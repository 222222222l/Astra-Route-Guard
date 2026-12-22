"""Install only our four reviewed user hook definitions using the Codex hooks/list inventory."""
import hashlib, json, os, shutil, subprocess, sys, tempfile, time, tomllib
from pathlib import Path
import guard, managed
from v13 import desktop_guard as dg

HERE=Path(__file__).resolve().parent
SOURCE=HERE/"v13/desktop_guard.py"
APP=guard.BASE/"desktop"
USER=Path(os.getenv("CODEX_HOME") or Path.home()/".codex").resolve()


def definitions(script):
    # Windows cmd, absolute paths. Python is isolated from cwd and user packages.
    exe=Path(sys.executable).resolve().as_posix()
    path=script.resolve().as_posix()
    if any(x in exe+path for x in ' "%!&|<>^'):
        raise ValueError("Unexpected install path")
    digest=hashlib.sha256(script.read_bytes()).hexdigest()
    code=f"import hashlib,sys;p=sys.argv[1];b=open(p,'rb').read();hashlib.sha256(b).hexdigest()=='{digest}' or sys.exit(2);exec(compile(b,p,'exec'),dict(__name__='__main__',__file__=p))"
    cmd=f'{exe} -I -S -B -X utf8 -c "{code}" {path}'
    return {name:[{"hooks":[dict(type="command",command=cmd,timeout=105 if name=="PreToolUse" else 6,
             statusMessage="Route Guard · "+name)]}] for name in dg.EVENTS}


class Client:
    def __init__(self,cli,cwd,home):
        self.cwd=cwd
        old=os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"]=str(home)
        try:
            self.ch=guard.Channel([str(cli),"--enable","respect_system_proxy"],cwd)
        finally:
            if old is None: os.environ.pop("CODEX_HOME",None)
            else: os.environ["CODEX_HOME"]=old
        self.rpc("initialize",{"clientInfo":{"name":"route_guard_setup","version":"1.4.0"}})
        self.ch.send("initialized",{},False)

    def rpc(self,method,p):
        i=self.ch.send(method,p)
        end=time.monotonic()+30
        while True:
            m=self.ch.recv(end)
            if m.get("method"):
                if "id" in m: raise RuntimeError("Unexpected interaction")
                continue
            if m.get("id")!=i: raise RuntimeError("RPC id")
            if "error" in m: raise RuntimeError((method,m["error"].get("code"),m["error"].get("message","")[:140]))
            return m["result"]

    def close(self):
        self.ch.close()


def inventory(client,home,defs):
    data=client.rpc("hooks/list",{"cwds":[str(client.cwd)]})["data"][0]
    if data["errors"]: raise RuntimeError(data["errors"])
    ours=[]
    for h in data["hooks"]:
        if h["source"]!="user" or Path(h["sourcePath"]).resolve()!=home.resolve()/"hooks.json":
            continue
        event=h["eventName"][0].upper()+h["eventName"][1:]
        if event in defs and h.get("command")==defs[event][0]["hooks"][0]["command"]:
            if h["handlerType"]!="command" or h.get("async") or h["timeoutSec"]!=defs[event][0]["hooks"][0]["timeout"] or h.get("matcher") or not h["enabled"]:
                raise RuntimeError("Unexpected hook fields")
            ours.append(h)
    if len(ours)!=4 or len(set(x["eventName"] for x in ours))!=4:
        raise RuntimeError(("Missing hook registrations",len(ours),data["warnings"][:2]))
    return ours


def review(client,home,defs):
    if json.loads((home/"hooks.json").read_text(encoding="utf-8"))!={"hooks":defs}:
        raise ValueError("Unexpected definitions")
    hooks=inventory(client,home,defs)
    changes={h["key"]:{"trusted_hash":h["currentHash"]} for h in hooks if h["trustStatus"]!="trusted"}
    if changes:
        client.rpc("config/batchWrite",{"edits":[{"keyPath":"hooks.state","value":changes,"mergeStrategy":"upsert"}],
                                        "reloadUserConfig":True})
    return hooks


def install(home,app,cli,cwd):
    home.mkdir(parents=True,exist_ok=True)
    app.mkdir(parents=True,exist_ok=True)
    path=home/"hooks.json"
    config=home/"config.toml"
    if path.exists(): raise FileExistsError("Preserve existing hooks.json")
    old=config.read_bytes() if config.exists() else b""
    before=tomllib.loads(old.decode("utf-8-sig"))
    if "hooks" in before: raise ValueError("Preserve existing inline hooks")
    previous=app/"config.before-hooks.toml"
    if home==USER:
        # Store config backups under CODEX_HOME only.
        previous=home/("config.toml.before-route-guard-"+time.strftime("%Y%m%d-%H%M%S")+".bak")
    with previous.open("xb") as f: f.write(old)
    script=app/"desktop_guard.py"
    with script.open("xb") as f: f.write(SOURCE.read_bytes())
    shutil.copytree(SOURCE.parent/"engine",app/"engine",ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    defs=definitions(script)
    with path.open("x",encoding="utf-8") as f: json.dump({"hooks":defs},f,indent=2,ensure_ascii=False)
    client=Client(cli,cwd,home)
    try:
        ours=review(client,home,defs)
    finally:
        client.close()
    after=tomllib.loads(config.read_text(encoding="utf-8-sig"))
    update=after.pop("hooks")
    if before!=after or set(update["state"])!={h["key"] for h in ours}:
        raise RuntimeError("Verify config changes")
    receipt=dict(backup=str(previous),hooks_sha=hashlib.sha256(path.read_bytes()).hexdigest(),
                 after_sha=hashlib.sha256(config.read_bytes()).hexdigest())
    (app/"install.json").write_text(json.dumps(receipt),encoding="utf-8")
    return check(home,app,cli,cwd)


def installed_script(app):
    meta=app/"install.json"
    name=json.loads(meta.read_bytes()).get("script") if meta.exists() else None
    if name not in (None,"desktop_guard.py","desktop_guard_131.py"):
        raise ValueError("Unknown script")
    return app/(name or "desktop_guard.py")

def check(home,app,cli,cwd):
    client=Client(cli,cwd,home)
    try:
        hooks=inventory(client,home,definitions(installed_script(app)))
        print("HOOKS",[(h["eventName"],h["trustStatus"]) for h in hooks])
        if not all(h["trustStatus"]=="trusted" for h in hooks): raise RuntimeError("Review required")
    finally:
        client.close()


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="guard-setup-") as folder:
        cwd=Path(folder)
        cli=Path(sys.argv[2] if len(sys.argv)>2 else os.getenv("CODEX_APP_RUNTIME_CLI_PATH") or managed.CLI)
        if not cli.is_file(): raise SystemExit("Supply the absolute path of the installed codex.exe as argument 2.")
        if sys.argv[1]=="fixture":
            install(cwd/"home",cwd/"app",cli,cwd)
        elif sys.argv[1]=="install":
            install(USER,APP,cli,cwd)
        elif sys.argv[1]=="check":
            check(USER,APP,cli,cwd)
        else:
            raise ValueError("fixture, install or check")
