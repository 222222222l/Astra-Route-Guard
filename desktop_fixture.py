"""Disposable Codex home and loopback provider. No real credentials.
Use --compact-only for the mid-turn desktop hook/recovery smoke test.
Use --network-only for two interrupted SSE responses before any compact.
"""
import http.server, json, os, sqlite3, tempfile, threading, time, sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import managed, hook_setup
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
        audio=any(isinstance(item,dict) and item.get("type")=="input_audio"
                  for msg in obj.get("input",[]) if isinstance(msg,dict)
                  for item in msg.get("content",[]) if isinstance(msg.get("content"),list))
        if s.mode.startswith("pool"):
            s.captures.append((self.headers.get("session-id"),self.headers.get("thread-id"),
                    obj.get("prompt_cache_key"),self.headers.get("Authorization")=="Bearer synthetic-fixture",
                    audio,obj.get("reasoning",{}).get("effort")))
        if audio:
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
        if s.mode=="network" and s.n in (6,7):
            # Incomplete SSE forces the real client, not the hook, to reconnect.
            self.wfile.write(b'event: response.created\ndata: {"type":"response.created","response":{"id":"partial"}}\n\n')
            self.wfile.flush()
            s.last_drop=time.monotonic()
            return
        if s.mode=="network" and s.n==9:
            s.recovery_wait=time.monotonic()-s.last_drop
        if s.n<=len(tasks) and tasks[s.n-1]!="summary":
            command=tasks[s.n-1]
            if command=="answer":
                with closing(sqlite3.connect(s.app/"turns.sqlite")) as db:
                    seed=db.execute("SELECT seed FROM turns ORDER BY rowid DESC LIMIT 1").fetchone()[0]
                command="Write-Output 'RGQA-"+dg.challenge(seed)[1]+"'"
            if command.startswith("fingerprint"):
                probe=int(command[-1])
                suspect = s.mode=="pool62" or (s.mode=="compact" and not PERSONAL and 10<=s.n<=12)
                label="gpt-6.2-astra" if suspect else dg.TARGET
                samples=Path(__file__).parent/"fixtures"/(label+".json")
                seq=json.loads(samples.read_bytes())[probe-1]["text"]
                command=f"Write-Output 'RGFP{probe} "+" ".join(seq.split())+"'"
            item={"id":"f_"+str(s.n),"type":"function_call","name":"exec_command","call_id":"c_"+str(s.n),
                  "arguments":json.dumps({"cmd":command,"yield_time_ms":1000})}
        else:
            item={"id":"m","type":"message","role":"assistant","content":[{"type":"output_text","text":"TEST_OK"}]}
        # Force a single genuine automatic compact between two tool calls.
        tokens = 69000 if s.mode=="compact" and s.n==5 else 200
        resp={"id":"resp_"+str(s.n),"model":dg.TARGET}
        for evt in [{"type":"response.created","response":resp},
                    {"type":"response.output_item.done","item":item},
                    {"type":"response.completed","response":dict(resp,status="completed",output=[],
                             usage={"input_tokens":tokens,"output_tokens":20,"total_tokens":tokens+20})}]:
            self.wfile.write(("event: "+evt["type"]+"\ndata: "+json.dumps(evt)+"\n\n").encode())
            self.wfile.flush()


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
            hook_setup.install(home,app,cli,workspace)
            if mode.startswith("pool"):
                before=(home/"hooks.json").read_bytes()
                hook_setup.install(home,app,cli,workspace)
                assert (home/"hooks.json").read_bytes()==before
            c=hook_setup.Client(cli,workspace,home)
        runs=[]
        events=[]
        try:
            data=c.rpc("thread/start",{"model":model, "cwd":str(workspace),"ephemeral":mode not in ("persistent","xhigh","pool62","pool63","compact","network"),
                        "sandbox":"read-only","approvalPolicy":"never","modelProvider":"fixture",
                        "config":{"web_search":"disabled"}})
            assert data["modelProvider"]=="fixture"
            tid=data["thread"]["id"]
            marked=mode=="explicit" or (mode=="compact" and not PERSONAL)
            flag="【关键】【指纹】" if marked else ("【关键】" if critical else "")
            auto=mode in ("persistent","pool62","pool63","network") or (mode=="compact" and PERSONAL)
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
            if mode=="network":
                net=db.execute("select rechecks,consecutive,pauses,merged from network_recovery").fetchall()
                seg=db.execute("select completed,last_issue from segments").fetchall()
                attempts=db.execute("select failed_requests,retries from turns").fetchone()
                wait=getattr(server,"recovery_wait",0)
                print("network",net,"recovery",seg,"native failures/retries",attempts,"wait",round(wait,2))
                assert attempts==(2,2) and net==[(1,0,1,1)] and wait>=19.5
                assert seg==[(0,"sampling_retry")] and "compacted" not in events
                assert runs.count(("stop","blocked"))==1 and runs[-1]==("stop","completed")
                assert [s for e,s in runs if e=="preToolUse"]==["completed"]*5+["blocked"]+["completed"]*5
                assert stats[0][1]=="" and stats[0][3]==2 and stats[0][-1]==1
                assert db.execute("select trigger,n,verdict from fp").fetchone()==("persistent",3,"consistent")
                assert server.n==len(commands)+1
            if mode.startswith("pool"):
                assert server.initial_qa and server.initial_fp
                assert all(x[:4]==(tid,tid,tid,True) for x in server.captures), "different session or authorization"
                native={x[-1] for x in server.captures if not x[4]}
                assert len(native)==1
                audio_efforts=[x[-1] for x in server.captures if x[4]]
                print("wire effort",native,"audio effort",audio_efforts)
                assert all(e in native for e in audio_efforts), "audio effort differs from native task"
                audios=sum(x[4] for x in server.captures)
                fp=db.execute("select trigger,n,verdict,audio from fp").fetchone()
                print("matched session-id/thread-id/cache key/credential",len(server.captures),"audio",audios,"fp",fp)
                if mode=="pool62":
                    assert audios==1 and fp==("persistent",3,"conflicting","accepted")
                    assert stats[0][1]=="fingerprint" and stats[0][-1]>=2
                else:
                    assert audios==0 and fp==("persistent",3,"consistent","not_triggered")
                    assert stats[0][3]==2 and stats[0][-1]==0
            if mode=="compact":
                seg = db.execute("select completed,retries,total_retries from segments").fetchall()
                fp = db.execute("select n,verdict,prediction from fp").fetchall()
                assert events.count("compacted")==1 and runs.count(("postCompact","completed"))==1
                assert runs.count(("stop","blocked"))==1 and runs[-1]==("stop","completed")
                extra=0 if PERSONAL else 2
                assert seg==[(1,extra,extra)] and fp==[(3,"consistent",dg.TARGET)], (seg,fp)
                assert db.execute("SELECT trigger FROM fp").fetchone()[0]==("persistent" if PERSONAL else "marked")
                assert stats[0][1]=="" and stats[0][3]==2 and stats[0][-1]==1+extra
                assert [s for e,s in runs if e=="preToolUse"]==(
                    ["completed"]*5+["blocked"]+(["completed"]*3+["blocked"])*extra+["completed"]*5)
                assert server.n==len(commands)+1
                print("PostCompact 1, Stop continuation 1, extra checks",extra)
            if mode in ("persistent","explicit","xhigh"):
                fps=db.execute("select trigger,n,errors,verdict,prediction,audio from fp").fetchall()
                print("fingerprint",fps)
                if mode=="xhigh":
                    assert not fps and stats[0][0]==0
                    assert not server.initial_qa and not server.initial_fp
                else:
                    assert fps and fps[0][3]=="consistent" and stats[0][3]==2, "automatic test not run"
                    assert server.initial_qa and server.initial_fp, "missing initial challenge"
        if mode=="reported":
            with closing(sqlite3.connect(home/"logs_2.sqlite")) as logs:
                print("local warnings",logs.execute("select target,thread_id=?,instr(feedback_log_body,?)>0,substr(feedback_log_body,-96) from logs where level='WARN' and feedback_log_body like '%server reported model %'",(tid,turnid)).fetchall())
            assert "reroute" in events
            assert stats[0][1]=="reported_mismatch" and stats[0][-1]>=1
        assert not any(status=="failed" for e,status in runs)
        if mode=="wrong": assert server.n==0 and stats[0][-1]==1
        elif mode=="other": assert server.n==1 and not stats
        elif mode=="qa": assert stats[0][2:4]==(1,2) and stats[0][-1]==1
        elif mode=="limit": assert stats[0][1]=="qa_limit" and stats[0][-1]==4


