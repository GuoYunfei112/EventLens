@echo off
setlocal
pushd "%~dp0" || exit /b 1
set PYTHONUTF8=1
chcp 65001 >nul
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" launch.py %*
) else (
  where py >nul 2>&1
  if errorlevel 1 (
    python launch.py %*
  ) else (
    py -3.12 launch.py %*
  )
)
set result=%errorlevel%
if not "%result%"=="0" (
  echo Check Python 3.12 and requirements-web.txt. See the startup guide.
  pause
)
popd
exit /b %result%
