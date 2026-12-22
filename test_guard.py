"""Offline unit suite. Does not require Codex, account credentials or network."""
import io, json, tempfile, time, unittest, wave
from pathlib import Path
import guard

def notice(method,**params):
    return dict(method=method,params=dict(threadId="t",**params))

class MockChannel:
    def __init__(self,scenario):
        self.scenario=scenario
        self.queue=[]
        self.sent=[]
        self.turns=0
    def send(self,method,params,request=True):
        self.sent.append([method,params])
        if not request: return
        i=len(self.sent)
        s=self.scenario
        r={}
        tail=[]
        if method=="account/read": r={"account":{"type":"apiKey" if s=="key" else "chatgpt"}}
        if method=="model/list":
            r={"data":[{"model":guard.MODEL,"inputModalities":["text"] if s=="no_audio" else ["audio","text"],
                        "supportedReasoningEfforts":[{"reasoningEffort":"high"}]}]}
        if method=="thread/start":
            r={"thread":{"id":"t"},"model":"different" if s=="wrong" else guard.MODEL,
               "modelProvider":"openai","serviceTier":"fast" if s=="fast" else None,
               "sandbox":{"type":"readOnly","networkAccess":s=="net"},"approvalPolicy":"never"}
        if method=="turn/start":
            self.turns+=1
            t="turn"+str(self.turns)
            r={"turn":{"id":t}}
            if self.turns==1:
                if any(x.get("type")=="localAudio" for x in params["input"]):
                    assert Path(params["input"][1]["path"]).read_bytes()[:4]==b"RIFF"
                assert "TASK_SECRET" not in str(params)
            start=notice("turn/started",turn={"id":t})
            route=notice("model/rerouted",turnId=t,fromModel=guard.MODEL,toModel="other",reason="synthetic")
            tail=[start]
            if s=="early":
                self.queue.extend([start,route])
            if s=="route" or (s=="late" and self.turns==2):tail.append(route)
            if s=="unrelated":
                route["params"]["threadId"]="somebody_else"
                tail.append(route)
            if s=="audio":tail.append(notice("error",turnId=t,error={"message":"Audio input is not supported by this model."}))
            if s=="meta":tail.append(notice("warning",message="Defaulting to fallback metadata"))
            if s=="tool":tail.append(notice("item/started",turnId=t,item={"type":"commandExecution"}))
            if s=="many" and self.turns==2:
                for _ in range(3):tail.append(notice("item/started",turnId=t,item={"type":"commandExecution"}))
            if s=="interactive":tail.append({"id":90,"method":"item/commandExecution/requestApproval","params":{}})
            if s=="failed":tail.append(notice("turn/completed",turn=dict(status="failed",id=t,error=dict(message="failure"))))
            if s!="missing":
                tail.append(notice("thread/tokenUsage/updated",turnId=t,tokenUsage=dict(total=dict(totalTokens=500*self.turns))))
            value=guard.compact(guard.sample(42)[1]) if self.turns==1 else "OK"
            if s=="bad":value="[1,2,3]"
            tail.append(notice("item/completed",turnId=t,item={"type":"agentMessage","id":"i","text":value}))
            tail.append(notice("turn/completed",turn=dict(status="completed",id=t)))
        if method=="turn/interrupt":
            self.queue=[notice("turn/completed",turn={"id":params["turnId"],"status":"interrupted"})]
        self.queue.append(dict(id=i,result=r))
        self.queue.extend(tail)
        return i
    def recv(self,deadline):
        if time.monotonic()>=deadline:raise guard.Halt(14,"TIME_LIMIT")
        return self.queue.pop(0)

