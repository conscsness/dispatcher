@echo off
setlocal
title Dispatcher
if not exist "%~dp0setup.py" (
  echo Please extract the zip file first: right-click it, then "Extract All...".
  echo Then start Install in the extracted folder.
  goto end
)
if exist "%~dp0runtime\python.exe" (
  "%~dp0runtime\python.exe" "%~dp0setup.py"
  goto end
)
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul
if not errorlevel 1 (
  py -3 "%~dp0setup.py"
  goto end
)
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul
if not errorlevel 1 (
  python "%~dp0setup.py"
  goto end
)
echo This copy of Dispatcher has no Python of its own, and none was found on this computer.
echo Use the complete package (Dispatcher-Windows zip), or install Python 3.13 from python.org.
:end
if not defined ACD_NOPAUSE pause
