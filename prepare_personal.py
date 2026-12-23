"""Prepare a 1.8 overlay from a reviewed personal 1.7 installation.
No credentials, trust changes or inference. Never imported by the company installer.
"""
import argparse
import hashlib
import shutil
from pathlib import Path

HERE=Path(__file__).resolve().parent
INSTALLER="54beeb38976066cc71293ec759e80002c36cb4a21ecc3666a5f2ca4f71211a13"
ENGINE="03674b03c692e2f66b4c7075f912d5dce6d9a33d396526c4b96bb14482957463"


def digest(folder):
    h=hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            h.update(path.relative_to(folder).as_posix().encode()+b'\0'+hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def build(source,out):
    raw=(source/"hook_setup.py").read_bytes()
    if hashlib.sha256(raw).hexdigest()!=INSTALLER or digest(source/"v16/engine")!=ENGINE:
        raise ValueError("Expected personal 1.7.0 sources")
    installer=raw.decode("utf8")
    edits=[
        ('"1.3.2","1.6.0","1.7.0"', '"1.3.2","1.6.0","1.7.0","1.8.0"'),
        ('if record.get("version")!="1.7.0":','if record.get("version") not in ("1.7.0","1.8.0"):'),
        ('"version":"1.7.0"', '"version":"1.8.0"'),
        ('version="1.7.0"', 'version="1.8.0"'),
        ('{"PreToolUse":105,','{"UserPromptSubmit":185,"PreToolUse":240,'),
        ('            if (old.name!=', '            prior["PreToolUse"][0]["hooks"][0]["timeout"]=105\n            prior["UserPromptSubmit"][0]["hooks"][0]["timeout"]=6\n            if (old.name!='),
        ('before-170-', 'before-180-'),
    ]
    for old,new in edits:
        if installer.count(old)!=1:
            raise ValueError("Unexpected installer structure")
        installer=installer.replace(old,new)
    out.mkdir(parents=True,exist_ok=False)
    def write(name,text):
        (out/name).write_text(text,encoding="utf8",newline="\n")
    write("hook_setup.py",installer)
    engine=out/"v16/engine"
    shutil.copytree(source/"v16/engine",engine,ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
    shutil.copyfile(HERE/"personal_worker.py",engine/"fp_worker.py")
    guard=(HERE/"v13/desktop_guard.py").read_text(encoding="utf8")
    line,=[x for x in guard.splitlines() if x.startswith("ENGINE_DIGEST = ")]
    write("v16/desktop_guard.py",guard.replace(line,f'ENGINE_DIGEST = "{digest(engine)}"'))
    for name in ("verify_turn.py","test_network.py","test_hybrid.py","test_desktop.py","test_audio.py",
                 "test_verify_turn.py","desktop_fixture.py"):
        write(name,(HERE/name).read_text(encoding="utf8").replace("from v13","from v16"))
    tests=(HERE/"test_compaction.py").read_text(encoding="utf8").split("class Migration(")[0]
    tail=(source/"test_compaction.py").read_text(encoding="utf8").split("class Migration(")[1]
    tail=tail.replace('record("1.7.0",slots,new)','record("1.8.0",slots,new)')
    write("test_compaction.py",tests.replace("from v13","from v16")+"class Migration("+tail)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Prepare the changed files for a personal 1.7 installation.")
    parser.add_argument("personal_source",type=Path)
    parser.add_argument("new_directory",type=Path)
    args=parser.parse_args()
    build(args.personal_source,args.new_directory)
