@echo off
cd /d "%~dp0"
rem Use the repo-root .venv python if it exists (see README)
set PY=python
if exist "..\.venv\Scripts\python.exe" set PY=..\.venv\Scripts\python.exe
rem 3단계에서 아래 줄 끝에 --live 를 붙이면 실제 주문이 나갑니다.
%PY% live_trade.py >> live_console.log 2>&1
