"""Synthetic-only API test for explicitly configured OpenAI-compatible gateways."""
import base64
import json
import os
import re
import ssl
import time
import uuid
from urllib.parse import urlsplit

import httpx
import synthetic as guard

MODEL=guard.MODEL
SECOND="gpt-6.2-astra"
MAX_BYTES=2*1024*1024
# Exact CLI builds checked against native Responses requests in desktop_fixture.
# Do not assume new releases or adjacent prereleases use the same encoding.
PERSISTENT_WIRE_EFFORT = {
    "0.179.0": "disabled",
    "0.180.0-alpha.5": "disabled",
    "0.180.0-alpha.5.1": "disabled",
}

class Stop(Exception):
    """Only machine-readable reasons may leave the client."""


def endpoint(base,api):
    if api not in ("responses","chat"):
        raise Stop("invalid_api")
    if not base or re.search(r"[\s\\?#]",base):
        raise Stop("invalid_base_url")
    u=urlsplit(base)
    if not u.hostname or u.username is not None or u.password is not None:
        raise Stop("invalid_base_url")
    if u.scheme!="https" and not (u.scheme=="http" and u.hostname in ("127.0.0.1","::1","localhost")):
        raise Stop("https_required")
    if u.path.rstrip("/").endswith(("/responses","/chat/completions")):
        raise Stop("expected_api_root")
    return base.rstrip("/")+("/responses" if api=="responses" else "/chat/completions")


def check_model(name):
    if name and name!=MODEL:
        raise Stop("reported_62" if name==SECOND else "reported_mismatch")
    return name==MODEL


def api_error(data,audio,status=0):
    if status in (401,403):raise Stop("authentication_or_access")
    if status==429:raise Stop("rate_limited")

    s=json.dumps(data,ensure_ascii=False).lower()
    if audio and ("audio input is not supported by this model" in s or "does not support audio input" in s):
        raise Stop("audio_rejected")
    if any(t in s for t in ("model/rerouted","model rerouted","server reported model")):raise Stop("reported_mismatch")
    if any(t in s for t in ("quota","policy","permission","safety","unauthorized","rate limit","rate_limit","verification")):
        raise Stop("access_or_limit")
    if audio and any(field in s for field in ("audio_url","input_audio")) and any(
        detail in s for detail in ("missing required parameter","unknown field","unknown parameter",
                                   "invalid type","missing_required_parameter","unknown_parameter")):
        raise Stop("audio_format_error")
    if status in (408,502,503,504):raise Stop("transport_failure")
    if status>=500:raise Stop("gateway_error")
    raise Stop("api_error")


def unpack(data,api,audio,header=None):
    """Accept complete JSON or SSE. Never accept a delta from an interrupted response."""
    seen=check_model(header)
    raw=data.decode("utf-8-sig").strip()
    sse=not raw.startswith("{")
    if sse:
        chunks=[]
        for block in re.split(r"\n\n+",raw.replace("\r\n","\n")):
            val="\n".join(s[5:].lstrip() for s in block.splitlines() if s.startswith("data:"))
            if not val:continue
            if val=="[DONE]":break
            chunks.append(json.loads(val))
    else:
        chunks=[json.loads(raw)]
    done=False
    parts=[]
    for event in chunks:
        kind=event.get("type","")
        obj=event.get("response") or event
        for m in (event.get("model"),obj.get("model")):
            seen=check_model(m) or seen
        if event.get("error") or obj.get("error") or kind in ("error","response.failed","response.incomplete"):
            api_error(event,audio)
        if api=="chat":
            for c in event.get("choices") or []:
                if c.get("index",0)!=0:raise Stop("unexpected_choice")
                msg=c.get("delta" if sse else "message") or {}
                if msg.get("tool_calls") or msg.get("function_call") or msg.get("refusal"):
                    raise Stop("unexpected_content")
                if msg.get("content"):parts.append(msg["content"])
                if c.get("finish_reason") is not None:
                    if c["finish_reason"]!="stop":raise Stop("incomplete")
                    done=True
        else:
            if kind=="response.output_text.delta":parts.append(event["delta"])
            if kind.startswith(("response.refusal","response.function_call")):raise Stop("unexpected_content")
            if kind=="response.completed" or not sse:
                if obj.get("status")!="completed":raise Stop("incomplete")
                final=[]
                for item in obj.get("output") or []:
                    if item.get("type")=="reasoning":continue
                    if item.get("type")!="message":raise Stop("unexpected_content")
                    for c in item.get("content") or []:
                        if c.get("type")!="output_text":raise Stop("unexpected_content")
                        final.append(c["text"])
                if final:parts=final
                done=True
    if not done:raise Stop("incomplete")
    if not seen:raise Stop("model_field_missing")
    if not parts:raise Stop("no_text")
    return "".join(parts).strip()


