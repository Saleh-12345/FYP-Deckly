"""Web routes. Run from the project root: python -m uvicorn app.server:app --port 8000"""
import hashlib
import json
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Optional

from fastapi import BackgroundTasks, Cookie, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import accounts, llm
from app.evaluation_api import approve_paid_run, benchmark_outputs, build_router, read_json, restore_saved_slides, write_json
from app.local_guest import GUEST_EMAIL, is_direct_local, local_guest
from app.llm import LLMError, providers_status
from app.metrics import paid_openrouter_cost, recorded_paid_spend, save_metrics, summarize, with_latency_breakdown
from app.pipeline.extract import SUPPORTED_EXTENSIONS
from app.pipeline.run_deck import NotBuilt, run_deck, study_slides
from app.pptx_export import powerpoint_download
from app.slide_composition import METHODS as SLIDE_METHODS, compose, lesson_cards

ROOT = Path(__file__).resolve().parent.parent
UPLOADS = ROOT / "data" / "uploads"
OUTPUTS = ROOT / "data" / "outputs"
EVALUATION_OUTPUTS = ROOT / "data" / "evaluation"
ACTIVE_DECKS = set()
DECK_JOB_LOCK = Lock()
app = FastAPI(title="DECKLY")
accounts.init()


class Creds(BaseModel):
    email: str
    password: str
    name: str = ""


class UploadFingerprint(BaseModel):
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def current_user(request: Request, session: Optional[str] = Cookie(default=None)):
    user = accounts.user_from_token(session)
    if not user:
        raise HTTPException(401, "Please sign in.")
    if user["email"] == GUEST_EMAIL:
        if not is_direct_local(request):
            raise HTTPException(401, "The dev admin account is only available on localhost.")
        return {**user, "dev_admin": True}
    return user


def _start_session(response: Response, user):
    token = accounts.new_session(user["id"])
    response.set_cookie("session", token, httponly=True, samesite="lax", max_age=accounts.SESSION_SECONDS)
    return user


def _clean_email(email):
    email = email.strip().lower()
    if email == GUEST_EMAIL:
        raise HTTPException(400, "This address is reserved for localhost sign-in.")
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
            if not result.get("slides"):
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


def _saved_result(run_id: str, user):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", run_id) or run_id in {".", ".."}:
        raise HTTPException(404, "Saved transformation not found.")
    base_dirs = benchmark_outputs(EVALUATION_OUTPUTS, user["id"], OUTPUTS / "evaluation",
                                  all_accounts=user.get("dev_admin", False))
    for directory in base_dirs:
        path = (directory / f"{run_id}.json").resolve()
        if path.is_file() and path.parent == directory.resolve():
            break
    else:
        raise HTTPException(404, "Saved transformation not found.")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(404, "Saved transformation could not be read.")
    if not result.get("slides") and directory != OUTPUTS:
        for batch in (directory / "benchmarks").glob("*"):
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
    scenes = result.get("authored_scenes") or compose(result, "rules", {})[0]
    payload = {key: value for key, value in result.items() if key != "authored_scenes"}
    return {**payload, "lesson_slides": lesson_cards(scenes, include_notes=True)}


@app.get("/api/history/{run_id}")
def history_result(run_id: str, user=Depends(current_user)):
    return _with_lesson(_saved_result(run_id, user))


@app.get("/api/history/{run_id}/powerpoint")
def download_powerpoint(run_id: str, user=Depends(current_user)):
    result = _saved_result(run_id, user)
    return powerpoint_download(result, result.get("source_name") or "study-slides")


def save_upload(file):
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
    return run_id, path, source_name, source_hash.hexdigest()


def transform_upload(run_id, path, source_name, source_hash, approach, on_wait=None, on_attempt=None,
                     composer="rules", on_composing=None):
    stats = {"tokens": 0, "calls": 0, "providers": [], "on_provider_wait": on_wait,
             "on_provider_attempt": on_attempt}
    started = time.perf_counter()
    outcome = {"source_name": source_name, "approach": approach,
               "started_at": datetime.now(timezone.utc).isoformat(), "status": "failed"}
    try:
        # Same pipeline as a benchmark method run: the local planner writes the plan text and the
        # chosen composer turns the question pyramid into slides.
        result = run_deck(path, approach, stats, planner="local")
        if composer != "rules":
            if on_composing:
                on_composing()
            result["authored_scenes"], _ = compose(result, composer, stats)
        metadata = result.setdefault("meta", {})
        metadata["composer"] = composer
        metadata["metrics"] = summarize(stats, time.perf_counter() - started)
        if "composition_review_notes" in stats:
            metadata["composition_review_notes"] = stats["composition_review_notes"]
        outcome["status"] = "fallback" if stats.get("planner_fallback") or stats.get("chapter_fallback_reason") else "success"
    except NotBuilt as e:
        outcome["error"] = str(e)
        raise HTTPException(501, str(e))
    except ValueError as e:
        outcome["error"] = str(e)
        raise HTTPException(400, str(e))
    except (llm.ProviderUnavailable, llm.ModelMismatch) as e:
        outcome.update(status="provider_unavailable", error=str(e))
        raise HTTPException(503, str(e)) from e
    except LLMError as e:
        outcome["error"] = str(e)
        raise HTTPException(502, str(e))
    finally:
        save_metrics(OUTPUTS, run_id, with_latency_breakdown({**summarize(stats, time.perf_counter() - started), **outcome}))
    result["run_id"] = run_id
    result["source_name"] = source_name
    result["transformed_at"] = datetime.now(timezone.utc).isoformat()
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    (OUTPUTS / f"{run_id}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    history_item = {
        "id": run_id,
        "filename": source_name,
        "transformed_at": result["transformed_at"],
        "source_sha256": source_hash,
    }
    (OUTPUTS / f"{run_id}.meta.json").write_text(json.dumps(history_item, ensure_ascii=False), encoding="utf-8")
    return result


