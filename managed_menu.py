"""Windows menu for the locally installed, pinned CLI."""
import subprocess
import sys
from pathlib import Path
import managed


def ask_path(label):
    return input(label + " > ").strip().strip('"')


def main():
    print("""Codex Route Guard  ·  本机增强版 1.2
gpt-6.3-astra  /  high  /  独立 CLI 0.179.0
只管理从这里发出的任务。无法证明后台模型身份。

1   核对登录、模型目录和线程配置，不发模型回合
2   仅做在线预检
3   预检后执行只读任务
4   预检后允许工作区写入，建议使用专用工作副本
5   运行全部离线测试
0   退出

在线预检和任务会消耗额度，已开额外付费的账号可能产生费用。
默认每段最多尝试 3 次。遇到策略改模立即停止。按 Ctrl+C 可取消。""")
    choice = input("选择 > ").strip()
    if choice == "1":
        return managed.main(["check"])
    if choice == "5":
        return subprocess.run([sys.executable, "-X","utf8","-B","-m","unittest","-v",
                               "test_guard","test_managed","test_desktop"],cwd=Path(__file__).resolve().parent).returncode
    if choice not in ("2","3","4"):
        return 0
    args = ["probe" if choice == "2" else "run"]
    check = input("回车自动选择，A 强制音频和答题，T 仅答题 > ").strip().upper()
    if check not in ("","A","T"):
        return 16
    args += ["--check", {"":"auto","A":"audio","T":"text"}[check]]
    if choice != "2":
        cwd = ask_path("项目文件夹绝对路径")
        if not Path(cwd).is_absolute() or not Path(cwd).is_dir():
            print("没有找到项目文件夹。")
            return 15
        args += ["--cwd", cwd]
        while True:
            path = ask_path("UTF-8 任务说明文件绝对路径" if "--task" not in args else
                            "下一段任务文件绝对路径，回车结束添加")
            if not path and "--task" in args:
                break
            if not Path(path).is_absolute() or not Path(path).is_file():
                print("没有找到任务文件。")
                return 15
            args += ["--task", path]
        print(f"项目 {cwd}，共 {args.count('--task')} 段。仅在可信目录运行，项目指令可能随预检进入上下文。")
    if choice == "4":
        args += ["--write"]
        word = "WRITE"
        print("正式回合可以改文件。中断后不会自动撤销改动或重发写任务。")
    else:
        word = "Y"
    if input(f"输入 {word} 确认在线运行 > ").strip().upper() != word:
        return 16
    return managed.main(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (EOFError, KeyboardInterrupt):
        sys.exit(16)
