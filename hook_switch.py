"""Pause or resume only an unmodified Route Guard user hook file on Windows."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from hook_setup import APP, USER, definitions, installed_script


def switch(mode,home,app):
    if os.name!="nt":
        raise RuntimeError("Windows only")
    receipt=json.loads((app/"install.json").read_text(encoding="utf-8"))
    active=home/"hooks.json"
    paused=home/"hooks.route-guard.paused.json"
    src,dst=(active,paused) if mode=="pause" else (paused,active)
    if src.is_symlink() or not src.is_file() or dst.exists() or dst.is_symlink():
        raise RuntimeError("文件状态已改变，请在 Codex 设置中检查 Hooks。")
    raw=src.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=receipt["hooks_sha"]:
        raise RuntimeError("钩子定义已经修改，请使用 Codex 设置单独停用。")
    if mode=="resume" and json.loads(raw)!={"hooks":definitions(installed_script(app))}:
        raise RuntimeError("脚本或解释器已更改，请重新审阅。")
    src.rename(dst)
    print("Route Guard 已暂停。" if mode=="pause" else "Route Guard 已恢复。")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["pause","resume"])
    mode=parser.parse_args().mode
    if USER != (Path.home()/".codex").resolve():
        raise SystemExit("当前 CODEX_HOME 与安装位置不一致。")
    switch(mode,USER,APP)
