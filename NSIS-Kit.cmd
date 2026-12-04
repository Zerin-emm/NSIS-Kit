@echo off
rem =====================================================================
rem  NSIS-Kit launcher
rem  Python lookup: PATH first, then D:\Tools\Python, then local .\python
rem  Keep this file ASCII-only: cmd.exe re-decodes the file after chcp.
rem =====================================================================
setlocal
chcp 65001 >nul 2>nul
set "KIT=%~dp0"
set "PYEXE="

where python.exe >nul 2>nul && set "PYEXE=python.exe"
if not defined PYEXE if exist "D:\Tools\Python\python.exe" set "PYEXE=D:\Tools\Python\python.exe"
if not defined PYEXE if exist "%KIT%python\python.exe" set "PYEXE=%KIT%python\python.exe"

if not defined PYEXE (
  echo [NSIS-Kit] Python not found. Install Python 3.9+ or add python.exe to PATH.
  exit /b 1
)

"%PYEXE%" "%KIT%NSIS-Kit.py" %*
exit /b %ERRORLEVEL%
