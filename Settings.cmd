@echo off
setlocal
set "PYTHONPATH="
set "PYTHONHOME="
pushd "%~dp0" || exit /b 1
where py.exe >nul 2>nul
if errorlevel 1 goto fallback
py -3 -B -X utf8 settings.pyw
goto done
:fallback
python -B -X utf8 settings.pyw
:done
if errorlevel 1 pause
popd