class Suite(unittest.TestCase):
    def run_case(self,scenario,*extra):
        opts=guard.options(["run","--task","unused","--cwd",".","--seed","42","--audio",*extra])
        c=MockChannel(scenario)
        d={}
        g=guard.Guard(c,opts,d)
        result=None
        code=0
        with tempfile.TemporaryDirectory() as t:
            try:result=g.execute(Path(t),"TASK_SECRET",Path(t))
            except guard.Halt as e:code=e.code
            finally:g.stop()
        self.assertNotIn("TASK_SECRET",guard.compact(d))
        self.assertNotIn(t,guard.compact(d))
        return code,c,d,result
    def test_two_turns(self):
        code,c,d,result=self.run_case("ok","--write")
        self.assertEqual((code,c.turns,d["tokens_observed"],result),(0,2,1000,"OK"))
        self.assertEqual([p["sandboxPolicy"]["type"] for m,p in c.sent if m=="turn/start"],["readOnly","workspaceWrite"])
    def test_read_only_default(self):
        self.assertEqual([p["sandboxPolicy"]["type"] for m,p in self.run_case("ok")[1].sent if m=="turn/start"],["readOnly"]*2)
    def test_failures_before_task(self):
        for s,k in [("key",15),("no_audio",10),("wrong",10),("fast",10),("net",15),
                    ("audio",12),("bad",13),("meta",10),("tool",13),("failed",15),("missing",15),("interactive",15)]:
            with self.subTest(case=s):
                code,c,d,_=self.run_case(s)
                self.assertEqual(code,k)
                self.assertLessEqual(c.turns,1)
                self.assertFalse(any("TASK_SECRET" in str(p) for _,p in c.sent))
    def test_reroute(self):
        for s,n in [("route",1),("early",1),("late",2)]:
            with self.subTest(case=s):
                code,c,d,_=self.run_case(s)
                self.assertEqual((code,c.turns,d["interrupt"]),(11,n,"interrupted"))
                self.assertEqual(c.sent[-1],["turn/interrupt",{"threadId":"t","turnId":"turn"+str(n)}])
    def test_other_thread(self):self.assertEqual(self.run_case("unrelated")[0],0)
    def test_token_budget(self):
        code,c,d,_=self.run_case("ok","--tokens","500")
        self.assertEqual((code,c.turns),(14,1))
    def test_tool_budget(self):self.assertEqual(self.run_case("many","--steps","1")[0],14)
    def test_time_budget(self):
        c=MockChannel("ok")
        g=guard.Guard(c,guard.options(["probe"]),{})
        g.deadline=0
        with self.assertRaises(guard.Halt) as err: g.one_turn("probe",[])
        self.assertEqual(err.exception.code,14)
        self.assertEqual(c.sent,[])
    def test_case_42(self):
        self.assertEqual(guard.sample(42)[1],[4,4,"ADEH"])
        for i in range(1000):
            prompt,ans=guard.sample(i)
            self.assertTrue(guard.grade(guard.compact(ans),ans))
            self.assertFalse(guard.grade("yes",ans))
            self.assertFalse(guard.grade(guard.compact([True,ans[1],ans[2]]),ans))
    def test_wav(self):
        with wave.open(io.BytesIO(guard.tone())) as f:
            self.assertEqual((f.getnchannels(),f.getframerate(),f.getnframes()),(1,24000,28800))
    def test_audit(self):
        with tempfile.TemporaryDirectory() as t:
            rows=[("session_meta",{"cli_version":"0.179.0","source":"cli"}),
                  ("turn_context",{"model":guard.MODEL,"effort":"high"}),
                  ("response_item",{"text":"DONT_PRINT turn_context gpt-5.6-luna"}),
                  ("turn_context",{"model":"gpt-6.2-astra","effort":"high"}),
                  ("event_msg",{"type":"token_count","info":{"total_token_usage":{"output_tokens":500}}})]
            path=Path(t)/"rollout-test.jsonl"
            path.write_text("".join(guard.compact(dict(type=k,payload=v))+"\n" for k,v in rows)+'{"turn_context":',encoding="utf-8")
            data=guard.audit(Path(t),10)[0]
            self.assertEqual((data["configuration_changes"],data["read_errors"],data["last_total"]["output_tokens"]),(1,1,500))
            self.assertNotIn("DONT_PRINT",str(data))
            self.assertNotIn("luna",str(data))
if __name__=="__main__":unittest.main()
