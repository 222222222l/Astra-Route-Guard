"""In-turn desktop recovery. No user profile, network or real tool invocation."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hook_setup
import test_hybrid
import test_verify_turn
import verify_turn
from v13 import desktop_guard as d


class Recovery(unittest.TestCase):
    def setUp(self):
        self.h = test_hybrid.Hybrid("test_auto")
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.call, self.row, self.tool = self.h.call, self.h.row, self.h.tool
        self.clock = 2000000000.
        self.enterContext(patch.object(d.time, "time", side_effect=lambda: self.clock))
        self.waits = []
        def wait(seconds):
            self.waits.append(seconds)
            self.clock += seconds
        self.enterContext(patch.object(d.time, "sleep", side_effect=wait))
        self.h.question()
        self.h.probe(d.TARGET, "not_triggered")
        self.assertEqual(self.tool("Write-Output 'initial'"), {})
        self.assertEqual(self.code(), 0)

    def code(self):
        return verify_turn.decide(dict(model=d.TARGET, effort="persistent", active=True),
                                  self.row("turns"), True, self.row("fp"), True, True,
                                  self.row("segments"))[0]

    def compact(self, trigger="auto"):
        return self.call("PostCompact", trigger=trigger)

    def qa(self):
        seed = self.row("turns")["seed"]
        out = self.tool("Write-Output 'RGQA-"+d.challenge(seed)[1]+"'")
        self.assertIn("通过", out["systemMessage"])

    def score(self, verdict="consistent", audio="not_triggered", pred=d.TARGET):
        self.qa()
        result = dict(prediction=pred, confidence=.98, audio=audio, verdict=verdict)
        with patch.object(d, "engine", return_value=result):
            for n in (1,2,3):
                out = self.h.reply(n)
        return out

    def denied(self, out):
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_only_applied_compaction_invalidates(self):
        for name in ("foreground_compaction","background_compaction"):
            self.call("PreModelRequest", kind=name, model="summary")
            self.call("PostModelRequest", kind=name, status="failed", model="summary")
        self.assertEqual(self.code(), 0)
        self.assertIsNone(self.row("segments"))
        for i, trigger in enumerate(("auto","manual"),1):
            self.compact(trigger)
            self.assertEqual(self.row("segments")["completed"], i)
            self.assertEqual(self.code(), 28)
            self.assertEqual(self.row("fp")["n"], 0)
            for _ in range(3):
                self.denied(self.call("PreToolUse", tool_name="apply_patch"))
            self.assertEqual(self.row("turns")["misses"], 0)
            self.score()
            self.assertEqual(self.code(), 24)
            self.assertEqual(self.tool("Write-Output 'next'"), {})
            self.assertEqual(self.code(), 0)
        self.assertFalse(self.waits)

    def test_parallel_denials_bounded(self):
        self.compact()
        for _ in range(12):
            self.denied(self.call("PreToolUse", tool_name="apply_patch"))
        self.assertEqual(self.row("turns")["reason"], "prompt_limit")
        self.assertFalse(self.compact()["continue"])

    def test_partial_group_erased_and_scoring_race(self):
        self.compact()
        self.qa()
        self.h.reply(1)
        self.assertNotEqual(self.row("fp")["answers"], "[]")
        self.compact()
        self.assertEqual(self.row("fp")["answers"], "[]")
        self.qa()
        def compact_while_worker_scores(*args):
            self.compact()
            return dict(prediction=d.TARGET,verdict="consistent",confidence=1.,audio="not_triggered")
        with patch.object(d, "engine", side_effect=compact_while_worker_scores):
            for n in (1,2,3):
                out = self.h.reply(n)
        self.denied(out)
        self.assertEqual(self.row("fp")["verdict"], "pending")
        self.assertEqual(self.row("turns")["passed"], 0)
        self.assertEqual(self.row("segments")["completed"], 3)
        self.denied(self.tool("write"))
        self.score()
        self.assertEqual(self.tool("write"), {})
        self.assertEqual(self.code(), 0)

    def test_suspected_downgrade_needs_two_clean_groups(self):
        self.compact()
        self.denied(self.score("conflicting", "accepted", "gpt-6.2-sol"))
        self.denied(self.tool("work"))
        self.denied(self.score())
        self.assertEqual(self.code(), 28)
        self.assertEqual(self.row("segments")["confirmations"], 1)
        self.score()
        self.assertEqual(self.tool("work"), {})
        self.assertEqual(self.waits, [2,5])
        self.assertEqual(self.code(), 0)
        self.assertEqual(self.row("segments")["total_retries"], 2)

    def test_two_suspect_groups_stop(self):
        self.compact()
        for _ in range(2):
            self.denied(self.score("conflicting", "accepted", "gpt-6.2-astra"))
        self.assertEqual(self.code(), 21)
        self.assertFalse(self.compact()["continue"])
        self.assertEqual(self.call("Stop"), {})

    def test_low_confidence_retry_and_next_compact(self):
        self.compact()
        self.denied(self.score("low_confidence"))
        self.score()
        self.assertEqual(self.tool("work"), {})
        self.assertEqual(self.code(), 0)
        self.compact()
        self.assertEqual(self.row("segments")["retries"], 0)
        self.assertEqual(self.row("segments")["total_retries"], 1)

    def test_exhaustion_cannot_be_reset_by_recompression(self):
        self.compact()
        for _ in range(3):
            self.denied(self.score("unavailable", pred=None))
            if self.code()!=21:
                self.compact()
        self.assertEqual(self.code(), 21)
        self.assertEqual(self.row("segments")["total_retries"], 2)
        self.denied(self.tool("work"))
        self.assertEqual(self.waits, [2,5])

    def test_retry_chain_once(self):
        self.compact()
        self.score()
        self.call("PostModelRequest",status="failed",error="connection reset")
        self.call("PreModelRequest",attempt_number=2)
        self.call("PostModelRequest",attempt_number=2,status="completed")
        self.assertEqual(self.row("network_recovery")["rechecks"], 1)
        self.denied(self.tool("work"))
        self.score()
        self.assertEqual(self.tool("work"), {})
        self.assertEqual(self.code(), 0)

    def test_auth_or_quota_cannot_resume(self):
        self.compact()
        self.call("PostModelRequest",status="failed",error="429 rate limit, timeout")
        self.assertEqual(self.call("Stop"), {})
        self.assertEqual(self.row("turns")["reason"],"access_or_limit")
        self.denied(self.tool("work"))
        self.assertEqual(self.row("segments")["total_retries"],0)

    def test_wrong_qa_one_retry_then_success(self):
        self.compact()
        for _ in range(3):
            self.denied(self.tool("Write-Output 'RGQA-0-0-Z'"))
        self.assertEqual(self.row("segments")["last_issue"],"qa_limit")
        self.score()
        self.assertEqual(self.tool("work"),{})
        self.assertEqual(self.code(),0)

    def test_invalid_fp_refreshes_entire_group(self):
        self.compact()
        self.qa()
        self.h.reply(1)
        for _ in range(3):
            self.denied(self.h.reply(1))
        self.assertEqual(self.row("segments")["last_issue"],"invalid")
        self.assertEqual(self.row("fp")["answers"],"[]")
        self.assertEqual(self.row("turns")["passed"],0)
        self.score()
        self.assertEqual(self.tool("work"),{})
        self.assertEqual(self.code(),0)

    def test_no_audio_configuration_no_automatic_retry(self):
        self.compact()
        self.denied(self.score("uncertain","provider_changed","gpt-6.2-sol"))
        self.assertEqual(self.code(),21)
        self.assertEqual(self.row("segments")["total_retries"],0)

    def test_warning_arriving_while_scoring(self):
        self.compact()
        self.qa()
        def warning(*args):
            with patch.object(d,"mismatch",return_value=True):
                self.call("PostModelRequest", status="completed")
            return dict(prediction=d.TARGET,verdict="consistent",confidence=1.,audio="not_triggered")
        with patch.object(d,"engine",side_effect=warning):
            for n in (1,2,3):
                out=self.h.reply(n)
        self.denied(out)
        self.assertEqual(self.row("turns")["reason"],"reported_mismatch")
        self.assertEqual(self.code(),21)

    def test_thread_mismatch_never_retries(self):
        self.compact()
        self.call("PreModelRequest", thread_id="f"*36)
        self.assertEqual(self.code(),21)
        self.assertFalse(self.compact()["continue"])

    def test_config_mismatch_sticky(self):
        self.call("PreModelRequest", model="other")
        self.assertFalse(self.compact()["continue"])
        self.denied(self.tool("write"))
        self.assertEqual(self.row("turns")["reason"],"model_mismatch")

    def test_audio_rejection_terminal(self):
        self.compact()
        self.denied(self.score("audio_rejected","rejected","gpt-6.2-astra"))
        self.assertEqual(self.code(),21)
        self.assertEqual(self.row("segments")["total_retries"],0)

    def test_explicit_route_terminal(self):
        self.compact()
        self.denied(self.score("rerouted","rerouted","gpt-6.2-sol"))
        self.assertEqual(self.code(),21)
        self.assertFalse(self.compact()["continue"])

    def test_stop_once_and_no_task_replay(self):
        self.assertEqual(self.call("Stop"), {})
        self.compact()
        self.denied(self.tool("SECRET-WRITE"))
        self.assertEqual(self.call("Stop", stop_hook_active=True), {})
        out = self.call("Stop", stop_hook_active=False, last_assistant_message="PRIVATE")
        self.assertEqual(out["decision"],"block")
        self.assertIn("RGQA",out["reason"])
        self.assertEqual(self.call("Stop"), {})
        data=json.dumps(out)+"\n".join(self.h.db.iterdump())
        self.assertNotIn("SECRET-WRITE", data)
        self.assertNotIn("PRIVATE", data)
        self.score()
        self.assertEqual(self.call("Stop"), {})

    def test_subagent_and_other_turn_no_effect(self):
        self.call("PostCompact", agent_id="child")
        self.call("PostCompact", turn_id="3"*36)
        self.assertEqual(self.code(),0)
        self.assertIsNone(self.row("segments"))

    def test_timeout_recheck(self):
        self.compact()
        self.qa()
        with self.h.db:
            self.h.db.execute("UPDATE fp SET verdict='testing',n=3")
            self.h.db.execute("UPDATE segments SET testing_at=?", (self.clock,))
        self.denied(self.tool("work"))
        self.clock += 100
        self.denied(self.tool("work"))
        self.assertEqual(self.row("segments")["last_issue"], "scorer_timeout")
        self.score()
        self.assertEqual(self.tool("work"), {})
        self.assertEqual(self.code(),0)


class Receipts(unittest.TestCase):
    def setUp(self):
        self.h = test_verify_turn.TestEvidence("test_success")
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.h.good()

    def test_latest_only(self):
        h=self.h
        self.assertEqual(h.check(),0)
        h.hook("PostCompact",trigger="auto")
        self.assertEqual(h.check(),24)
        h.hook("PreToolUse",tool_name="apply_patch")
        h.hook("PreModelRequest")
        seed = h.db.execute("SELECT seed FROM turns").fetchone()[0]
        h.hook("PreToolUse",tool_name="Bash",
               tool_input={"command":"Write-Output 'RGQA-"+d.challenge(seed)[1]+"'"})
        self.assertEqual(h.check(),24)
        h.hook("PreModelRequest")
        h.hook("PreToolUse",tool_name="apply_patch")
        result=verify_turn.inspect(h.thread,h.thread)
        self.assertEqual(result["code"],0)
        self.assertEqual(result["post_compact"]["completed"],1)
        self.assertEqual(result["backend_identity"],"unknown")

    def test_read_only_old_schema(self):
        with self.h.db:
            self.h.db.execute("DROP TABLE segments")
        self.assertEqual(self.h.check(),0)
        with self.assertRaises(sqlite3.OperationalError):
            self.h.db.execute("SELECT * FROM segments")
        self.h.hook("PostCompact",trigger="manual")
        self.assertNotEqual(self.h.check(),0)

    def test_compaction_during_read(self):
        original=verify_turn.metadata
        calls=[]
        def race(path):
            if calls:
                self.h.hook("PostCompact",trigger="auto")
            calls.append(1)
            return original(path)
        with patch.object(verify_turn,"metadata",side_effect=race):
            self.assertEqual(self.h.check(),28)


class Migration(unittest.TestCase):
    def test_upgrade_preserves_others_and_reinstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            old=root/"desktop_guard.py"
            old.write_text("# test")
            existing=hook_setup.definitions(old)
            legacy={k:v for k,v in existing.items() if k not in ("PostCompact","Stop","SubagentStop")}
            extra=dict(hooks=[dict(type="command", command="echo other")])
            raw=json.dumps({"hooks":dict(legacy,PostCompact=[extra],Stop=[extra])}).encode()
            def record(version,slots,content):
                (root/"install.json").write_text(json.dumps(dict(version=version,
                        script=old.name,script_sha=hook_setup.digest(old.read_bytes()),slots=slots,
                        hooks_sha=hook_setup.digest(content))))
            record("1.5.0",{k:0 for k in legacy},raw)
            new,slots=hook_setup.merge(root,root,raw,existing)
            self.assertEqual(len(slots),7)
            for name in ("PostCompact","Stop"):
                self.assertEqual(slots[name],1)
                self.assertEqual(json.loads(new)["hooks"][name],[extra]+existing[name])
            for version in ("1.6.0","1.6.1",hook_setup.VERSION):
                with self.subTest(version=version):
                    previous=json.loads(new)
                    prior=slots.copy()
                    if version!="1.7.0":
                        del previous["hooks"]["SubagentStop"]
                        del prior["SubagentStop"]
                    data=json.dumps(previous).encode()
                    record(version,prior,data)
                    self.assertEqual(hook_setup.merge(root,root,data,existing),(new,slots))
            with self.assertRaises(ValueError):
                hook_setup.merge(root,root,raw,existing)


if __name__=="__main__":
    unittest.main()
