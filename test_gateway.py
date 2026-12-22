"""No external traffic. HTTPX MockTransport and published numeric holdout replies."""
import base64
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import httpx

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"v13/engine"))
import gateway as g
import fp_worker
import guard

def samples(model):
    return json.loads((ROOT/"fixtures"/(model+".json")).read_bytes())

class ProbeTest(unittest.TestCase):
    def setUp(self):
        p=patch.dict(os.environ,{"ASTRA_BASE_URL":"https://proxy.invalid/pool/v1",
                "ASTRA_API_KEY":"test-marker", "ASTRA_SESSION_ID":"stable-test",
                "ASTRA_EFFORT":"persistent","ASTRA_API":"responses"},clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.calls=[]

    def respond(self,req):
        self.calls.append(req)
        body=json.loads(req.content)
        i=len(self.calls)
        model=g.MODEL
        if i==1:reply=json.dumps(guard.sample(42)[1])
        elif i<=4:reply=self.answers[i-2]["text"]
        else:reply="AUDIO_OK"
        if i==5 and self.reject:
            return httpx.Response(400,json={"error":{"message":self.reject}})
        if "messages" in body:
            return httpx.Response(200,json={"model":model,
                  "choices":[{"finish_reason":"stop","message":{"content":reply}}]})
        events=[{"type":"response.created","response":{"model":model}},
                {"type":"response.output_text.delta","delta":reply},
                {"type":"response.completed","response":{"status":"completed","model":model}}]
        return httpx.Response(200,text="".join("data: "+json.dumps(i)+"\n\n" for i in events))

    def run_probe(self,model,api="responses",reject=None):
        os.environ["ASTRA_API"]=api
        self.answers=samples(model)
        self.reject=reject
        with patch.object(g.secrets,"randbits",return_value=42):
            report=g.probe(httpx.MockTransport(self.respond))
        for req in self.calls:
            self.assertEqual(req.headers["session_id"],"stable-test")
            self.assertEqual(req.headers["authorization"],"Bearer test-marker")
            self.assertEqual(req.url.host,"proxy.invalid")
            self.assertEqual(req.url.path,"/pool/v1/"+("responses" if api=="responses" else "chat/completions"))
            body=json.loads(req.content)
            self.assertIs(body["store"],False)
            if api=="responses":self.assertEqual(body["prompt_cache_key"],"stable-test")
        for secret in ("proxy.invalid","test-marker","stable-test","AUDIO_OK"):
            self.assertNotIn(secret,json.dumps(report))
        return report

    def test_responses(self):
        report=self.run_probe(g.MODEL)
        self.assertEqual((report["code"],report["calls"],report.get("prediction")),(0,4,g.MODEL),report)

    def test_min_confidence(self):
        os.environ["ASTRA_MIN_CONFIDENCE"]="0.80"
        with patch.object(fp_worker,"score",return_value=(g.MODEL,.51)):
            report=self.run_probe(g.MODEL)
        self.assertEqual((report["code"],report["calls"],report["verdict"]),(2,4,"low_confidence"))

    def test_chat(self):
        report=self.run_probe(g.MODEL,"chat")
        self.assertEqual((report["code"],report["calls"]),(0,4),report)

    def test_conflict(self):
        report=self.run_probe(g.SECOND)
        self.assertEqual((report["code"],report["calls"],report["verdict"]),(2,5,"conflicting"),report)
        wav=json.loads(self.calls[-1].content)["input"][0]["content"][1]["input_audio"]
        self.assertEqual(base64.b64decode(wav["data"])[:4],b"RIFF")

    def test_sol(self):
        with patch.object(fp_worker,"score",return_value=("gpt-6.2-sol",.85)):
            report=self.run_probe(g.SECOND)
            self.assertEqual((report["code"],report["calls"],report["verdict"]),(2,5,"conflicting"),report)

    def test_rejection(self):
        report=self.run_probe(g.SECOND,"chat","Audio input is not supported by this model")
        self.assertEqual((report["code"],report["calls"],report["verdict"]),(2,5,"audio_rejected"),report)

    def test_malformed_audio(self):
        report=self.run_probe(g.SECOND,reject="gateway: unknown field input_audio")
        self.assertEqual((report["code"],report["calls"],report["verdict"]),(2,5,"uncertain"),report)

    def test_failures(self):
        for status,expected in [(429,"rate_limited"),(401,"authentication_or_access"),(503,"gateway_error"),(307,"redirect_refused")]:
            def fail(req):
                return httpx.Response(status,headers={"Location":"https://wrong.invalid/"},text="secret-data")
            report=g.probe(httpx.MockTransport(fail))
            self.assertEqual((report["code"],report["reason"],report["calls"]),(2,expected,1))
            self.assertNotIn("secret-data",json.dumps(report))

    def test_missing_key(self):
        del os.environ["ASTRA_API_KEY"]
        report=g.probe(httpx.MockTransport(self.respond))
        self.assertEqual(report["code"],2)
        self.assertEqual(report["calls"],0)

    def test_bad_qa(self):
        def fail(req):return httpx.Response(200,json={"status":"completed","model":g.MODEL,
                "output":[{"type":"message","content":[{"type":"output_text","text":"wrong"}]}]})
        report=g.probe(httpx.MockTransport(fail))
        self.assertEqual((report["reason"],report["calls"]),("wrong_answer",1))

    def test_declared_switch(self):
        with self.assertRaisesRegex(g.Stop,"reported_62"):
            g.unpack(b'data: {"type":"response.created","response":{"model":"gpt-6.2-astra"}}\n\n',"responses",False)
        with self.assertRaisesRegex(g.Stop,"reported_mismatch"):
            g.unpack(b"{}","responses",False,"other")

    def test_truncated(self):
        with self.assertRaisesRegex(g.Stop,"incomplete"):
            g.unpack(b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n',"responses",False,g.MODEL)

    def test_bad_url(self):
        for addr in ["","http://notlocal.invalid","https://user:pass@example.invalid/v1",
                     "https://a.invalid/v1?secret","https://a.invalid/v1/responses"]:
            with self.assertRaises(g.Stop):g.endpoint(addr,"responses")

if __name__=="__main__":unittest.main()
