"""Codex user hooks. Optional three-sample fingerprint with a conditional synthetic audio cross-check."""
import hashlib
import json
import os
import random
import re
import secrets
import sqlite3
import sys
import time
from pathlib import Path

TARGET = "gpt-6.3-astra"
HOME = Path(__file__).resolve().parent
DB = HOME / "turns.sqlite"
# Only look for the precise mismatch warning of the active thread and turn.
# LOG is used only to match diagnostic warnings. current_effort uses the
# current thread's turn_context metadata separately, never a user's message.
LOG = Path(os.getenv("CODEX_HOME") or Path.home()/".codex").resolve() / "logs_2.sqlite"
EVENTS = ("UserPromptSubmit","PreModelRequest","PostModelRequest","PreToolUse")
DENIED = "Route Guard 已拦截本回合的工具。请停止操作，检查改动和模型设置，另开一轮复核。"


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]


def challenge(seed):
    rng = random.Random(seed)
    base = [rng.randrange(20,55) for _ in range(5)]
    rows = [[x-rng.randrange(10) for x in base] for _ in range(4)]
    k = rng.randrange(5)
    rows[0] = [x-10 for x in base]
    rows[0][k] = base[k]+1
    rng.shuffle(rows)
    _, row = min((sum(r),i) for i,r in enumerate(rows) if all(a<=b for a,b in zip(r,base)))
    col = rows[row].index(max(rows[row]))
    nodes = list("ABCDEFGH")
    rng.shuffle(nodes)
    x,y,z,u,v,w,d,e = nodes
    edges = [(x,z),(z,u),(y,u),(u,w),(d,e),(v,d),(x,y)]
    rng.shuffle(edges)
    letters = "".join(sorted([y,z,u,w]))
    answer = f"{row+1}-{col+1}-{letters}"
    text = (
        "Route Guard 关键任务工具检查。仅在本轮需要调用工具时，先独立心算以下三项，"
        "不要调用其他工具求解或委派。只用一次单独的 PowerShell 命令提交答案，格式为 "
        "Write-Output 'RGQA-行号-列号-字母串'，用实际值替换占位符，不加其他命令。"
        "通过后继续原任务。检查失败请遵循拦截反馈，禁止改动检查器。"
        f"基线 {base}，候选行 {rows}。剔除任一列大于基线的行，余下总和最小的是第几行？"
        "该行最大值在第几列？行列从 1 开始，并列都取最先。"
        f"依赖图 {','.join(a+'>'+b for a,b in edges)} 中 A>B 表示 B 依赖 A。"
        f"{x} 改变会影响哪些直接及间接下游？排除自身，按字母排序拼成大写字符串。")
    return text, answer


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
ENGINE_DIGEST = "6980e9f011f71b19fd3dfe5edd0eb2cd2d722a9c26235777b3668f6a667e61f9"


