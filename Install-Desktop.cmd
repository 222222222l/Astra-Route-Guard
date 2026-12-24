@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 2
set "RG_ENV=%LOCALAPPDATA%\CodexRouteGuard\personal-venv"
set "RG_PY=%RG_ENV%\Scripts\python.exe"
set "PYTHONPATH="
set "PYTHONHOME="
echo Astra Route Guard 1.9.0 ^| Windows Codex Desktop
echo 本次将为当前 Windows 用户安装或更新七个受信任的 Codex 钩子。
echo 个人版需要 ChatGPT 登录。缺少固定版音频 CLI 时将从 npm 安装 0.179.0。
echo 若要取消，请关闭窗口。继续安装请按任意键。
pause >nul
if exist "%RG_PY%" goto dependencies
where py.exe >nul 2>nul
if errorlevel 1 goto try_python
py -3 -m venv "%RG_ENV%"
if not errorlevel 1 goto dependencies
:try_python
python -m venv "%RG_ENV%"
if errorlevel 1 goto failed
:dependencies
"%RG_PY%" -I -c "import sys;assert sys.version_info >= (3,11)"
if errorlevel 1 goto failed
"%RG_PY%" -I -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
if exist "%LOCALAPPDATA%\CodexRouteGuard\0.179.0\node_modules\@openai\codex-win32-x64\vendor\x86_64-pc-windows-msvc\bin\codex.exe" goto pincheck
where npm.cmd >nul 2>nul
if errorlevel 1 goto failed
call npm.cmd install --prefix "%LOCALAPPDATA%\CodexRouteGuard\0.179.0" --no-audit --no-fund --ignore-scripts --no-save "@openai/codex-win32-x64@npm:@openai/codex@0.179.0-win32-x64"
if errorlevel 1 goto failed
:pincheck
"%RG_PY%" -B -c "import managed,subprocess,sys;sys.exit(subprocess.check_output([str(managed.CLI),'--version']).decode().strip()!='codex-cli '+managed.PIN)"
if errorlevel 1 goto failed
"%RG_PY%" -X utf8 -B hook_setup.py install
if errorlevel 1 goto failed
echo 安装完成。桌面 Route Guard Settings 可设置检测规则。
echo 请完全退出 Codex 再打开。选择 GPT-6.3 Astra 和 Persistent 后直接提交任务。
popd
pause
exit /b 0
:failed
echo 安装未通过，请检查 Python 3.11+、npm、依赖源、桌面版和原有配置。不要发送密钥或原始配置。
popd
pause
exit /b 2