@app.post("/api/run")
def run(file: UploadFile = File(...), approach: str = Form("hybrid")):
    return _with_lesson(transform_upload(*save_upload(file), approach))


@app.post("/api/deck-jobs", status_code=202)
def queue_deck(background: BackgroundTasks, file: UploadFile = File(...), approach: str = Form("hybrid"),
               provider: str = Form(""), approval: str = Form(""), composer: str = Form("rules"),
               user=Depends(current_user)):
    if composer not in SLIDE_METHODS or composer == "linear":
        raise HTTPException(400, "Choose a valid slide composer.")
    if approach == "local" and composer != "rules":
        raise HTTPException(400, "Use Rules to create slides without a model.")
    pin = None
    if provider == llm.PAID_OPENROUTER:
        if approach == "local":
            raise HTTPException(400, "Local-only does not use an API provider.")
        if not llm.provider_key(provider):
            raise HTTPException(400, "Set OPENROUTER_PAID_API_KEY in the server’s .env file first.")
        model = llm.provider_model(provider)
        if model != llm.PAID_MODEL_ID:
            raise HTTPException(400, f"Paid DeepSeek runs are fixed to {llm.PAID_MODEL_ID}.")
        pin = llm.PinnedModel(provider, model, "deepseek", max_output_tokens=llm.PAID_DEFAULT_OUTPUT_TOKENS,
                              retry_wait_limit=llm.rate_limit_wait_budget(),
                              paid_approved=approve_paid_run(approval),
                              billing_directory=EVALUATION_OUTPUTS / str(user["id"]))
    elif provider:
        raise HTTPException(400, "Choose the default route or OpenRouter · paid DeepSeek.")
    upload = save_upload(file)
    run_id = upload[0]
    job = OUTPUTS / "deck-jobs" / f"{run_id}.json"
    state = {"id": run_id, "owner": user["id"], "status": "queued", "message": "Waiting to start…"}

    def update(**fields):
        with DECK_JOB_LOCK:
            state.update(fields)
            write_json(job, state)

    def execute():
        def wait(provider, delay, reason):
            update(**llm.provider_progress(provider, delay, reason))

        def attempt(_record):
            if pin:
                live_attempts.append(_record)
                update(**paid_openrouter_cost(live_attempts))

        live_attempts = []

        def finish(status, message):
            billing = {}
            metrics_file = OUTPUTS / f"{run_id}.metrics.json"
            if pin and metrics_file.is_file():
                billing = {key: value for key, value in read_json(metrics_file).items()
                           if key.startswith("paid_openrouter_")}
            update(status=status, message=message, retry_at=None, **billing)

        try:
            update(status="running", message="Processing slides…")
            with llm.use_pinned_model(pin):
                transform_upload(*upload, approach, on_wait=wait, on_attempt=attempt, composer=composer,
                                 on_composing=lambda: update(message="Authoring the teaching slides…", retry_at=None))
            finish("finished", "Deck ready.")
        except HTTPException as exc:
            status = "provider_unavailable" if exc.status_code == 503 else "failed"
            finish(status, exc.detail)
        except Exception:
            finish("failed", "Could not process this deck. Check the file and try again.")
            raise
        finally:
            with DECK_JOB_LOCK:
                ACTIVE_DECKS.discard(run_id)

    update()
    with DECK_JOB_LOCK:
        ACTIVE_DECKS.add(run_id)
    background.add_task(execute)
    return {key: value for key, value in state.items() if key != "owner"}


@app.get("/api/deck-jobs/{run_id}")
def deck_job(run_id: str, user=Depends(current_user)):
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(404, "Deck job not found.")
    path = OUTPUTS / "deck-jobs" / f"{run_id}.json"
    with DECK_JOB_LOCK:
        if not path.is_file():
            raise HTTPException(404, "Deck job not found.")
        state = read_json(path)
        if state.pop("owner") != user["id"]:
            raise HTTPException(404, "Deck job not found.")
        if state["status"] in {"queued", "running"} and run_id not in ACTIVE_DECKS:
            state.update(status="interrupted", message="The server restarted. Upload the deck again to continue.",
                         retry_at=None)
    return state


@app.get("/api/billing/total")
def billing_total(response: Response, user=Depends(current_user)):
    response.headers["Cache-Control"] = "no-store"
    all_accounts = user.get("dev_admin", False)
    folders = benchmark_outputs(EVALUATION_OUTPUTS, user["id"], OUTPUTS / "evaluation", all_accounts=all_accounts)
    paths = []
    for folder in folders:
        if folder != OUTPUTS or all_accounts:
            paths.extend(folder.glob("*.metrics.json"))
        paths.extend(folder.glob(".paid-attempts/*.json"))
        paths.extend(folder.glob("benchmarks/*/results.json"))
        paths.extend(folder.glob("benchmarks/*/composition/*/results.json"))
        paths.extend(folder.glob("benchmarks/*/composition/*/runs/*/results.json"))
    if not all_accounts:
        for job in (OUTPUTS / "deck-jobs").glob("*.json"):
            try:
                if read_json(job).get("owner") == user["id"] and re.fullmatch(r"[a-f0-9]{32}", job.stem):
                    paths.append(OUTPUTS / f"{job.stem}.metrics.json")
            except (OSError, ValueError):
                continue
    return recorded_paid_spend(paths)


# Keep this last so it doesn't shadow the /api routes.
app.include_router(build_router(lambda: EVALUATION_OUTPUTS, current_user, lambda: OUTPUTS / "evaluation",
                                lambda: UPLOADS))
app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
