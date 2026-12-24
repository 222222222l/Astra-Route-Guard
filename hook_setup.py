"""Install only our reviewed user hook definitions using the Codex hooks/list inventory."""
import copy, re, hashlib, json, os, shutil, subprocess, sys, tempfile, time, tomllib
from pathlib import Path
import guard
from v16 import desktop_guard as dg
UPSTREAM="038fac8758ad4ece0398747c4d43cd750f302b69"

VERSION="1.9.0"
HERE=Path(__file__).resolve().parent
SOURCE=HERE/"v16/desktop_guard.py"
APP=guard.BASE/"desktop"
USER=Path(os.getenv("CODEX_HOME") or Path.home()/".codex").resolve()


def definitions(script,exe_path=None,raw=None):
    # Windows cmd, absolute paths. Python is isolated from cwd and user packages.
    exe=Path(exe_path or sys.executable).resolve().as_posix()
    path=script.resolve().as_posix()
    if any(x in exe+path for x in ' "%!&|<>^'):
        raise ValueError("Unexpected install path")
    digest=hashlib.sha256(script.read_bytes() if raw is None else raw).hexdigest()
    code=f"import hashlib,sys;p=sys.argv[1];b=open(p,'rb').read();hashlib.sha256(b).hexdigest()=='{digest}' or sys.exit(2);exec(compile(b,p,'exec'),dict(__name__='__main__',__file__=p))"
    cmd=f'{exe} -I -S -B -X utf8 -c "{code}" {path}'
    return {name:[{"hooks":[dict(type="command",command=cmd,timeout={"UserPromptSubmit":185,"PreToolUse":240,"Stop":60,"SubagentStop":60}.get(name,6),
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
        try:
            self.rpc("initialize",{"clientInfo":{"name":"route_guard_setup","version":VERSION}})
            self.ch.send("initialized",{},False)
        except BaseException:
            self.ch.close()
            raise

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
    if len(ours)!=len(defs) or len(set(x["eventName"] for x in ours))!=len(defs):
        raise RuntimeError(("Missing hook registrations",len(ours),data["warnings"][:2]))
    return ours


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def replace(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(data)
    os.replace(f.name,path)


def installed_script(app):
    meta=app/"install.json"
    name=json.loads(meta.read_bytes()).get("script") if meta.exists() else None
    if name and name!="desktop_guard_132.py" and not re.fullmatch(r"desktop_guard(?:_[a-f0-9]{16})?\.py",name):
        raise ValueError("Unexpected install. Keep personal and company installs separate.")
    return app/(name or "desktop_guard.py")


def merge(home,app,raw,defs):
    """Append only, or replace our own handlers in place. Never trust adjacent entries."""
    doc=json.loads(raw.decode("utf-8-sig")) if raw is not None else {"hooks":{}}
    current=doc.setdefault("hooks",{})
    meta=app/"install.json"
    if (home/"hooks.route-guard.paused.json").exists():
        raise ValueError("Existing installation paused")
    if meta.exists():
        record=json.loads(meta.read_bytes())
        if record.get("version") not in ("1.3.2","1.6.0","1.7.0","1.8.0",VERSION) or raw is None or digest(raw)!=record.get("hooks_sha"):
            raise ValueError("Different installation or modified hooks. Kept intact.")
        old=installed_script(app)
        if record["version"]=="1.3.2":
            # Only the reviewed personal 1.3.2 script and its four dedicated registrations.
            prior={k:v for k,v in definitions(old).items() if k not in ("PostCompact","Stop","SubagentStop")}
            prior["PreToolUse"][0]["hooks"][0]["timeout"]=105
            prior["UserPromptSubmit"][0]["hooks"][0]["timeout"]=6
            if (old.name!="desktop_guard_132.py" or
                digest(old.read_bytes())!="13c0163b2e92855640af5ad28b9efc09bdcc05c15f557acc97076dae85e084c4"
                or record["script_sha"]!=digest(old.read_bytes()) or doc!={"hooks":prior}):
                raise ValueError("Personal hooks have changed")
            slots={name:0 for name in prior}
        else:
            if record.get("source")!="personal":raise ValueError("Different provider installation")
            if record["script_sha"]!=digest(old.read_bytes()):raise ValueError("Changed hook script")
            slots=record["slots"]
        expected=set(defs)
        if record.get("version") not in ("1.7.0","1.8.0",VERSION):
            expected.discard("SubagentStop")
        if record.get("version")=="1.3.2":
            expected-= {"PostCompact","Stop"}
        if set(slots)!=expected:
            raise ValueError("Incomplete hook inventory")
        for name in defs:
            handlers=current.setdefault(name,[])
            if name in slots:
                handlers[slots[name]]=defs[name][0]
            else:
                # A pre-existing non-Guard compact/stop handler is not ours.
                slots[name]=len(handlers)
                handlers.extend(defs[name])
    else:
        if any((app/n).exists() for n in ("desktop_guard.py","engine","turns.sqlite")):
            raise ValueError("Missing prior install record")
        if "CodexRouteGuard/desktop/" in json.dumps(doc).replace("\\","/"):
            raise ValueError("Existing untracked Route Guard")
        slots={}
        for name in defs:
            handlers=current.setdefault(name,[])
            slots[name]=len(handlers)
            handlers.extend(defs[name])
    return json.dumps(doc,ensure_ascii=False,indent=2).encode(),slots



def bundled(raw):
    # Keep isolated Python hooks self-contained under their existing trust hash.
    line=re.compile(rb"^from route_policy import [^\r\n]+",re.M)
    if len(line.findall(raw))!=1:
        raise ValueError("Missing policy import")
    return line.sub(lambda m:(HERE/"route_policy.py").read_bytes(),raw)


def panel_install(app):
    raw=bundled((HERE/"settings.pyw").read_bytes())
    compile(raw,"settings.pyw","exec")
    target=app/("settings_"+digest(raw)[:16]+".pyw")
    if target.is_symlink() or (target.exists() and target.read_bytes()!=raw):
        raise ValueError("Changed settings panel")
    if not target.exists():
        with target.open("xb") as f:f.write(raw)
    return target


def shortcut(app):
    if os.name!="nt":
        return
    record=json.loads((app/"install.json").read_bytes())
    panel=app/record["panel"]
    exe=Path(sys.executable).with_name("pythonw.exe")
    if not exe.is_file() or not panel.is_file():
        raise ValueError("Missing panel runtime")
    # No user-supplied strings are interpolated into PowerShell source.
    script=r"""
    $ErrorActionPreference='Stop'
    $shell=New-Object -ComObject WScript.Shell
    $name=Join-Path ([Environment]::GetFolderPath('Desktop')) 'Route Guard Settings.lnk'
    $link=$shell.CreateShortcut($name)
    if ((Test-Path -LiteralPath $name) -and $link.Description -ne 'Route Guard Settings') { throw 'Name in use' }
    $link.TargetPath=$env:RG_SETTINGS_EXE
    $link.Arguments='-I -B -X utf8 "'+$env:RG_SETTINGS_PANEL+'"'
    $link.WorkingDirectory=Split-Path -LiteralPath $env:RG_SETTINGS_PANEL
    $link.Description='Route Guard Settings'
    $link.IconLocation="$env:SystemRoot\System32\shell32.dll,21"
    $link.Save()
    """
    shell=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run([str(shell),"-NoProfile","-NonInteractive","-Command",script],
        env=dict(os.environ,RG_SETTINGS_EXE=str(exe),RG_SETTINGS_PANEL=str(panel)),
        timeout=15,check=True,creationflags=subprocess.CREATE_NO_WINDOW)
    print("Route Guard Settings",panel)


def install(home,app,cli,cwd):
    home.mkdir(parents=True,exist_ok=True)
    app.mkdir(parents=True,exist_ok=True)
    path,config,meta=home/"hooks.json",home/"config.toml",app/"install.json"
    if any(p.is_symlink() for p in (path,config,meta,app)):raise ValueError("Unexpected symlink")
    read=lambda p:p.read_bytes() if p.exists() else None
    old,old_cfg,old_meta=map(read,(path,config,meta))
    before=tomllib.loads((old_cfg or b"").decode("utf-8-sig"))
    if before.get("features",{}).get("hooks") is False:
        raise ValueError("Codex hooks are disabled in this profile.")
    if set(before.get("hooks",{}))-{"state"}:
        raise ValueError("Inline hooks found. Kept intact.")
    source="personal"
    eng="engine_"+dg.ENGINE_DIGEST[:16]
    src=bundled(SOURCE.read_bytes())
    src=src.replace(b'ENGINE_DIR = "engine"',b'ENGINE_DIR = "'+eng.encode()+b'"')
    script=app/("desktop_guard_"+digest(src)[:16]+".py")
    defs=definitions(script,raw=src)
    new,slots=merge(home,app,old,defs)
    if script.exists():
        if script.is_symlink() or script.read_bytes()!=src:raise ValueError("Changed script")
    else:
        with script.open("xb") as f:f.write(src)
    if not (app/eng).exists():
        shutil.copytree(SOURCE.parent/"engine",app/eng,ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
    if (app/eng).is_symlink():raise ValueError("Engine symlink")
    import runpy
    answers=json.loads((HERE/"fixtures"/"gpt-6.3-astra.json").read_bytes())
    # No credentials and no audio context during installation.
    test=runpy.run_path(str(script))["engine"](answers)
    if test.get("prediction")!=dg.TARGET:
        raise RuntimeError("Offline scorer failed. Check Python dependencies.")
    previous={}
    if home==USER and old_meta:
        stamp=time.strftime("%Y%m%d-%H%M%S")
        saved=app/("backup-"+json.loads(old_meta)["version"]+"-"+stamp)
        saved.mkdir()
        for p in (meta, path, installed_script(app)):shutil.copy2(p,saved/p.name)
        if (app/"turns.sqlite").exists():
            from contextlib import closing
            import sqlite3
            with closing(sqlite3.connect((app/"turns.sqlite").as_uri()+"?mode=ro",uri=True)) as db, \
                 closing(sqlite3.connect(saved/"turns.sqlite")) as snapshot:
                db.backup(snapshot)
        cfg=home/("config.toml.before-190-"+stamp+".bak")
        with cfg.open("xb") as f:f.write(old_cfg or b"")
        previous=dict(previous=str(saved),previous_config=str(cfg))
        print("Backup",saved,cfg)
    panel=panel_install(app)
    expected=copy.deepcopy(before)
    if (old,old_cfg,old_meta)!=tuple(map(read,(path,config,meta))):raise RuntimeError("Concurrent edit")
    replace(path,new)
    try:
        client=Client(cli,cwd,home)
        try:
            hooks=inventory(client,home,defs)
            changes={}
            state=expected.setdefault("hooks",{}).setdefault("state",{})
            for h in hooks:
                state.setdefault(h["key"],{})["trusted_hash"]=h["currentHash"]
                if h["trustStatus"]!="trusted":changes[h["key"]]={"trusted_hash":h["currentHash"]}
            if read(path)!=new or read(config)!=old_cfg or script.read_bytes()!=src:
                raise RuntimeError("Concurrent edit")
            if changes:
                client.rpc("config/batchWrite",{"edits":[{"keyPath":"hooks.state","value":changes,
                           "mergeStrategy":"upsert"}],"reloadUserConfig":True})
        finally:
            client.close()
        if tomllib.loads(config.read_text(encoding="utf-8-sig"))!=expected or read(path)!=new:
            raise RuntimeError("Unexpected config change")
        receipt=dict(version=VERSION,index_home=str(home),panel=panel.name,script=script.name,script_sha=digest(src),slots=slots,
                     hooks_sha=digest(new),source=source,engine_sha=dg.ENGINE_DIGEST,
                     personal_base=UPSTREAM,core_sha=digest(SOURCE.read_bytes()),after_sha=digest(read(config)),**previous)
        replace(meta,json.dumps(receipt).encode())
        check(home,app,cli,cwd)
    except BaseException:
        if read(path)==new:
            if old is None:path.unlink()
            else:replace(path,old)
        if read(meta)!=old_meta:
            if old_meta is None:meta.unlink(missing_ok=True)
            else:replace(meta,old_meta)
        if read(config)!=old_cfg and tomllib.loads((read(config) or b"").decode("utf-8-sig"))==expected:
            if old_cfg is None:config.unlink(missing_ok=True)
            else:replace(config,old_cfg)
        raise


def check(home,app,cli,cwd):
    client=Client(cli,cwd,home)
    try:
        hooks=inventory(client,home,definitions(installed_script(app)))
        print("HOOKS",[(h["eventName"],h["trustStatus"]) for h in hooks])
        if not all(h["trustStatus"]=="trusted" for h in hooks):raise RuntimeError("Review required")
        record=json.loads((app/"install.json").read_bytes())
        script=installed_script(app)
        if (record.get("source")!="personal" or digest(script.read_bytes())!=record["script_sha"]
            or digest((home/"hooks.json").read_bytes())!=record["hooks_sha"]
            or record.get("engine_sha")!=dg.ENGINE_DIGEST):
            raise ValueError("Personal install receipt mismatch")
        print("Personal audio via the pinned local CLI on verified OpenAI sessions")
    finally:
        client.close()


def desktop_cli():
    hint=os.getenv("CODEX_APP_RUNTIME_CLI_PATH")
    if hint and Path(hint).is_absolute() and Path(hint).is_file():return Path(hint)
    if os.name=="nt":
        shell=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        code=("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "(Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1).InstallLocation")
        root=subprocess.check_output([str(shell),"-NoProfile","-NonInteractive","-Command",code],
                                     timeout=30).decode("utf-8-sig").strip()
        if root and Path(root).is_absolute():return Path(root)/"app/resources/codex.exe"
    raise SystemExit("Specify the full path to the Codex Desktop codex.exe as argument 2.")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="guard-setup-") as folder:
        cwd=Path(folder)
        cli=Path(sys.argv[2]) if len(sys.argv)>2 else desktop_cli()
        if not cli.is_absolute() or not cli.is_file():raise SystemExit("Expected the full path to codex.exe.")
        try:
            if sys.argv[1]=="fixture":install(cwd/"home",cwd/"app",cli,cwd)
            elif sys.argv[1]=="install":
                import tkinter
                install(USER,APP,cli,cwd)
                try:shortcut(APP)
                except (ValueError,OSError,subprocess.SubprocessError):
                    print("Shortcut unavailable. Use Settings.cmd instead.")
            elif sys.argv[1]=="check":check(USER,APP,cli,cwd)
            else:raise SystemExit("fixture, install or check")
        except (ValueError,RuntimeError,OSError,KeyError,TypeError) as exc:
            # Codex RPC errors may contain parts of configuration. Do not echo them.
            print("Setup failed:",type(exc).__name__,"Check the provider, existing hooks and interpreter path.",file=sys.stderr)
            sys.exit(2)
