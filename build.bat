@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set "PETDIST="
for /f "delims=" %%V in ('python -m src.version') do set "PETDIST=dist\%%V"
if not defined PETDIST exit /b 1
python tools\build_voice.py
if errorlevel 1 exit /b 1
python -m PyInstaller --clean --noconfirm --distpath "%PETDIST%" --log-level WARN ElainaDesktopPet.spec
if errorlevel 1 exit /b 1
copy /Y README.md "%PETDIST%\ElainaDesktopPetSource\README.md" >nul
if errorlevel 1 exit /b 1
copy /Y "CREDITS.txt" "%PETDIST%\ElainaDesktopPetSource\CREDITS.txt" >nul
if errorlevel 1 exit /b 1
for %%N in (LICENSE GUIDE.md) do (
    copy /Y "%%N" "%PETDIST%\ElainaDesktopPetSource\%%N" >nul
    if errorlevel 1 exit /b 1
)
if /I "%~1"=="release" (
    python tools\package_release.py
    if errorlevel 1 exit /b 1
) else (
    start "" /wait "%PETDIST%\ElainaDesktopPetSource\ElainaDesktopPetSource.exe" --self-test
    if errorlevel 1 exit /b 1
)
exit /b 0
