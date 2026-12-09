@echo off
cd /d "%~dp0"
rem Use the repo-root .venv python if it exists (see README)
set PY=python
if exist "..\.venv\Scripts\python.exe" set PY=..\.venv\Scripts\python.exe
%PY% paper_trade.py >> paper_console.log 2>&1
%PY% paper_trade_multi.py >> paper_console.log 2>&1
