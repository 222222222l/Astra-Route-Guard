"""All cases are offline. Numeric stand-ins exercise the gate only."""
import json, sqlite3, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
from v13 import desktop_guard as d
from v13.engine import fp_worker as worker
import verify_turn as v

class Hybrid(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        p=patch.object(d,"LOG",root/"dummy.sqlite")
        p.start()
        self.addCleanup(p.stop)
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.sid="1"*36
        self.tid="2"*36
        self.file=root/"sessions"/("rollout-"+self.sid+".jsonl")
        self.file.parent.mkdir()
        self.context("persistent")
        self.audio=self.enterContext(patch.object(d,"engine",return_value={"audio":"accepted"}))

    def context(self,effort,turn=None):
        payload=dict(turn_id=turn or self.tid,model=d.TARGET,effort=effort)
        self.file.write_text(json.dumps(dict(type="turn_context",payload=payload))+"\n",encoding="utf-8")

    def call(self,event,**options):
        packet=dict(hook_event_name=event,model=d.TARGET,session_id=self.sid,thread_id=self.sid,
                    turn_id=self.tid,transcript_path=str(self.file))
        packet.update(options)
        with self.db: return d.run(packet,self.db)

    def tool(self,text):
        self.call("PreModelRequest")
        return self.call("PreToolUse",tool_name="Bash",tool_input=dict(command=text))

    def row(self,table):
        r=self.db.execute("select * from "+table).fetchone()
        return dict(r) if r else None

    def question(self,prompt="【关键】【指纹】test"):
        out=self.call("UserPromptSubmit",prompt=prompt)
        assert "RGFP1" in out["hookSpecificOutput"]["additionalContext"]
        assert self.row("audio_checks")["status"]=="accepted"

    def reply(self,n):
        return self.tool("Write-Output 'RGFP"+str(n)+" "+" ".join([str(n)]*300)+"'")

    def probe(self,pred,audio):
        fake=dict(prediction=pred,verdict="consistent" if pred==d.TARGET else "conflicting",
                  confidence=.90,audio=audio)
        with patch.object(d,"engine",return_value=fake) as engine:
            for n in (1,2,3): out=self.reply(n)
            engine.assert_called_once()
            self.assertEqual(len(engine.call_args.args[0]),3)
        self.assertEqual(self.row("fp")["answers"],"[]")
        return out

    def verdict(self):
        return v.decide(dict(effort="persistent",model=d.TARGET,active=True),
                        self.row("turns"),True,self.row("fp"),True,audio=self.row("audio_checks"))[0]

    def test_auto(self):
        self.question()
        self.assertEqual(self.row("fp")["trigger"],"marked")
        self.assertEqual(self.verdict(),28)
        self.probe(d.TARGET,"not_triggered")
        self.assertEqual(self.verdict(),24)
        self.assertEqual(self.tool("Write-Output 'OK'"),{})
        self.assertEqual(self.verdict(),0)
        self.call("PreModelRequest",model="other")
        self.assertEqual(self.verdict(),21)

    def test_retry_after_fingerprint_invalidates(self):
        self.question()
        self.probe(d.TARGET,"not_triggered")
        self.call("PreModelRequest",attempt_number=2)
        out=self.tool("Write-Output 'STOP'")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"],"deny")
        self.assertEqual(self.row("turns")["reason"],"")
        self.assertEqual(self.row("network_recovery")["rechecks"],1)
        self.assertEqual(self.verdict(),28)

    def test_failure_during_samples(self):
        self.question()
        self.reply(1)
        self.call("PostModelRequest",status="failed",error="connection reset")
        self.assertEqual(self.row("turns")["reason"],"")
        self.assertEqual(self.row("fp")["answers"],"[]")
        self.assertEqual(self.verdict(),28)

    def test_changed_thread(self):
        self.question()
        self.call("PreModelRequest",thread_id="9"*36)
        self.assertEqual(self.row("turns")["reason"],"affinity_uncertain")

    def test_manual(self):
        self.context("xhigh")
        self.question("【关键】【指纹】test")
        self.assertEqual(self.row("fp")["trigger"],"marked")
        self.probe(d.TARGET,"not_triggered")
        self.tool("Write-Output 'OK'")
        info=dict(effort="xhigh",model=d.TARGET,active=True)
        self.assertEqual(v.decide(info,self.row("turns"),True,self.row("fp"),True,True,audio=self.row("audio_checks"))[0],29)

    def test_auto_verifier(self):
        out=self.call("UserPromptSubmit",prompt="regular")
        self.assertNotIn("hookSpecificOutput",out)
        self.assertIsNone(self.row("fp"))
        self.assertEqual(self.row("audio_checks")["trigger"],"persistent")
        self.tool("Write-Output 'OK'")
        info=dict(effort="persistent",model=d.TARGET,active=True)
        self.assertEqual(v.decide(info,self.row("turns"),True,None,False,True,audio=self.row("audio_checks"))[0],0)
        info["effort"]="xhigh"
        self.assertEqual(v.decide(info,self.row("turns"),True,None,False,True,audio=self.row("audio_checks"))[0],29)
        self.audio.assert_called_once()
        self.assertIsNone(self.audio.call_args.args[0])

    def test_xhigh(self):
        self.context("xhigh")
        self.call("UserPromptSubmit",prompt="normal")
        self.assertIsNone(self.row("fp"))
        self.assertFalse(self.row("turns")["critical"])

    def test_manual_audio(self):
        self.context("xhigh")
        self.call("UserPromptSubmit",prompt="【关键】test")
        self.assertIsNone(self.row("fp"))
        self.assertTrue(self.row("turns")["critical"])
        self.assertEqual(self.row("audio_checks")["trigger"],"marked")
        self.assertEqual(self.verdict(),27)

    def test_wrong_turn(self):
        self.context("persistent","3"*36)
        self.call("UserPromptSubmit",prompt="test")
        self.assertIsNone(self.row("fp"))
        self.context("persistent")
        self.audio=self.enterContext(patch.object(d,"engine",return_value={"audio":"accepted"}))
        denied=self.tool("Write-Output 'premature'")
        self.assertEqual(denied["hookSpecificOutput"]["permissionDecision"],"deny")
        self.assertEqual(self.row("audio_checks")["trigger"],"persistent")

    def test_wrong_thread(self):
        self.call("UserPromptSubmit",session_id="3"*36,thread_id="3"*36,prompt="test")
        self.assertIsNone(self.row("fp"))

    def test_no_subagent_inference(self):
        self.call("UserPromptSubmit",agent_id="child",prompt="test")
        self.assertIsNone(self.row("fp"))

    def test_62_conflict(self):
        self.question()
        denied=self.probe("gpt-6.2-astra","accepted")
        self.assertIn("conflicting",denied["systemMessage"])
        self.assertEqual(self.verdict(),21)
        self.assertEqual(self.tool("Write-Output 'STOP'")["hookSpecificOutput"]["permissionDecision"],"deny")

    def test_invalid(self):
        self.question()
        self.reply(1)
        for n in range(3):
            out=self.reply(1)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"],"deny")
        self.assertEqual(self.row("fp")["verdict"],"invalid")
        self.assertEqual(self.row("fp")["answers"],"[]")
        self.assertEqual(self.verdict(),21)

    def test_scoring_failure(self):
        self.question()
        with patch.object(d,"engine",side_effect=RuntimeError()):
            for n in (1,2,3): self.reply(n)
        self.assertEqual(self.row("fp")["verdict"],"unavailable")
        self.assertEqual(self.verdict(),21)

    def test_audio_policy(self):
        for pred,audio,expected in [
            ("gpt-6.2-astra","rejected","audio_rejected"),
            ("gpt-6.2-astra","accepted","conflicting"),
            ("gpt-6.2-astra","unavailable","uncertain"),
            ("gpt-6.2-astra","rerouted","rerouted"),
            ("gpt-6.2-sol","accepted","conflicting"),
            ("gpt-6.2-sol","rejected","audio_rejected"),
            ("other","accepted","uncertain"),
            (d.TARGET,"accepted","consistent")]:
            calls=[]
            with patch.object(worker,"score",return_value=(pred,.9)):
                out=worker.evaluate([],probe=lambda:calls.append("audio") or audio)
            self.assertEqual(out["verdict"],expected)
            self.assertEqual(len(calls),int(pred in ("gpt-6.2-astra","gpt-6.2-sol")))

if __name__=="__main__":unittest.main()