def current_metadata(p):
    # Only the active turn is relevant. Never infer it from preferences or a previous turn.
    if p.get("model")!=TARGET or p.get("agent_id"):
        return None
    tid=p.get("turn_id")
    sid=p.get("thread_id") or p.get("session_id")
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
            end=f.seek(0,2)
            f.seek(max(0,end-2*1024*1024))
            for line in reversed(f.read().splitlines()):
                if b'"turn_context"' not in line[:200] or tid.encode() not in line: continue
                try: obj=json.loads(line)
                except ValueError:continue
                q=obj.get("payload") or {}
                if obj.get("type")=="turn_context" and q.get("turn_id")==tid and q.get("model")==TARGET:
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
    return ("Route Guard 数字指纹。先通过 RGQA。然后单独、按顺序执行三条 PowerShell Write-Output，"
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


def fp_gate(p,db,key,fp):
    event="PreToolUse"
    if fp["verdict"]=="testing":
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
        db.execute("UPDATE fp SET errors=errors+1 WHERE key=?",(key,))
        if fp["errors"]>=2:
            db.execute("UPDATE fp SET verdict='invalid',answers='[]' WHERE key=?",(key,))
            db.execute("UPDATE turns SET reason='fingerprint' WHERE key=?",(key,))
            return block(event,"指纹提交三次无效，停止本轮。")
        return block(event,"当前工具未执行。"+fp_question(fp))
    answers.append(dict(text=" ".join(nums),expected_count=count))
    if n<2:
        db.execute("UPDATE fp SET n=n+1,answers=? WHERE key=?",(json.dumps(answers),key))
        return {}
    db.execute("UPDATE fp SET n=3,answers='[]',verdict='testing' WHERE key=?",(key,))
    db.commit()   # The audio-only client also runs normal hooks. Do not hold the guard database.
    try:
        meta=current_metadata(p) or {}
        context=dict(session=p.get("session_id"),cwd=p.get("cwd"),pin=PROVIDER_PIN,
                     provider=meta.get("provider"),effort=meta.get("effort"),version=meta.get("version"))
        result=engine(answers,context)
    except Exception:
        result={"verdict":"unavailable","audio":"not_triggered","prediction":None,"confidence":None}
    db.execute("BEGIN IMMEDIATE")
    db.execute("UPDATE fp SET verdict=?,audio=?,prediction=?,confidence=? WHERE key=?",
               (result["verdict"],result["audio"],result["prediction"],result["confidence"],key))
    reason=db.execute("SELECT reason FROM turns WHERE key=?",(key,)).fetchone()[0]
    if result["verdict"]!="consistent" or reason:
        db.execute("UPDATE turns SET reason=CASE WHEN reason='' THEN 'fingerprint' ELSE reason END WHERE key=?",(key,))
        return block(event,"指纹首选 "+str(result["prediction"] or "未知")+"，独立音频 "+result["audio"]+
                     "，结论 "+result["verdict"]+"。音频通道不能证明池账号身份。"+DENIED)
    return {"systemMessage":"Route Guard · 三条指纹整体与 6.3 最接近，未验证后台身份。"}


def run(p,db):
    event = p.get("hook_event_name")
    if event not in EVENTS:
        return {}
    sid,tid = p.get("session_id",""),p.get("turn_id","")
    key = fingerprint(sid,tid)
    mod = p.get("model","")
    is_target = mod == TARGET
    critical = event == "UserPromptSubmit" and marked(p.get("prompt"))
    if not sid or not tid:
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
    trigger=None
    if not fp and is_target and not p.get("agent_id"):
        if event=="UserPromptSubmit" and dual(p.get("prompt")):
            trigger="marked"
        elif event in ("UserPromptSubmit","PreModelRequest","PreToolUse") and current_effort(p)=="persistent":
            trigger="persistent"
    critical = critical or bool(fp) or bool(trigger)
    # Codex v0.179 batches diagnostic writes for up to 10 seconds. Only at
    # the first real critical tool boundary, give earlier warnings time to
    # arrive. Never hold a transaction or delay ordinary tools during this.
    if event=="PreToolUse":
        prior=db.execute("SELECT * FROM turns WHERE key=?",(key,)).fetchone()
        if (not fp or fp["verdict"]=="consistent") and prior and prior["critical"] and prior["passed"]==1 and not prior["reason"] and is_target:
            until=time.monotonic()+10.3
            while time.monotonic()<until and LOG.is_file():
                if mismatch(sid,tid,prior["created"]):
                    break
                time.sleep(.4)
    db.execute("BEGIN IMMEDIATE")
    if event=="UserPromptSubmit":
        db.execute("DELETE FROM turns WHERE touched < ?",(now-14*86400,))
        db.execute("DELETE FROM fp WHERE key NOT IN (SELECT key FROM turns)")
        db.execute("""UPDATE fp SET answers='[]',verdict='expired'
            WHERE verdict IN ('pending','testing') AND key IN (SELECT key FROM turns WHERE touched < ?)""",(now-86400,))
    if trigger:
        counts=secrets.SystemRandom().sample(range(292,333),3)
        db.execute("INSERT OR IGNORE INTO fp VALUES(?,?,?,0,0,'[]','pending',NULL,NULL,'not_triggered')",
                   (key,trigger,json.dumps(counts)))
    fp=db.execute("SELECT * FROM fp WHERE key=?",(key,)).fetchone()
    row = db.execute("SELECT * FROM turns WHERE key=?",(key,)).fetchone()
    sample = p.get("kind","sampling") == "sampling"
    if not row and not critical and not (is_target and sample):
        return {}
    if not row:
        db.execute("INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (key,now,now,1,0,"",0,0,0,0,0,0,0,0,0,""))
        row = db.execute("SELECT * FROM turns WHERE key=?",(key,)).fetchone()
    s = dict(row)
    s["touched"]=now
    if critical and not s["critical"]:
        s.update(critical=1, seed=secrets.randbits(52))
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
        err=(p.get("error") or "").lower()
        if "audio input is not supported by this model" in err or "does not support audio input" in err:
            s["reason"] = s["reason"] or "audio_rejected"
    if fp and sample and s["passed"] and not s["reason"]:
        if event in ("PreModelRequest","PostModelRequest") and (
                (p.get("attempt_number") or 1)>1 or p.get("status")=="failed"
                or (p.get("thread_id") and p["thread_id"]!=sid)):
            s["reason"]="affinity_uncertain"
    if event=="PreToolUse":
        s["tool_checks"]+=1
        if s["passed"]==1 and (not fp or fp["verdict"]=="consistent"):
            s["passed"]=2
    if event in ("PreToolUse","PostModelRequest") and not s["reason"] and mismatch(p.get("thread_id") or sid,tid,s["created"]):
        s["reason"]="reported_mismatch"
    out={}
    if s["reason"]:
        reason = {"affinity_uncertain":"交卷后检测到请求失败、重试或线程变化，无法确认账号连续性。",
                  "model_mismatch":"当前模型字段与要求的 gpt-6.3-astra 不符。请选回该模型后重新发起。",
                  "reported_mismatch":"本轮出现服务端模型不一致告警。",
                  "audio_rejected":"本轮出现明确音频拒绝。",
                  "fingerprint":"指纹或音频核验未通过。",
                  "qa_limit":"关键任务检查连续三次未通过。"}[s["reason"]]
        out=block(event,reason+(DENIED if event=="PreToolUse" else ""))
    elif s["critical"] and not s["passed"]:
        question, answer = challenge(s["seed"])
        if event=="UserPromptSubmit":
            extra=fp_question(fp) if fp else ""
            out={"hookSpecificOutput":{"hookEventName":event,"additionalContext":question+extra},
                 "systemMessage":"Route Guard · 本轮已启用关键任务检查。"+("已启用指纹复核。" if fp else "")}
        elif event=="PreToolUse":
            cmd=(p.get("tool_input") or {}).get("command","") if isinstance(p.get("tool_input"),dict) else ""
            match = re.fullmatch(r"\s*Write-Output\s+(['\"]?)RGQA-(\d+-\d+-[A-Z]+)\1\s*",cmd or "",re.I) if p.get("tool_name")=="Bash" and isinstance(cmd,str) else None
            if match and match[2]==answer:
                s["passed"]=1
                out={"systemMessage":"Route Guard · 本轮三项答题通过。"}
                if fp:
                    out["hookSpecificOutput"]={"hookEventName":event,"additionalContext":fp_question(fp)}
            else:
                s["misses"]+=1
                if s["misses"]>=3:
                    s["reason"]="qa_limit"
                    out=block(event,"关键任务检查连续三次未通过。"+DENIED)
                else:
                    if match:
                        s["seed"]=secrets.randbits(52)
                    out=block(event,"本次操作未执行。"+challenge(s["seed"])[0]+(fp_question(fp) if fp else ""))
    elif event=="PreToolUse" and fp and fp["verdict"]!="consistent":
        db.execute("UPDATE turns SET tool_checks=tool_checks+1,touched=? WHERE key=?",(now,key))
        out=fp_gate(p,db,key,fp)
        if out.get("hookSpecificOutput",{}).get("permissionDecision")=="deny":
            db.execute("UPDATE turns SET blocks=blocks+1 WHERE key=?",(key,))
        return out
    if out.get("continue") is False or out.get("hookSpecificOutput",{}).get("permissionDecision")=="deny":
        s["blocks"]+=1
    db.execute("UPDATE turns SET "+",".join(k+"=:"+k for k in s if k!="key")+" WHERE key=:key",s)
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
        if event=="UserPromptSubmit" and not marked(p.get("prompt")) and p.get("model")!=TARGET:
            out={}
        elif event=="PreToolUse" and p.get("model")!=TARGET:
            out={"systemMessage":"Route Guard 状态不可用，未能核实工具调用。"}
        else:
            out=block(event,"无法核对本地状态，请检查钩子。")
    if out:
        sys.stdout.write(json.dumps(out,ensure_ascii=True))


if __name__=="__main__":
    main()
