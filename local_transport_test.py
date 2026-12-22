"""Isolated CLI transport smoke test. Loopback fake provider, no real account."""
import contextlib
import io
import sys
import json
import os
from pathlib import Path
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import guard, managed


class LocalFixture(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        data = self.rfile.read(int(self.headers.get("Content-Length","0")))
        if not self.path.endswith("/responses"):
            self.send_error(404)
            return
        last_user = next(i for i in reversed(json.loads(data)["input"]) if i.get("role")=="user")
        current = json.dumps(last_user)
        audio = '"input_audio"' in current
        task = "LOCAL_TEST_SEGMENT" in current
        n = len(self.server.observed)
        self.server.observed.append((audio, task, len(data)))
        if n == self.server.reject:
            self.send_response(400)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"Audio input is not supported by this model.","type":"invalid_request_error"}}')
            return
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.send_header("Connection","close")
        self.end_headers()
        answer = "OK" if task else guard.compact(guard.sample(42+int(n>0))[1])
        response = {"id":f"resp_{n}","model":guard.MODEL}
        for evt in [
            {"type":"response.created","response":response},
            {"type":"response.output_item.done","item":{"id":f"m_{n}","type":"message","role":"assistant",
              "content":[{"type":"output_text","text":answer}]}},
            {"type":"response.completed","response":dict(response, status="completed", output=[],
             usage={"input_tokens":200,"output_tokens":20,"total_tokens":220})}]:
            self.wfile.write(("event: "+evt["type"]+"\ndata: "+guard.compact(evt)+"\n\n").encode())
            self.wfile.flush()


class FixtureClient(managed.Managed):
    # The fixture has no login. Start a real read-only thread on the local
    # provider instead of the production account and catalog checks.
    def setup(self,cwd):
        self.rpc("initialize",{"clientInfo":{"name":"route_guard_fixture","version":"1.0"}})
        self.ch.send("initialized",{},False)
        data = self.rpc("thread/start",{"model":guard.MODEL, "cwd":str(cwd),"ephemeral":True,
                        "sandbox":"read-only","approvalPolicy":"never","modelProvider":"fixture",
                        "config":{"web_search":"disabled"}})
        if data["modelProvider"]!="fixture" or data["sandbox"]["type"]!="readOnly":
            raise RuntimeError("unexpected provider or sandbox")
        self.tid=data["thread"]["id"]
        self.report["fixture_only"]=True

    def event(self,msg):
        if msg.get("method")=="error":
            print("fixture error",str(msg["params"].get("error",{}).get("message",""))[:200], file=sys.stderr)
        return super().event(msg)


def test(reject):
    with tempfile.TemporaryDirectory(prefix="route-guard-fixture-") as td, \
            ThreadingHTTPServer(("127.0.0.1",0),LocalFixture) as server:
        server.observed = []
        server.reject = reject
        root=Path(td)
        home=root/"home"
        home.mkdir()
        (home/"config.toml").write_text(f'''model_provider="fixture"
model="{guard.MODEL}"
check_for_update_on_startup=false
[analytics]
enabled=false
[model_providers.fixture]
name="fixture"
base_url="http://127.0.0.1:{server.server_port}/v1"
wire_api="responses"
request_max_retries=0
stream_max_retries=0
''',encoding="utf-8")
        threading.Thread(target=server.serve_forever,daemon=True).start()
        env = {k:v for k,v in os.environ.items() if k.upper() in (
               "SYSTEMROOT","COMSPEC","PATH","PATHEXT","WINDIR","TEMP","TMP","PROGRAMFILES",
               "PROGRAMFILES(X86)","PROCESSOR_ARCHITECTURE","SYSTEMDRIVE","USERNAME","USERPROFILE",
               "LOCALAPPDATA","APPDATA","PROGRAMDATA")}
        env.update(CODEX_HOME=str(home), NO_PROXY="127.0.0.1,localhost",
                   HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")
        with patch.dict(os.environ,env,clear=True):
            ch=guard.Channel([str(managed.CLI)],root)
        opts=managed.options(["run","--task","dummy","--cwd",td,"--check","audio","--seconds","45"])
        opts.seed=42
        report={}
        g=FixtureClient(ch,opts,report)
        try:
            output=io.StringIO()
            with contextlib.redirect_stdout(output):
                g.execute(root,["LOCAL_TEST_SEGMENT"],root)
            expected=[(True,False),(True,True)]
            if reject is not None:
                expected = expected[:reject+1]+expected
            assert [s[:2] for s in server.observed]==expected and output.getvalue().strip()=="OK"
            assert report["completed_segments"]==1
            print("LOCAL_TRANSPORT_OK",len(server.observed))
        finally:
            g.stop()
            ch.close()
            server.shutdown()
            print("local observations (audio, task, bytes)",server.observed,report)


if __name__ == "__main__":
    test(None)
    test(0)
    test(1)
