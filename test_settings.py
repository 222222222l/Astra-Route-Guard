"""Settings, isolated hooks and Tk interaction. No real home, transcript or API."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import hook_setup
import route_policy as policy
import test_hybrid
import verify_turn

d = hook_setup.dg
A = "01a29e00-c512-7b30-baf2-bc5caa800001"
B = "01a29e01-c512-7b30-baf2-bc5caa800002"


class Rules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.path = self.home / policy.SETTINGS
        self.data = policy.defaults()
        self.panel = runpy.run_path(str(hook_setup.panel_install(self.home)))

    def test_hierarchy(self):
        data = self.data
        t = policy.birth_ms(A,self.home)
        data["since"] = t + 1
        policy.set_row(data,"new","high",["both",True,True])
        policy.set_row(data,"all","high",["audio",False,True])
        def row(sid):
            return policy.resolve_rule(data,policy.scope_key(sid),policy.birth_ms(sid,self.home),"high")
        self.assertEqual(row(A),(["audio",False,True],"all"))
        self.assertEqual(row(B),(["both",True,True],"new"))
        policy.set_row(data,policy.scope_key(B),"high",["off",True,False])
        self.assertEqual(row(B)[0][0],"off")
        policy.set_row(data,policy.scope_key(B),"high",None)
        self.assertEqual(row(B)[0][0],"both")
        policy.set_row(data,"new","high",None)
        self.assertEqual(data["since"],0)
        self.assertEqual(row(B)[0][0],"audio")

    def test_cutoff_is_first_save(self):
        original = deepcopy(self.data)
        policy.set_row(self.data,"new","high",["audio",True,True])
        saved, raw = self.panel["commit"](self.path,self.data,None,original)
        self.assertGreater(saved["since"],0)
        policy.set_row(self.data,"new","low",["off",True,True])
        fresh, _ = self.panel["commit"](self.path,self.data,raw,saved)
        self.assertEqual(saved["since"],fresh["since"])

    def test_compare_and_replace_and_validation(self):
        raw = policy.save_rules(self.path,self.data,None)
        with self.assertRaises(ValueError):
            policy.save_rules(self.path,self.data,None)
        for bad in ({"enabled":1},{"schema":2},{"rules":{"new":{"high":["off",False,True]}}},
                    {"rules":{"all":{"max":["both",1,0]}}},{"rules":{"all":{"low":["bad",True,True]}}}):
            with self.assertRaises(ValueError):
                policy.save_rules(self.path,{**self.data,**bad},raw)
        self.assertEqual(policy.read_rules(self.path),(self.data,raw))
        self.path.write_bytes(b'{"truncated"')
        with self.assertRaises(ValueError):policy.read_rules(self.path)

    def make_index(self):
        with sqlite3.connect(self.home/"state_5.sqlite") as db:
            db.execute("CREATE TABLE threads(id,title,updated_at,cwd,archived,agent_path,has_user_event,name,source)")
            for sid,archived,agent in ((A,0,None),(B,1,None),("f"*36,0,"/child")):
                db.execute("INSERT INTO threads VALUES(?,?,?,?,?,?,?,?,?)",
                    (sid,"Synthetic demo",1700000000,"demo",archived,agent,0,"Renamed","desktop"))
        db.close()

    def test_metadata_only(self):
        self.make_index()
        rows=self.panel["history"](self.home)
        self.assertEqual(set(rows),{policy.scope_key(A),policy.scope_key(B)})
        self.assertTrue(rows[policy.scope_key(B)]["archived"])
        self.assertEqual(rows[policy.scope_key(A)]["title"],"Renamed")
        policy.set_row(self.data,policy.scope_key(A),"xhigh",["fingerprint",False,True])
        raw=policy.save_rules(self.path,self.data,None)
        self.assertNotIn(A.encode(),raw)
        self.assertNotIn(b"demo",raw)

    def test_tk_edit_search_reload(self):
        self.make_index()
        tk=self.panel["tk"]
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app=self.panel["Panel"](root,self.home,self.home)
        self.assertEqual(len(app.tree.get_children()),1)
        app.archive.set(True)
        app.find.set(B[-8:])
        self.assertEqual(app.tree.get_children(),(policy.scope_key(B),))
        app.tree.selection_set(policy.scope_key(B))
        root.update()
        self.assertEqual(app.scope,policy.scope_key(B))
        box=app.widgets["xhigh"][0]
        box.current(4)
        app.select_mode("xhigh")
        app.widgets["xhigh"][2].invoke()
        self.assertEqual(app.preview("xhigh")[0],["fingerprint",False,True])
        self.assertTrue(app.save())
        app.navigate("all")
        self.assertEqual(app.preview("xhigh")[0][0],"monitor")
        app.navigate("new")
        app.batch("audio")
        self.assertTrue(app.save())
        app.reload()
        self.assertEqual(app.preview("low")[0][0],"audio")
        app.navigate(policy.scope_key(B))
        self.assertEqual(app.preview("xhigh")[0],["fingerprint",False,True])
        app.batch(None)
        app.master.invoke()
        app.save_btn.invoke()
        data,_=policy.read_rules(self.path)
        self.assertFalse(data["enabled"])
        self.assertNotIn(policy.scope_key(B),data["rules"])


class Integration(unittest.TestCase):
    def setUp(self):
        self.h=h=test_hybrid.Hybrid("test_auto")
        h.setUp()
        self.addCleanup(h.doCleanups)
        self.root=h.file.parent.parent
        self.enterContext(patch.object(d,"HOME",self.root))
        self.enterContext(patch.object(d.time,"sleep"))
        self.data=policy.defaults()
        self.raw=None
        self.call,self.row,self.tool=h.call,h.row,h.tool
        self.h.context("xhigh")

    def write(self,mode="audio",network=True,compact=True,scope="all",effort="xhigh"):
        policy.set_row(self.data,scope,effort,[mode,network,compact])
        self.raw=policy.save_rules(self.root/policy.SETTINGS,self.data,self.raw)

    def submit(self,prompt="normal"):
        return self.call("UserPromptSubmit",prompt=prompt)

    def verify(self):
        return verify_turn.decide(dict(active=True,model=d.TARGET,effort="xhigh"),
            self.row("turns"),True,self.row("fp"),False,False,self.row("segments"),
            self.row("audio_checks"),self.row("turn_policy"))[0]

    def test_fp_only_never_probes(self):
        self.write("fingerprint")
        self.assertIn("RGFP1",str(self.submit()))
        self.assertEqual(self.row("audio_checks")["status"],"disabled")
        self.h.probe(d.TARGET,"not_triggered")
        self.tool("first")
        self.assertEqual(self.verify(),0)
        self.call("PostCompact")
        self.assertNotEqual(self.verify(),0)
        self.assertIn("RGFP1",str(self.tool("stale")))
        self.h.probe(d.TARGET,"not_triggered")
        self.tool("resumed")
        self.assertEqual(self.verify(),0)
        self.call("PostModelRequest",status="failed",error="connection reset")
        with self.h.db:self.h.db.execute("UPDATE segments SET retry_after=0")
        self.assertIn("RGFP1",str(self.tool("old request")))
        self.h.probe(d.TARGET,"not_triggered")
        self.tool("resume")
        self.assertEqual(self.verify(),0)
        self.h.audio.assert_not_called()

    def test_fp_only_suspect_no_audio(self):
        self.write("fingerprint")
        self.submit()
        self.h.probe("gpt-6.2-astra","not_triggered")
        self.assertEqual(self.verify(),21)
        self.h.audio.assert_not_called()

    def test_mismatched_policy_cannot_pass(self):
        self.write("both")
        self.h.question("normal")
        self.h.probe(d.TARGET,"not_triggered")
        self.tool("work")
        self.assertEqual(self.verify(),0)
        with self.h.db:self.h.db.execute("UPDATE turn_policy SET mode='fingerprint'")
        self.assertNotEqual(self.verify(),0)

    def test_thread_beats_all_and_no_auto_child(self):
        self.write("monitor")
        self.write("audio",scope=policy.scope_key(self.h.sid))
        self.submit()
        self.assertEqual(self.row("turn_policy")["source"],"thread")
        self.call("UserPromptSubmit",agent_id="4"*36,thread_id="4"*36,prompt="regular")
        self.h.audio.assert_called_once()
        self.tool("work")
        self.assertEqual(self.verify(),0)

    def test_master_off_includes_child(self):
        self.data["enabled"]=False
        self.write("both")
        self.submit("【关键】【指纹】")
        self.call("UserPromptSubmit",agent_id="4"*36,thread_id="4"*36,prompt="【关键】work")
        self.h.audio.assert_not_called()
        self.assertIsNone(self.row("turns"))
        self.assertEqual(self.verify(),30)

    def test_disabled_effort_and_pinned_until_next_turn(self):
        self.write("off")
        self.submit("【关键】")
        self.write("audio")
        self.tool("ignored")
        self.h.audio.assert_not_called()
        self.assertEqual(self.verify(),30)
        self.h.tid="7"*36
        self.h.context("xhigh")
        self.submit()
        self.h.audio.assert_called_once()
        self.write("off")
        self.call("PostModelRequest",status="failed",error="quota")
        self.assertIn("deny",str(self.tool("must not run")))

    def test_rechecks_independent(self):
        self.write("audio",network=False)
        self.submit()
        self.tool("safe")
        self.call("PreModelRequest",attempt_number=2)
        self.assertIsNone(self.row("network_recovery"))
        self.assertEqual(self.verify(),0)
        self.call("PostCompact")
        self.assertIn("deny",str(self.tool("stale")))
        self.assertEqual(self.h.audio.call_count,2)

    def test_no_compact_recheck_keeps_network_protection(self):
        self.write("audio",compact=False)
        self.submit()
        self.tool("work")
        self.call("PostCompact")
        self.assertEqual(self.verify(),0)
        self.call("PreModelRequest",attempt_number=2)
        self.assertNotEqual(self.verify(),0)

    def test_late_metadata_uses_original_rules(self):
        self.write("audio")
        self.h.context("xhigh",turn="5"*36)
        self.submit()
        self.write("off")
        self.h.context("xhigh")
        self.assertIn("deny",str(self.tool("premature")))
        self.h.audio.assert_called_once()

    def test_each_effort(self):
        for i,e in enumerate(policy.EFFORTS):
            self.h.tid=str(i)*36
            self.h.context(e)
            self.write("audio",effort=e)
            self.submit()
        self.assertEqual(self.h.audio.call_count,len(policy.EFFORTS))

    def test_missing_effort_and_unrelated_model_no_automatic_test(self):
        self.write("both")
        self.h.context("unknown")
        self.submit()
        self.call("UserPromptSubmit",turn_id="6"*36,model="gpt-6.2-astra")
        self.h.audio.assert_not_called()
