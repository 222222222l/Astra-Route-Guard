import sqlite3
import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import patch
import verify_turn as v
from v13 import desktop_guard as d

class TestEvidence(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.thread="01010101-1234-abcd-8544-123456789aaa"
        self.turn="03030303-1234-abcd-8544-123456789bbb"
        self.other="04040404-1234-abcd-8544-123456789ccc"
        self.path=self.root/"sessions"/("rollout-"+self.thread+".jsonl")
        self.path.parent.mkdir()
        for field in ["HOME","APP"]:
            p=patch.object(v,field,self.root)
            p.start()
            self.addCleanup(p.stop)
        p=patch.object(d,"LOG",self.root/"missing.sqlite")
        p.start()
        self.addCleanup(p.stop)
        with v.closing(sqlite3.connect(self.root/"state_5.sqlite")) as conn:
            conn.execute("CREATE TABLE threads (id,rollout_path)")
            conn.execute("INSERT INTO threads VALUES (?,?)",(self.thread,str(self.path)))
            conn.commit()
        self.db=sqlite3.connect(self.root/"turns.sqlite")
        self.addCleanup(self.db.close)
        self.start(self.turn)

    def start(self,tid):
        with self.path.open("a",encoding="utf-8") as f:
            for j in [{"type":"event_msg","payload":{"type":"task_started","turn_id":tid}},
                      {"type":"turn_context","payload":{"turn_id":tid,"model":v.TARGET,"effort":"xhigh"}}]:
                f.write(json.dumps(j)+"\n")

    def hook(self,e,**args):
        with self.db:
            return d.run(dict(session_id=self.thread,turn_id=self.turn,model=v.TARGET,hook_event_name=e,**args),self.db)

    def good(self):
        with patch.object(d.secrets,"randbits",return_value=42):
            self.hook("UserPromptSubmit",prompt="【关键】test")
        self.hook("PreModelRequest")
        self.hook("PreToolUse",tool_name="Bash",tool_input={"command":"Write-Output 'RGQA-4-4-ADEH'"})
        self.hook("PreModelRequest")
        self.hook("PreToolUse",tool_name="Bash",tool_input={"command":"Write-Output 'OK'"})

    def check(self):
        return v.inspect(self.thread,self.thread)['code']

    def test_success(self):
        self.good()
        self.assertEqual(self.check(),0)

    @unittest.skipUnless(v.os.name=="nt","Windows extended paths")
    def test_after_windows_restart(self):
        self.good()
        path="\\\\?\\"+str(self.path)
        self.assertEqual(v.session_file(path,self.root,self.thread),self.path)
        self.assertEqual(d.current_effort(dict(transcript_path=path,turn_id=self.turn,
                             session_id=self.thread,model=d.TARGET)),"xhigh")

    def test_wrong_folder_or_thread(self):
        other=self.root/self.path.name
        other.write_text("",encoding="utf8")
        for path,sid in [(other,self.thread),(self.path,self.other)]:
            with self.assertRaises(ValueError):
                v.session_file(path,self.root,sid)

    def test_no_cross_turn_pass(self):
        self.good()
        self.start(self.other)
        self.assertEqual(self.check(),20)
        self.assertEqual(v.inspect(self.thread,self.thread,self.turn[-8:],False)["code"],0)

    def test_ordinary(self):
        self.hook("UserPromptSubmit",prompt="ordinary")
        self.assertEqual(self.check(),22)

    def test_only_answer(self):
        with patch.object(d.secrets,"randbits",return_value=42):
            self.hook("UserPromptSubmit",prompt="【关键】test")
        self.hook("PreModelRequest")
        self.hook("PreToolUse",tool_name="Bash",tool_input={"command":"Write-Output 'RGQA-4-4-ADEH'"})
        self.assertEqual(self.check(),24)

    def test_later_block(self):
        self.good()
        self.hook("PreModelRequest",kind="sampling")
        self.hook("PostModelRequest",status="failed",error="Audio input is not supported by this model")
        self.assertEqual(self.check(),21)

    def test_completed(self):
        self.good()
        with self.path.open("a") as fp:
            fp.write(json.dumps({"type":"event_msg","payload":{"type":"task_complete","turn_id":self.turn}})+"\n")
        self.assertEqual(self.check(),25)

    def test_ambiguous(self):
        with self.assertRaises(ValueError):
            v.identify("1234abcd","dummy",{"11111234abcd":1,"22221234abcd":2})

if __name__=="__main__":unittest.main()
