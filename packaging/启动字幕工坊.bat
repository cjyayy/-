@echo off
cd /d "%~dp0"
if exist "SubStudio.exe" (
  start "" "SubStudio.exe"
  goto :done
)
echo 找不到 SubStudio.exe
pause
:done
