@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if "%PY%"=="" (
  py -3.12 -c "import sys" >nul 2>nul
  if not errorlevel 1 set "PY=py -3.12"
)
if "%PY%"=="" set "PY=python"

echo [1/3] checking dependencies
%PY% -c "import webview, pyaudio, websockets, dashscope" || (
  echo    installing from requirements.txt
  %PY% -m pip install -r requirements.txt || goto :fail
)
%PY% -m PyInstaller --version >nul 2>nul || %PY% -m pip install pyinstaller || goto :fail

echo [2/3] cleaning old build
if exist build rmdir /s /q build
if exist dist\Talk_To_Me rmdir /s /q dist\Talk_To_Me

echo [3/3] building
%PY% -m PyInstaller Talk_To_Me.spec --noconfirm || goto :fail

if exist "dist\Talk_To_Me\Talk_To_Me.exe" (
  echo.
  echo DONE: dist\Talk_To_Me\Talk_To_Me.exe
  echo Move the whole dist\Talk_To_Me folder, not just the exe.
) else (
  echo Build finished but the exe is missing.
  goto :fail
)
pause
exit /b 0

:fail
echo.
echo BUILD FAILED - see the log above.
pause
exit /b 1