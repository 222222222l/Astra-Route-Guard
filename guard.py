"""Codex Route Guard | Python 3.10+. No third party Python modules."""
import argparse, datetime as dt, io, json, math, os, queue, random, re, secrets
import shutil, struct, subprocess, sys, tempfile, threading, time, wave
from pathlib import Path

MODEL = "gpt-6.3-astra"
BASE = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "CodexRouteGuard"
PINS = ("0.179.0", "0.177.4")
HINTS = {
    0: "本次检查通过，后端模型身份未知。",
    10: "线程配置、模型目录或 CLI 版本不符，已停止。",
    11: "当前线程收到服务明确改模事件，已请求停止。请查看原因。",
    12: "服务明确拒绝音频输入。当前路径能力异常，具体模型未知。",
    13: "小测未通过或使用了工具。暂停正式任务，不能据此判断模型。",
    14: "触及时间、用量或步骤上限，停止当前任务。",
    15: "登录、协议、权限、服务或环境异常，任务未获放行或未完成。",
    16: "手动取消。",
    17: "没有可分析的本地会话。"
}
class Halt(Exception):
    def __init__(self, code, kind):
        self.code, self.kind = code, kind
        super().__init__(kind)

def compact(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))

def label(x):
    return x if isinstance(x, str) and re.fullmatch(r"[a-zA-Z0-9_.:/-]{1,96}", x) else "unknown"

def check_error(error):
    msg = compact(error).lower()
    if "audio input is not supported by this model" in msg or "does not support audio input" in msg:
        raise Halt(12, "AUDIO_REJECTED")
    for key, kind in [("rate_limit","RATE_LIMIT"),("usage limit","USAGE_LIMIT"),
                      ("overloaded","SERVICE_BUSY"),("unauthorized","AUTH_ERROR"),
                      ("login","AUTH_ERROR"),("audio","AUDIO_TRANSPORT_OR_FORMAT"),
                      ("sandbox","SANDBOX_ERROR"),("invalid params","INVALID_PARAMS")]:
        if key in msg:
            raise Halt(15, kind)
    raise Halt(15, "RPC_OR_TURN_ERROR")

def sample(seed):
    # Three independent checks from asset calibration and incremental builds.
    rng = random.Random(seed)
    base = [rng.randrange(20, 55) for _ in range(5)]
    rows = [[n-rng.randint(0,9) for n in base] for _ in range(4)]
    k = rng.randrange(5)
    rows[0] = [n-10 for n in base]
    rows[0][k] = base[k]+1
    rng.shuffle(rows)
    eligible = [i for i,row in enumerate(rows) if all(a<=b for a,b in zip(row,base))]
    best = min(eligible,key=lambda i:(sum(rows[i]),i))
    worst = rows[best].index(max(rows[best]))
    nodes = list("ABCDEFGH")
    rng.shuffle(nodes)
    x,y,z,u,v,w,d,e = nodes
    edges = [(x,z),(z,u),(y,u),(u,w),(d,e),(v,d),(x,y)]
    rng.shuffle(edges)
    affected = {x}
    for _ in nodes:
        affected.update([b for a,b in edges if a in affected])
    expect = [best+1, worst+1, "".join(sorted(affected-{x}))]
    task = ("One isolated QA check. Use no tools, files, commands or delegation. Return only a JSON "
            "array [row_number,column_number,\"letters\"]. Rows and columns start at 1. "
            f"Baseline errors {base}. Candidate rows {rows}. Discard any row above baseline "
            "in ANY column. Of remaining rows pick lowest sum, ties first. Give its row number "
            "and the column of its largest error, ties first. Separately, in this build graph "
            f"{','.join(a+'>'+b for a,b in edges)} A>B means B depends on A. "
            f"If {x} changes, give all transitive dependents including direct ones, except {x}, "
            "as one alphabetically sorted string without spaces.")
    return task, expect

