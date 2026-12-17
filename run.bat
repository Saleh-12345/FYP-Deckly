@echo off
cd /d %~dp0
if not exist .venv ( py -m venv .venv || python -m venv .venv )
call .venv\Scripts\activate
pip install -q -r requirements.txt
if not exist .env copy .env.example .env
start "" http://localhost:8000
python -m uvicorn app.server:app --host 127.0.0.1 --port 8000 --reload --reload-dir app --reload-dir web
