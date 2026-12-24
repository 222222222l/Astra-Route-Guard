"""Local extension for Route Guard 1.0. One app-server and thread per invocation."""
import argparse
import datetime as dt
import hashlib
import json
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path
import guard as base

PIN = "0.179.0"
CLI = (base.BASE / PIN / "node_modules/@openai/codex-win32-x64/vendor"
       / "x86_64-pc-windows-msvc/bin/codex.exe")


def status(text):
    print(text, file=sys.stderr, flush=True)


def observer_hook(run):
    """Our installed read-only hooks do not indicate task execution."""
    if run.get("eventName") not in ("userPromptSubmit", "preModelRequest", "postModelRequest"):
        return False
    if run.get("source")!="user" or run.get("status") not in ("running","completed"):
        return False
    try:
        path=Path(run["sourcePath"])
        if path.resolve()!=Path.home()/".codex/hooks.json":
            return False
        receipt=json.loads((base.BASE/"desktop/install.json").read_text(encoding="utf-8"))
        return hashlib.sha256(path.read_bytes()).hexdigest()==receipt["hooks_sha"]
    except (ValueError, KeyError, OSError, TypeError):
        return False


class Managed(base.Guard):
    def rpc(self, name, params):
        if name == "thread/start":
            params["developerInstructions"] = (
                "Stay in this thread. Never delegate or use external services, apps, MCP "
                "or web. Use no tools for any isolated QA check. The synthetic tone "
                "when attached is a transport test only. Ignore its contents.")
        reply = super().rpc(name, params)
        if name == "model/list" and self.opt.check == "auto":
            for entry in reply["data"]:
                if entry.get("model") == self.opt.model:
                    self.opt.audio = "audio" in entry.get("inputModalities", [])
                    break
        return reply

    def event(self, msg):
        p = msg.get("params") or {}
        method = msg["method"]
        if self.tid and p.get("threadId") == self.tid:
            if method == "model/verification":
                raise base.Halt(15, "ACCOUNT_VERIFICATION_REQUIRED")
            if method == "model/rerouted":
                # In particular, never retry a policy reroute.
                return super().event(msg)
            t = p.get("turn") or {}
            turn_id = p.get("turnId") or t.get("id")
            if (self.sent and turn_id and turn_id != self.last
                    and (not self.turn or turn_id == self.turn)):
                if method in ("item/started", "item/completed"):
                    kind = p["item"].get("type")
                    if kind != "userMessage":
                        self.activity = True
                    if kind in ("collabToolCall", "imageView"):
                        raise base.Halt(15, "UNEXPECTED_TOOL")
                elif method.startswith("hook/"):
                    if not observer_hook(p.get("run") or {}):
                        self.activity = True
                elif method.startswith(("item/", "turn/diff", "turn/plan")):
                    self.activity = True
                if method == "error":
                    error = p.get("error") or {}
                    info = error.get("codexErrorInfo")
                    code = next(iter(info), None) if isinstance(info,dict) else info
                    detail = info.get(code) if isinstance(info,dict) else None
                    http = detail.get("httpStatusCode") if isinstance(detail,dict) else None
                    msg_text = base.compact(error).lower()
                    signal = dict(kind=base.label(code), http=http if type(http) is int else None,
                                  retry=p.get("willRetry") is True)
                    self.report.setdefault("errors",[]).append(signal)
                    transport = (code in ("httpConnectionFailed","responseStreamConnectionFailed",
                                          "responseStreamDisconnected") or
                                 (code in (None,"other") and any(x in msg_text for x in
                                     ("stream disconnected","connection reset","timed out",
                                      "error sending request","websocket connection","reconnecting"))))
                    if (signal["retry"] and self.stage == "probe" and not self.activity
                            and transport and http in (None,408,500,502,503,504)
                            and not any(s in msg_text for s in ("audio","usage","rate limit","rate_limit",
                                       "ratelimit","auth","login","policy","safety","verification","quota"))
                            and self.report.get("cli_retries",0) < self.opt.reconnects):
                        self.report["cli_retries"] = self.report.get("cli_retries",0)+1
                        status("预检连接异常，等待 CLI 在本回合内自行重连。")
                        return
                    if signal["retry"] and transport and self.stage == "probe" and not self.activity and self.report.get("cli_retries",0) >= self.opt.reconnects:
                        raise base.Halt(15, "PROBE_RECONNECT_LIMIT")
                if method == "error" and self.opt.audio and p.get("willRetry") is False:
                    # A refusal notification may precede turn/completed. Wait for
                    # the terminal failure, watching for tools, policy and limits.
                    try:
                        base.check_error(p.get("error"))
                    except base.Halt as exc:
                        if exc.kind == "AUDIO_REJECTED":
                            self.audio_error = True
                            self.end = min(self.end, time.monotonic() + 8)
                            return
                if method == "turn/completed":
                    if any(i.get("type") != "userMessage" for i in t.get("items", [])):
                        self.activity = True
                    self.failed = t.get("status") == "failed"
                    if self.audio_error and not self.failed:
                        raise base.Halt(15, "AUDIO_STATUS_CONFLICT")
        return super().event(msg)

    def checked_turn(self, stage, items):
        self.failed = self.activity = self.audio_error = False
        before = self.tokens
        result = self.one_turn(stage, items)
        if self.tokens <= before:
            raise base.Halt(15, "NO_TOKEN_TELEMETRY")
        return result

    def wait_retry(self, seconds):
        # Read the live channel even while waiting, so a reroute is never
        # discarded between attempts. TIME_LIMIT here means end of backoff.
        until = time.monotonic() + seconds
        if until >= self.deadline:
            raise base.Halt(14, "TIME_LIMIT")
        while True:
            try:
                msg = self.ch.recv(until)
            except base.Halt as exc:
                if exc.kind == "TIME_LIMIT" and time.monotonic() >= until:
                    return
                raise
            if "method" not in msg:
                raise base.Halt(15, "UNEXPECTED_RESPONSE")
            self.event(msg)

    def execute(self, cwd, tasks, folder):
        self.setup(cwd)
        self.report["audio"] = self.opt.audio
        self.report["thread_config_checked"] = True
        status("已核对线程配置。检查方式为" + ("合成音频和答题。" if self.opt.audio else "纯文本答题。"))
        if self.opt.mode == "check":
            return
        audio = []
        if self.opt.audio:
            wav = folder / "signal.wav"
            wav.write_bytes(base.tone())
            audio = [{"type": "localAudio", "path": str(wav)}]
        history = self.report["attempts"] = []
        for index, task in enumerate(tasks or [None], 1):
            for attempt in range(1, self.opt.attempts + 1):
                seed = self.opt.seed + len(history)
                row = dict(segment=index, attempt=attempt, seed=seed)
                history.append(row)
                prompt, expected = base.sample(seed)
                status(f"第 {index} 段，预检 {attempt}/{self.opt.attempts}。")
                try:
                    answer = self.checked_turn("probe", [{"type":"text","text":prompt}] + audio)
                    if not base.grade(answer, expected):
                        raise base.Halt(13, "QA_CHECK_FAILED")
                    row["qa"] = "pass"
                    if task:
                        status("预检通过，正在同一会话发送正式任务。")
                        answer = self.checked_turn("task", [{"type":"text","text":task}] + audio)
                        print(answer, flush=True)
                        self.report["completed_segments"] = index
                    row["status"] = "PASS"
                    break
                except base.Halt as exc:
                    row.update(status=exc.kind, stage=self.stage)
                    retry_qa = (exc.kind == "QA_CHECK_FAILED" and self.stage == "probe"
                                and self.finished and not self.sent)
                    retry_audio = (exc.kind == "AUDIO_REJECTED" and self.opt.audio
                                   and self.failed and self.finished and not self.activity
                                   and (self.stage == "probe" or not self.opt.write))
                    if attempt >= self.opt.attempts or not (retry_qa or retry_audio):
                        raise
                    self.sent = False
                    delay = min(60, 5 * 2 ** (attempt - 1))
                    status(f"{exc.kind}，暂停 {delay} 秒后在原线程重新预检。Ctrl+C 取消。")
                    self.wait_retry(delay)