def tone():
    data = io.BytesIO()
    with wave.open(data, "wb") as w:
        w.setparams((1,2,24000,0,"NONE","not compressed"))
        w.writeframes(b"".join(struct.pack("<h",int(4800*math.sin(2*math.pi*440*i/24000)))
                                for i in range(28800)))
    return data.getvalue()

def grade(answer, expected):
    answer = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$","",answer.strip(),flags=re.I)
    try:
        a = json.loads(answer)
        return (isinstance(a,list) and len(a)==3 and type(a[0]) is type(a[1]) is int
                and a == expected)
    except (ValueError, RecursionError):
        return False

def launcher(opt):
    if opt.pin:
        path = BASE / opt.pin / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
    elif opt.cli:
        path = Path(opt.cli).expanduser().absolute()
    else:
        found = shutil.which("codex")
        if not found:
            raise Halt(15,"CLI_MISSING")
        path = Path(found)
        if path.parent.resolve()==Path.cwd().resolve():
            raise Halt(15,"USE_EXPLICIT_TRUSTED_CLI")
    if path.suffix.lower() in (".cmd",".bat",".ps1"):
        path = path.parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
    if not path.is_file():
        raise Halt(15,"CLI_NOT_INSTALLED")
    if path.suffix.lower() in (".js",".mjs"):
        node = shutil.which("node")
        if not node or Path(node).parent.resolve() == Path.cwd().resolve():
            raise Halt(15,"NODE_MISSING_OR_LOCAL")
        return [node,str(path)]
    return [str(path)]

def audit(root, count):
    # Only parse metadata. Never search natural-language output for model names.
    files = sorted(((p.stat().st_mtime, p) for p in root.rglob("rollout-*.jsonl")
                    if p.is_file() and not p.is_symlink()),reverse=True)[:count]
    rows = []
    for stamp,path in files:
        seen, args, sub, errors, switches, totals = set(), [], False, 0, 0, None
        version = "unknown"
        try:
            with path.open("rb") as f:
                for raw in f:
                    if b'turn_context' not in raw and b'session_meta' not in raw and b'token_count' not in raw:
                        continue
                    try:
                        o = json.loads(raw)
                    except (ValueError, RecursionError):
                        errors += 1
                        continue
                    if not isinstance(o,dict) or not isinstance(o.get("payload"),dict):
                        continue
                    p = o["payload"]
                    if o.get("type")=="session_meta":
                        version = label(p.get("cli_version"))
                        sub = "subagent" in compact(p.get("source")).lower()
                    elif o.get("type")=="turn_context":
                        name = label(p.get("model"))
                        if name=="unknown": continue
                        if args and name != args[-1]: switches+=1
                        if not args or name!=args[-1]: args.append(name)
                        seen.add((name,label(p.get("effort"))))
                    elif o.get("type")=="event_msg" and p.get("type")=="token_count":
                        info = p.get("info")
                        usage = info.get("total_token_usage") if isinstance(info,dict) else None
                        if isinstance(usage,dict):
                            totals = {k:usage[k] for k in ("output_tokens","reasoning_output_tokens")
                                      if type(usage.get(k)) is int}
        except OSError: errors+=1
        rows.append(dict(time=dt.datetime.fromtimestamp(stamp).astimezone().isoformat(timespec="seconds"),
                         cli=version,subagent=sub,configured=sorted(seen),configuration_changes=switches,
                         last_total=totals,read_errors=errors))
    return rows

