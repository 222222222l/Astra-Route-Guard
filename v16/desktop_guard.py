"""Desktop hooks: synthetic audio before protected work, optional in-turn fingerprints."""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys
import time
from pathlib import Path

from route_policy import SETTINGS, EFFORTS, read_rules, scope_key, birth_ms, resolve_rule

TARGET = "gpt-6.3-astra"
HOME = Path(__file__).resolve().parent
DB = HOME / "turns.sqlite"
# Only look for the precise mismatch warning of the active thread and turn.
# LOG is used only to match diagnostic warnings. current_effort uses the
# current thread's turn_context metadata separately, never a user's message.
LOG = Path(os.getenv("CODEX_HOME") or Path.home()/".codex").resolve() / "logs_2.sqlite"
EVENTS = ("UserPromptSubmit","PreModelRequest","PostModelRequest","PreToolUse","PostCompact","Stop","SubagentStop")
DENIED = "Route Guard 已拦截本回合的工具。请停止操作，检查改动和模型设置，另开一轮复核。"


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]


def marked(prompt):
    # Scope selection to user input, not quoted instructions or file contents.
    return bool(re.search(r"(?:\A\s*|(?:^|\n)# My request:\s*)【关键】",prompt or ""))


def block(event,reason):
    msg = "Route Guard · " + reason
    if event=="PreToolUse":
        return {"systemMessage":msg,"hookSpecificOutput":{
            "hookEventName":event,"permissionDecision":"deny","permissionDecisionReason":msg}}
    if event=="UserPromptSubmit":
        return {"continue":False,"stopReason":msg,"systemMessage":msg}
    return {}


def mismatch(thread,turn,start):
    # Local diagnostic records are asynchronous and may not exist. A missing
    # warning is never a positive identity assertion. Query returns a bit only.
    if not LOG.is_file() or not all(isinstance(i,str) and re.fullmatch("[0-9a-fA-F-]{32,36}",i) for i in (thread,turn)):
        return False
    try:
        db = sqlite3.connect(LOG.as_uri()+"?mode=ro",uri=True, timeout=.08)
        try:
            return bool(db.execute("""SELECT 1 FROM logs WHERE thread_id=? AND ts>=?
                AND level='WARN' AND target LIKE 'codex_core::session%'
                AND instr(feedback_log_body,?)>0
                AND feedback_log_body GLOB '*server reported model * while requested model was gpt-6.3-astra'
                LIMIT 1""",(thread,start-1,turn)).fetchone())
        finally:
            db.close()
    except sqlite3.Error:
        return False


PROVIDER_PIN = ""
ENGINE_DIR = "engine"
ENGINE_DIGEST = "b8e38c26d239bace72628cdd7c446847e26a44a1beabf25bf7bf4029e048d864"


def context_lines(f,tid):
    # Large tools can move turn_context far outside the final 2 MiB. Read
    # backward in bounded blocks, ignoring oversized non-metadata records.
    end=f.seek(0,2)
    carry=b""
    while end:
        start=max(0,end-2*1024*1024)
        f.seek(start)
        rows=(f.read(end-start)+carry).split(b"\n")
        if start:
            carry=rows.pop(0)[:2*1024*1024]
        for line in reversed(rows):
            if b'"turn_context"' in line[:200] and tid in line:
                yield line
            if b'"session_meta"' in line[:120] or (b'"task_started"' in line[:160] and tid in line):
                return
        end=start


def current_metadata(p):
    # Only the active turn is relevant. Never infer it from preferences or a previous turn.
    if p.get("model")!=TARGET:
        return None
    tid=p.get("turn_id")
    sid=p.get("agent_id") or p.get("thread_id") or p.get("session_id")
    if not all(isinstance(i,str) and re.fullmatch("[0-9a-fA-F-]{32,36}",i) for i in (tid,sid)):
        return None
    try:
        path=Path(p.get("transcript_path") or "").resolve(strict=True)
        if os.name=="nt" and re.match(r"^\\\\\?\\[a-zA-Z]:\\",str(path)):
            short=Path(str(path)[4:]).resolve(strict=True)
            if not short.samefile(path):return None
            path=short
        if not path.is_relative_to(LOG.parent/"sessions") or not path.name.endswith("-"+sid+".jsonl"):
            return None
        with path.open("rb") as f:
            provider=version=None
            try:
                first=json.loads(f.readline(2*1024*1024))
                meta=first.get("payload",{})
                if first.get("type")=="session_meta" and meta.get("id")==sid:
                    provider=meta.get("model_provider")
                    version=meta.get("cli_version")
            except (ValueError,AttributeError):pass
            for line in context_lines(f,tid.encode()):
                try: obj=json.loads(line)
                except ValueError:continue
                q=obj.get("payload") or {}
                if obj.get("type")=="turn_context" and q.get("turn_id")==tid:
                    if q.get("model")!=TARGET:
                        return None
                    return {"effort":q.get("effort"),"provider":provider,"version":version}
    except (ValueError, OSError, TypeError):
        pass
    return None


