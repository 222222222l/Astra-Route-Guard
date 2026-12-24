"""Read-only, turn-scoped evidence checker for Route Guard desktop 1.9.
No RPCs or additional inference. Never submits a test answer or edits the hook DB.
"""
import argparse
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

ROOT=Path(__file__).resolve().parent
HOME=Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").resolve()
APP=Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local"/"share")/"CodexRouteGuard"/"desktop"
TARGET="gpt-6.3-astra"


def key(sid,tid):
    return hashlib.sha256(json.dumps((sid,tid)).encode()).hexdigest()[:32]


def readonly(path):
    return closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=1.5))


def session_file(raw,root,thread):
    # SQLite sometimes uses extended Windows paths for sessions resumed after a restart.
    path=Path(raw).resolve(strict=True)
    if os.name=="nt" and re.match(r"^\\\\\?\\[a-zA-Z]:\\",str(path)):
        short=Path(str(path)[4:]).resolve(strict=True)
        if not short.samefile(path):
            raise ValueError("会话路径不一致")
        path=short
    if not path.is_relative_to(root/"sessions") or not path.name.endswith("-"+thread+".jsonl"):
        raise ValueError("不读取当前会话以外的文件")
    return path


def metadata(path):
    # Narrow to task/turn boundaries. Do not parse user or assistant messages.
    turns={}
    latest=None
    with path.open("rb") as f:
        for line in f:
            if not any(tag in line for tag in (b'"turn_context"',b'"task_started"',b'"turn_started"',b'"task_complete"',b'"turn_complete"',b'"turn_aborted"')):
                continue
            try:
                row=json.loads(line)
            except ValueError:
                continue
            p=row.get("payload")
            if not isinstance(p,dict): continue
            event=p.get("type") if row.get("type")=="event_msg" else row.get("type")
            t=p.get("turn_id")
            if event in ("task_started","turn_started") and t:
                turns[t]=dict(time=row.get("timestamp"),active=True,model=None,effort=None)
                latest=t
            elif event=="turn_context" and t:
                turns.setdefault(t,dict(time=row.get("timestamp"),active=None))
                turns[t].update(model=p.get("model"),effort=p.get("effort"))
                if latest is None: latest=t
            elif event in ("task_complete","turn_complete","turn_aborted") and (t or latest) in turns:
                turns[t or latest]["active"]=False
    if latest is None: raise ValueError("无可靠的回合元数据")
    return latest,turns


def identify(prefix,latest,turns):
    if prefix:
        if not re.fullmatch(r"[a-f0-9-]{8,36}",prefix,re.I):
            raise ValueError("回合标识需为完整 ID 或至少 8 位的末尾字符")
        possible=[k for k in turns if k.endswith(prefix.lower())]
        if len(possible)!=1:raise ValueError("回合标识不唯一或不在此聊天")
        return possible[0]
    return latest


def read_segment(db,k):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='segments'").fetchone():
        return None
    row=db.execute("""SELECT revision,completed,retries,total_retries,last_issue,confirmations,
                      start_tools,start_requests,start_blocks,prompts,nudged FROM segments WHERE key=?""",(k,)).fetchone()
    return dict(row) if row else None


def read_network(db,k):
    if db.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('network_recovery','segments')").fetchone()[0]!=2:
        return None
    row=db.execute("""SELECT n.rechecks,n.consecutive,n.pauses,n.merged,s.retry_after,s.revision,
                             s.last_issue,s.retries AS score_retries,s.nudged
                      FROM network_recovery n JOIN segments s USING(key) WHERE n.key=?""",(k,)).fetchone()
    return dict(row) if row else None


def read_audio(db,k):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='audio_checks'").fetchone():
        return None
    row=db.execute("""SELECT trigger,needs_fp,revision,status,stage,attempts,total,checked
                      FROM audio_checks WHERE key=?""",(k,)).fetchone()
    return dict(row) if row else None


