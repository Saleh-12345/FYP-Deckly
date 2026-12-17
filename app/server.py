"""Web routes. Run from the project root: python -m uvicorn app.server:app --port 8000"""
import hashlib
import json
import re
import tempfile
import uuid
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import accounts
from app.local_guest import local_guest
from app.evaluation_api import build_router, read_json, restore_saved_slides
from app.metrics import save_metrics, summarize, with_latency_breakdown
from app.llm import LLMError, providers_status
from app.pipeline.extract import SUPPORTED_EXTENSIONS
from app.pipeline.run_deck import NotBuilt, run_deck, study_slides
from app.pptx_export import powerpoint_download
from app.slide_composition import compose, lesson_cards

ROOT = Path(__file__).resolve().parent.parent
OUTPUTS = ROOT / "data" / "outputs"
app = FastAPI(title="DECKLY")
accounts.init()


class Creds(BaseModel):
    email: str
    password: str
    name: str = ""


class UploadFingerprint(BaseModel):
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def current_user(session: Optional[str] = Cookie(default=None)):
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
    if guest := local_guest(request):
        return _start_session(response, guest)
    try:
        user = accounts.register(_clean_email(body.email), body.password, body.name.strip())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _start_session(response, user)


@app.post("/api/auth/login")
def login(body: Creds, response: Response, request: Request):
    if guest := local_guest(request):
        return _start_session(response, guest)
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
        runs.append({"run_id": path.name.removesuffix(".metrics.json"), **with_latency_breakdown(item)})
    runs.sort(key=lambda item: item.get("started_at", ""), reverse=True)
    return {"runs": runs}


@app.get("/api/history")
def history(user=Depends(current_user)):
    """List saved transformations that can be reopened in the slide viewer."""
    runs = []
    indexed = set()

    for output in (OUTPUTS, OUTPUTS / "evaluation" / str(user["id"])):
        if not output.exists():
            continue
        for path in output.glob("*.meta.json"):
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            run_id = item.get("id")
            if not run_id or run_id in indexed:
                continue
            indexed.add(run_id)
            run = {key: item[key] for key in ("id", "filename", "transformed_at") if key in item}
            result_path = output / f"{run_id}.json"
            try:
                result = read_json(result_path)
            except (OSError, ValueError):
                result = {}
            approach = (result.get("meta") or {}).get("approach") or result.get("approach")
            if approach != "hybrid":
                continue
            run["approach"] = approach
            runs.append(run)

        # Include older saved transformations created before the history index existed.
        for path in output.glob("*.json"):
            if path.name.endswith((".meta.json", ".metrics.json")) or path.stem in indexed:
                continue
            try:
                result = read_json(path)
            except (OSError, ValueError):
                continue
            if not (result.get("slides") or result.get("pyramid") and output != OUTPUTS):
                continue
            run_id = result.get("run_id") or path.stem
            indexed.add(run_id)
            run = {
                "id": run_id,
                "filename": result.get("source_name") or path.stem,
                "transformed_at": result.get("transformed_at") or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
            }
            approach = (result.get("meta") or {}).get("approach") or result.get("approach")
            if approach != "hybrid":
                continue
            run["approach"] = approach
            runs.append(run)
    runs.sort(key=lambda item: item["transformed_at"], reverse=True)
    return {"runs": runs}


def _saved_result(run_id: str, user):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", run_id) or run_id in {".", ".."}:
        raise HTTPException(404, "Saved transformation not found.")
    outputs = OUTPUTS / "evaluation" / str(user["id"])
    paths = [(OUTPUTS / f"{run_id}.json").resolve(), (outputs / f"{run_id}.json").resolve()]
    path = next((candidate for candidate in paths if candidate.is_file()
                 and candidate.parent in {OUTPUTS.resolve(), outputs.resolve()}), None)
    if path is None:
        raise HTTPException(404, "Saved transformation not found.")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(404, "Saved transformation could not be read.")
    if not result.get("slides") and path.parent == outputs.resolve():
        for batch in (outputs / "benchmarks").glob("*"):
            report = batch / "results.json"
            if not report.is_file():
                continue
            try:
                rows = read_json(report)
            except (OSError, ValueError):
                continue
            row = next((item for item in rows if item["run_id"] == run_id
                        and item["phase"] == "methods" and item["status"] in {"success", "fallback"}), None)
            if row:
                result = restore_saved_slides(batch, row, result)
                break
    if not result.get("slides"):
        raise HTTPException(404, "This saved run has no slide cards.")
    result["slides"] = study_slides(result)
    return result


def _with_lesson(result):
    scenes, _ = compose(result, "rules", {})
    return {**result, "lesson_slides": lesson_cards(scenes, include_notes=True)}


@app.get("/api/history/{run_id}")
def history_result(run_id: str, user=Depends(current_user)):
    return _with_lesson(_saved_result(run_id, user))


@app.get("/api/history/{run_id}/powerpoint")
def download_powerpoint(run_id: str, user=Depends(current_user)):
    result = _saved_result(run_id, user)
    return powerpoint_download(result, result.get("source_name") or "study-slides")


@app.post("/api/run")
def run(file: UploadFile = File(...), approach: str = Form("single")):
    extension = Path(file.filename or "").suffix.casefold()
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(400, "Supported file types are .ppt, .pptx, .pdf, and .docx.")
    source_hash = hashlib.sha256()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"deck{extension}"
        with path.open("wb") as f:
            while True:
                chunk = file.file.read(1024 * 1024)
                if not chunk:
                    break
                source_hash.update(chunk)
                f.write(chunk)
        stats = {"tokens": 0, "calls": 0, "providers": []}
        run_id = uuid.uuid4().hex
        started = time.perf_counter()
        outcome = {"source_name": Path(file.filename).name, "approach": approach,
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
            metrics = summarize(stats, time.perf_counter() - started)
            save_metrics(OUTPUTS, run_id, with_latency_breakdown({**metrics, **outcome}))
    result["run_id"] = run_id
    result["source_name"] = Path(file.filename).name
    result["transformed_at"] = datetime.now(timezone.utc).isoformat()
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    (OUTPUTS / f"{run_id}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    history_item = {
        "id": run_id,
        "filename": result["source_name"],
        "transformed_at": result["transformed_at"],
        "source_sha256": source_hash.hexdigest(),
    }
    (OUTPUTS / f"{run_id}.meta.json").write_text(json.dumps(history_item, ensure_ascii=False), encoding="utf-8")
    return _with_lesson(result)


# Keep this last so it doesn't shadow the /api routes.
app.include_router(build_router(lambda: OUTPUTS, current_user))
app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
