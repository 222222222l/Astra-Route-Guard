"""Interactive Windows entry point. All network operations require a menu choice."""
import os
import shutil
import subprocess
import sys
from pathlib import Path
if sys.version_info < (3,10):
    sys.exit("需要 Python 3.10 或更高版本。")
import guard

def prepare(pin):
    root=guard.BASE / pin
    js=root/"node_modules"/"@openai"/"codex"/"bin"/"codex.js"
    if js.is_file(): return True
    npm=shutil.which("npm.cmd" if os.name=="nt" else "npm")
    if not npm or Path(npm).parent.resolve()==Path.cwd().resolve():
        print("需要可用的 Node.js 和 npm。")
        return False
    if input(f"将从 npm 安装 @openai/codex@{pin} 到 {root}，保留原安装。输入 Y 继续 > ").strip().lower()!="y":
        return False
    root.mkdir(parents=True,exist_ok=True)
    cmd=[npm,"install","--prefix",".","--no-save","--no-audit","--no-fund","@openai/codex@"+pin]
    return subprocess.run(cmd,cwd=root,check=False).returncode==0 and js.is_file()

def use(pin,seed=None,work=None):
    args=["probe" if work is None else "run","--audio"]
    if pin:args.extend(["--pin",pin])
    if seed is not None: args.extend(["--seed",str(seed)])
    if work: args.extend(["--task",work[1],"--cwd",work[0]])
    print("\n",pin or "PATH 中的 Codex", "·",guard.MODEL,"· high · 含合成短音")
    return guard.main(args)

def main():
    print("""Codex Route Guard 1.0   |   主线程预检
1   离线查看最近 12 份本地会话的配置与用量
2   用当前 PATH 中的 CLI 做一次在线小测
3   用独立 0.179.0 做一次在线小测
4   用独立 0.177.4 做一次在线小测
5   两个独立版本做四次配对小测，顺序 ABBA
6   用独立 0.179.0 做小测，成功后在同一线程执行只读任务
7   离线自测程序
8   用独立 0.179.0 做一次纯文本小测，排查音频故障
9   使用独立 0.179.0 执行官方 Codex 登录
0   退出
在线选项消耗 ChatGPT 额度，可能触发已配置的额外付费。程序不接受 API Key 账号。
请只使用可信的本地配置和项目。程序不会接管已打开的桌面会话。""")
    choice=input("选择 > ").strip()
    if choice=="1":return guard.main(["audit"])
    if choice=="7":return subprocess.run([sys.executable,"-X","utf8","-B","-m","unittest","-v","test_guard"]).returncode
    if choice=="2":return use(None)
    if choice in ("8","9"):
        pin=guard.PINS[0]
        if not prepare(pin):return 15
        if choice=="8":return guard.main(["probe","--pin",pin,"--seed","4218"])
        return subprocess.run(guard.launcher(guard.options(["probe","--pin",pin]))+["login"]).returncode
    if choice in ("3","4"):
        pin=guard.PINS[int(choice)-3]
        return use(pin) if prepare(pin) else 15
    if choice=="5":
        if input("最多 4 次新会话请求。输入 Y 确认消耗额度 > ").strip().lower()!="y":return 0
        a,b=guard.PINS
        if not (prepare(a) and prepare(b)):return 15
        rows=[]
        for pin,seed in [(a,4218),(b,4218),(b,7359),(a,7359)]:
            status=use(pin,seed)
            rows.append((pin,seed,status))
            if status not in (0,12,13):break
        print("版本 / 同题编号 / 退出码")
        for row in rows:print(*row)
        if len(rows)!=4:print("本组提前结束，不能用不完整数据选择版本。")
        elif all(x[2]==0 for x in rows):print("两版均通过，保留 0.179.0。")
        elif all(x[2] in (12,13) for x in rows):print("两版均有异常，暂停长任务。")
        else: print("有差异。请在另一时段复测，先核对是哪一项异常。")
        return max(x[2] for x in rows)
    if choice=="6":
        work=[input("项目绝对路径 > ").strip().strip('"'),input("任务说明 txt 绝对路径 > ").strip().strip('"')]
        if not all(Path(x).is_absolute() for x in work):
            print("需要绝对路径。")
            return 15
        if not prepare(guard.PINS[0]):return 15
        if input("通过小测后会将任务发送给 Codex，允许读取此项目。输入 Y 继续 > ").strip().lower()!="y":return 0
        return use(guard.PINS[0],work=work)
    return 0

if __name__=="__main__":
    try:sys.exit(main())
    except (KeyboardInterrupt,EOFError):sys.exit(16)
    except guard.Halt as exc:sys.exit(exc.kind)
    except OSError as exc:sys.exit("本地启动失败 "+type(exc).__name__)