def decide(info,r,live,fp=None,expect_fp=False,require_auto=False,seg=None,audio=None,policy=None):
    if policy and policy['mode']=='off' and not r:return 30,'本轮设置已关闭检测'
    if not r: return 20,"无本轮记录，未证实受保护"
    if r["reason"]:return 21,"本轮记录了熔断，停止操作并核查现场"
    if not r["critical"]:return 22,"仅普通监测，未进入关键模式"
    if info.get("model")!=TARGET:return 23,"模型配置未核实或与目标不符"
    if not audio:
        return 24,"没有本轮音频回执，旧版记录不能用于新版放行"
    fp_only=audio["status"]=="disabled"
    if audio["trigger"]=="policy":
        if (not policy or policy["mode"] not in ("audio","fingerprint","both")
                or policy["effort"]!=info.get("effort")
                or fp_only!=(policy["mode"]=="fingerprint")
                or bool(audio["needs_fp"])!=(policy["mode"] in ("fingerprint","both"))):
            return 24,"检测记录与本轮规则不一致"
    elif fp_only:
        return 24,"缺少仅指纹规则"
    if require_auto and (info.get("effort")!="persistent" or audio["trigger"] not in ("persistent","policy") or fp_only):
        return 29,"没有证实由本轮 Persistent 自动触发"
    if (expect_fp or audio["needs_fp"]) and not fp:
        return 27,"要求指纹检查，但没有本轮指纹记录"
    if fp and (not audio["needs_fp"] or fp["verdict"]!="consistent" or fp["prediction"]!=TARGET or fp["n"]!=3):
        return 28,"指纹检查进行中或未通过，停止关键操作"
    if fp_only:
        if (not fp or fp["audio"]!="not_triggered" or audio["attempts"] or audio.get("total")
                or audio["checked"] or audio["revision"]!=(seg["revision"] if seg else 0)):
            return 24,"仅指纹记录不完整"
    elif (audio["status"]!="accepted" or not audio["checked"] or not 1<=audio["attempts"]<=2
            or audio["stage"] not in ("UserPromptSubmit","PreToolUse")
            or audio["revision"]!=(seg["revision"] if seg else 0)):
        return 24,"当前阶段的音频请求未通过或已失效"
    requests,tools,blocks=r["requests"],r["tool_checks"],r["blocks"]
    if seg:
        requests-=seg["start_requests"]
        tools-=seg["start_tools"]
        blocks-=seg["start_blocks"]
        if seg["confirmations"]!=1 or blocks!=seg["prompts"]:
            return 28,"仍缺独立复核"
    if r["passed"]!=2 or requests<1 or tools-blocks<(4 if fp else 1):
        return 24,"检查尚未完成，需至少核验一次后续工具"
    if live and info.get("active") is not True:
        return 25,"未确认这是进行中的回合，禁止使用旧结果放行"
    if fp_only:return 0,"三条指纹及后续工具检查通过，未发送音频"
    return 0,("音频请求已接受，三条指纹和后续工具检查通过" if fp else "音频请求已接受，已检查后续工具")