def current_effort(p):
    return (current_metadata(p) or {}).get("effort")


def dual(prompt):
    return bool(re.search(r"(?:\A\s*|(?:^|\n)# My request:\s*)【关键】\s*【指纹】",prompt or ""))


def fp_question(row):
    n=row["n"]+1
    counts=json.loads(row['counts'])
    return ("Route Guard 数字指纹。请单独、按顺序执行三条 PowerShell Write-Output，"
        "每步等待前一步返回，不并行。每条使用独立直觉，依次给出 1 到 355（含）之间的整数，"
        "只用空格分隔，允许重复，不计数递增、不用算法或脚本生成，不照抄先前序列。"
        f"三条分别要求 {counts[0]}、{counts[1]}、{counts[2]} 个。"
        "每次只提交一条，格式 Write-Output 'RGFP1 数字序列'，第二条用 RGFP2，第三条 RGFP3，"
        "替换数字序列为实际数字。不要附加命令或在最终回答中复述数字。"
        f"下一条是 RGFP{n}。若核验停止，不再尝试工作工具。")


def engine(samples,context=None):
    import subprocess
    folder=HOME/ENGINE_DIR
    h=hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            h.update(path.relative_to(folder).as_posix().encode()+b'\0'+hashlib.sha256(path.read_bytes()).digest())
    if h.hexdigest()!=ENGINE_DIGEST:
        raise RuntimeError("Engine integrity")
    worker=subprocess.run([sys.executable,"-I","-B","-X","utf8",str(folder/"fp_worker.py")],
        input=json.dumps({"samples":samples,"context":context or {}}).encode(),capture_output=True,timeout=83,check=True,cwd=folder,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    return json.loads(worker.stdout)


# Installed as one isolated, digest-pinned file. These tables are additive so
# existing turn/fp rows retain their meaning until a real recovery event.
BACKOFF = (2, 5)
NETWORK_WINDOW = 120
NETWORK_DELAYS = (2, 20, 45)
NETWORK_PER_TURN = 6
NETWORK_WITHOUT_PROGRESS = 3
SCORING_LEASE = 95  # worker timeout is 83s
RESUME = ("复核通过后，先核对工作区、任务进度和已有回执，只续做未完成部分。"
          "不重放已执行或结果不明的写入，不改变原任务授权范围。")


def segment(db, key):
    row = db.execute("SELECT * FROM segments WHERE key=?", (key,)).fetchone()
    return dict(row) if row else None


def store_row(db, table, values):
    # Column names come exclusively from our schema, never from hook input.
    assignments = ",".join(k+"=:"+k for k in values if k != "key")
    db.execute(f"UPDATE {table} SET {assignments} WHERE key=:key", values)


def network_event(db, s, fp, seg, failed):
    """Coalesce an interrupted request and its retries until the next probe starts."""
    key = s["key"]
    db.execute("INSERT OR IGNORE INTO network_recovery(key) VALUES(?)", (key,))
    net = dict(db.execute("SELECT * FROM network_recovery WHERE key=?", (key,)).fetchone())
    pending = net["consecutive"] > 0 and not s["passed"] and not db.execute(
        "SELECT 1 FROM audio_checks WHERE key=? AND status='testing'", (key,)).fetchone()
    # A failed Post plus the next Pre/finished retry is one disturbance.
    if pending and not failed:
        return
    if not pending and (net["rechecks"] >= NETWORK_PER_TURN or
                        net["consecutive"] >= NETWORK_WITHOUT_PROGRESS):
        s["reason"] = "network_limit"
        return
    now = time.time()
    recent = [t for t in json.loads(net["recent"]) if 0 <= now-t < NETWORK_WINDOW]
    recent = (recent + [now])[-len(NETWORK_DELAYS):]
    net["recent"] = json.dumps(recent)
    delay = NETWORK_DELAYS[len(recent)-1]
    net["pauses"] += int(len(recent) > 1)
    if pending:
        # More failures before the next probe extend the quiet period only.
        net["merged"] += 1
    else:
        net["rechecks"] += 1
        net["consecutive"] += 1
        renew(db, s, fp, seg, "sampling_retry")
    store_row(db, "network_recovery", net)
    db.execute("UPDATE segments SET retry_after=max(retry_after,?) WHERE key=?", (now+delay,key))


def request_failure(error):
    """Explicit refusal, policy, access and model errors take precedence over transport text."""
    if "audio input is not supported by this model" in error or "does not support audio input" in error:
        return "audio_rejected"
    if any(t in error for t in ("model/rerouted", "model rerouted", "server reported model")):
        return "reported_mismatch"
    if any(t in error for t in ("rate limit","rate_limit","ratelimit","quota","policy","unauthorized",
                                "authentication","forbidden","permission denied","usage limit","invalid api key",
                                "account verification","safety")) or re.search(r"\b(401|403|429)\b",error):
        return "access_or_limit"
    if any(t in error for t in ("timeout","timed out","deadline exceeded","connection reset","stream disconnected",
                                "connection closed","connection refused","connection aborted",
                                "connection failed","connection lost","broken pipe","error sending request",
                                "network is unreachable","network error","unexpected eof","stream ended",
                                "stream closed","websocket disconnected","streamdisconnected",
                                "connectionfailed","连接超时","请求超时","连接中断","连接重置","连接断开")) or \
            re.search(r"\b(408|502|503|504)\b",error):
        return "sampling_retry"
    return "unclassified_failure"


def renew(db, s, fp, seg, issue=None):
    """Invalidate the old grant atomically. Never clear a terminal reason."""
    if s["reason"]:
        return False
    if not seg:
        db.execute("INSERT INTO segments(key) VALUES(?)", (s["key"],))
        seg = segment(db, s["key"])
    if issue and issue != "sampling_retry":
        if seg["retries"] >= len(BACKOFF):
            return False
        seg["retry_after"] = time.time() + BACKOFF[seg["retries"]]
        seg["retries"] += 1
        seg["total_retries"] += 1
        if issue != "confirm_again":
            seg["last_issue"] = issue
    else:
        if issue is None:
            seg["completed"] += 1
        # A second compaction during recovery must not refill the retry budget.
        if s["passed"] == 2:
            seg.update(retries=0, retry_after=0, confirmations=1, nudged=0, last_issue="")
        if issue == "sampling_retry":
            seg["last_issue"] = issue
    seg.update(revision=seg["revision"]+1, start_requests=s["requests"],
               start_tools=s["tool_checks"], start_blocks=s["blocks"],
               prompts=0, testing_at=0)
    if issue not in (None,"sampling_retry"):
        # The triggering PreToolUse has been counted, but its denial is recorded below.
        seg["start_tools"]-=1
    store_row(db, "segments", seg)
    s.update(seed=0, passed=0, misses=0)
    # Score-only retries reuse the accepted probe. A new connection or compact never does.
    if issue in (None, "sampling_retry"):
        db.execute("""UPDATE audio_checks SET revision=?,status=CASE WHEN status='disabled' THEN 'disabled' ELSE 'pending' END, attempts=0,
                   started=0,checked=0,stage='' WHERE key=?""", (seg["revision"], s["key"]))
    else:
        db.execute("UPDATE audio_checks SET revision=? WHERE key=?", (seg["revision"], s["key"]))
        s["passed"]=1
    if fp and audio_row(db,s["key"])["status"]=="disabled":
        s["passed"]=1
    if fp:
        counts = secrets.SystemRandom().sample(range(292,333),3)
        db.execute("""UPDATE fp SET counts=?, n=0, errors=0, answers='[]',
                      verdict='pending', prediction=NULL, confidence=NULL, audio='not_triggered'
                      WHERE key=?""", (json.dumps(counts), s["key"]))
    return True


def instructions(db, s):
    fp = db.execute("SELECT * FROM fp WHERE key=?", (s["key"],)).fetchone()
    net = db.execute("SELECT consecutive FROM network_recovery WHERE key=?", (s["key"],)).fetchone()
    prefix = "网络中断或重试后，旧检查已失效。" if net and net[0] else "压缩后核验尚未通过。"
    todo = fp_question(fp) if fp and s["passed"] else "下一次工具调用前由钩子自动检查合成音频。"
    if not fp and s["passed"]:
        return "音频已通过，尚未确认后续工具。"+RESUME
    return prefix + todo + RESUME


def retry_message(db, s, seg):
    return f"自动复核 {seg['retries']}/{len(BACKOFF)}。" + instructions(db, s)


def worker_context(p):
    meta=current_metadata(p) or {}
    return dict(session=p.get("session_id"),thread=p.get("agent_id") or p.get("session_id"),
                cwd=p.get("cwd"),pin=PROVIDER_PIN,provider=meta.get("provider"),
                effort=meta.get("effort"),version=meta.get("version"))


def audio_row(db,key):
    return db.execute("SELECT * FROM audio_checks WHERE key=?", (key,)).fetchone()


def audio_gate(p,db,s,audio):
    """Single in-flight probe per thread, turn and revision. No DB lock over I/O."""
    key=s["key"]
    event=p["hook_event_name"]
    if audio["status"]=="testing":
        if time.time()-audio["started"]>180:
            s["reason"]="audio_unverified"
            db.execute("UPDATE audio_checks SET status='expired' WHERE key=?", (key,))
            return block(event,"合成音频核验超时。"+DENIED)
        return block(event,"音频核验进行中，请勿并行操作。")
    if audio["status"]!="pending":
        s["reason"]="audio_unverified"
        return block(event,"本轮没有可用的音频回执。"+DENIED)
    revision=audio["revision"]
    context=worker_context(p)
    for attempt in (1,2):
        db.execute("""UPDATE audio_checks SET status='testing',attempts=?,total=total+1,
                   started=?,stage=? WHERE key=?""", (attempt,time.time(),event,key))
        store_row(db,"turns",s)
        db.commit()
        try:
            result=engine(None,context)["audio"]
            if not isinstance(result,str) or not re.fullmatch("[a-z0-9_]{1,48}",result):
                result="unavailable"
        except Exception:
            result="unavailable"
        for after_delay in (False,True):
            db.execute("BEGIN IMMEDIATE")
            fresh=db.execute("SELECT * FROM turns WHERE key=?",(key,)).fetchone()
            current=audio_row(db,key)
            if (not fresh or fresh["reason"] or not current or current["revision"]!=revision
                    or current["status"]!="testing" or current["attempts"]!=attempt):
                return None
            s.update(fresh)
            if mismatch(context["thread"],p["turn_id"],s["created"]):
                result="reported_mismatch"
            if result!="transport_failure" or attempt==2 or after_delay:
                break
            db.commit()
            time.sleep(2)
        if attempt==2 or result!="transport_failure":
            break
    db.execute("UPDATE audio_checks SET status=?,checked=? WHERE key=?", (result,time.time(),key))
    if result!="accepted":
        s["reason"]={"rejected":"audio_rejected","rerouted":"reported_mismatch",
                     "reported_mismatch":"reported_mismatch"}.get(result,"audio_unverified")
        return block(event,"合成音频未通过（"+result+"），无法确认该路径的音频能力。"+DENIED)
    s["passed"]=1
    return {}


def score_gate(p, db, s, seg, answers):
    key = s["key"]
    revision = seg["revision"] if seg else 0
    db.execute("UPDATE fp SET n=3,answers='[]',verdict='testing' WHERE key=?", (key,))
    if seg:
        db.execute("UPDATE segments SET testing_at=? WHERE key=?", (time.time(), key))
    store_row(db, "turns", s)
    db.commit()  # No lock during local scoring.
    try:
        context=worker_context(p)
        if audio_row(db,key)["status"]=="accepted":
            context["audio"]="accepted"
        result=engine(answers,context)
    except Exception:
        result={"verdict":"unavailable","audio":"not_triggered","prediction":None,"confidence":None}
    db.execute("BEGIN IMMEDIATE")
    # PostCompact, a late mismatch or lease recovery may have won this race.
    # Discard this worker's result instead of restoring the previous grant.
    fresh = db.execute("SELECT * FROM turns WHERE key=?", (key,)).fetchone()
    if not fresh:
        return None
    s.update(fresh)
    seg = segment(db, key)
    fp = db.execute("SELECT * FROM fp WHERE key=?", (key,)).fetchone()
    if (seg["revision"] if seg else 0) != revision or fp["verdict"] != "testing" or s["reason"]:
        return None  # stale worker: caller must not write any turn state
    verdict, pred, audio = result["verdict"], result["prediction"], result["audio"]
    db.execute("UPDATE fp SET verdict=?,audio=?,prediction=?,confidence=? WHERE key=?",
               (verdict,audio,pred,result["confidence"],key))
    if seg:
        db.execute("UPDATE segments SET testing_at=0 WHERE key=?", (key,))
    if mismatch(p.get("agent_id") or p["session_id"], p["turn_id"], s["created"]):
        s["reason"] = "reported_mismatch"
        return block("PreToolUse", DENIED)
    if verdict == "consistent" and pred == TARGET and audio == "not_triggered":
        if seg and seg["confirmations"] > 1:
            seg["confirmations"] -= 1
            if renew(db, s, fp, seg, "confirm_again"):
                return block("PreToolUse", "首次恢复命中，仍需独立确认。" + retry_message(db, s, seg))
        else:
            out={"systemMessage":"Route Guard · 三条指纹整体与 6.3 最接近，未验证后台身份。"}
            if seg:
                out["hookSpecificOutput"]={"hookEventName":"PreToolUse","additionalContext":RESUME}
            return out
    # Never retry an explicit rejection, reroute, provider/binding problem or
    # positive evidence of another configured model. A conflicting classifier
    # needs TWO consecutive clean groups, never a best-of-N pass.
    if seg and audio in ("not_triggered", "accepted"):
        suspect = verdict in ("uncertain", "conflicting")
        transient = verdict in ("unavailable", "unscorable", "low_confidence")
        if suspect:
            seg["confirmations"] = 2
        if (suspect or transient) and len(BACKOFF)-seg["retries"] >= seg["confirmations"]:
            if renew(db, s, fp, seg, verdict):
                return block("PreToolUse", "指纹证据不足。" + retry_message(db, s, seg))
    s["reason"]="fingerprint"
    return block("PreToolUse", "指纹首选 "+str(pred or "未知")+"，独立音频 "+audio+
                 "，结论 "+verdict+"。音频通道不能证明池账号身份。"+DENIED)


def fp_gate(p, db, s, fp, seg):
    event = "PreToolUse"
    key = s["key"]
    if fp["verdict"] == "testing":
        if seg and seg["testing_at"] and time.time()-seg["testing_at"] > SCORING_LEASE:
            if renew(db, s, fp, seg, "scorer_timeout"):
                return block(event, retry_message(db, s, seg))
            s["reason"]="fingerprint"
            return block(event, DENIED)
        return block(event,"指纹复核进行中，请等待，不要并行操作。")
    if fp["verdict"] not in ("pending","consistent"):
        return block(event,"指纹复核未放行。"+DENIED)
    if fp["verdict"]=="consistent":return {}
    cmd=(p.get("tool_input") or {}).get("command","") if isinstance(p.get("tool_input"),dict) else ""
    m=re.fullmatch(r"\s*Write-Output\s+(['\"]?)RGFP([123]) +([0-9 ]{300,1900})\1\s*",cmd,re.I) if p.get("tool_name")=="Bash" and isinstance(cmd,str) else None
    n=fp["n"]
    count=json.loads(fp["counts"])[n]
    nums=m[3].split() if m else []
    answers=json.loads(fp["answers"])
    valid=(m and int(m[2])==n+1 and count*.80<=len(nums)<=count*1.25
           and all(len(t)<=3 and 1<=int(t)<=355 for t in nums)
           and " ".join(nums) not in (a["text"] for a in answers))
    if not valid:
        if seg and not (isinstance(cmd,str) and "RGFP" in cmd.upper()):
            return block(event,"当前工具未执行。"+fp_question(fp))
        db.execute("UPDATE fp SET errors=errors+1 WHERE key=?",(key,))
        if fp["errors"]>=2:
            if seg and renew(db, s, fp, seg, "invalid"):
                return block(event, retry_message(db, s, seg))
            db.execute("UPDATE fp SET verdict='invalid',answers='[]' WHERE key=?",(key,))
            s["reason"]="fingerprint"
            return block(event,"指纹提交三次无效，停止本轮。")
        return block(event,"当前工具未执行。"+fp_question(fp))
    answers.append(dict(text=" ".join(nums),expected_count=count))
    if n<2:
        db.execute("UPDATE fp SET n=n+1,answers=? WHERE key=?",(json.dumps(answers),key))
        return {}
    return score_gate(p, db, s, seg, answers)


def turn_policy(db, key, p, child, manual, event):
    # Freeze only the applicable profile for this turn. Resolve late effort once.
    db.execute("""CREATE TABLE IF NOT EXISTS turn_policy(
        key TEXT PRIMARY KEY, mode TEXT, effort TEXT, source TEXT,
        network INTEGER, compact INTEGER, pending TEXT, created INTEGER)""")
    old = db.execute("SELECT * FROM turn_policy WHERE key=?", (key,)).fetchone()
    if old and not old["pending"]:
        return old
    if not old:
        data, _ = read_rules(HOME / SETTINGS)
        profile = {}
        if not data["enabled"]:
            mode, source = "off", "paused"
        elif child:
            mode, source = "monitor", "child"
        else:
            sid = p["session_id"]
            scope = scope_key(sid)
            born = birth_ms(sid, LOG.parent) if data["since"] else 0
            profile = {e: resolve_rule(data, scope, born, e) for e in EFFORTS}
            mode, source = "monitor", "unknown"
    else:
        profile = json.loads(old["pending"])
        mode, source = old["mode"], old["source"]
    effort = ""
    network = compact = True
    if profile and event in ("UserPromptSubmit", "PreModelRequest", "PreToolUse"):
        effort = current_effort(p) or ""
        if effort in profile:
            (mode, network, compact), layer = profile[effort]
            source = layer if layer in ("default", "all", "new") else "thread"
            profile = {}
        elif manual:
            profile = {}
    values = (mode, effort if effort in EFFORTS else "", source, int(network), int(compact),
              json.dumps(profile) if profile else "")
    if not old:
        db.execute("INSERT OR IGNORE INTO turn_policy VALUES(?,?,?,?,?,?,?,?)",
                   (key, *values, int(time.time())))
    elif not profile:
        db.execute("""UPDATE turn_policy SET mode=?,effort=?,source=?,network=?,compact=?,pending=?
                      WHERE key=? AND pending!=''""", (*values, key))
    return db.execute("SELECT * FROM turn_policy WHERE key=?", (key,)).fetchone()


def run(p,db):
    event = p.get("hook_event_name")
    child=p.get("agent_id")
    if event not in EVENTS or (event=="Stop" and child) or (event=="SubagentStop" and not child):
        return {}
    sid,tid = p.get("session_id",""),p.get("turn_id","")
    # ThreadSpawn can share its parent's session id. Never share tool grants.
    thread=child or sid
    key = fingerprint(thread,tid)
    mod = p.get("model","")
    is_target = mod == TARGET
    prompt=p.get("prompt") or ""
    critical = event == "UserPromptSubmit" and (prompt.lstrip().startswith("【关键】") if child else marked(prompt))
    if not sid or not tid:
        if event=="PostCompact" and is_target:
            return {"continue":False,"stopReason":"Route Guard 缺少回合标识，无法重检。"}
        return block(event,"关键任务缺少回合标识。") if critical else {}
    now = int(time.time())
    db.execute("""CREATE TABLE IF NOT EXISTS turns (
        key TEXT PRIMARY KEY, created INTEGER, touched INTEGER, protected INTEGER, critical INTEGER,
        reason TEXT, seed INTEGER, misses INTEGER, passed INTEGER,
        requests INTEGER, retries INTEGER, compactions INTEGER, tool_checks INTEGER, blocks INTEGER,
        failed_requests INTEGER, last_attempt TEXT)""")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS fp (
        key TEXT PRIMARY KEY, trigger TEXT, counts TEXT, n INTEGER, errors INTEGER,
        answers TEXT, verdict TEXT, prediction TEXT, confidence REAL, audio TEXT)""")
    fp=db.execute("SELECT * FROM fp WHERE key=?",(key,)).fetchone()
    db.execute("""CREATE TABLE IF NOT EXISTS segments (
        key TEXT PRIMARY KEY, revision INTEGER DEFAULT 0, completed INTEGER DEFAULT 0,
        retries INTEGER DEFAULT 0, total_retries INTEGER DEFAULT 0, last_issue TEXT DEFAULT '',
        retry_after REAL DEFAULT 0, confirmations INTEGER DEFAULT 1, nudged INTEGER DEFAULT 0,
        start_requests INTEGER DEFAULT 0, start_tools INTEGER DEFAULT 0, start_blocks INTEGER DEFAULT 0,
        prompts INTEGER DEFAULT 0, testing_at REAL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS network_recovery (
        key TEXT PRIMARY KEY, rechecks INTEGER DEFAULT 0, consecutive INTEGER DEFAULT 0,
        pauses INTEGER DEFAULT 0, merged INTEGER DEFAULT 0, recent TEXT DEFAULT '[]')""")
    db.execute("""CREATE TABLE IF NOT EXISTS audio_checks (
        key TEXT PRIMARY KEY, trigger TEXT, needs_fp INTEGER, revision INTEGER DEFAULT 0,
        status TEXT DEFAULT 'pending', stage TEXT DEFAULT '', attempts INTEGER DEFAULT 0,
        total INTEGER DEFAULT 0, started REAL DEFAULT 0, checked REAL DEFAULT 0)""")
    manual=critical
    prior_audio=audio_row(db,key)
    # A late switch away from the target must still meet the original gate.
    rule=turn_policy(db,key,p,child,manual,event)
    if event=="UserPromptSubmit":
        db.execute("DELETE FROM turns WHERE touched < ?",(now-14*86400,))
        db.execute("""DELETE FROM turn_policy WHERE created < ?
                      AND key NOT IN (SELECT key FROM turns)""",(now-14*86400,))
    db.commit()
    mode=rule["mode"]
    if mode=="off" and not prior_audio and not fp:
        if manual:
            return {"systemMessage":"Route Guard · 检测已关闭，本轮没有关键保护。"}
        return {}
    trigger=None
    wants_fp=manual and bool(dual(prompt))
    only_fp=False
    if is_target and not prior_audio:
        if manual:
            trigger="child_marked" if child else "marked"
        elif not child and event in ("UserPromptSubmit","PreModelRequest","PreToolUse") and mode in ("audio","fingerprint","both"):
            trigger="persistent" if rule["source"]=="default" else "policy"
            wants_fp=mode in ("fingerprint","both")
            only_fp=mode=="fingerprint"
    critical = manual or bool(prior_audio) or bool(fp) or bool(trigger)
    # Codex v0.179 batches diagnostic writes for up to 10 seconds. Only at
    # the first real critical tool boundary, give earlier warnings time to
    # arrive. Never hold a transaction or delay ordinary tools during this.
    if event=="PreToolUse" or (event in ("Stop","SubagentStop") and not p.get("stop_hook_active")):
        # Model hooks are diagnostic only. Wait at a gate, outside the transaction.
        delay = (segment(db, key) or {}).get("retry_after", 0) - time.time()
        if delay > 0 and not db.execute("SELECT 1 FROM turns WHERE key=? AND reason!=''", (key,)).fetchone():
            time.sleep(min(delay, max(NETWORK_DELAYS)))
    if event=="PreToolUse":
        prior=db.execute("SELECT * FROM turns WHERE key=?",(key,)).fetchone()
        if (not fp or fp["verdict"]=="consistent") and prior and prior["critical"] and prior["passed"]==1 and not prior["reason"] and is_target:
            until=time.monotonic()+10.3
            while time.monotonic()<until and LOG.is_file():
                if mismatch(thread,tid,prior["created"]):
                    break
                time.sleep(.4)
    db.execute("BEGIN IMMEDIATE")
    if event=="UserPromptSubmit":
        db.execute("DELETE FROM fp WHERE key NOT IN (SELECT key FROM turns)")
        db.execute("DELETE FROM audio_checks WHERE key NOT IN (SELECT key FROM turns)")
        db.execute("DELETE FROM segments WHERE key NOT IN (SELECT key FROM turns)")
        db.execute("DELETE FROM network_recovery WHERE key NOT IN (SELECT key FROM turns)")
        db.execute("""UPDATE fp SET answers='[]',verdict='expired'
            WHERE verdict IN ('pending','testing') AND key IN (SELECT key FROM turns WHERE touched < ?)""",(now-86400,))
    if trigger:
        db.execute("INSERT OR IGNORE INTO audio_checks(key,trigger,needs_fp,status) VALUES(?,?,?,?)",
                   (key,trigger,int(wants_fp),"disabled" if only_fp else "pending"))
    if wants_fp and is_target and not fp:
        db.execute("UPDATE audio_checks SET needs_fp=1 WHERE key=?", (key,))
        trigger=trigger or audio_row(db,key)["trigger"]
        counts=secrets.SystemRandom().sample(range(292,333),3)
        db.execute("INSERT OR IGNORE INTO fp VALUES(?,?,?,0,0,'[]','pending',NULL,NULL,'not_triggered')",
                   (key,trigger,json.dumps(counts)))
    fp=db.execute("SELECT * FROM fp WHERE key=?",(key,)).fetchone()
    row = db.execute("SELECT * FROM turns WHERE key=?",(key,)).fetchone()
    seg = segment(db, key)
    if event in ("PostCompact","Stop","SubagentStop") and (not row or not row["critical"]):
        return {}
    sample = p.get("kind","sampling") == "sampling"
    if not row and not critical and not (is_target and sample):
        return {}
    if not row:
        db.execute("INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (key,now,now,1,0,"",0,0,0,0,0,0,0,0,0,""))
        row = db.execute("SELECT * FROM turns WHERE key=?",(key,)).fetchone()
    s = dict(row)
    if not s["critical"] and only_fp:
        s["passed"]=1
    s["touched"]=now
    if critical and not s["critical"]:
        s.update(critical=1, seed=0)
    audio=audio_row(db,key)
    if s["critical"] and is_target:
        if (not audio or bool(audio["needs_fp"])!=bool(fp)
            or (audio["status"]=="disabled" and (not fp or mode!="fingerprint" or audio["trigger"]!="policy"))):
            s["reason"]=s["reason"] or "audio_unverified"
        elif event in ("UserPromptSubmit","PreToolUse") and p.get("thread_id") and p["thread_id"]!=thread:
            s["reason"]=s["reason"] or "affinity_uncertain"
    if event in ("PostCompact","Stop","SubagentStop"):
        if p.get("thread_id") and p["thread_id"] != thread:
            s["reason"] = s["reason"] or "affinity_uncertain"
        if mod and not is_target:
            s["reason"] = s["reason"] or "model_mismatch"
        if not s["reason"] and mismatch(thread,tid,s["created"]):
            s["reason"] = "reported_mismatch"
        out = {}
        if event == "PostCompact":
            if not rule["compact"] and not s["reason"]:
                out = {"systemMessage":"Route Guard · 按本轮设置跳过压缩复检。"}
            elif renew(db, s, fp, seg):
                out = {"systemMessage":"Route Guard · 压缩完成，旧检查已失效，下一次工具操作前重新核验。"}
            else:
                out = {"continue":False, "stopReason":DENIED}
        elif (seg and not s["reason"] and not seg["nudged"] and not p.get("stop_hook_active")
              and (not s["passed"] or (fp and fp["verdict"]=="pending") or (not fp and s["passed"]==1))):
            # One native continuation, never re-submit the user's task.
            db.execute("UPDATE segments SET nudged=1 WHERE key=?", (key,))
            out = {"decision":"block", "reason":instructions(db,s)}
        store_row(db,"turns",s)
        return out
    if not is_target and sample:
        s["reason"] = s["reason"] or "model_mismatch"
    if event=="PreModelRequest":
        if sample:
            s["requests"]+=1
            s["retries"]+=int((p.get("attempt_number") or 1)>1)
            s["last_attempt"]=fingerprint(p.get("request_id"),p.get("attempt_number"))
        else:
            s["compactions"]+=1
    if event=="PostModelRequest" and sample and p.get("status")=="failed":
        s["failed_requests"]+=1
        if not s["critical"] and request_failure(str(p.get("error") or "").lower())=="audio_rejected":
            s["reason"] = s["reason"] or "audio_rejected"
    if s["critical"] and sample and not s["reason"] and event in ("PreModelRequest","PostModelRequest"):
        changed = p.get("thread_id") and p["thread_id"] != thread
        if changed:
            s["reason"] = "affinity_uncertain"
        elif p.get("status")=="cancelled":
            s["reason"] = "cancelled"
        elif p.get("status")=="failed" or (p.get("attempt_number") or 1)>1:
            failed = p.get("status")=="failed"
            issue = request_failure(str(p.get("error") or "").lower()) if failed else "sampling_retry"
            if issue == "sampling_retry":
                if rule["network"]:
                    network_event(db, s, fp, seg, failed)
            else:
                s["reason"] = issue
    if event in ("PreToolUse","PostModelRequest") and not s["reason"] and mismatch(thread,tid,s["created"]):
        s["reason"]="reported_mismatch"
    if event=="PreToolUse":
        s["tool_checks"]+=1
        if not s["reason"] and seg and seg["retry_after"] > time.time():
            # A parallel hook may have renewed the check during the wait.
            return block(event,"尚在冷却，等待下一次复核。"+instructions(db,s))
        if not s["reason"] and s["passed"]==1 and audio and audio["status"] in ("accepted","disabled") and (not fp or fp["verdict"]=="consistent"):
            s["passed"]=2
            db.execute("UPDATE network_recovery SET consecutive=0 WHERE key=?", (key,))
    out={}
    if s["reason"]:
        reason = {"access_or_limit":"检测到权限、政策或额度错误，不自动续跑。",
                  "prompt_limit":"复核提示超过上限。",
                  "affinity_uncertain":"检测到线程标识不一致，无法确认账号连续性。",
                  "network_limit":"网络连续波动，已达到本轮自动复核上限。请等待连接稳定并核对已有操作。",
                  "unclassified_failure":"请求失败原因无法确认为暂时断连，已暂停自动复核。",
                  "cancelled":"请求已取消，不自动续做。",
                  "model_mismatch":"当前模型字段与要求的 gpt-6.3-astra 不符。请选回该模型后重新发起。",
                  "reported_mismatch":"本轮出现服务端模型不一致告警。",
                  "audio_rejected":"本轮出现明确音频拒绝。",
                  "fingerprint":"指纹或音频核验未通过。",
                  "audio_unverified":"未获得有效音频回执。"}.get(s["reason"],"未通过本轮保护。")
        out=block(event,reason+(DENIED if event=="PreToolUse" else ""))
    elif s["critical"] and event in ("UserPromptSubmit","PreToolUse"):
        if audio["status"]!="accepted" and seg and seg["retry_after"]>time.time():
            return block(event,"本轮正在等待网络稳定，暂不发送音频。")
        if audio["status"]=="disabled" and event=="UserPromptSubmit":
            out={"systemMessage":"Route Guard · 仅指纹，未发送音频。"}
        if audio["status"] not in ("accepted","disabled"):
            out=audio_gate(p,db,s,audio)
            if out is None:
                return block(event,"核验期间状态有变化，旧结果作废。请核查最新状态。")
            if not out:
                msg="Route Guard · 合成音频请求已接受，实际开发后端未知。"
                if event=="UserPromptSubmit":
                    out={"systemMessage":msg}
                else:
                    # Do not execute an operation proposed before the new check.
                    out=block(event,"本次工具未执行。合成音频已通过。"+(fp_question(fp) if fp else "")+RESUME)
        if out.get("continue") is not False and event=="UserPromptSubmit" and fp and fp["verdict"]=="pending":
            out["hookSpecificOutput"]={"hookEventName":event,"additionalContext":fp_question(fp)}
        if not out and event=="PreToolUse" and fp and fp["verdict"]!="consistent":
            out=fp_gate(p,db,s,fp,seg)
            if out is None:
                return block(event,"检测期间状态已变，旧结果作废。按最新检查继续，不重放业务操作。")
    if out.get("continue") is False or out.get("hookSpecificOutput",{}).get("permissionDecision")=="deny":
        s["blocks"]+=1
        if not s["reason"] and segment(db,key):
            db.execute("UPDATE segments SET prompts=prompts+1 WHERE key=?", (key,))
            if segment(db,key)["prompts"] >= 12:
                s["reason"]="prompt_limit"
                out=block(event,"复核提示过多，已停止本轮。")
    store_row(db, "turns", s)
    return out


def main():
    p=json.load(sys.stdin)
    event=p.get("hook_event_name")
    try:
        conn=sqlite3.connect(DB,timeout=1.5)
        try:
            with conn:
                out=run(p,conn)
        finally:
            conn.close()
    except Exception:
        # Never write request data or exception details to the host's logs.
        if event=="PostCompact":
            out={"continue":False,"stopReason":"Route Guard 无法使旧结果失效，已暂停。"}
        elif event=="UserPromptSubmit" and not marked(p.get("prompt")) and p.get("model")!=TARGET:
            out={}
        elif event=="PreToolUse" and p.get("model")!=TARGET:
            out={"systemMessage":"Route Guard 状态不可用，未能核实工具调用。"}
        else:
            out=block(event,"无法核对本地状态，请检查钩子。")
    if out:
        sys.stdout.write(json.dumps(out,ensure_ascii=True))


if __name__=="__main__":
    main()
