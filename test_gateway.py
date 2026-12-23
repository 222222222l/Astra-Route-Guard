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
        if i==1:reply="AUDIO_OK"
        else:reply=self.answers[i-2]["text"]
        if i==1 and self.reject:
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
        report=g.probe(httpx.MockTransport(self.respond),fingerprint=True)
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

    def test_text_only_proxy_can_echo_the_ack(self):
        # Counterexample: this fake endpoint ignores every input_audio block.
        def strip_audio(req):
            msg=json.loads(req.content)["input"][0]["content"]
            self.assertTrue(any(x["type"]=="input_audio" for x in msg))
            text=next(x["text"] for x in msg if x["type"]=="input_text")
            ack=text.split()[-1].rstrip(".")
            return httpx.Response(200,json={"status":"completed","model":g.MODEL,
                "output":[{"type":"message","content":[{"type":"output_text","text":ack}]}]})
        report=g.probe(httpx.MockTransport(strip_audio))
        self.assertEqual(report["verdict"],"audio_accepted")
        self.assertEqual(report["backend_identity"],"unknown")
        self.assertNotIn("prediction",report)

    def test_single_audio_default(self):
        self.reject=None
        report=g.probe(httpx.MockTransport(self.respond))
        self.assertEqual((report["code"],report["calls"],report["samples"],report["audio"]),(0,1,0,"accepted"))
        self.assertEqual(report["backend_identity"],"unknown")
        self.assertNotIn("qa",report)
        self.assertEqual(json.loads(self.calls[0].content)["input"][0]["content"][1]["type"],"input_audio")

    def test_responses_inline_wav_matches_native_codex(self):
        self.reject=None
        result=g.probe(httpx.MockTransport(self.respond))
        self.assertEqual(result["code"],0)
        body=json.loads(self.calls[0].content)
        audio=body["input"][0]["content"][1]
        self.assertEqual(set(audio),{"type","audio_url"})
        self.assertEqual(audio["type"],"input_audio")
        prefix,data=audio["audio_url"].split(",",1)
        self.assertEqual(prefix,"data:audio/wav;base64")
        self.assertEqual(base64.b64decode(data,validate=True),g.guard.tone())

    def test_chat_keeps_nested_wav(self):
        os.environ["ASTRA_API"]="chat"
        self.reject=None
        result=g.probe(httpx.MockTransport(self.respond))
        self.assertEqual(result["code"],0)
        audio=json.loads(self.calls[0].content)["messages"][0]["content"][1]
        self.assertEqual(set(audio),{"type","input_audio"})
        self.assertEqual(audio["type"],"input_audio")
        self.assertEqual(audio["input_audio"]["format"],"wav")
        self.assertEqual(base64.b64decode(audio["input_audio"]["data"],validate=True),g.guard.tone())

    def test_audio_schema_errors_are_not_model_rejections(self):
        report=self.run_probe(g.MODEL,reject="Missing required parameter: 'input[0].content[1].audio_url'.")
        self.assertEqual((report["code"],report["calls"],report["reason"]),(2,1,"audio_format_error"))
        self.assertEqual(report["verdict"],"unverified")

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
        self.assertEqual((report["code"],report["calls"],report["verdict"]),(2,4,"conflicting"),report)
        self.assertEqual(sum(b'"input_audio"' in req.content for req in self.calls),1)

    def test_sol(self):
        with patch.object(fp_worker,"score",return_value=("gpt-6.2-sol",.85)):
            report=self.run_probe(g.SECOND)
            self.assertEqual((report["code"],report["calls"],report["verdict"]),(2,4,"conflicting"),report)

    def test_rejection(self):
        report=self.run_probe(g.SECOND,"chat","Audio input is not supported by this model")
        self.assertEqual((report["code"],report["calls"],report["verdict"]),(2,1,"audio_rejected"),report)

    def test_malformed_audio(self):
        report=self.run_probe(g.SECOND,reject="gateway: unknown field input_audio")
        self.assertEqual((report["code"],report["calls"],report["verdict"]),(2,1,"unverified"),report)

    def test_failures(self):
        for status,expected in [(429,"rate_limited"),(401,"authentication_or_access"),(503,"transport_failure"),(307,"redirect_refused")]:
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

    def test_bad_ack(self):
        def fail(req):return httpx.Response(200,json={"status":"completed","model":g.MODEL,
                "output":[{"type":"message","content":[{"type":"output_text","text":"wrong"}]}]})
        report=g.probe(httpx.MockTransport(fail))
        self.assertEqual((report["reason"],report["calls"]),("unexpected_reply",1))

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
