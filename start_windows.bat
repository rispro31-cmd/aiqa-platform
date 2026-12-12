@echo off
REM Start AIQA on Windows. Opens at http://localhost:8000
REM For full sandbox isolation (resource limits, no network) run start.sh inside WSL or use Docker instead.
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\pip install -q -r requirements.txt
)
start "" http://localhost:8000
.venv\Scripts\python -m qa_platform.web --port 8000