def inspect(session,thread,suffix=None,live=True,expect_fp=False,require_auto=False):
    # Child threads share the parent session, but have independent turn evidence.
    session=thread
    with readonly(HOME/"state_5.sqlite") as db:
        row=db.execute("select rollout_path from threads where id=?",(thread,)).fetchone()
    if not row: raise ValueError("当前会话没有本地索引")
    path=session_file(row[0],HOME,thread)
    latest,turns=metadata(path)
    turn=identify(suffix,latest,turns)
    info=turns[turn]
    with readonly(APP/"turns.sqlite") as db:
        db.row_factory=sqlite3.Row
        db.execute("BEGIN")
        policy=None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='turn_policy'").fetchone():
            item=db.execute("SELECT mode,effort,source,network,compact FROM turn_policy WHERE key=?",
                            (key(session,turn),)).fetchone()
            if item:policy=dict(item)
        seg=read_segment(db,key(session,turn))
        net=read_network(db,key(session,turn))
        audio=read_audio(db,key(session,turn))
        record=db.execute("""SELECT critical,passed,misses,requests,tool_checks,blocks,reason,
                             retries,compactions,failed_requests,touched FROM turns WHERE key=?""",
                          (key(session,turn),)).fetchone()
        fp=None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fp'").fetchone():
            result=db.execute("SELECT trigger,n,errors,verdict,prediction,confidence,audio FROM fp WHERE key=?",
                              (key(session,turn),)).fetchone()
            if result: fp=dict(result)
    r=dict(record) if record else None
    code,status=decide(info,r,live,fp,expect_fp,require_auto,seg,audio,policy)
    log_counts=None
    try:
        with readonly(HOME/'logs_2.sqlite') as db:
            hits=db.execute("""SELECT count(*),coalesce(sum(target like '%hook%'),0),
                    coalesce(sum(level='WARN' AND target LIKE 'codex_core::session%'
                      AND feedback_log_body GLOB '*server reported model * while requested model was gpt-6.3-astra'),0)
                    FROM logs WHERE thread_id=? and instr(feedback_log_body,?)>0""",(thread,turn)).fetchone()
            log_counts=dict(rows=hits[0],hook_target=hits[1],mismatch_warnings=hits[2])
            if hits[2]:
                code,status=21,"发现该回合的服务端模型不一致告警"
    except sqlite3.Error:
        pass
    if live and code==0:
        again,bounds=metadata(path)
        if latest!=again or turn!=again or not bounds[again].get("active"):
            code,status=25,"校验期间回合变化，停止"
        # A compaction or terminal warning can land during the log scan.
        with readonly(APP/"turns.sqlite") as db:
            db.row_factory=sqlite3.Row
            db.execute("BEGIN")
            k=key(session,turn)
            now=db.execute("SELECT reason,passed FROM turns WHERE key=?",(k,)).fetchone()
            if not now or now["reason"] or now["passed"]!=2 or read_segment(db,k)!=seg or read_network(db,k)!=net or read_audio(db,k)!=audio:
                code,status=28,"校验时本轮检查发生变化，请重新核对"
    if net and code==0:
        status="已核实本回合网络异常后的最新检查及后续工具调用"
    elif seg and code==0:
        status="已核实最近一次压缩后的检查及后续工具调用"
    return dict(checked_at=datetime.now().astimezone().isoformat(timespec="seconds"),
           thread_suffix=thread[-8:],turn_suffix=turn[-8:],scope="live" if live else "history",
           turn=info,guard=r,policy=policy,audio=audio,fingerprint=fp,network_recovery=net,
           post_compact=seg if seg and seg["completed"] else None,
           diagnostic_counts=log_counts,backend_identity="unknown",pool_account_identity="unknown",
           status=status,code=code)


def main():
    ap=argparse.ArgumentParser(description="只读核查当前 Codex 回合；历史复核支持指定聊天 ID 和回合尾号。")
    ap.add_argument("--thread",help="明确指定同机主聊天 UUID，仅用于历史复核")
    ap.add_argument("--turn",help="同一聊天的回合 ID 或末尾 8 位，仅用于历史复核")
    ap.add_argument("--save",action="store_true",help="只保存不含对话正文的摘要")
    ap.add_argument("--require-fp",action="store_true",help="要求本轮三条指纹完成")
    ap.add_argument("--require-persistent",action="store_true",help="要求本轮确认为 Persistent 并由模式自动触发音频")
    args=ap.parse_args()
    try:
        thread=args.thread or os.getenv("CODEX_THREAD_ID","")
        session=thread if args.thread else (os.getenv("CODEX_SESSION_ID") or thread)
        if not re.fullmatch(r"[0-9a-f-]{36}",thread):raise ValueError("请在对应 Codex 聊天执行，或用 --thread 指定主聊天 UUID")
        live=not (args.thread or args.turn)
        report=inspect(session,thread,args.turn,live,args.require_fp,args.require_persistent)
        if args.save:
            folder=ROOT/"receipts"
            folder.mkdir(exist_ok=True)
            file=folder/("guard-"+report["thread_suffix"]+"-"+report["turn_suffix"]+"-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f")+".json")
            with file.open("x",encoding="utf-8") as f:
                json.dump(report,f,indent=2,ensure_ascii=False)
            print(file)
        print(json.dumps(report,indent=2,ensure_ascii=False))
        return report["code"]
    except (ValueError,sqlite3.Error,OSError,TypeError,KeyError) as exc:
        print("未能验证本轮，停止关键操作。",str(exc),file=sys.stderr)
        return 26
if __name__=="__main__": sys.exit(main())
