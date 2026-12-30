@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import sys; sys.exit(0 if sys.version_info[:2] == (3,14) and sys.maxsize > 2**32 else 1)" >nul 2>&1
if errorlevel 1 (
    echo Please install Python 3.14 x64 and enable python on PATH. See README.md.
    goto :failed
)
"%PY%" -c "import PySide6,sys;sys.exit(PySide6.__version__ != '6.12.0')" >nul 2>&1
if errorlevel 1 goto :setup
goto :ready

:setup
echo First run requires PySide6 6.12.0. Setup installs it into .venv for this project only.
choice /c YN /m "Create or use .venv and download the dependencies now"
if errorlevel 2 exit /b 1
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto :failed
)
set "PY=.venv\Scripts\python.exe"
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 goto :failed

:ready
if not exist "build\voice\ElainaVoice.exe" (
    "%PY%" tools\build_voice.py
    if errorlevel 1 echo Optional speech input unavailable. Text input still works.
)
if /I "%~1"=="--self-test" goto :check
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "%~dp0main.py" --panel %*
    exit /b 0
)
where.exe pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pythonw.exe "%~dp0main.py" --panel %*
    exit /b 0
)
"%PY%" main.py --panel %*
if errorlevel 1 goto :failed
exit /b 0

:check
"%PY%" main.py --self-test
exit /b %errorlevel%

:failed
if /I not "%~1"=="--self-test" pause
exit /b 1
