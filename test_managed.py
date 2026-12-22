import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import guard
import managed
from test_guard import MockChannel, notice


class Channel(MockChannel):
    def __init__(self, scenario, events):
        super().__init__(scenario)
        self.events = iter(events)
        self.waits = []

    def send(self, method, params, request=True):
        if method != "turn/start":
            return super().send(method, params, request)
        self.sent.append((method, params))
        self.turns += 1
        tid = f"turn{self.turns}"
        step = next(self.events)
        seq = len(self.sent)
        self.queue += [dict(id=seq, result={"turn":{"id":tid}}), notice("turn/started", turn={"id":tid})]
        def emit(m, **kwargs):
            self.queue.append(notice(m, turnId=tid, **kwargs))
        if step == "tool" or step == "partial":
            emit("item/started", item={"type":"commandExecution"})
        if step == "route":
            emit("model/rerouted", fromModel=guard.MODEL, toModel="other", reason="highRiskCyberActivity")
        if step in ("reject","partial","no_end","disputed"):
            err = {"message":"Audio input is not supported by this model."}
            emit("error", error=err, willRetry=False)
            if step != "no_end":
                emit("turn/completed", turn={"id":tid, "status":"failed" if step != "disputed" else "completed", "error":err})
            return seq
        if step != "missing":
            emit("thread/tokenUsage/updated", tokenUsage={"total":{"totalTokens":500*self.turns}})
        value = guard.compact(guard.sample(step)[1]) if isinstance(step, int) else step
        emit("item/completed", item={"type":"agentMessage","id":tid,"text":value})
        emit("turn/completed", turn={"id":tid,"status":"completed"})
        return seq

    def recv(self, deadline):
        if not self.queue:
            raise guard.Halt(14,"TIME_LIMIT")
        return super().recv(deadline)


class Tests(unittest.TestCase):
    def case(self, events, *args, tasks=("SECRET",), scenario="ok", real_wait=False):
        opts = managed.options(["run","--task","x","--cwd",".",*args])
        opts.seed = 42
        c = Channel(scenario, events)
        r = {}
        g = managed.Managed(c, opts, r)
        if not real_wait:
            g.wait_retry = c.waits.append
        status = "OK"
        with tempfile.TemporaryDirectory() as td, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            try:
                g.execute(Path(td), tasks, Path(td))
            except guard.Halt as exc:
                status = exc.kind
            finally:
                g.stop()
        self.assertNotIn("SECRET", guard.compact(r))
        starts = [p for m,p in c.sent if m == "turn/start"]
        self.assertTrue(all(p["threadId"]=="t" for p in starts))
        return status, starts, c.waits, r

    def test_missed_qa_then_pass(self):
        status, turns, waits, r = self.case(["wrong",43,"done"], "--write")
        self.assertEqual((status, waits, r["completed_segments"]), ("OK",[5],1))
        self.assertEqual([p["sandboxPolicy"]["type"] for p in turns], ["readOnly"]*2+["workspaceWrite"])
        self.assertTrue(all(p["input"][1]["type"] == "localAudio" for p in turns))
        self.assertEqual(["SECRET" in str(p) for p in turns], [False,False,True])

    def test_audio_then_pass(self):
        self.assertEqual(self.case(["reject",43,"done"])[0],"OK")

    def test_confirmed_readonly_audio_failure(self):
        status, turns, waits, _ = self.case([42,"reject",43,"done"])
        self.assertEqual((status,len(turns),waits),("OK",4,[5]))

    def test_no_replay(self):
        for events, args, expected in [
            ([42,"reject"],["--write"],"AUDIO_REJECTED"),
            ([42,"partial"],[],"AUDIO_REJECTED"),
            (["no_end"],[],"TIME_LIMIT"),
            (["disputed"],[],"AUDIO_STATUS_CONFLICT"),
            (["tool"],[],"PROBE_USED_TOOL"),
            (["missing"],[],"NO_TOKEN_TELEMETRY"),
            ([42,"missing"],[],"NO_TOKEN_TELEMETRY"),
            ([42],["--tokens","500"],"TOKEN_LIMIT"),
            (["route"],[],"REPORTED_REROUTE"),
            ([42,"route"],[],"REPORTED_REROUTE")]:
            with self.subTest(events=events):
                status, turns, waits, r = self.case(events, *args)
                self.assertEqual((status,len(turns),waits),(expected,len(events),[]))
                if events[-1]=="route":
                    self.assertEqual(r["interrupt"],"interrupted")

    def test_stop_at_cap(self):
        status, turns, waits, _ = self.case(["bad","bad","bad"])
        self.assertEqual((status,len(turns),waits),("QA_CHECK_FAILED",3,[5,10]))
        self.assertNotIn("SECRET",str(turns))

    def test_segments(self):
        status, turns, waits, r = self.case([42,"done","bad",44,"done"], tasks=["SECRET","SECRET2"])
        self.assertEqual((status,len(turns),waits,r["completed_segments"]),("OK",5,[5],2))
        self.assertNotIn("SECRET2",str(turns[:-1]))

    def test_text_and_strict(self):
        for args, scenario in [([], "no_audio"), (["--check","text"], "ok")]:
            status, turns, _, r = self.case([42,"done"], *args, scenario=scenario)
            self.assertEqual((status,r["audio"]),("OK",False))
            self.assertTrue(all(len(p["input"])==1 for p in turns))
        self.assertEqual(self.case([], "--check","audio", scenario="no_audio")[0],"AUDIO_NOT_ADVERTISED")

    def test_backoff_deadline(self):
        self.assertEqual(self.case(["bad"],"--seconds","1",real_wait=True)[0],"TIME_LIMIT")

    def test_event_during_backoff(self):
        c = Channel("ok",[])
        g = managed.Managed(c, managed.options(["probe"]), {})
        g.tid = "t"
        c.queue.append(notice("model/rerouted", turnId="x", reason="highRiskCyberActivity"))
        with self.assertRaisesRegex(guard.Halt,"REPORTED_REROUTE"):
            g.wait_retry(5)

    def test_normal_backoff(self):
        c = Channel("ok",[])
        g = managed.Managed(c, managed.options(["probe"]), {})
        with patch("time.monotonic", side_effect=[1,6]):
            g.wait_retry(5)

    def test_reconnect_only_during_probe(self):
        def state():
            g = managed.Managed(Channel("ok",[]),managed.options(["probe"]),{})
            g.stage, g.sent, g.activity, g.tid, g.turn = "probe", True, False, "t", "1"
            return g
        def error(http=None):
            info = {"responseStreamDisconnected":{"httpStatusCode":http}}
            return notice("error",turnId="1",error={"codexErrorInfo":info},willRetry=True)
        g = state()
        with redirect_stderr(StringIO()):
            g.event(error())
            g.event(error(502))
        with self.assertRaisesRegex(guard.Halt,"PROBE_RECONNECT_LIMIT"):
            g.event(error())
        for mode, http in [("task",502),("probe",401),("probe",429)]:
            g = state()
            g.stage = mode
            with self.assertRaisesRegex(guard.Halt,"STOP_ON_RETRY"):
                g.event(error(http))

    def test_verification_stops(self):
        g = managed.Managed(Channel("ok",[]),managed.options(["probe"]),{})
        g.tid = "t"
        with self.assertRaisesRegex(guard.Halt,"ACCOUNT_VERIFICATION_REQUIRED"):
            g.event(notice("model/verification",turnId="1"))

if __name__ == "__main__":
    unittest.main()
