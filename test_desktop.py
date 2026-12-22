import json
import sqlite3
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from v13 import desktop_guard as d
import guard


class TestDesktop(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.conn=sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.sid="1"*36
        self.tid="2"*36
        self.log=Path(self.temp.name)/"logs.sqlite"
        p=patch.object(d,"LOG",self.log)
        p.start()
        self.addCleanup(p.stop)

    def evt(self,e,model=d.TARGET,**fields):
        fields.setdefault("turn_id",self.tid)
        with self.conn:
            return d.run(dict(session_id=self.sid,hook_event_name=e,model=model,**fields),self.conn)

    def test_other(self):
        self.assertEqual(self.evt("UserPromptSubmit","gpt-6.2-astra",prompt="review"),{})
        self.assertEqual(self.evt("PreToolUse","gpt-6.2-astra"),{})
        self.assertFalse(self.evt("UserPromptSubmit","gpt-6.2-astra",prompt=" 【关键】开发")["continue"])
        self.assertEqual(self.evt("PreToolUse","gpt-6.2-astra",turn_id="other"),{})

    def test_marker(self):
        self.assertTrue(d.marked("context\n# My request:\n【关键】a"))
        self.assertFalse(d.marked("请解释【关键】标志"))
        self.assertFalse(d.marked("hello\n【关键】flag"))

    def test_same_turn_switch_sticks(self):
        self.evt("UserPromptSubmit",prompt="ordinary")
        self.evt("PreModelRequest",model="other",kind="sampling")
        self.evt("PostModelRequest")
        self.assertEqual(self.evt("PreToolUse")["hookSpecificOutput"]["permissionDecision"],"deny")
        self.assertEqual(self.evt("PreToolUse",turn_id="third"),{})

    def test_model_error(self):
        self.evt("UserPromptSubmit",prompt="initial")
        self.evt("PostModelRequest",status="failed",error="Audio input is not supported by this model.")
        self.assertIn("音频拒绝",self.evt("PreToolUse")["systemMessage"])

    def test_no_false_trigger(self):
        self.evt("UserPromptSubmit",prompt="ordinary")
        self.evt("PreModelRequest","other",kind="background_compaction")
        self.evt("PostModelRequest",error="connection reset",status="failed")
        self.assertEqual(self.evt("PreToolUse"),{})

    def test_qa(self):
        for i in range(200):
            a,b,c=guard.sample(i)[1]
            self.assertEqual(d.challenge(i)[1],f"{a}-{b}-{c}")
        with patch.object(d.secrets,"randbits",return_value=42):
            self.evt("UserPromptSubmit",prompt="【关键】开发")
        self.assertIn("systemMessage",self.evt("PreToolUse",tool_name="Bash",
                        tool_input={"command":"Write-Output 'RGQA-4-4-ADEH' && echo suffix"}))
        out=self.evt("PreToolUse",tool_name="Bash",tool_input={"command":"Write-Output 'RGQA-4-4-ADEH'"})
        self.assertIn("通过",out["systemMessage"])
        self.assertEqual(self.evt("PreToolUse",tool_name="apply_patch"),{})

    def test_qa_limit(self):
        self.evt("UserPromptSubmit",prompt="【关键】test")
        for i in range(4):
            self.assertEqual(self.evt("PreToolUse",tool_name="apply_patch")["hookSpecificOutput"]["permissionDecision"],"deny")
        self.assertEqual(self.conn.execute("SELECT reason FROM turns").fetchone()[0],"qa_limit")

    def test_no_prompt_storage(self):
        secret="NEVER_LOG_THIS"
        self.evt("UserPromptSubmit",prompt=secret)
        self.evt("PostModelRequest",error=secret,status="failed")
        self.evt("PreToolUse",tool_name="Bash",tool_input={"command":secret})
        data="\n".join(self.conn.iterdump())
        for text in (secret,self.sid,self.tid):
            self.assertNotIn(text,data)

    def test_warning_scope(self):
        db=sqlite3.connect(self.log)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE logs(thread_id,ts,level,target,feedback_log_body)")
        db.execute("INSERT INTO logs VALUES(?,?,?, ?,?)",(self.sid,22,"WARN","codex_core::session",
            "turn_id="+self.tid+": server reported model other while requested model was gpt-6.3-astra"))
        db.commit()
        self.assertTrue(d.mismatch(self.sid,self.tid,21))
        self.assertFalse(d.mismatch("a"*36,self.tid,21))
        self.assertFalse(d.mismatch(self.sid,"3"*36,21))
        self.assertFalse(d.mismatch(self.sid,self.tid,30))


if __name__=="__main__":
    unittest.main()
