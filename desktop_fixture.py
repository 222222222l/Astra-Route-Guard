"""Disposable Codex home and loopback provider. No real credentials.
Use --compact-only for the mid-turn desktop hook/recovery smoke test.
Use --network-only for two interrupted SSE responses before any compact.
"""
import base64
import http.server, json, os, sqlite3, tempfile, threading, time, sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import managed, hook_setup
from guard import tone
from v13 import desktop_guard as dg

PERSONAL=(Path(dg.__file__).parent/"engine/managed.py").is_file()

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        data=self.rfile.read(int(self.headers.get("Content-Length","0")))
        if not self.path.endswith("/responses"):
            self.send_error(404)
            return
        s=self.server
        obj=json.loads(data)
        clips=[part for msg in obj.get("input",[]) if isinstance(msg,dict) and isinstance(msg.get("content"),list)
               for part in msg["content"] if isinstance(part,dict) and part.get("type")=="input_audio"]
        audio=bool(clips)
        s.captures.append((self.headers.get("session-id"),self.headers.get("thread-id"),
                    obj.get("prompt_cache_key"),self.headers.get("Authorization")=="Bearer synthetic-fixture",
                    audio,obj.get("reasoning",{}).get("effort")))
        if audio:
            expected="data:audio/wav;base64,"+base64.b64encode(tone()).decode("ascii")
            if clips!=[{"type":"input_audio","audio_url":expected}]:
                self.send_error(400,"Invalid type or missing required parameter: audio_url")
                return
            if s.mode=="reject":
                self.send_error(400,"Audio input is not supported by this model")
                return
            if s.mode=="transient" and len(s.captures)==1:
                self.send_error(503,"Retry")
                return
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status":"completed","model":dg.TARGET,
                 "output":[{"type":"message","content":[{"type":"output_text","text":"AUDIO_OK"}]}]}).encode())
            return
        s.n+=1
        if s.n==1:
            s.initial_qa=b"RGQA-" in data
            s.initial_fp=b"RGFP1" in data
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.send_header("Connection","close")
        if s.mode=="reported" and s.n==1:
            self.send_header("openai-model","fixture-other")
        self.end_headers()
        tasks=s.commands
        if s.mode=="network" and s.n in (2,3):
            # Incomplete SSE forces the real client, not the hook, to reconnect.
            self.wfile.write(b'event: response.created\ndata: {"type":"response.created","response":{"id":"partial"}}\n\n')
            self.wfile.flush()
            s.last_drop=time.monotonic()
            return
        if s.mode=="network" and s.n==5:
            s.recovery_wait=time.monotonic()-s.last_drop
        if s.n<=len(tasks) and tasks[s.n-1]!="summary":
            command=tasks[s.n-1]
            if command.startswith("fingerprint"):
                probe=int(command[-1])
                suspect = s.mode=="pool62"
                label="gpt-6.2-astra" if suspect else dg.TARGET
                samples=Path.cwd()/"fixtures"/(label+".json")
                seq=json.loads(samples.read_bytes())[probe-1]["text"]
                command=f"Write-Output 'RGFP{probe} "+" ".join(seq.split())+"'"
            item={"id":"f_"+str(s.n),"type":"function_call","name":"exec_command","call_id":"c_"+str(s.n),
                  "arguments":json.dumps({"cmd":command,"yield_time_ms":1000})}
        else:
            item={"id":"m","type":"message","role":"assistant","content":[{"type":"output_text","text":"TEST_OK"}]}
        # Force a single genuine automatic compact between two tool calls.
        tokens = 69000 if s.mode=="compact" and s.n==1 else 200
        resp={"id":"resp_"+str(s.n),"model":dg.TARGET}
        for evt in [{"type":"response.created","response":resp},
                    {"type":"response.output_item.done","item":item},
                    {"type":"response.completed","response":dict(resp,status="completed",output=[],
                             usage={"input_tokens":tokens,"output_tokens":20,"total_tokens":tokens+20})}]:
            self.wfile.write(("event: "+evt["type"]+"\ndata: "+json.dumps(evt)+"\n\n").encode())
            self.wfile.flush()