class Channel:
    """Single stdio app-server. Requests and notifications share the same stream."""
    def __init__(self, cmd, cwd):
        self.proc = subprocess.Popen(cmd+["app-server"],cwd=cwd,stdin=subprocess.PIPE,
                  stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,shell=False)
        self.q = queue.Queue(maxsize=256)
        self.seq = 0
        threading.Thread(target=self._read,daemon=True).start()
    def _read(self):
        try:
            for line in self.proc.stdout:
                try: self.q.put(json.loads(line))
                except (ValueError, RecursionError):
                    self.q.put(None)
                    break
        finally:
            self.q.put(None)
    def send(self,method,params,request=True):
        obj = dict(method=method,params=params)
        if request:
            self.seq+=1
            obj["id"] = self.seq
        self.proc.stdin.write((compact(obj)+"\n").encode())
        self.proc.stdin.flush()
        return obj.get("id")
    def recv(self,deadline):
        left = deadline-time.monotonic()
        if left<=0: raise Halt(14,"TIME_LIMIT")
        try: obj = self.q.get(timeout=left)
        except queue.Empty: raise Halt(14,"TIME_LIMIT")
        if not isinstance(obj,dict): raise Halt(15,"CLI_STREAM_CLOSED")
        return obj
    def close(self):
        try: self.proc.stdin.close()
        except OSError: pass
        try: self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try: self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2)
        self.proc.stdout.close()

