@echo off
cd /d "%~dp0"
rem Use the repo-root .venv python if it exists (see README)
set PY=python
if exist "..\.venv\Scripts\python.exe" set PY=..\.venv\Scripts\python.exe
set PYTHONIOENCODING=utf-8
rem Real sells: change the next line to  set GUARD_ARGS=--live  (only when run_live.bat also uses --live)
set GUARD_ARGS=
:loop
%PY% guard.py %GUARD_ARGS% >> guard_console.log 2>&1
echo [%date% %time%] guard.py exited, restarting in 30s >> guard_console.log
ping -n 31 127.0.0.1 > nul
goto loop