def simulated_personal(root):
    # Local copy only. Production workers never accept fixture accounts.
    import shutil, hashlib
    src=hook_setup.SOURCE
    dest=root/"personal"
    shutil.copytree(src.parent/"engine",dest/"engine",ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
    worker=dest/"engine/fp_worker.py"
    text=worker.read_text(encoding="utf8")
    start=text.index("def audio_probe(")
    text=text[:start]+'def audio_probe(): raise AssertionError("no live transport")\n\n'+text[text.index("def score("):]
    text=text.replace('result={"audio":probe()}', 'result={"audio":"accepted" if ctx.get("provider")=="fixture" else "unverified_provider"}')
    worker.write_text(text,encoding="utf8")
    h=hashlib.sha256()
    for p in sorted((dest/"engine").rglob("*")):
        if p.is_file():
            h.update(p.relative_to(dest/"engine").as_posix().encode()+b'\0'+hashlib.sha256(p.read_bytes()).digest())
    out=dest/src.name
    out.write_bytes(src.read_bytes().replace(dg.ENGINE_DIGEST.encode(),h.hexdigest().encode()))
    return patch.object(hook_setup,"SOURCE",out)


def run(cli,mode,model,critical,commands):
    with tempfile.TemporaryDirectory(prefix="guard-hook-test-") as td, \
          http.server.ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        server.commands=commands
        server.mode=mode
        server.n=0
        server.captures=[]
        root=Path(td).resolve()
        home=root/"home"
        home.mkdir()
        workspace=root/"workspace"
        workspace.mkdir()
        app=root/"app"
        server.app=app
        (home/"config.toml").write_text(f'''model_provider="fixture"
model="{model}"
check_for_update_on_startup=false
project_doc_max_bytes=0
model_auto_compact_token_limit=32000
[analytics]
enabled=false
[model_providers.fixture]
name="fixture"
env_key="FAKE_POOL_KEY"
base_url="http://127.0.0.1:{server.server_port}/v1"
wire_api="responses"
request_max_retries=0
stream_max_retries={3 if mode=="network" else 0}
''',encoding="utf-8")
        threading.Thread(target=server.serve_forever,daemon=True).start()
        env={k:v for k,v in os.environ.items() if k.upper() in (
               "SYSTEMROOT","COMSPEC","PATH","PATHEXT","WINDIR","TEMP","TMP","PROGRAMFILES",
               "PROGRAMFILES(X86)","PROCESSOR_ARCHITECTURE","SYSTEMDRIVE","USERNAME","USERPROFILE",
               "LOCALAPPDATA","APPDATA","PROGRAMDATA")}
        env.update(CODEX_HOME=str(home),FAKE_POOL_KEY="synthetic-fixture",NO_PROXY="127.0.0.1,localhost",
                   HTTP_PROXY="http://127.0.0.1:1",HTTPS_PROXY="http://127.0.0.1:1")
        with patch.dict(os.environ,env,clear=True):
            if PERSONAL and mode!="unverified":
                with simulated_personal(root):
                    hook_setup.install(home,app,cli,workspace)
            else:
                hook_setup.install(home,app,cli,workspace)
            if mode.startswith("pool"):
                before=(home/"hooks.json").read_bytes()
                hook_setup.install(home,app,cli,workspace)
                assert (home/"hooks.json").read_bytes()==before
            c=hook_setup.Client(cli,workspace,home)
        runs=[]
        events=[]
        try:
            data=c.rpc("thread/start",{"model":model, "cwd":str(workspace),"ephemeral":False,
                        "sandbox":"read-only","approvalPolicy":"never","modelProvider":"fixture",
                        "config":{"web_search":"disabled"}})
            assert data["modelProvider"]=="fixture"
            tid=data["thread"]["id"]
            if mode.startswith("rule_"):
                import route_policy as policy
                data=policy.defaults()
                scope=policy.scope_key(tid) if mode!="rule_new" else "new"
                if scope=="new":data["since"]=1
                choice={"rule_fp":"fingerprint","rule_off":"off","rule_new":"both"}[mode]
                policy.set_row(data,scope,"xhigh",[choice,True,True])
                policy.save_rules(app/policy.SETTINGS,data,None)
            marked=mode in ("explicit","pool62")
            flag="【关键】【指纹】" if marked else ("【关键】" if critical else "")
            auto=mode in ("persistent","pool62","pool63","network","compact")
            rep=c.rpc("turn/start",{"threadId":tid,"effort":"persistent" if auto else "xhigh","input":[{"type":"text","text":flag+"Test fixture"}]})
            turnid=rep["turn"]["id"]
            end=time.monotonic()+(170 if mode in ("compact","network") else 90)
            while True:
                m=c.ch.recv(end)
                p=m.get("params",{})
                name=m.get("method","")
                if name=="hook/completed":
                    h=p["run"]
                    runs.append((h["eventName"],h["status"]))
                    if h["status"]=="failed": print(str(h.get("entries"))[:340])
                if name=="item/completed" and p["item"]["type"]=="contextCompaction":
                    events.append("compacted")
                if name=="model/rerouted":
                    events.append("reroute")
                if name=="item/completed" and p["item"]["type"]=="commandExecution":
                    events.append("command_"+p["item"]["status"])
                if name=="error": print(str(p.get("error",""))[:240])
                if name=="turn/completed":break
        finally:
            c.close()
            server.shutdown()
        print(mode,"calls",server.n,events,"initial QA/FP",getattr(server,"initial_qa",None),getattr(server,"initial_fp",None),
              "hooks",len(runs))
        with closing(sqlite3.connect(app/"turns.sqlite")) as db:
            stats=db.execute("SELECT critical,reason,misses,passed,requests,tool_checks,blocks FROM turns").fetchall()
            print("stats",stats)
            audio=db.execute("select trigger,status,stage,total from audio_checks").fetchall()
            fp=db.execute("select trigger,n,verdict,audio from fp").fetchall()
            print("audio",audio,"fingerprint",fp)
            assert not getattr(server,"initial_qa",False)
            assert not any(status=="failed" for e,status in runs)
            if mode.startswith("rule_"):
                policy=db.execute("SELECT mode,effort,source FROM turn_policy WHERE key=?",(dg.fingerprint(tid,turnid),)).fetchone()
                assert policy==(choice,"xhigh","new" if mode=="rule_new" else "thread"),policy
                assert server.n==len(commands)+1
                if mode=="rule_off":
                    assert not audio and not fp and not stats and not server.initial_fp
                    return
                assert fp==[("policy",3,"consistent","not_triggered")] and server.initial_fp
                assert stats[0][1]=="" and stats[0][3]==2 and stats[0][-1]==0
                if mode=="rule_fp":
                    assert audio==[("policy","disabled","",0)] and not any(x[4] for x in server.captures)
                else:
                    assert audio==[("policy","accepted","UserPromptSubmit",1)]
                    if not PERSONAL:assert server.captures[0][4] and server.captures[0][-1]=="xhigh"
                return
            if mode in ("other","wrong","xhigh"):
                assert not audio and not fp
                if mode=="other":assert not stats and server.n==1
                if mode=="wrong":assert server.n==0 and stats[0][1]=="model_mismatch"
                if mode=="xhigh":assert stats[0][0]==0 and server.n==2
                return
            if mode in ("reject","unverified"):
                expected="rejected" if mode=="reject" else "unverified_provider"
                assert not server.n and not fp and stats[0][1] and audio[0][1:]==(expected,"UserPromptSubmit",1)
                return
            if not PERSONAL:
                assert server.captures[0][4], "first payload must be audio"
                assert all(x[:4]==(tid,tid,tid,True) for x in server.captures)
                native={x[-1] for x in server.captures if not x[4]}
                probes=[x[-1] for x in server.captures if x[4]]
                assert len(native)==1 and all(e in native for e in probes)
                assert len(probes)==audio[0][3]
            assert server.initial_fp==marked
            if mode=="pool62":
                assert fp==[("marked",3,"conflicting","accepted")] and audio[0][3]==1
                assert stats[0][1]=="fingerprint"
                return
            if mode=="explicit":
                assert fp==[("marked",3,"consistent","not_triggered")]
            else:
                assert not fp
            if mode in ("compact","network"):
                assert audio==[("persistent","accepted","PreToolUse",2)]
                assert stats[0][1]=="" and stats[0][3]==2 and stats[0][-1]==1
                assert runs.count(("stop","blocked"))==1 and runs[-1]==("stop","completed")
                assert [s for e,s in runs if e=="preToolUse"]==["completed","blocked","completed"]
                assert server.n==len(commands)+1
                if mode=="compact":
                    assert events.count("compacted")==1 and runs.count(("postCompact","completed"))==1
                    assert db.execute("select completed from segments").fetchone()==(1,)
                else:
                    net=db.execute("select rechecks,consecutive,pauses,merged from network_recovery").fetchall()
                    attempts=db.execute("select failed_requests,retries from turns").fetchone()
                    wait=getattr(server,"recovery_wait",0)
                    print("network",net,"native failures/retries",attempts,"wait",round(wait,2))
                    assert attempts==(2,2) and net==[(1,0,1,1)] and wait>=19.5
                    assert "compacted" not in events
            else:
                assert audio==[("persistent" if auto else "marked","accepted","UserPromptSubmit",2 if mode=="transient" else 1)]
                if mode!="reported":
                    assert stats[0][3]==2 and stats[0][-1]==0 and server.n==len(commands)+1
        if mode=="reported":
            with closing(sqlite3.connect(home/"logs_2.sqlite")) as logs:
                print("local warnings",logs.execute("select target,thread_id=?,instr(feedback_log_body,?)>0,substr(feedback_log_body,-96) from logs where level='WARN' and feedback_log_body like '%server reported model %'",(tid,turnid)).fetchall())
            assert "reroute" in events
            assert stats[0][1]=="reported_mismatch" and stats[0][-1]>=1


if __name__=="__main__":
    cli=Path(sys.argv[1]) if len(sys.argv)>1 else managed.CLI
    if "--settings-only" in sys.argv[2:]:
        for mode in ("rule_fp","rule_new","rule_off"):
            run(cli,mode,dg.TARGET,False,([] if mode=="rule_off" else ["fingerprint1","fingerprint2","fingerprint3"])+["Write-Output 'OK'"])
        sys.exit(0)
    if "--network-only" in sys.argv[2:]:
        run(cli,"network",dg.TARGET,False,["Write-Output 'FIRST'","drop","drop","Write-Output 'HELD'","summary","Write-Output 'NEXT'"])
        sys.exit(0)
    if "--compact-only" in sys.argv[2:]:
        run(cli,"compact",dg.TARGET,False,["Write-Output 'FIRST'","summary","Write-Output 'HELD'","summary","Write-Output 'NEXT'"])
        sys.exit(0)
    run(cli,"wrong","gpt-6.2-astra",True,[])
    run(cli,"other","gpt-6.2-astra",False,[])
    for mode in ("xhigh","persistent","marked","reported"):
        run(cli,mode,dg.TARGET,mode in ("marked","reported"),["Write-Output 'OK'"])
    for mode in (("explicit",) if PERSONAL else ("explicit","pool62")):
        run(cli,mode,dg.TARGET,False,["fingerprint1","fingerprint2","fingerprint3","Write-Output 'OK'"])
    for mode in (("unverified",) if PERSONAL else ("reject","transient")):
        run(cli,mode,dg.TARGET,True,["Write-Output 'OK'"])