class Guard:
    def __init__(self,channel,opt,report):
        self.ch,self.opt,self.report = channel,opt,report
        self.tid=self.turn=None
        self.stage="setup"
        self.finished=False
        self.sent=False
        self.last=None
        self.tokens=0
        self.steps=0
        self.deadline=time.monotonic()+opt.seconds
        self.end=self.deadline
        self.messages={}
        self.delta={}
    def rpc(self,name,params):
        id_ = self.ch.send(name,params)
        while True:
            msg = self.ch.recv(self.end)
            if msg.get("method"): self.event(msg)
            elif msg.get("id")==id_:
                if msg.get("error"): check_error(msg["error"])
                if not isinstance(msg.get("result"),dict): raise Halt(15,"NO_RPC_RESULT")
                return msg["result"]
            else: raise Halt(15,"UNEXPECTED_RPC")
    def setup(self,cwd):
        self.end=min(self.deadline,time.monotonic()+45)
        self.rpc("initialize",{"clientInfo":{"name":"codex_route_guard","version":"1.0.0",
                                             "title":"Codex Route Guard"}})
        self.ch.send("initialized",{},False)
        acc = self.rpc("account/read",{"refreshToken":False}).get("account") or {}
        if acc.get("type")!="chatgpt": raise Halt(15,"CHATGPT_LOGIN_REQUIRED")
        cursor=None
        for _ in range(12):
            page = self.rpc("model/list",{"limit":100,"cursor":cursor,"includeHidden":False})
            found=next((m for m in page["data"] if m.get("model")==self.opt.model),None)
            if found: break
            cursor=page.get("nextCursor")
            if not cursor: break
        if not found: raise Halt(10,"MODEL_NOT_LISTED")
        if self.opt.effort not in [x.get("reasoningEffort") for x in found.get("supportedReasoningEfforts",[])]:
            raise Halt(10,"EFFORT_NOT_LISTED")
        self.report["catalog_audio"] = "audio" in found.get("inputModalities",[])
        if self.opt.audio and not self.report["catalog_audio"]: raise Halt(10,"AUDIO_NOT_ADVERTISED")
        # Never ask for a more permissive thread. A write task explicitly opts in on turn two.
        data=self.rpc("thread/start",{"model":self.opt.model,"cwd":str(cwd),
                      "approvalPolicy":"never","sandbox":"read-only","ephemeral":True,
                      "config":{"model_reasoning_effort":self.opt.effort,"web_search":"disabled"},
                      "developerInstructions":"Stay in this one thread. Do not delegate or use external services, apps, MCP or web. For the first QA check, use no tools."})
        self.tid=data["thread"]["id"]
        self.report["configured"]=label(data.get("model"))
        if not self.tid or data.get("model")!=self.opt.model or data.get("modelProvider")!="openai":
            raise Halt(10,"THREAD_CONFIG_MISMATCH")
        if data.get("reasoningEffort") not in (None,self.opt.effort): raise Halt(10,"EFFORT_MISMATCH")
        if data.get("serviceTier") not in (None,"default","standard"): raise Halt(10,"CHECK_SPEED_TIER")
        sandbox=data.get("sandbox",{})
        if sandbox.get("type")!="readOnly" or sandbox.get("networkAccess") or data.get("approvalPolicy")!="never":
            raise Halt(15,"THREAD_PERMISSIONS_MISMATCH")
    def event(self,msg):
        name=msg["method"]
        p=msg.get("params") or {}
        if "id" in msg:
            # No approval, user input or credential requests are answered automatically.
            raise Halt(15,"INTERACTIVE_REQUEST")
        if name=="warning" and (not self.tid or p.get("threadId") in (None,self.tid)):
            warn=compact(p.get("message","")).lower()
            if "fallback metadata" in warn or "model metadata" in warn and "not found" in warn:
                raise Halt(10,"MISSING_MODEL_METADATA")
            if self.opt.audio and "audio" in warn: raise Halt(15,"AUDIO_WARNING")
        if not self.tid or p.get("threadId")!=self.tid: return
        if name=="model/rerouted":
            self.report["reroute"]={k:label(p.get(k)) for k in ("fromModel","toModel","reason")}
            if self.turn is None and self.sent: self.turn=p.get("turnId")
            raise Halt(11,"REPORTED_REROUTE")
        turn=p.get("turn",{})
        tid=p.get("turnId") or turn.get("id")
        if not self.sent or not tid: return
        if tid==self.last: return
        if not self.turn: self.turn=tid
        if tid!=self.turn: raise Halt(15,"UNEXPECTED_TURN")
        if name=="error":
            if not p.get("willRetry") or "audio" in compact(p.get("error")).lower(): check_error(p.get("error"))
            raise Halt(15,"STOP_ON_RETRY")
        if name=="thread/tokenUsage/updated":
            total=p["tokenUsage"]["total"]
            n=total["totalTokens"]
            if type(n) is not int or n<0: raise Halt(15,"BAD_USAGE")
            self.tokens=max(self.tokens,n)
            self.report["tokens_observed"]=self.tokens
            self.report["output_tokens"]=total.get("outputTokens")
            self.report["reasoning_tokens"]=total.get("reasoningOutputTokens")
            if self.tokens>=self.opt.tokens: raise Halt(14,"TOKEN_LIMIT")
        if name in ("item/started","item/completed"):
            item=p.get("item",{})
            kind=item.get("type")
            if kind in ("commandExecution","fileChange","mcpToolCall","collabAgentToolCall",
                        "webSearch","dynamicToolCall","imageGeneration","toolCall"):
                if self.stage=="probe": raise Halt(13,"PROBE_USED_TOOL")
                if kind not in ("commandExecution","fileChange"): raise Halt(15,"UNEXPECTED_TOOL")
                if name=="item/started":
                    self.steps+=1
                    self.report["tools_started"]=self.steps
                    if self.steps>self.opt.steps: raise Halt(14,"STEP_LIMIT")
            if name=="item/completed" and kind=="agentMessage": self.message(item)
        if name=="item/agentMessage/delta":
            key=p["itemId"]
            self.delta[key]=self.delta.get(key,"")+p["delta"]
        if name=="turn/completed":
            self.finished=True
            if turn.get("status")!="completed": check_error(turn.get("error"))
            for item in turn.get("items",[]):
                if item.get("type")=="agentMessage": self.message(item)
    def message(self,item):
        if item.get("phase")!="commentary" and item.get("text"):
            self.messages[item["id"]]=item["text"]
    def one_turn(self,stage,items):
        self.stage=self.report["stage"]=stage
        self.finished=False
        self.last,self.turn=self.turn,None
        self.messages.clear()
        self.delta.clear()
        self.end=min(self.deadline,time.monotonic()+self.opt.probe_seconds) if stage=="probe" else self.deadline
        if time.monotonic()>=self.end: raise Halt(14,"TIME_LIMIT")
        self.sent=True
        write=(stage=="task" and self.opt.write)
        params={"threadId":self.tid,"input":items,"effort":self.opt.effort,"model":self.opt.model,
                "approvalPolicy":"never","sandboxPolicy":{"type":"workspaceWrite" if write else "readOnly",
                                                         "networkAccess":False}}
        reply=self.rpc("turn/start",params)
        actual=reply["turn"]["id"]
        if not actual or self.turn and self.turn!=actual: raise Halt(15,"TURN_ID_MISMATCH")
        self.turn=actual
        while not self.finished:
            msg=self.ch.recv(self.end)
            if "method" not in msg: raise Halt(15,"UNEXPECTED_RESPONSE")
            self.event(msg)
        self.sent=False
        result=list(self.messages.values()) or list(self.delta.values())
        if not result: raise Halt(15,"EMPTY_ANSWER")
        return result[-1]
    def stop(self):
        if not self.sent or self.finished or not self.tid: return
        self.report["interrupt"]="unconfirmed"
        try:
            until=time.monotonic()+3
            while not self.turn:
                m=self.ch.recv(until)
                p=m.get("params",{})
                if p.get("threadId")==self.tid: self.turn=p.get("turnId") or p.get("turn",{}).get("id")
                if m.get("result",{}).get("turn"): self.turn=m["result"]["turn"]["id"]
            self.ch.send("turn/interrupt",{"threadId":self.tid,"turnId":self.turn})
            while True:
                m=self.ch.recv(until)
                p=m.get("params",{})
                t=p.get("turn",{})
                if m.get("method")=="turn/completed" and p.get("threadId")==self.tid and t.get("id")==self.turn:
                    self.report["interrupt"]=label(t.get("status"))
                    return
        except (Exception,KeyboardInterrupt): pass
    def execute(self,cwd,task,folder):
        self.setup(cwd)
        prompt,expected=sample(self.opt.seed)
        items=[{"type":"text","text":prompt}]
        if self.opt.audio:
            wav=folder/"signal.wav"
            wav.write_bytes(tone())
            items[0]["text"]+=" The attached synthetic tone is a transport test. Ignore its contents."
            items.append({"type":"localAudio","path":str(wav)})
        start=time.monotonic()
        answer=self.one_turn("probe",items)
        self.report["probe_s"]=round(time.monotonic()-start,2)
        if not grade(answer,expected): raise Halt(13,"QA_CHECK_FAILED")
        self.report["qa"]="pass"
        if self.opt.audio: self.report["audio_observation"]="no_visible_rejection"
        if not self.tokens: raise Halt(15,"NO_TOKEN_TELEMETRY")
        self.report["probe_tokens"]=self.tokens
        if task:
            if time.monotonic()>=self.deadline: raise Halt(14,"TIME_LIMIT")
            print("小测通过。开始同线程任务，继续监听改模事件和用量。",file=sys.stderr,flush=True)
            return self.one_turn("task",[{"type":"text","text":task}])
        return None

