"""Build a personal 1.7 upgrade from the reviewed personal 1.6 source.

No install, login, inference, trust edits or access to the user's Codex profile.
The company installer never imports or runs this utility.
"""
import argparse
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
INSTALLER_160 = "a46fc6c783393e8a82c3852adf598996f69ca3180bc2f828e265e2a446367ad4"
ENGINE = "03674b03c692e2f66b4c7075f912d5dce6d9a33d396526c4b96bb14482957463"


def build(source, out):
    original = (source/"hook_setup.py").read_bytes()
    if hashlib.sha256(original).hexdigest() != INSTALLER_160:
        raise ValueError("Expected the original personal 1.6.0 installer")
    installer = original.decode("utf-8")
    replacements = [
        ('"1.3.2","1.6.0"', '"1.3.2","1.6.0","1.7.0"'),
        ('if record.get("version")!="1.6.0":', 'if record.get("version")!="1.7.0":\n            expected.discard("SubagentStop")\n        if record.get("version")=="1.3.2":'),
        ('if k not in ("PostCompact","Stop")','if k not in ("PostCompact","Stop","SubagentStop")'),
        ('"version":"1.6.0"', '"version":"1.7.0"'),
        ('version="1.6.0"', 'version="1.7.0"'),
        ('105 if name=="PreToolUse" else 6','{"PreToolUse":105,"Stop":60,"SubagentStop":60}.get(name,6)'),
        ('before-160-', 'before-170-'),
        ('upstream=UPSTREAM', 'personal_base=UPSTREAM,core_sha=digest(SOURCE.read_bytes())'),
    ]
    for old,new in replacements:
        if installer.count(old)!=1:
            raise ValueError("Unexpected installer structure")
        installer=installer.replace(old,new)
    guard=(HERE/"v13/desktop_guard.py").read_text(encoding="utf8")
    line, = [x for x in guard.splitlines() if x.startswith("ENGINE_DIGEST = ")]
    guard=guard.replace(line,f'ENGINE_DIGEST = "{ENGINE}"')
    out.mkdir(parents=True,exist_ok=False)
    (out/"v16").mkdir()
    (out/"v16/desktop_guard.py").write_text(guard,encoding="utf8",newline="\n")
    (out/"hook_setup.py").write_text(installer,encoding="utf8",newline="\n")
    for name in ("verify_turn.py","test_network.py","test_hybrid.py","desktop_fixture.py"):
        code=(HERE/name).read_text(encoding="utf8").replace("from v13","from v16")
        (out/name).write_text(code,encoding="utf8",newline="\n")
    # Keep the personal installer migration tests specific to that profile.
    tests=(HERE/"test_compaction.py").read_text(encoding="utf8").split("class Migration(")[0]
    tail=(source/"test_compaction.py").read_text(encoding="utf8").split("class Migration(")[1]
    tail=tail.replace("len(slots),6","len(slots),7").replace('record("1.6.0",','record("1.7.0",')
    (out/"test_compaction.py").write_text(tests.replace("from v13","from v16")+"class Migration("+tail,
                                            encoding="utf8",newline="\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Prepare only the changed files for an existing personal 1.6 installation.")
    parser.add_argument("personal_source",type=Path)
    parser.add_argument("new_directory",type=Path)
    args=parser.parse_args()
    build(args.personal_source,args.new_directory)