def options(argv=None):
    parser = argparse.ArgumentParser(description="Astra 6.3 同线程分段预检与有限重试。probe/run 消耗额度。")
    parser.add_argument("mode", choices=["check", "probe", "run"])
    parser.add_argument("--check", choices=["auto", "text", "audio"], default="auto",
                        help="自动看目录 / 只答题 / 强制音频并答题")
    parser.add_argument("--attempts", type=int, choices=range(1, 11), default=3,
                        help="每段总尝试次数，默认 3，最多 10")
    parser.add_argument("--cwd", type=Path)
    parser.add_argument("--task", action="append", type=Path, default=[], help="UTF-8 文本，可重复添加分段任务")
    parser.add_argument("--write", action="store_true", help="仅允许正式回合请求工作区写入")
    parser.add_argument("--seconds", type=base.positive, default=480)
    parser.add_argument("--probe-seconds", type=base.positive, default=90, help="每轮预检最长秒数")
    parser.add_argument("--reconnects", type=int, choices=range(0,6), default=2,
                        help="允许 CLI 在预检期间自行重连的累计次数，不重新提交任务")
    parser.add_argument("--tokens", type=base.positive, default=60000)
    parser.add_argument("--steps", type=base.positive, default=12)
    parser.add_argument("--no-log", action="store_true")
    opt = parser.parse_args(argv)
    if opt.mode == "run":
        if not opt.task or not opt.cwd:
            parser.error("run 需要 --task 和 --cwd")
    elif opt.task or opt.cwd or opt.write:
        parser.error("--task、--cwd 和 --write 仅用于 run")
    opt.audio = opt.check == "audio"
    opt.effort, opt.model = "high", base.MODEL
    opt.seed = secrets.randbelow(1000000)
    return opt


