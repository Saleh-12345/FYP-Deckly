"""Web routes. Run from the project root: python -m uvicorn app.server:app --port 8000"""
import json
import re
import shutil
import tempfile
import uuid
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles

from app.metrics import summarize, save_metrics
from app.llm import LLMError, providers_status
from app.pipeline.run_deck import NotBuilt, run_deck

ROOT = Path(__file__).resolve().parent.parent
OUTPUTS = ROOT / "data" / "outputs"
app = FastAPI(title="DECKLY")


@app.get("/api/health")
def health():
    return {"providers": providers_status()}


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
def history():
    """List saved transformations that can be reopened in the slide viewer."""
    if not OUTPUTS.exists():
        return {"runs": []}
    runs = []
    indexed = set()
    for path in OUTPUTS.glob("*.meta.json"):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        indexed.add(item.get("id"))
        runs.append(item)
    # Include older saved transformations created before the history index existed.
    for path in OUTPUTS.glob("*.json"):
        if path.name.endswith((".meta.json", ".metrics.json")) or path.stem in indexed:
            continue
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not result.get("slides"):
            continue
        runs.append({
            "id": result.get("run_id") or path.stem,
            "filename": result.get("source_name") or path.stem,
            "transformed_at": result.get("transformed_at") or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
        })
    runs.sort(key=lambda item: item["transformed_at"], reverse=True)
    return {"runs": runs}


@app.get("/api/history/{run_id}")
def history_result(run_id: str):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", run_id) or run_id in {".", ".."}:
        raise HTTPException(404, "Saved transformation not found.")
    path = (OUTPUTS / f"{run_id}.json").resolve()
    if path.parent != OUTPUTS.resolve() or not path.is_file():
        raise HTTPException(404, "Saved transformation not found.")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(404, "Saved transformation could not be read.")
    if not result.get("slides"):
        raise HTTPException(404, "This saved run has no slide cards.")
    return result


@app.post("/api/run")
def run(file: UploadFile = File(...), approach: str = Form("single")):
    if not (file.filename or "").lower().endswith(".pptx"):
        raise HTTPException(400, "Only .pptx files are supported.")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "deck.pptx"
        with path.open("wb") as f:
            shutil.copyfileobj(file.file, f)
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
            save_metrics(OUTPUTS, run_id, {**summarize(stats, time.perf_counter() - started), **outcome})
    result["run_id"] = run_id
    result["source_name"] = Path(file.filename).name
    result["transformed_at"] = datetime.now(timezone.utc).isoformat()
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    (OUTPUTS / f"{run_id}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    history_item = {"id": run_id, "filename": result["source_name"], "transformed_at": result["transformed_at"]}
    (OUTPUTS / f"{run_id}.meta.json").write_text(json.dumps(history_item, ensure_ascii=False), encoding="utf-8")
    return result


# Keep this last so it doesn't shadow the /api routes.
app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
