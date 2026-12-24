"""Offline tests. No user account, project input or remote model calls."""
import json
import unittest
from unittest.mock import patch

import test_hybrid
import verify_turn
from v16 import desktop_guard as d


class AudioGate(unittest.TestCase):
    def setUp(self):
        h=self.h=test_hybrid.Hybrid("test_auto")
        h.setUp()
        self.addCleanup(h.doCleanups)
        self.call,self.tool,self.row,self.probe=h.call,h.tool,h.row,h.audio
        self.wait=self.enterContext(patch.object(d.time,"sleep"))

    def live(self):
        return verify_turn.decide(dict(model=d.TARGET,effort="persistent",active=True),
            self.row("turns"),True,self.row("fp"),False,True,self.row("segments"),self.row("audio_checks"))[0]

    def submit(self):
        return self.call("UserPromptSubmit",prompt="private-content")

    def test_first_payload_and_no_duplicates(self):
        self.assertNotIn("hookSpecificOutput",self.submit())
        self.assertEqual(self.live(),24)
        self.assertEqual(self.submit(),{})
        self.assertFalse(self.tool("write"))
        self.assertFalse(self.tool("read"))
        self.assertEqual(self.live(),0)
        self.probe.assert_called_once()
        self.assertNotIn("private-content",str(self.probe.call_args))
        self.assertNotIn("private-content","\n".join(self.h.db.iterdump()))
        self.assertEqual(self.row("audio_checks")["stage"],"UserPromptSubmit")
        self.assertFalse(self.row("audio_checks")["needs_fp"])
        self.assertIsNone(self.row("fp"))

    def test_no_auto_child(self):
        self.call("UserPromptSubmit",agent_id="4"*36,thread_id="4"*36,prompt="no marker")
        self.probe.assert_not_called()
        self.call("UserPromptSubmit",agent_id="4"*36,thread_id="4"*36,prompt="【关键】work")
        self.probe.assert_called_once()
        self.assertEqual(self.row("audio_checks")["trigger"],"child_marked")
        self.assertIsNone(self.row("fp"))

    def test_transient_recovery(self):
        self.probe.side_effect=[{"audio":"transport_failure"},{"audio":"accepted"}]
        self.submit()
        self.assertFalse(self.tool("write"))
        self.assertEqual(self.live(),0)
        self.assertEqual(self.row("audio_checks")["attempts"],2)
        self.wait.assert_called_once_with(2)

    def test_transport_budget(self):
        self.probe.return_value={"audio":"transport_failure"}
        self.assertFalse(self.submit()["continue"])
        self.assertEqual(self.live(),21)
        self.assertFalse(self.submit()["continue"])
        self.assertEqual(self.probe.call_count,2)
        self.assertEqual(self.row("turns")["reason"],"audio_unverified")

    def test_no_fail_open(self):
        for i,status in enumerate(("unverified_provider","not_advertised","access_or_limit","rejected",
                  "model_field_missing","unexpected_reply","rerouted","unavailable","incomplete",None)):
            with self.subTest(status=status):
                self.probe.return_value={"audio":status}
                self.assertFalse(self.call("UserPromptSubmit",turn_id=str(i)*36,prompt="【关键】X")["continue"])
                self.assertEqual(self.probe.call_count,i+1)
        self.wait.assert_not_called()

    def test_single_inflight_even_for_parallel_tools(self):
        def concurrent(*args):
            self.assertFalse(self.h.db.in_transaction)
            self.assertEqual(self.tool("parallel")["hookSpecificOutput"]["permissionDecision"],"deny")
            return {"audio":"accepted"}
        self.probe.side_effect=concurrent
        self.submit()
        self.assertFalse(self.tool("work"))
        self.assertEqual(self.live(),0)
        self.probe.assert_called_once()

    def test_stale_probe_after_compaction(self):
        def compact(*args):
            self.call("PostCompact")
            return {"audio":"accepted"}
        self.probe.side_effect=compact
        self.assertFalse(self.submit()["continue"])
        self.assertEqual(self.row("audio_checks")["status"],"pending")
        self.assertNotEqual(self.live(),0)

    def test_cancel_during_retry_pause(self):
        self.wait.side_effect=lambda _:self.call("PostModelRequest",status="cancelled")
        self.probe.return_value={"audio":"transport_failure"}
        self.assertFalse(self.submit()["continue"])
        self.probe.assert_called_once()
        self.assertEqual(self.row("turns")["reason"],"cancelled")

    def test_audio_renewal_compact_and_network(self):
        self.submit()
        self.tool("first")
        self.assertEqual(self.live(),0)
        self.call("PostCompact")
        self.assertNotEqual(self.live(),0)
        self.assertEqual(self.tool("stale")["hookSpecificOutput"]["permissionDecision"],"deny")
        self.assertEqual(self.live(),24)
        self.assertEqual(self.call("Stop")["decision"],"block")
        self.assertFalse(self.tool("resumed"))
        self.assertEqual(self.live(),0)
        self.call("PreModelRequest",attempt_number=2)
        self.assertEqual(self.row("audio_checks")["status"],"pending")
        with self.h.db:
            self.h.db.execute("UPDATE segments SET retry_after=0")
        self.probe.return_value={"audio":"rejected"}
        self.assertEqual(self.tool("unsafe")["hookSpecificOutput"]["permissionDecision"],"deny")
        self.assertEqual(self.live(),21)
        self.assertEqual(self.probe.call_count,3)
        self.assertEqual(self.row("audio_checks")["total"],3)

    def test_long_task_metadata(self):
        meta=dict(type="session_meta",payload=dict(id=self.h.sid,model_provider="fixture"))
        self.h.file.write_bytes(json.dumps(meta).encode()+b"\n"+self.h.file.read_bytes()+b"x"*(3*1024*1024)+b"\n")
        self.submit()
        self.assertEqual(self.probe.call_args.args[1]["provider"],"fixture")

    def test_old_receipt_or_missing_audio_never_passes(self):
        self.submit()
        self.tool("one")
        with self.h.db:
            self.h.db.execute("DELETE FROM audio_checks")
        self.assertNotEqual(self.live(),0)

    def test_fp_score_uses_existing_probe(self):
        self.h.question()
        self.probe.assert_called_once()
        for i in (1,2):self.h.reply(i)
        result=dict(prediction="gpt-6.2-astra",verdict="conflicting",confidence=.95,audio="accepted")
        with patch.object(d,"engine",return_value=result) as score:
            self.h.reply(3)
            self.assertEqual(score.call_args.args[1]["audio"],"accepted")
        self.assertEqual(self.row("turns")["reason"],"fingerprint")
        self.probe.assert_called_once()