def positive(s):
    n=int(s)
    if n<1: raise argparse.ArgumentTypeError("value must be positive")
    return n

def options(argv=None):
    ap=argparse.ArgumentParser(description="Codex Route Guard | audit 离线，probe 和 run 消耗订阅额度。")
    modes=ap.add_subparsers(dest="mode",required=True)
    a=modes.add_parser("audit",help="只统计本地配置变化，不能还原隐藏路由")
    a.add_argument("--root",type=Path,default=Path(os.getenv("CODEX_HOME") or Path.home()/".codex")/"sessions")
    a.add_argument("--count",type=positive,default=12)
    for name in ("probe","run"):
        a=modes.add_parser(name,help="小测" if name=="probe" else "通过小测后发送一个正式任务")
        group=a.add_mutually_exclusive_group()
        group.add_argument("--cli",help="受信任的 codex.exe 或 bin/codex.js 绝对路径")
        group.add_argument("--pin",choices=PINS,help="选择已安装的独立 CLI")
        a.add_argument("--model",default=MODEL)
        a.add_argument("--effort",default="high")
        a.add_argument("--audio",action="store_true",help="同时发送本地合成短音")
        a.add_argument("--seed",type=int,default=secrets.randbelow(1000000))
        a.add_argument("--tokens",type=positive,default=60000 if name=="run" else 20000)
        a.add_argument("--seconds",type=positive,default=480 if name=="run" else 120)
        a.add_argument("--probe-seconds",type=positive,default=90)
        a.add_argument("--steps",type=positive,default=12)
        a.add_argument("--no-log",action="store_true")
        if name=="run":
            a.add_argument("--task",type=Path,required=True,help="UTF-8 任务说明文件，开测前只在本机读取")
            a.add_argument("--cwd",type=Path,required=True,help="现有项目目录")
            a.add_argument("--write",action="store_true",help="仅第二轮请求开放工作区写入，建议使用临时 worktree")
        else:
            a.set_defaults(write=False)
    opt=ap.parse_args(argv)
    if opt.mode!="audit" and (label(opt.model)=="unknown" or label(opt.effort)=="unknown"):
        ap.error("invalid model or effort")
    return opt