if __name__=="__main__":
    cli=Path(sys.argv[1]) if len(sys.argv)>1 else managed.CLI
    if "--network-only" in sys.argv[2:]:
        group=["answer","fingerprint1","fingerprint2","fingerprint3"]
        run(cli,"network",dg.TARGET,False,
            group+["Write-Output 'FIRST'","drop","drop","Write-Output 'HELD'","summary"]+group+["Write-Output 'NEXT'"])
        sys.exit(0)
    if "--compact-only" in sys.argv[2:]:
        # First summary is the compactor response. The second simulates a
        # model trying to end the turn after a denial. Stop must continue it.
        group = ["answer","fingerprint1","fingerprint2","fingerprint3"]
        run(cli,"compact",dg.TARGET,False,
            group+["Write-Output 'FIRST'","summary","Write-Output 'HELD'","summary"]+group*(1 if PERSONAL else 3)+["Write-Output 'NEXT'"])
        sys.exit(0)
    bad="Write-Output 'RGQA-0-0-Z'"
    run(cli,"wrong","gpt-6.2-astra",True,[])
    run(cli,"other","gpt-6.2-astra",False,[])
    run(cli,"qa",dg.TARGET,True,[bad,"answer","Write-Output 'OK'"])
    run(cli,"limit",dg.TARGET,True,[bad,bad,bad,"Write-Output 'OK'"])
    run(cli,"reported",dg.TARGET,True,["answer","Write-Output 'OK'"])
    for mode in ("persistent","explicit"):
        run(cli,mode,dg.TARGET,False,["answer","fingerprint1","fingerprint2","fingerprint3","Write-Output 'OK'"])
    run(cli,"xhigh",dg.TARGET,False,["Write-Output 'OK'"])
    for mode in (() if PERSONAL else ("pool62","pool63")):
        run(cli,mode,dg.TARGET,False,["answer","fingerprint1","fingerprint2","fingerprint3","Write-Output 'OK'"])
