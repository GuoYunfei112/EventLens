@echo off
setlocal
pushd "%~dp0" || exit /b 1
set PYTHONUTF8=1
chcp 65001 >nul
if exist ".venv\Scripts\python.exe" goto install
where py >nul 2>&1
if errorlevel 1 (
  python -c "import sys;sys.exit(sys.version_info[:2] != (3,12))" || goto failed
  python -m venv .venv || goto failed
) else (
  py -3.12 -m venv .venv || goto failed
)
:install
".venv\Scripts\python.exe" -m pip install -r requirements-web.txt || goto failed
".venv\Scripts\python.exe" launch.py --check || goto failed
echo Ready. Double-click EventLens.cmd to start the website.
popd
pause
exit /b 0
:failed
echo Setup failed. Check Python 3.12 and internet connection.
popd
pause
exit /b 1
