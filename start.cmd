@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"
where py.exe >nul 2>nul
if errorlevel 1 goto usepython
py -3 -X utf8 -B menu.py
goto done
:usepython
python -X utf8 -B menu.py
:done
popd
pause
endlocal
