@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 15
python -X utf8 -B managed_menu.py
set "RET=%ERRORLEVEL%"
popd
pause
exit /b %RET%
