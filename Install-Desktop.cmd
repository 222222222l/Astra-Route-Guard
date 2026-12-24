@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 2
set "RG_ENV=%LOCALAPPDATA%\CodexRouteGuard\company-venv"
set "RG_PY=%RG_ENV%\Scripts\python.exe"
set "PYTHONPATH="
set "PYTHONHOME="
echo Astra Route Guard 1.9.0 ^| Windows Codex Desktop
echo 本次将为当前 Windows 用户安装或更新七个受信任的 Codex 钩子。
echo 请先确认公司允许使用本工具。安装不需要粘贴 API Key。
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
"%RG_PY%" -X utf8 -B api_guard.py --self-test
if errorlevel 1 goto failed
"%RG_PY%" -X utf8 -B hook_setup.py install
if errorlevel 1 goto failed
echo 安装完成。桌面 Route Guard Settings 可设置检测规则。检查上方 Audio configuration。若提示 unavailable，受保护回合将停止，请先核对公司网关配置。
echo 请完全退出 Codex 再打开。选择 GPT-6.3 Astra 和 Persistent 后直接提交任务。
popd
pause
exit /b 0
:failed
echo 安装未通过，请检查 Python 3.11+、依赖源、桌面版和原有配置。不要发送密钥或原始配置。
popd
pause
exit /b 2