class PersonalAudioTransport(unittest.TestCase):
    def test_personal_wav_only_with_simulated_cli(self):
        from pathlib import Path
        import guard, managed, test_managed
        if (Path(d.__file__).parent/"engine/managed.py").is_file():
            from v16.engine import fp_worker as personal
        else:
            import personal_worker as personal
        for scenario,step,expected in (
            ("ok","AUDIO_OK","accepted"),("ok","wrong","unexpected_reply"),
            ("ok","reject","rejected"),("ok","no_end","rejected"),("ok","route","rerouted"),
            ("ok","tool","unavailable"),("no_audio","unused","not_advertised"),
            ("key","unused","unavailable")
        ):
            with self.subTest(scenario=scenario,step=step):
                c=test_managed.Channel(scenario,[step])
                c.close=lambda:None
                original=c.send
                def record(method,params,request=True):
                    if method=="turn/start":
                        self.assertEqual(params["sandboxPolicy"]["type"],"readOnly")
                        inputs=params["input"]
                        self.assertEqual(len(inputs),2)
                        self.assertIn("AUDIO_OK",inputs[0]["text"])
                        self.assertNotIn("RGQA",inputs[0]["text"])
                        self.assertEqual(inputs[1]["type"],"localAudio")
                        self.assertEqual(Path(inputs[1]["path"]).read_bytes()[:4],b"RIFF")
                    return original(method,params,request)
                c.send=record
                with patch.object(guard,"Channel",return_value=c), patch.object(personal.subprocess,"run") as cli:
                    cli.return_value.stdout=("codex-cli "+managed.PIN).encode()
                    self.assertEqual(personal.audio_probe(),expected)
                self.assertEqual(c.turns,int(scenario=="ok"))
                if c.turns:
                    req=next(value for name,value in c.sent if name=="turn/start")
                    self.assertFalse(Path(req["input"][1]["path"]).exists())
