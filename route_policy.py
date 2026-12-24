"""Shared settings codec. Inlined by the installer into two independent programs."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
from pathlib import Path

EFFORTS = ("persistent", "max", "xhigh", "high", "medium", "low", "minimal", "none")
MODES = ("off", "monitor", "audio", "fingerprint", "both")
SETTINGS = "detection.json"
SCOPE_ID = r"[a-f0-9]{32}"
MAX_SIZE = 1024 * 1024


def defaults():
    return {"schema": 1, "enabled": True, "since": 0, "rules": {}}


def validate(data):
    if (not isinstance(data, dict) or set(data) != set(defaults())
            or type(data["schema"]) is not int or data["schema"] != 1
            or type(data["enabled"]) is not bool or type(data["since"]) is not int
            or not 0 <= data["since"] < 10**13 or not isinstance(data["rules"], dict)):
        raise ValueError("设置版本或格式错误")
    for scope, rows in data["rules"].items():
        if (scope not in ("all", "new") and not re.fullmatch(SCOPE_ID, scope)) or not isinstance(rows, dict):
            raise ValueError("范围格式错误")
        for effort, row in rows.items():
            if (effort not in EFFORTS or not isinstance(row, list) or len(row) != 3
                    or row[0] not in MODES or any(type(x) is not bool for x in row[1:])):
                raise ValueError("检测规则格式错误")
    if bool(data["since"]) != bool(data["rules"].get("new")):
        raise ValueError("新对话生效时间不完整")
    return data


def read_rules(path):
    if path.is_symlink():
        raise ValueError("设置不能使用符号链接")
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_SIZE + 1)
    except FileNotFoundError:
        return defaults(), None
    if len(raw) > MAX_SIZE:
        raise ValueError("设置文件过大")
    return validate(json.loads(raw)), raw


def save_rules(path, data, previous):
    """Compare and replace under a short, auto-released writer transaction."""
    raw = (json.dumps(validate(data), sort_keys=True, indent=2) + "\n").encode()
    if len(raw) > MAX_SIZE:
        raise ValueError("设置文件过大")
    lock = sqlite3.connect(path.with_suffix(".lock.sqlite"), timeout=2)
    tmp = None
    try:
        lock.execute("BEGIN IMMEDIATE")
        if read_rules(path)[1] != previous:
            raise ValueError("另一窗口已保存设置，请重新载入后再编辑。")
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(.04)
    finally:
        lock.close()
        if tmp:
            tmp.unlink(missing_ok=True)
    return raw


def scope_key(sid):
    return hashlib.sha256(("thread:" + sid.lower()).encode()).hexdigest()[:32]


def birth_ms(sid, home):
    # A Codex UUIDv7 carries the thread creation time, even before the index flush.
    if re.fullmatch(r"[\da-f]{8}-[\da-f]{4}-7[\da-f]{3}-[\da-f]{4}-[\da-f]{12}", sid, re.I):
        return int(sid.replace("-", "")[:12], 16)
    try:
        db = sqlite3.connect((home / "state_5.sqlite").as_uri() + "?mode=ro", uri=True, timeout=.15)
        try:
            row = db.execute("SELECT created_at FROM threads WHERE id=?", (sid,)).fetchone()
            return int(row[0]) * 1000 if row else 0
        finally:
            db.close()
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return 0


def resolve_rule(data, scope, born, effort):
    """Return an editable copy and its source. No meeting of unrelated thread IDs."""
    layers = [scope]
    if scope != "all" and data["since"] and born >= data["since"]:
        layers.append("new")
    layers.append("all")
    for layer in layers:
        row = data["rules"].get(layer, {}).get(effort)
        if row:
            return list(row), layer
    return ["audio" if effort == "persistent" else "monitor", True, True], "default"


def set_row(data, scope, effort, row):
    if row is None:
        group = data["rules"].get(scope, {})
        group.pop(effort, None)
        if not group:
            data["rules"].pop(scope, None)
    else:
        data["rules"].setdefault(scope, {})[effort] = list(row)
    if not data["rules"].get("new"):
        data["since"] = 0
