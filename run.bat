@echo off
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3.12 -c "import sys; raise SystemExit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set PY=py -3.12
  if not defined PY py -3.11 -c "import sys; raise SystemExit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set PY=py -3.11
  if not defined PY py -3 -c "import sys; raise SystemExit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set PY=py -3
)
if not defined PY (
  python -c "import sys; raise SystemExit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set PY=python
)
if not defined PY (
  echo Install Python 3.11 or 3.12 from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
if not exist .venv (
  %PY% -m venv .venv
)
call .venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if not exist .env copy .env.example .env
echo Dashboard: http://127.0.0.1:8000
echo On Windows, set the PC to stay awake or the bot stops when the machine sleeps.
start "" http://127.0.0.1:8000
python -m bot.main
pause
