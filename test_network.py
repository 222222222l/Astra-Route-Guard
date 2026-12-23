"""Real hook state transitions on disposable SQLite databases. No API calls."""
import unittest
from unittest.mock import patch

import test_compaction
import verify_turn
from v13 import desktop_guard as d


class Network(unittest.TestCase):
    def setUp(self):
        h = self.h = test_compaction.Recovery("test_retry_chain_once")
        h.setUp()
        self.addCleanup(h.doCleanups)
        self.call, self.row = h.call, h.row

    def lost(self, message="request timed out"):
        self.call("PostModelRequest", status="failed", error=message)

    def resume(self):
        self.h.denied(self.h.tool("business"))
        out=self.h.score()
        self.assertIn("不重放",out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.h.tool("next"), {})
        self.assertEqual(self.h.code(), 0)

    def test_precompact_timeout_retry_chain(self):
        self.lost()
        self.call("PreModelRequest",attempt_number=2)
        self.call("PostModelRequest",attempt_number=2,status="completed")
        self.assertEqual(self.row("segments")["completed"],0)
        self.assertEqual(self.row("network_recovery")["rechecks"],1)
        self.assertEqual(self.row("fp")["verdict"],"pending")
        self.assertEqual(self.h.code(),28)
        self.assertEqual(self.call("Stop")["decision"],"block")
        self.assertEqual(self.call("Stop"),{})
        self.resume()
        self.assertEqual(self.h.waits,[2])
        self.assertEqual(self.row("network_recovery")["consecutive"],0)

    def test_failures_coalesce_and_quiet_period_extends(self):
        for attempt in range(2,5):
            self.lost("stream disconnected before completion")
            self.call("PreModelRequest",attempt_number=attempt)
            self.h.clock+=1
        net=self.row("network_recovery")
        self.assertEqual((net["rechecks"],net["merged"],net["pauses"]),(1,2,2))
        self.assertEqual(self.row("segments")["revision"],1)
        self.resume()
        self.assertEqual(self.h.waits,[44])

    def test_distinct_outages_throttle_then_decay(self):
        for dt in (0,10,10,121):
            self.h.clock+=dt
            self.lost()
            self.resume()
        self.assertEqual(self.h.waits,[2,20,45,2])

    def test_recovery_budget_survives_compaction(self):
        for _ in range(d.NETWORK_PER_TURN):
            self.lost()
            self.resume()
            self.h.compact()
            self.h.score()
            self.assertEqual(self.h.tool("next"),{})
        self.lost()
        self.assertEqual(self.row("turns")["reason"],"network_limit")
        self.h.denied(self.h.tool("write"))
        self.assertEqual(self.call("Stop"),{})
        self.assertFalse(self.h.compact()["continue"])

    def test_repeated_interruption_during_qa_is_bounded(self):
        for _ in range(d.NETWORK_WITHOUT_PROGRESS):
            self.lost("connection reset by peer")
            self.h.qa()
            self.h.h.reply(1)
        self.lost()
        self.assertEqual(self.row("turns")["reason"],"network_limit")
        self.assertEqual(self.h.code(),21)

    def test_stale_worker_cannot_release(self):
        self.lost()
        self.h.qa()
        def race(*args):
            self.lost("broken pipe")
            return dict(prediction=d.TARGET,verdict="consistent",confidence=1.,audio="not_triggered")
        with patch.object(d,"engine",side_effect=race):
            for n in (1,2,3):
                out=self.h.h.reply(n)
        self.h.denied(out)
        self.assertEqual(self.row("fp")["verdict"],"pending")
        self.assertEqual(self.row("fp")["answers"],"[]")
        self.resume()

    def test_no_sleep_inside_transaction_and_no_early_unlock(self):
        self.lost()
        def more_network_errors(seconds):
            self.assertFalse(self.h.h.db.in_transaction)
            self.lost()
        with patch.object(d.time,"sleep",side_effect=more_network_errors):
            self.h.denied(self.h.tool("write"))
        self.assertEqual(self.row("turns")["passed"],0)
        self.resume()

    def test_conflict_after_outage_still_needs_two_groups(self):
        self.lost()
        self.h.denied(self.h.score("conflicting","accepted","gpt-6.2-astra"))
        self.h.denied(self.h.score())
        self.assertNotEqual(self.h.code(),0)
        self.h.score()
        self.assertEqual(self.h.tool("after"),{})
        self.assertEqual(self.h.code(),0)
        self.assertEqual(self.row("segments")["retries"],2)
        self.assertEqual(self.row("network_recovery")["rechecks"],1)

    def test_terminal_errors_and_interrupt_never_recover(self):
        for text,reason in (("timeout 401","access_or_limit"),("429 rate limit timeout","access_or_limit"),
                            ("policy: connection reset","access_or_limit"),
                            ("audio input is not supported by this model","audio_rejected"),
                            ("model/rerouted: timeout","reported_mismatch"),
                            ("invalid request","unclassified_failure")):
            self.assertEqual(d.request_failure(text),reason)
        self.lost()
        self.call("PostModelRequest",status="cancelled")
        self.assertEqual(self.row("turns")["reason"],"cancelled")
        self.assertEqual(self.call("Stop"),{})
        self.h.denied(self.h.tool("write"))

    def test_non_network_failures_do_not_trigger_retry(self):
        self.lost("429 rate limit timeout")
        self.call("PreModelRequest",attempt_number=2)
        self.assertEqual(self.row("turns")["reason"],"access_or_limit")
        self.assertIsNone(self.row("network_recovery"))

    def test_unprotected_turn_not_promoted(self):
        args=dict(turn_id="9"*36)
        self.call("UserPromptSubmit",prompt="ordinary",**args)
        self.call("PostModelRequest",status="failed",error="timeout",**args)
        self.call("PreModelRequest",attempt_number=2,**args)
        self.assertEqual(self.call("PreToolUse",tool_name="apply_patch",**args),{})
        self.assertIsNone(self.row("network_recovery"))

    def test_child_visible_request_events_only(self):
        # Same parent session, distinct child turn. Synthetic hook payloads;
        # this test does not dispatch a worker or establish host coverage.
        child = dict(agent_id="worker",turn_id="8"*36)
        self.call("UserPromptSubmit",prompt="test",**child)
        self.call("PreModelRequest",**child)
        self.call("PostModelRequest",status="failed",error="connection reset",**child)
        self.call("PreModelRequest",attempt_number=2,**child)
        self.assertEqual(self.call("PreToolUse",tool_name="apply_patch",**child),{})
        self.assertEqual(self.call("PostCompact",**child),{})
        self.assertEqual(self.call("Stop",**child),{})
        db=self.h.h.db
        key=d.fingerprint(child["agent_id"],child["turn_id"])
        row=db.execute("select critical,requests,failed_requests,retries from turns where key=?",(key,)).fetchone()
        self.assertEqual(tuple(row),(0,2,1,1))
        for table in ("fp","segments","network_recovery"):
            self.assertIsNone(db.execute("select 1 from "+table+" where key=?",(key,)).fetchone())
        self.call("PreModelRequest",model="other",**child)
        self.h.denied(self.call("PreToolUse",tool_name="apply_patch",**child))
        self.assertEqual(self.h.code(),0)

    def test_dispatch_marker_is_scoped_to_one_child(self):
        # Deliberately collide parent and sibling turn ids. Never share a grant.
        worker="7"*36
        key=d.fingerprint(worker,self.h.h.tid)
        def send(event, **kw):
            return self.call(event,agent_id=worker,thread_id=worker,**kw)
        def state(table):
            return self.h.h.db.execute("SELECT * FROM "+table+" WHERE key=?",(key,)).fetchone()
        def tool(command):
            send("PreModelRequest")
            return send("PreToolUse",tool_name="Bash",tool_input={"command":command})
        def verify():
            tool("Write-Output 'RGQA-"+d.challenge(state("turns")["seed"])[1]+"'")
            result=dict(prediction=d.TARGET,verdict="consistent",confidence=.99,audio="not_triggered")
            with patch.object(d,"engine",return_value=result) as engine:
                for n in (1,2,3):
                    tool("Write-Output 'RGFP"+str(n)+" "+" ".join([str(n)]*300)+"'")
                ctx=engine.call_args.args[1]
                self.assertEqual((ctx["session"],ctx["thread"]),(self.h.h.sid,worker))
            self.assertEqual(tool("work"),{})
            self.assertEqual(state("turns")["passed"],2)
            self.assertEqual(state("fp")["verdict"],"consistent")
        parent=d.fingerprint(self.h.h.sid,self.h.h.tid)
        def parent_rows():
            return [self.h.h.db.execute("SELECT * FROM "+t+" WHERE key=?",(parent,)).fetchall()
                    for t in ("turns","fp","segments","network_recovery")]
        baseline=parent_rows()
        out=send("UserPromptSubmit",prompt="【关键】【指纹】Review")
        self.assertIn("RGFP1",str(out))
        self.assertEqual(state("fp")["trigger"],"child_marked")
        self.h.denied(tool("work"))
        self.assertEqual(self.call("UserPromptSubmit",agent_id="6"*36,thread_id="6"*36,
                                   prompt="context\n# My request:\n【关键】【指纹】quoted"),{})
        verify()
        send("PostModelRequest",status="failed",error="stream disconnected")
        self.assertEqual(send("SubagentStop")["decision"],"block")
        self.assertEqual(send("SubagentStop"),{})
        verify()
        send("PostCompact",trigger="auto")
        self.assertEqual(state("segments")["completed"],1)
        self.h.denied(tool("work"))
        verify()
        self.assertEqual(parent_rows(),baseline)

    def test_marked_child_wrong_model_refused(self):
        out=self.call("UserPromptSubmit",agent_id="8"*36,thread_id="8"*36,
                      model="other",prompt="【关键】【指纹】test")
        self.assertFalse(out["continue"])
        self.assertEqual(self.h.code(),0)

    def test_hard_failure_wins_while_waiting(self):
        self.lost("HTTP 504 Gateway Timeout")
        self.lost("audio input is not supported by this model")
        self.assertEqual(self.row("turns")["reason"],"audio_rejected")
        self.assertEqual(self.call("Stop"),{})
        self.assertEqual(self.h.waits,[])

    def test_different_thread_is_terminal(self):
        self.call("PreModelRequest",thread_id="7"*36,attempt_number=2)
        self.assertEqual(self.row("turns")["reason"],"affinity_uncertain")
        self.assertIsNone(self.row("network_recovery"))


