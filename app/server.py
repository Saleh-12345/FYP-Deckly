"""Web routes. Run from the project root: python -m uvicorn app.server:app --port 8000"""
import hashlib
import json
import re
import uuid
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import Cookie, Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import accounts
from app.evaluation_api import build_router, read_json
from app.metrics import save_metrics, summarize
from app.llm import LLMError, providers_status
from app.pipeline.extract import SUPPORTED_EXTENSIONS
from app.pipeline.run_deck import NotBuilt, run_deck

ROOT = Path(__file__).resolve().parent.parent
UPLOADS = ROOT / "data" / "uploads"
OUTPUTS = ROOT / "data" / "outputs"
EVALUATION_OUTPUTS = ROOT / "data" / "evaluation"
app = FastAPI(title="DECKLY")
accounts.init()


class Creds(BaseModel):
    email: str
    password: str
    name: str = ""


class UploadFingerprint(BaseModel):
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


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


def _clean_email(email):
    email = email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(400, "Enter a valid email address.")
    return email


@app.get("/api/auth/config")
def auth_config():
    return {"google_client_id": ""}


@app.post("/api/auth/register")
def register(body: Creds, response: Response, request: Request):
    if _local_guest_mode(request):
        return _start_session(response, _guest_user())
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


@app.post("/api/auth/logout")
def logout(response: Response, session: Optional[str] = Cookie(default=None)):
    accounts.end_session(session)
    response.delete_cookie("session")
    return {"ok": True}


@app.get("/api/auth/me")
def me(user=Depends(current_user)):
    return user


@app.get("/api/health")
def health():
    return {"providers": providers_status()}


@app.post("/api/uploads/check")
def check_upload(fingerprint: UploadFingerprint):
    """Report whether this exact deck has a saved successful transformation."""
    for path in OUTPUTS.glob("*.meta.json"):
        try:
            metadata = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if metadata.get("source_sha256") == fingerprint.sha256:
            return {"duplicate": True}
    return {"duplicate": False}


@app.get("/api/metrics")
def metrics():
    """Return saved run metrics, including failed pipeline attempts."""
    runs = []
    for path in OUTPUTS.glob("*.metrics.json"):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        runs.append({"run_id": path.name.removesuffix(".metrics.json"), **item})
    runs.sort(key=lambda item: item.get("started_at", ""), reverse=True)
    return {"runs": runs}


@app.get("/api/history")
def history(user=Depends(current_user)):
    """List saved transformations that can be reopened in the slide viewer."""
    runs = []
    indexed = set()

    if OUTPUTS.exists():
        for path in OUTPUTS.glob("*.meta.json"):
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            run_id = item.get("id")
            if not run_id or run_id in indexed:
                continue
            indexed.add(run_id)
            run = {key: item[key] for key in ("id", "filename", "transformed_at") if key in item}
            try:
                result = read_json(OUTPUTS / f"{run_id}.json")
            except (OSError, ValueError):
                result = {}
            approach = (result.get("meta") or {}).get("approach") or result.get("approach")
            if approach != "hybrid":
                continue
            run["approach"] = approach
            runs.append(run)

        # Include older saved transformations created before the history index existed.
        for path in OUTPUTS.glob("*.json"):
            if path.name.endswith((".meta.json", ".metrics.json")) or path.stem in indexed:
                continue
            try:
                result = read_json(path)
            except (OSError, ValueError):
                continue
            if not result.get("slides"):
                continue
            approach = (result.get("meta") or {}).get("approach") or result.get("approach")
            if approach != "hybrid":
                continue
            run_id = result.get("run_id") or path.stem
            indexed.add(run_id)
            runs.append({
                "id": run_id,
                "filename": result.get("source_name") or path.stem,
                "transformed_at": result.get("transformed_at") or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                "approach": approach,
            })
    runs.sort(key=lambda item: item["transformed_at"], reverse=True)
    return {"runs": runs}


@app.get("/api/history/{run_id}")
def history_result(run_id: str, user=Depends(current_user)):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", run_id) or run_id in {".", ".."}:
        raise HTTPException(404, "Saved transformation not found.")
    path = (OUTPUTS / f"{run_id}.json").resolve()
    if not path.is_file() or path.parent != OUTPUTS.resolve():
        raise HTTPException(404, "Saved transformation not found.")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(404, "Saved transformation could not be read.")
    approach = (result.get("meta") or {}).get("approach") or result.get("approach")
    if approach != "hybrid":
        raise HTTPException(404, "Saved transformation not found.")
    if not result.get("slides"):
        raise HTTPException(404, "This saved run has no slide cards.")
    return result


@app.post("/api/run")
def run(file: UploadFile = File(...)):
    approach = "hybrid"
    source_name = Path(file.filename or "deck").name
    extension = Path(source_name).suffix.casefold()
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(400, "Supported file types are .ppt, .pptx, .pdf, and .docx.")
    source_hash = hashlib.sha256()
    run_id = uuid.uuid4().hex
    UPLOADS.mkdir(parents=True, exist_ok=True)
    path = UPLOADS / f"{run_id}{extension}"
    with path.open("wb") as f:
        while True:
            chunk = file.file.read(1024 * 1024)
            if not chunk:
                break
            source_hash.update(chunk)
            f.write(chunk)
    stats = {"tokens": 0, "calls": 0, "providers": []}
    started = time.perf_counter()
    outcome = {"source_name": source_name, "approach": approach,
               "started_at": datetime.now(timezone.utc).isoformat(), "status": "failed"}
    try:
        result = run_deck(path, approach, stats)
        outcome["status"] = "success"
    except NotBuilt as e:
        outcome["error"] = str(e)
        raise HTTPException(501, str(e))
    except ValueError as e:
        outcome["error"] = str(e)
        raise HTTPException(400, str(e))
    except LLMError as e:
        outcome["error"] = str(e)
        raise HTTPException(502, str(e))
    finally:
        save_metrics(OUTPUTS, run_id, {**summarize(stats, time.perf_counter() - started), **outcome})
    result["run_id"] = run_id
    result["source_name"] = source_name
    result["transformed_at"] = datetime.now(timezone.utc).isoformat()
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    (OUTPUTS / f"{run_id}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    history_item = {
        "id": run_id,
        "filename": source_name,
        "transformed_at": result["transformed_at"],
        "source_sha256": source_hash.hexdigest(),
    }
    (OUTPUTS / f"{run_id}.meta.json").write_text(json.dumps(history_item, ensure_ascii=False), encoding="utf-8")
    return result


# Keep this last so it doesn't shadow the /api routes.
app.include_router(build_router(lambda: EVALUATION_OUTPUTS, current_user))
app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