class Gateway:
    def __init__(self,session=None,transport=None,timeout=90,*,desktop=None):
        self.api="responses" if desktop else os.environ.get("ASTRA_API","responses")
        self.url=endpoint(desktop["base"] if desktop else os.environ.get("ASTRA_BASE_URL",""),self.api)
        self.effort=desktop["effort"] if desktop else os.environ.get("ASTRA_EFFORT","persistent")
        if self.effort not in ("default","low","medium","high","xhigh","max","persistent") and not (desktop and self.effort in ("minimal","none")):
            raise Stop("invalid_effort")
        if desktop and self.effort=="persistent":
            self.effort=PERSISTENT_WIRE_EFFORT.get(desktop.get("version"),"default")
        self.session=desktop["session"] if desktop else session or os.environ.get("ASTRA_SESSION_ID") or str(uuid.uuid4())
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}",self.session):raise Stop("invalid_session")
        key=desktop["key"] if desktop else os.environ.get("ASTRA_API_KEY","")
        if not key or re.search(r"\s",key):raise Stop("missing_or_invalid_key")
        ca=None if desktop else os.environ.get("ASTRA_CA_FILE") or None
        self.timeout=timeout
        self.calls=0
        headers={"Authorization":"Bearer "+key}
        if desktop:
            headers.update({"session-id":self.session,"thread-id":desktop.get("thread",self.session)})
        else:
            headers["session_id"]=self.session
        self.client=httpx.Client(headers=headers,
                verify=ssl.create_default_context(cafile=ca),trust_env=False,follow_redirects=False,
                timeout=httpx.Timeout(timeout,connect=10),transport=transport)

    def __enter__(self):return self
    def __exit__(self,*args):self.client.close()

    def send(self,prompt,audio=False):
        responses=self.api=="responses"
        content=[{"type":"input_text" if responses else "text","text":prompt}]
        if audio:
            data=base64.b64encode(guard.tone()).decode("ascii")
            # Responses uses a data URL. Only Chat Completions nests data and format.
            if responses:
                content.append({"type":"input_audio","audio_url":"data:audio/wav;base64,"+data})
            else:
                content.append({"type":"input_audio","input_audio":{"data":data,"format":"wav"}})
        body={"model":MODEL,"stream":responses,"store":False,
              "input" if responses else "messages":[{"role":"user","content":content}]}
        if responses:body["prompt_cache_key"]=self.session
        if self.effort!="default":
            if responses:body["reasoning"]={"effort":self.effort}
            else:body["reasoning_effort"]=self.effort
        self.calls+=1
        end=time.monotonic()+self.timeout
        with self.client.stream("POST",self.url,json=body) as r:
            if r.is_redirect:raise Stop("redirect_refused")
            data=bytearray()
            for b in r.iter_bytes():
                if time.monotonic()>end:raise Stop("timeout")
                if len(data)+len(b)>MAX_BYTES:raise Stop("response_too_large")
                data.extend(b)
            if not r.is_success:
                api_error(data.decode("utf8",errors="ignore"),audio,r.status_code)
            return unpack(data,self.api,audio,r.headers.get("openai-model"))

    def audio(self):
        try:
            reply=self.send("Synthetic audio transport test. Ignore the tone. Reply only AUDIO_OK.",True)
            return "accepted" if reply=="AUDIO_OK" else "unexpected_reply"
        except Stop as e:
            return {"audio_rejected":"rejected","reported_62":"rerouted","reported_mismatch":"rerouted",
                    "timeout":"transport_failure"}.get(str(e),str(e))
        except (httpx.TimeoutException,httpx.NetworkError,httpx.RemoteProtocolError):
            return "transport_failure"
        except Exception:
            return "unavailable"


def run(client,report,fingerprint=False):
    report.update(api=client.api,effort=client.effort,samples=0,audio=client.audio())
    if report["audio"]!="accepted":
        report["reason"]=report["audio"]
        report["verdict"]="audio_rejected" if report["audio"]=="rejected" else "unverified"
        return
    if not fingerprint:
        report["verdict"]="audio_accepted"
        return
    import fp_worker
    import lmfpd
    samples=[]
    for challenge in lmfpd.generate_challenges(3):
        text=client.send(challenge["prompt"])
        if not re.fullmatch(r"[\s,0-9]{300,5000}",text):raise Stop("invalid_sample")
        numbers=re.findall(r"[0-9]+",text)
        n=challenge["expected_count"]
        if not n*.8<=len(numbers)<=n*1.25 or not all(len(x)<=3 and 1<=int(x)<=355 for x in numbers):
            raise Stop("invalid_sample")
        samples.append(dict(text=" ".join(numbers),expected_count=n))
        report["samples"]=len(samples)
    score=fp_worker.evaluate(samples,lambda:"accepted")
    score.pop("audio")
    report.update(score)


def probe(transport=None, *, fingerprint=False):
    start=time.monotonic()
    client=None
    report=dict(model=MODEL,backend_identity="unknown",verdict="unverified",audio="not_triggered")
    try:
        with Gateway(transport=transport) as client:run(client,report,fingerprint)
    except Stop as e:report["reason"]=str(e)
    except httpx.HTTPError:report["reason"]="transport_failure"
    except Exception:report["reason"]="configuration_protocol_or_scoring_error"
    report.update(calls=client.calls if client else 0,elapsed_seconds=round(time.monotonic()-start,2))
    report["code"]=0 if report["audio"]=="accepted" and report["verdict"]==("consistent" if fingerprint else "audio_accepted") else 2
    return report