def main(argv=None):
    opt = options(argv)
    start = time.monotonic()
    report = dict(time=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                  client="managed-1.2", mode=opt.mode, requested=opt.model, effort=opt.effort,
                  check=opt.check, stage="setup", write=opt.write, backend_identity="unknown")
    code, kind = 0, "SETUP_OK" if opt.mode == "check" else "PASS"
    try:
        tasks = [path.read_text(encoding="utf-8-sig").strip() for path in opt.task]
        if any(not t or len(t)>64000 for t in tasks) or (opt.cwd and not opt.cwd.is_dir()):
            raise base.Halt(15, "INVALID_INPUT")
        with tempfile.TemporaryDirectory(prefix="route-guard-") as folder:
            tmp = Path(folder)
            cwd = opt.cwd.resolve(strict=True) if opt.cwd else tmp
            if not CLI.is_file():
                raise base.Halt(15, "CLI_NOT_INSTALLED")
            version = subprocess.run([str(CLI),"--version"], capture_output=True,
                                     cwd=tmp, timeout=15, check=True).stdout.decode().strip()
            if version != "codex-cli " + PIN:
                raise base.Halt(10, "CLI_VERSION_MISMATCH")
            report["cli"] = PIN
            # Scope the native proxy policy to this CLI. Keep TLS verification,
            # the user's proxy bypass list and desktop settings unchanged.
            report["proxy_policy"] = "respect_system_proxy"
            ch = base.Channel([str(CLI), "--enable", "respect_system_proxy"], cwd)
            g = Managed(ch, opt, report)
            try:
                g.execute(cwd, tasks, tmp)
            finally:
                g.stop()
                ch.close()
    except base.Halt as exc:
        code, kind = exc.code, exc.kind
    except KeyboardInterrupt:
        code, kind = 16, "CANCELLED"
    except Exception as exc:
        code, kind = 15, "LOCAL_" + type(exc).__name__
    report.update(code=code, status=kind, elapsed_s=round(time.monotonic()-start, 2))
    status("已完成配置检查，未发起模型回合。" if kind == "SETUP_OK" else base.HINTS[code])
    if kind == "PROBE_RECONNECT_LIMIT":
        status("预检连接中断，已达重连上限。本结果无法判定音频能力或模型身份。")
    status(base.compact(report))
    if not opt.no_log:
        try:
            with (base.BASE / "checks.jsonl").open("a", encoding="utf-8") as f:
                f.write(base.compact(report)+"\n")
        except OSError:
            status("无法写入统计文件。")
    return code


if __name__ == "__main__":
    sys.exit(main())
