"""Web server: sign-in, per-user decks, and the /api/run pipeline."""
import os
import tempfile
from pathlib import Path
from typing import Optional

import httpx
from fastapi import Cookie, Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent

# Load .env before the pipeline imports, so every module sees the keys.
_env = ROOT / ".env"
if _env.exists():
    for line in _env.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

from app import accounts  # noqa: E402
from app.pipeline.extract import SUPPORTED_EXTENSIONS  # noqa: E402
from app.pipeline.run_deck import NotBuilt, run_deck  # noqa: E402

accounts.init()
app = FastAPI(title="Course Narrative Engine")
MAX_MB = 50


# ---------- who is signed in ----------
def _local_guest_mode(request: Request):
    client = request.client
    return bool(client and client.host in {"127.0.0.1", "::1"})


def _guest_user():
    guest = accounts.google_user("guest@deckly.invalid", "Shared local account")
    return {**guest, "guest": True}


def current_user(request: Request, session: Optional[str] = Cookie(default=None)):
    if _local_guest_mode(request):
        if not accounts.user_from_token(session):
            raise HTTPException(401, "Please sign in.")
        return _guest_user()
    user = accounts.user_from_token(session)
    if not user:
        raise HTTPException(401, "Please sign in.")
    return user


def _start_session(response: Response, user):
    token = accounts.new_session(user["id"])
    response.set_cookie("session", token, httponly=True, samesite="lax", max_age=accounts.SESSION_SECONDS)
    return user


class Creds(BaseModel):
    email: str
    password: str
    name: str = ""


class GoogleToken(BaseModel):
    credential: str


def _clean_email(email):
    email = email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(400, "Enter a valid email address.")
    return email


@app.get("/api/auth/config")
def auth_config():
    return {"google_client_id": os.environ.get("GOOGLE_CLIENT_ID", "")}


@app.post("/api/auth/register")
def register(body: Creds, response: Response, request: Request):
    if _local_guest_mode(request):
        return _start_session(response, _guest_user())
    if len(body.password) < 8:
        raise HTTPException(400, "Use a password with at least 8 characters.")
    try:
        user = accounts.register(_clean_email(body.email), body.password, body.name.strip())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _start_session(response, user)


@app.post("/api/auth/login")
def login(body: Creds, response: Response, request: Request):
    if _local_guest_mode(request):
        return _start_session(response, _guest_user())
    try:
        user = accounts.login(_clean_email(body.email), body.password)
    except ValueError as e:
        raise HTTPException(401, str(e))
    return _start_session(response, user)


@app.post("/api/auth/google")
def google_login(body: GoogleToken, response: Response):
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "")
    if not client_id:
        raise HTTPException(503, "Google sign-in is not set up. Add GOOGLE_CLIENT_ID to .env.")
    try:
        r = httpx.get("https://oauth2.googleapis.com/tokeninfo",
                      params={"id_token": body.credential}, timeout=10)
    except httpx.HTTPError:
        raise HTTPException(503, "Could not reach Google. Check your internet connection.")
    info = r.json() if r.status_code == 200 else {}
    if info.get("aud") != client_id or str(info.get("email_verified")).lower() != "true":
        raise HTTPException(401, "Google sign-in failed. Try again.")
    return _start_session(response, accounts.google_user(info["email"].lower(), info.get("name", "")))


@app.post("/api/auth/logout")
def logout(response: Response, session: Optional[str] = Cookie(default=None)):
    if session:
        accounts.end_session(session)
    response.delete_cookie("session")
    return {"ok": True}


@app.get("/api/auth/me")
def me(user=Depends(current_user)):
    return user


# ---------- pipeline ----------
@app.get("/api/health")
def health():
    keys = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "mistral": "MISTRAL_API_KEY"}
    return {"providers": {name: bool(os.environ.get(env)) for name, env in keys.items()}}


@app.post("/api/run")
def run(file: UploadFile = File(...), user=Depends(current_user)):
    approach = "hybrid"
    name = file.filename or "deck"
    extension = Path(name).suffix.casefold()
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(400, "Upload a .ppt, .pptx, .pdf, or .docx file.")
    data = file.file.read()
    if len(data) > MAX_MB * 1024 * 1024:
        raise HTTPException(400, f"This file is over {MAX_MB} MB.")
    with tempfile.NamedTemporaryFile(suffix=extension, delete=False) as tmp:
        tmp.write(data)
    try:
        result = run_deck(tmp.name, approach)
    except (ValueError, NotBuilt) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"Something went wrong ({type(e).__name__}): {e}")
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    result["run_id"] = accounts.save_run(user["id"], name, data, approach, result)
    return result


# ---------- each user's saved decks (the frontend calls /api/history) ----------
def _own_run(run_id, user):
    run = accounts.get_run(user["id"], run_id)
    if not run:
        raise HTTPException(404, "Deck not found.")
    return run


@app.get("/api/history")
def history(user=Depends(current_user)):
    return {"runs": accounts.list_runs(user["id"])}


@app.get("/api/history/{run_id}")
def history_detail(run_id: str, user=Depends(current_user)):
    return _own_run(run_id, user)["result"]


@app.get("/api/history/{run_id}/file")
def history_file(run_id: str, user=Depends(current_user)):
    run = _own_run(run_id, user)
    return FileResponse(run["file_path"], filename=run["filename"])


@app.delete("/api/history/{run_id}")
def history_delete(run_id: str, user=Depends(current_user)):
    _own_run(run_id, user)
    accounts.delete_run(user["id"], run_id)
    return {"ok": True}


app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")