def main(argv=None):
    opt=options(argv)
    if opt.mode=="audit":
        try: rows=audit(opt.root,opt.count)
        except OSError: rows=[]
        if not rows:
            print(HINTS[17])
            return 17
        print("仅显示配置和用量，无法由历史记录鉴别后端模型。")
        for row in rows: print(compact(row))
        return 0
    if opt.mode=="run":
        try:
            task=opt.task.read_text(encoding="utf-8-sig").strip()
            work=opt.cwd.resolve(strict=True)
            if not task or not work.is_dir() or len(task)>64000: raise ValueError()
        except (OSError,ValueError):
            print("请提供现有项目目录和非空 UTF-8 任务文件，最多 64000 个字符。",file=sys.stderr)
            return 15
    else: task=None
    report=dict(time=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                requested=opt.model,effort=opt.effort,seed=opt.seed,audio=opt.audio,
                mode=opt.mode,write=opt.write,stage="setup",backend_identity="unknown")
    start=time.monotonic()
    code,kind=0,"PASS"
    result=None
    try:
        cmd=launcher(opt)
        with tempfile.TemporaryDirectory(prefix="codex-guard-") as td:
            tmp=Path(td)
            version=subprocess.run(cmd+["--version"],capture_output=True,cwd=tmp,timeout=15,check=True)
            match=re.search(r"codex-cli\s+([0-9][\w.+-]*)",version.stdout.decode(errors="replace"))
            if not match: raise Halt(15,"VERSION_UNKNOWN")
            report["cli"]=match[1]
            if opt.pin and match[1]!=opt.pin: raise Halt(10,"CLI_VERSION_MISMATCH")
            cwd=work if task else tmp
            if os.name == "nt" and opt.pin == "0.179.0":
                cmd = [*cmd, "--enable", "respect_system_proxy"]
                report["proxy_policy"] = "respect_system_proxy"
            channel=Channel(cmd,cwd)
            guard=Guard(channel,opt,report)
            try: result=guard.execute(cwd,task,tmp)
            finally:
                guard.stop()
                channel.close()
    except Halt as exc: code,kind=exc.code,exc.kind
    except KeyboardInterrupt: code,kind=16,"CANCELLED"
    except Exception as exc: code,kind=15,"LOCAL_"+type(exc).__name__
    report.update(code=code,status=kind,elapsed_s=round(time.monotonic()-start,2))
    print(HINTS[code],file=sys.stderr)
    print(compact(report),file=sys.stderr)
    if not opt.no_log:
        try:
            BASE.mkdir(mode=0o700,parents=True,exist_ok=True)
            with (BASE/"checks.jsonl").open("a",encoding="utf-8") as f: f.write(compact(report)+"\n")
        except OSError: print("无法写入本地统计记录。",file=sys.stderr)
    if result: print(result)
    return code

if __name__=="__main__":
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"): stream.reconfigure(encoding="utf-8",errors="replace")
    sys.exit(main())
