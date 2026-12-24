"""Only loopback or in-memory traffic with artificial settings."""
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from v13.engine import codex_provider as provider
from v13.engine import fp_worker
from v13.engine import synthetic
import hook_setup as setup


class TestProvider(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.home=self.root/"home"
        self.home.mkdir()
        self.cfg=self.home/"config.toml"
        self.work=self.root/"work"
        self.work.mkdir()
        self.env=patch.dict(os.environ,dict(CODEX_HOME=str(self.home),
                SYNTHETIC_KEY="dummy-secret",ASTRA_API_KEY="unrelated",
                ASTRA_BASE_URL="https://wrong.invalid/v1",ASTRA_API="chat",ASTRA_SESSION_ID="wrong"))
        self.env.start()
        self.addCleanup(self.env.stop)
        self.configure()
        self.calls=[]

    def configure(self,auth='env_key="SYNTHETIC_KEY"',url="https://pool.invalid/team/v1"):
        cfg=f"""profile="work"
[profiles.work]
model_provider="company"
[model_providers.company]
name="sandbox"
base_url="{url}"
wire_api="responses"
{auth}
"""
        self.cfg.write_text(cfg,encoding="utf8")
        self.context=dict(session="1"*36,provider="company",effort="persistent",version="0.179.0",
                     pin=provider.binding(self.home)[0],cwd=str(self.work))

    def reply(self,request):
        self.calls.append(request)
        return httpx.Response(200,json={"model":"gpt-6.3-astra","status":"completed",
            "output":[{"type":"message","content":[{"type":"output_text","text":"AUDIO_OK"}]}]})

    def audio(self):
        return provider.audio(self.context,transport=httpx.MockTransport(self.reply))

    def test_desktop_strict_responses_format(self):
        def strict(request):
            msg=json.loads(request.content)["input"][0]["content"]
            expected="data:audio/wav;base64,"+base64.b64encode(synthetic.tone()).decode("ascii")
            if len(msg)!=2 or msg[1]!={"type":"input_audio","audio_url":expected}:
                return httpx.Response(400,json={"error":{"message":"Missing required parameter: audio_url"}})
            return self.reply(request)
        status=provider.audio(self.context,transport=httpx.MockTransport(strict))
        self.assertEqual(status,"accepted")
        self.assertEqual(len(self.calls),1)

    def test_new_desktop_efforts(self):
        self.context["version"]="0.180.0-alpha.5.1"
        for effort,wire in (("persistent","disabled"),("minimal","minimal"),("none","none")):
            self.context["effort"]=effort
            self.assertEqual(self.audio(),"accepted")
            self.assertEqual(json.loads(self.calls[-1].content)["reasoning"]["effort"],wire)

    def test_matching_environment(self):
        self.assertEqual(self.audio(),"accepted")
        request=self.calls[0]
        self.assertEqual(str(request.url),"https://pool.invalid/team/v1/responses")
        self.assertEqual(request.headers["authorization"],"Bearer dummy-secret")
        self.assertEqual(request.headers["session-id"],"1"*36)
        self.assertEqual(request.headers["thread-id"],"1"*36)
        self.assertEqual(json.loads(request.content)["prompt_cache_key"],"1"*36)
        self.assertEqual(json.loads(request.content)["reasoning"]["effort"],"disabled")

    def test_desktop_alpha_persistent_matches_native_audio_effort(self):
        self.context["version"]="0.180.0-alpha.5"
        self.assertEqual(self.audio(),"accepted")
        self.assertEqual(json.loads(self.calls[0].content).get("reasoning"),{"effort":"disabled"})

    def test_child_uses_parent_session_and_distinct_thread(self):
        self.context["thread"]="2"*36
        self.assertEqual(self.audio(),"accepted")
        self.assertEqual(self.calls[0].headers["session-id"],"1"*36)
        self.assertEqual(self.calls[0].headers["thread-id"],"2"*36)
        self.assertEqual(json.loads(self.calls[0].content)["prompt_cache_key"],"1"*36)
        self.context["thread"]="wrong"
        self.assertEqual(self.audio(),"no_thread")
        self.assertEqual(len(self.calls),1)

    def test_unknown_release_avoids_guessing_wire_effort(self):
        for version in (None,"other","0.180.0","0.180.0-alpha.50"):
            with self.subTest(version=version):
                self.context["version"]=version
                self.assertEqual(self.audio(),"accepted")
                self.assertNotIn("reasoning",json.loads(self.calls[-1].content))

    def test_non_persistent_effort_unchanged(self):
        self.context.update(version="0.180.0-alpha.5",effort="xhigh")
        self.assertEqual(self.audio(),"accepted")
        self.assertEqual(json.loads(self.calls[0].content)["reasoning"],{"effort":"xhigh"})

    def test_file_api_key(self):
        self.configure('requires_openai_auth=true')
        (self.home/"auth.json").write_text(json.dumps({"OPENAI_API_KEY":"synthetic-file","auth_mode":"apikey"}))
        self.assertEqual(self.audio(),"accepted")
        self.assertEqual(self.calls[0].headers["authorization"],"Bearer synthetic-file")

    def test_exclude_chatgpt(self):
        self.configure('requires_openai_auth=true')
        (self.home/"auth.json").write_text(json.dumps({"auth_mode":"chatgpt","tokens":{"access_token":"never-read"}}))
        self.assertEqual(self.audio(),"not_api_key")
        self.assertFalse(self.calls)

    def test_inline(self):
        self.configure('experimental_bearer_token="dummy-inline"')
        self.assertEqual(self.audio(),"accepted")
        self.assertEqual(self.calls[0].headers["authorization"],"Bearer dummy-inline")

    def test_endpoint_change(self):
        self.cfg.write_text(self.cfg.read_text().replace("pool.invalid","different.invalid"))
        self.assertEqual(self.audio(),"provider_changed")
        self.assertFalse(self.calls)

    def test_home_change(self):
        self.env2=self.root/"other"
        self.env2.mkdir()
        (self.env2/"config.toml").write_bytes(self.cfg.read_bytes())
        os.environ["CODEX_HOME"]=str(self.env2)
        self.assertEqual(self.audio(),"provider_changed")
        self.assertFalse(self.calls)

    def test_wrong_provider(self):
        self.context["provider"]="other"
        self.assertEqual(self.audio(),"provider_changed")
        self.assertFalse(self.calls)

    def test_missing_env(self):
        os.environ.pop("SYNTHETIC_KEY")
        self.assertEqual(self.audio(),"no_api_key")
        self.assertFalse(self.calls)

    def test_project_override(self):
        (self.work/".codex").mkdir()
        (self.work/".codex/config.toml").write_text('model_provider="foreign"')
        self.assertEqual(self.audio(),"project_override")
        self.assertFalse(self.calls)

    def test_unsafe_provider(self):
        for url in ("http://pool.invalid/v1","https://api.openai.com/v1","https://pool.invalid/v1?token=no"):
            self.configure(url=url)
            self.assertFalse(self.context["pin"])
            self.assertEqual(self.audio(),"unverified_provider")
        self.assertFalse(self.calls)

    def test_other_hooks_preserved(self):
        item={"hooks":[{"type":"command","command":"echo separate"}]}
        original={"hooks":{"PreToolUse":[item]}}
        definitions={k:[{"hooks":[{"type":"command","command":"echo test"}]}] for k in setup.dg.EVENTS}
        data,slots=setup.merge(self.home,self.root,json.dumps(original).encode(),definitions)
        self.assertEqual(json.loads(data)["hooks"]["PreToolUse"],[item]+definitions["PreToolUse"])
        self.assertEqual(slots["PreToolUse"],1)

    def test_no_audio_on_63(self):
        with patch.object(fp_worker,"score",return_value=("gpt-6.3-astra",.9)):
            self.assertEqual(fp_worker.evaluate([],self.audio)["audio"],"not_triggered")
            self.assertFalse(self.calls)


if __name__=="__main__":unittest.main()
