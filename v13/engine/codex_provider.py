"""Resolve only the desktop user's reviewed Responses provider, never a project's secrets."""
import hashlib
import json
import os
from pathlib import Path
import re
import tomllib
from urllib.parse import urlsplit

class Unavailable(Exception):
    pass


def read_user_file(home,name):
    path=home/name
    if path.is_symlink() or path.resolve(strict=True).parent!=home or path.stat().st_size>4*1024*1024:
        raise Unavailable("untrusted_config")
    return path.read_text(encoding="utf-8-sig")


def route(home):
    """Never return secrets. Pin the endpoint and credential selector, not the key."""
    cfg=tomllib.loads(read_user_file(home,"config.toml"))
    profile=cfg.get("profile")
    if profile:
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+",profile):raise Unavailable("unsupported_profile")
        if (home/(profile+".config.toml")).exists():raise Unavailable("external_profile")
    prof=cfg.get("profiles",{}).get(profile,{}) if profile else {}
    name=prof.get("model_provider",cfg.get("model_provider","openai"))
    entry=cfg.get("model_providers",{}).get(name,{})
    if "model_providers" in prof or entry.get("wire_api","responses")!="responses":
        raise Unavailable("unsupported_provider")
    if name=="openai" and not entry:
        entry={"base_url":prof.get("openai_base_url",cfg.get("openai_base_url")),
               "requires_openai_auth":True}
    url=(entry.get("base_url") or "").rstrip("/")
    u=urlsplit(url)
    if not u.hostname or u.username is not None or u.password is not None or re.search(r"[\s\\?#]",url):
        raise Unavailable("no_gateway")
    if u.scheme!="https" and not (u.scheme=="http" and u.hostname in ("127.0.0.1","localhost","::1")):
        raise Unavailable("tls_required")
    if any(u.hostname==h or u.hostname.endswith("."+h) for h in ("openai.com","chatgpt.com")):
        raise Unavailable("no_gateway")
    if any(entry.get(k) for k in ("auth","gateway_oauth","query_params","env_http_headers","http_headers","aws")):
        raise Unavailable("unsupported_provider")
    env_key=entry.get("env_key")
    if env_key and (not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",env_key) or entry.get("experimental_bearer_token")):
        raise Unavailable("ambiguous_key")
    if env_key: method="env:"+env_key
    elif entry.get("experimental_bearer_token"): method="inline"
    elif entry.get("requires_openai_auth"): method="api_file"
    else:raise Unavailable("no_key_source")
    signature=[str(home),name,url,method,profile,bool(entry.get("requires_openai_auth"))]
    pin=hashlib.sha256(json.dumps(signature,ensure_ascii=True).encode()).hexdigest()
    return pin,name,url,method,entry


def binding(home):
    try:
        pin,_,_,method,_=route(home.resolve())
        return pin,method.split(":")[0]
    except Unavailable as exc:return "",str(exc)
    except Exception:return "","unavailable"


def check_overrides(cwd,home):
    # Never select a URL or a credential from workspace configuration.
    path=Path(cwd).resolve(strict=True)
    for directory in [path,*path.parents]:
        layer=directory/".codex"/"config.toml"
        if not layer.exists() or layer.resolve()==home/"config.toml":continue
        if layer.is_symlink() or layer.stat().st_size>1024*1024:raise Unavailable("project_override")
        config=tomllib.loads(layer.read_text(encoding="utf-8-sig"))
        if set(config).intersection({"profile","profiles","model_provider","model_providers","openai_base_url"}):
            raise Unavailable("project_override")
        if (directory/".git").exists():break


def resolve(context):
    if not context.get("pin") or not context.get("provider"):
        raise Unavailable("unverified_provider")
    sid=context.get("session")
    if not isinstance(sid,str) or not re.fullmatch(r"[0-9a-fA-F-]{32,36}",sid):
        raise Unavailable("no_session")
    thread=context.get("thread",sid)
    if not isinstance(thread,str) or not re.fullmatch(r"[0-9a-fA-F-]{32,36}",thread):
        raise Unavailable("no_thread")
    home=Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").resolve(strict=True)
    pin,name,url,method,entry=route(home)
    if pin!=context["pin"] or name!=context["provider"]:
        raise Unavailable("provider_changed")
    check_overrides(context["cwd"],home)
    if method.startswith("env:"):
        key=os.environ.get(method[4:])
    elif method=="inline":
        key=entry["experimental_bearer_token"]
    else:
        # Only an explicitly API-key based account. No OAuth token, keyring or shell fallback.
        auth=json.loads(read_user_file(home,"auth.json"))
        if auth.get("tokens") or auth.get("auth_mode") not in (None,"apikey","api_key"):
            raise Unavailable("not_api_key")
        key=auth.get("OPENAI_API_KEY")
    if not isinstance(key,str) or not key.strip() or re.search(r"\s",key):
        raise Unavailable("no_api_key")
    return {"base":url,"key":key,"session":sid,"thread":thread,"version":context.get("version"),"effort":context.get("effort") or "default"}


def audio(context,transport=None):
    try:
        from gateway import Gateway
        params=resolve(context)
        with Gateway(desktop=params,transport=transport,timeout=45) as api:
            return api.audio()
    except Unavailable as exc:return str(exc)
    except Exception:return "unavailable"