class Evidence(unittest.TestCase):
    def test_child_receipt_uses_child_thread(self):
        h=test_compaction.test_verify_turn.TestEvidence("test_success")
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.hook("UserPromptSubmit",agent_id=h.thread,prompt="【关键】【指纹】review")
        report=verify_turn.inspect("a"*36,h.thread,expect_fp=True)
        self.assertEqual(report["fingerprint"]["trigger"],"child_marked")
        self.assertEqual(report["code"],28)

    def test_qa_only_recovery_not_mislabeled_as_compaction(self):
        h=test_compaction.test_verify_turn.TestEvidence("test_success")
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.good()
        h.hook("PostModelRequest",status="failed",error="stream disconnected")
        self.assertNotEqual(h.check(),0)
        seed=h.db.execute("SELECT seed FROM turns").fetchone()[0]
        with h.db:
            h.db.execute("UPDATE segments SET retry_after=0")
        h.hook("PreModelRequest")
        h.hook("PreToolUse",tool_name="Bash",tool_input={"command":"Write-Output 'RGQA-"+d.challenge(seed)[1]+"'"})
        h.hook("PreModelRequest")
        h.hook("PreToolUse",tool_name="apply_patch")
        report=verify_turn.inspect(h.thread,h.thread)
        self.assertEqual(report["code"],0)
        self.assertIsNone(report["post_compact"])
        self.assertIsNone(report["fingerprint"])
        self.assertEqual(report["network_recovery"]["rechecks"],1)
        self.assertEqual(report["network_recovery"]["consecutive"],0)
