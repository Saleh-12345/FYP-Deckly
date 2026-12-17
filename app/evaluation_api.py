"""Browser access to pinned benchmarks and source-grounded blind reviews."""
import csv
import hashlib
import io
import json
import logging
import random
import re
import secrets
import sqlite3
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError

from app import llm
from app.metrics import with_latency_breakdown
from app.pair_review import FORMATS as REVIEW_FORMATS, register_pair_reviews
from app.pipeline.extract import SUPPORTED_EXTENSIONS, extract
from app.pipeline.run_deck import APPROACHES, make_slides
from app.pipeline.slide_visuals import restore_visuals
from app.pptx_export import powerpoint_attachment, powerpoint_download
from app.slide_composition import METHODS as COMPOSITION_METHODS, compose, lesson_cards
from evaluation.compose_benchmark import COMPOSITION_REVISION, composition_csv, fixed_plan, run_composition
from evaluation.pricing import deepseek_flash_estimate
from evaluation.run_all import run, utc_now, write_results_csv


SAMPLE = llm.ROOT / "samples" / "Week_08_Floyd_Warshall_and_Johnson_APSP.pptx"
MAX_UPLOAD = 30 * 1024 * 1024
WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="deckly-evaluation")
ACTIVE = set()
COMPOSITION_ACTIVE = set()
JOB_LOCK = Lock()
LOGGER = logging.getLogger(__name__)
LEVELS = {"full", "partial", "missing"}
ORDER = {"met", "reversed", "missing"}


class BenchmarkSettings(BaseModel):
    first_slide: int = Field(ge=1)
    last_slide: int = Field(ge=1)
    provider: str = ""
    model: str = ""
    endpoint: str = ""
    methods: list[str] = Field(min_length=1, max_length=len(APPROACHES))
    repeats: int = Field(default=1, ge=1, le=3)
    max_output_tokens: int = Field(default=1800, ge=1, le=32000)
    planner_ab: bool = False
    sample: bool = False


class Topic(BaseModel):
    benchmark_id: str = Field(pattern=r"^[a-f0-9]{12}$")
    title: str = Field(min_length=1, max_length=100)
    concepts: list[str] = Field(min_length=1, max_length=20)
    dependencies: list[str] = Field(min_length=1, max_length=20)


class ReviewSetup(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    reviewers: list[str] = Field(min_length=1, max_length=6)
    topics: list[Topic] = Field(min_length=1, max_length=6)


class Rating(BaseModel):
    fidelity: str
    grouping: str
    curiosity: Literal["strong", "mixed", "weak"] | None = None
    answers: list[str]
    concepts: list[str]
    dependencies: list[str]
    evidence: str = Field(default="", max_length=4000)


def count_source_pages(path):
    extension = Path(path).suffix.casefold()
    if extension == ".pptx":
        from pptx import Presentation
        return len(Presentation(str(path)).slides)
    if extension == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise ValueError("Encrypted PDFs are not supported.")
        return len(reader.pages)
    if extension == ".ppt":
        from app.pipeline.extract import extract
        return max((unit["slide"] for unit in extract(path)[0]), default=0)
    if extension == ".docx":
        return 1
    raise ValueError("Choose a PowerPoint, PDF, or Word file.")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, item):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    temp.write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def private_output(root, owner):
    return root / str(owner)


def benchmark_outputs(root, owner, legacy_root=None, *, all_accounts=False):
    outputs = [private_output(root, owner), root]
    if legacy_root is not None:
        outputs.extend((private_output(legacy_root, owner), legacy_root.parent))
    if all_accounts:
        for directory in (root, legacy_root):
            if directory is not None and directory.is_dir():
                outputs.extend(path for path in sorted(directory.iterdir())
                               if re.fullmatch(r"[0-9]+", path.name) and path.is_dir() and not path.is_symlink())
    return list(dict.fromkeys(outputs))


def batch_path(root, owner, batch_id, legacy_root=None, *, all_accounts=False):
    if not re.fullmatch(r"[a-f0-9]{12}", batch_id):
        raise HTTPException(404, "Benchmark not found.")
    for output in benchmark_outputs(root, owner, legacy_root, all_accounts=all_accounts):
        path = output / "benchmarks" / batch_id
        if path.is_dir():
            return path, output
    raise HTTPException(404, "Benchmark not found.")


def batch_summary(path):
    state_file = path / "job.json"
    if state_file.exists():
        with JOB_LOCK:
            state = read_json(state_file)
            active = path in ACTIVE
        if state["status"] in {"queued", "running"} and not active:
            state.update(status="interrupted", message="The server stopped before this benchmark finished.")
        return state
    rows = read_json(path / "results.json")
    row = rows[0]
    return {"id": path.name, "status": "finished", "source_name": row["source_name"],
            "slides": row["slides"], "model": row["benchmark_model"], "provider": row["benchmark_provider"],
            "created_at": row["started_at"],
            "methods": sorted({r["approach"] for r in rows if r["phase"] == "methods"})}


def validate_benchmark(settings):
    if settings.last_slide < settings.first_slide:
        raise HTTPException(400, "Last page/slide must be at or after the first page/slide.")
    if any(method not in APPROACHES for method in settings.methods) or len(set(settings.methods)) != len(settings.methods):
        raise HTTPException(400, "Choose valid methods once each.")
    if settings.methods == ["local"]:
        return
    if not llm.providers_status().get(settings.provider):
        raise HTTPException(400, "Choose a provider with a configured key.")
    model = settings.model.strip()
    if (not re.fullmatch(r"[A-Za-z0-9_.:-]+(?:/[A-Za-z0-9_.:-]+)*", model)
            or model in {"openrouter/free", "openrouter/auto"}
            or (settings.provider == "gemini" and "/" in model)):
        raise HTTPException(400, "Enter an explicit model ID to pin the benchmark.")
    if settings.provider == "openrouter" and not re.fullmatch(r"[A-Za-z0-9_./-]{1,100}", settings.endpoint):
        raise HTTPException(400, "Enter one OpenRouter provider endpoint.")


def execute_job(path, deck, args, state):
    def save_source(source):
        units, _, visuals, warning = source
        write_json(path / "source.json", {"units": units, "visuals": visuals, "warning": warning})

    def on_run(row):
        state["completed"] += 1
        outcome = row["status"].replace("_", " ")
        state.update(message=f"{row['approach']} · {outcome}", retry_at=None)
        with JOB_LOCK:
            write_json(path / "job.json", state)

    def on_provider_wait(provider, delay, reason):
        with JOB_LOCK:
            state.update(llm.provider_progress(provider, delay, reason))
            write_json(path / "job.json", state)

    try:
        state.update(status="running", message="Reading the selected slides…")
        with JOB_LOCK:
            write_json(path / "job.json", state)
        _, rows = run(args, benchmark_id=state["id"], source_name=state["source_name"],
                      on_source=save_source, on_run=on_run, on_provider_wait=on_provider_wait)
        blocked = sum(row["status"] == "provider_unavailable" for row in rows)
        failed = sum(row["status"] == "failed" for row in rows)
        parts = [f"{len(rows)} results"]
        if blocked:
            parts.append(f"{blocked} provider unavailable")
        if failed:
            parts.append(f"{failed} method errors")
        state.update(status="finished", message=" · ".join(parts), retry_at=None)
    except (OSError, ValueError) as exc:
        state.update(status="failed", message=f"Could not read or benchmark those slides. {exc}")
    except Exception:
        LOGGER.exception("Evaluation benchmark %s stopped", state["id"])
        state.update(status="failed", message="The benchmark stopped. Check the PowerPoint file and try again.")
    finally:
        try:
            if state["status"] == "finished" and deck.suffix in REVIEW_FORMATS and deck.is_file():
                deck.replace(path / f"original{deck.suffix}")
            else:
                deck.unlink(missing_ok=True)
        finally:
            with JOB_LOCK:
                try:
                    write_json(path / "job.json", state)
                finally:
                    ACTIVE.discard(path)


def review_db(root):
    root.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(root / "reviews.sqlite3")
    connection.row_factory = sqlite3.Row
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS review_studies(
            id TEXT PRIMARY KEY, owner INTEGER NOT NULL, created TEXT NOT NULL, manifest TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS review_invites(
            token TEXT PRIMARY KEY, study_id TEXT NOT NULL, label TEXT NOT NULL,
            sequence TEXT NOT NULL, submitted INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS review_ratings(
            token TEXT NOT NULL, task TEXT NOT NULL, rating TEXT NOT NULL, PRIMARY KEY(token, task)
        );
    """)
    return closing(connection)


def get_study(db, study_id, owner):
    row = db.execute("SELECT * FROM review_studies WHERE id=? AND owner=?", (study_id, owner)).fetchone()
    if row is None:
        raise HTTPException(404, "Review study not found.")
    return row, json.loads(row["manifest"])


def get_invite(db, authorization):
    if not authorization.startswith("Bearer "):
        raise HTTPException(404, "Review link not found.")
    invite = db.execute("""
        SELECT review_invites.*, review_studies.owner, review_studies.manifest
        FROM review_invites JOIN review_studies ON review_studies.id = review_invites.study_id
        WHERE token=?
    """, (authorization[7:],)).fetchone()
    if invite is None:
        raise HTTPException(404, "Review link not found.")
    manifest = json.loads(invite["manifest"])
    if manifest.get("kind") == "pairs":
        raise HTTPException(404, "Review link not found.")
    return invite, manifest, json.loads(invite["sequence"])


def source_snapshot(path, row):
    source_file = path / "source.json"
    if source_file.exists():
        return read_json(source_file)
    if SAMPLE.is_file() and hashlib.sha256(SAMPLE.read_bytes()).hexdigest() == row.get("source_sha256"):
        units, _, visuals, warning = extract(SAMPLE, with_visuals=True, slide_range=row["slides"])
        source = {"units": units, "visuals": visuals, "warning": warning}
        write_json(source_file, source)
        return source
    raise HTTPException(400, "This saved run has no source slides for review. Run the deck from the evaluation page.")


def restore_saved_slides(path, row, plan, original=None):
    snapshot = path / "source.json"
    if snapshot.exists():
        plan = fixed_plan(plan, read_json(snapshot))
    pyramid = plan.get("pyramid")
    if not plan.get("slides") and pyramid:
        try:
            source = source_snapshot(path, row)
        except HTTPException as exc:
            if exc.status_code != 400:
                raise
        else:
            plan = {**plan, "slides": make_slides(pyramid, source["units"], source["visuals"]),
                    "visuals": source["visuals"]}
    original = original or path / f'original{Path(row.get("source_name") or "").suffix.casefold()}'
    return {**plan, "visuals": restore_visuals(plan.get("visuals") or [], original, row["slides"])}


def questions(tree):
    content = [{"question": tree["question"], "ids": tree["ids"]}] if tree["ids"] else []
    for child in tree["children"]:
        content.extend(questions(child))
    return content


def count_questions(tree):
    if not isinstance(tree, dict) or not tree.get("question"):
        return 0
    return 1 + sum(count_questions(child) for child in tree.get("children", []))


def review_manifest(root, owner, setup, legacy_root=None, *, all_accounts=False):
    topics, tasks, methods, config = [], {}, None, None
    for topic in setup.topics:
        path, output = batch_path(root, owner, topic.benchmark_id, legacy_root, all_accounts=all_accounts)
        state = batch_summary(path)
        if state["status"] != "finished":
            raise HTTPException(400, "Wait for the selected benchmark to finish.")
        rows = [r for r in read_json(path / "results.json") if r["phase"] == "methods"]
        expected = set(state["methods"])
        current = (rows[0]["benchmark_provider"], rows[0]["benchmark_model"], rows[0]["benchmark_endpoint"],
                   rows[0].get("max_output_tokens"))
        if config is not None and (config != current or methods != expected):
            raise HTTPException(400, "Select benchmarks with the same methods, provider, model, endpoint, and output limit.")
        config, methods = current, expected
        by_repeat = {}
        for row in rows:
            if row["status"] == "success":
                by_repeat.setdefault(row["repeat"], []).append(row)
        complete = next((by_repeat[repeat] for repeat in sorted(by_repeat)
                         if {row["approach"] for row in by_repeat[repeat]} == methods), None)
        if not complete:
            raise HTTPException(400, f"{topic.title} needs a repeat in which every selected method succeeds.")
        source_snapshot(path, rows[0])
        item = topic.model_dump()
        item["slides"] = rows[0]["slides"]
        if output.parent in {root, legacy_root} and re.fullmatch(r"[0-9]+", output.name):
            item["benchmark_owner"] = int(output.name)
        topics.append(item)
        for row in complete:
            tasks[secrets.token_hex(8)] = {"topic": len(topics) - 1, "run": row["run_id"],
                                           "method": row["approach"], "metrics": row}
    return {"title": setup.title, "topics": topics, "tasks": tasks, "model": config[1]}


def plan_for_task(root, owner, manifest, task, legacy_root=None):
    topic = manifest["topics"][task["topic"]]
    path, output = batch_path(root, topic.get("benchmark_owner", owner), topic["benchmark_id"], legacy_root)
    result = read_json(output / f'{task["run"]}.json')
    return topic, result, path


def validate_rating(rating, topic, result):
    for values, expected, allowed in (
        (rating.answers, questions(result["pyramid"]), LEVELS),
        (rating.concepts, topic["concepts"], LEVELS),
        (rating.dependencies, topic["dependencies"], ORDER),
    ):
        if len(values) != len(expected) or set(values) - allowed:
            raise HTTPException(400, "Score every listed item.")
    if rating.grouping not in {"strong", "mixed", "weak"} or rating.fidelity not in {"none", "minor", "major"}:
        raise HTTPException(400, "Choose a grouping and fidelity rating.")
    issue = (rating.grouping != "strong" or rating.fidelity != "none" or rating.curiosity in {"mixed", "weak"} or
             any(value != "full" for value in rating.answers + rating.concepts) or
             any(value != "met" for value in rating.dependencies))
    if issue and not rating.evidence.strip():
        raise HTTPException(400, "Cite a slide ID or question to explain at least one issue.")


def review_results(db, study_id, manifest):
    reviewers = db.execute("SELECT * FROM review_invites WHERE study_id=?", (study_id,)).fetchall()
    if not reviewers or any(not row["submitted"] for row in reviewers):
        raise HTTPException(409, "Results unlock after all reviewers submit.")
    results = []
    for task_id, task in manifest["tasks"].items():
        ratings = db.execute("""
            SELECT label, rating FROM review_ratings JOIN review_invites USING(token)
            WHERE study_id=? AND task=? ORDER BY label
        """, (study_id, task_id)).fetchall()
        details = [{"reviewer": row["label"], **json.loads(row["rating"])} for row in ratings]
        counts = {key: dict(Counter(value for rating in details
                                    for value in (rating[key] if isinstance(rating.get(key), list) else [rating.get(key)])
                                    if value is not None))
                  for key in ("answers", "concepts", "dependencies", "grouping", "fidelity", "curiosity")}
        topic = manifest["topics"][task["topic"]]
        results.append({"topic": topic["title"], "slides": topic["slides"], "method": task["method"],
                        "counts": counts, "ratings": details, "metrics": with_latency_breakdown(task["metrics"])})
    return {"title": manifest["title"], "model": manifest["model"], "results": results}


def build_router(output_root, current_user, legacy_root=lambda: None, uploads=lambda: None):
    router = APIRouter(prefix="/api/evaluation")

    def user_batch(user, batch_id):
        return batch_path(output_root(), user["id"], batch_id, legacy_root(),
                          all_accounts=user.get("dev_admin", False))

    def review_store():
        return review_db(legacy_root() or output_root())

    def pair_store():
        return review_db(output_root() / "slide-reviews")

    @router.get("/config")
    def config(user=Depends(current_user)):
        providers = [{"id": name, "model": llm.os.getenv(*settings["model"])}
                     for name, settings in llm.PROVIDERS.items() if llm.providers_status()[name]]
        return {"providers": providers, "sample": SAMPLE.is_file(), "methods": list(APPROACHES)}

    @router.post("/slide-count")
    def slide_count(file: UploadFile = File(...), user=Depends(current_user)):
        extension = Path(file.filename or "").suffix.casefold()
        if extension not in REVIEW_FORMATS | {".docx"}:
            raise HTTPException(400, "Choose a PowerPoint, PDF, or Word file.")
        payload = file.file.read(MAX_UPLOAD + 1)
        if not payload or len(payload) > MAX_UPLOAD:
            raise HTTPException(400, "Choose a nonempty file under 30 MB.")
        with tempfile.TemporaryDirectory(prefix="deckly-page-count-") as temporary:
            path = Path(temporary) / ("upload" + extension)
            path.write_bytes(payload)
            try:
                count = count_source_pages(path)
            except (OSError, ValueError, KeyError, IndexError) as exc:
                raise HTTPException(400, f"Could not read slide count. {exc}") from exc
        return {"count": count}

    @router.get("/benchmarks")
    def benchmarks(user=Depends(current_user)):
        root = output_root()
        batches = []
        seen = set()
        for base in benchmark_outputs(root, user["id"], legacy_root(), all_accounts=user.get("dev_admin", False)):
            for path in (base / "benchmarks").glob("*"):
                try:
                    if path.name not in seen:
                        batches.append(batch_summary(path))
                        seen.add(path.name)
                except (OSError, ValueError, IndexError):
                    continue
        return {"benchmarks": sorted(batches, key=lambda batch: batch["created_at"], reverse=True)}

    @router.post("/benchmarks", status_code=202)
    def start_benchmark(settings: str = Form(...), file: UploadFile | None = File(None), user=Depends(current_user)):
        try:
            options = BenchmarkSettings.model_validate_json(settings)
        except ValidationError as exc:
            raise HTTPException(400, "Check the slide range, methods, and benchmark settings.") from exc
        validate_benchmark(options)
        retry_wait_limit = llm.rate_limit_wait_budget()
        if options.sample and not SAMPLE.is_file():
            raise HTTPException(404, "The APSP sample is unavailable. Upload a PowerPoint file.")
        extension = Path(file.filename or "").suffix.casefold() if file else ""
        if not options.sample and (file is None or extension not in SUPPORTED_EXTENSIONS):
            raise HTTPException(400, "Choose a .ppt, .pptx, .pdf, or .docx file.")
        if extension == ".docx" and (options.first_slide, options.last_slide) != (1, 1):
            raise HTTPException(400, "DOCX files are processed as one document; use the range 1–1.")
        payload = SAMPLE.read_bytes() if options.sample else file.file.read(MAX_UPLOAD + 1)
        if not payload or len(payload) > MAX_UPLOAD:
            raise HTTPException(400, "Choose a supported file under 30 MB.")
        output = private_output(output_root(), user["id"])
        batch_id = secrets.token_hex(6)
        path = output / "benchmarks" / batch_id
        suffix = ".pptx" if options.sample else extension
        deck = path / f"input{suffix}"
        state = {"id": batch_id, "status": "queued", "source_name": SAMPLE.name if options.sample else Path(file.filename).name,
                 "created_at": utc_now(), "slides": [options.first_slide, options.last_slide],
                 "methods": options.methods, "model": options.model.strip() if options.methods != ["local"] else "Local-only",
                 "provider": options.provider, "total": len(options.methods) * options.repeats
                 + (2 if options.planner_ab and options.methods != ["local"] else 0),
                 "completed": 0, "message": "Waiting to start…"}
        with JOB_LOCK:
            if any(job.parent == path.parent for job in ACTIVE):
                raise HTTPException(409, "A benchmark is already running for this account.")
            path.mkdir(parents=True)
            deck.write_bytes(payload)
            write_json(path / "job.json", state)
            ACTIVE.add(path)
        args = SimpleNamespace(deck=deck, output=output, slides=tuple(state["slides"]), methods=options.methods,
                               provider=options.provider, model=state["model"], endpoint=options.endpoint or None,
                               max_output_tokens=options.max_output_tokens, repeats=options.repeats,
                               planner_ab=options.planner_ab and options.methods != ["local"], timeout=45,
                               retry_wait_limit=retry_wait_limit)
        WORKER.submit(execute_job, path, deck, args, dict(state))
        return state

    @router.get("/benchmarks/{batch_id}")
    def get_benchmark(batch_id: str, user=Depends(current_user)):
        path, output = user_batch(user, batch_id)
        state = batch_summary(path)
        report = path / "results.json"
        rows = read_json(report) if state["status"] == "finished" and report.exists() else []
        counts = {}
        for row in rows:
            run_id = row.get("run_id") if row.get("phase") == "methods" else row.get("tree_run_id")
            if run_id and run_id not in counts:
                try:
                    counts[run_id] = count_questions(read_json(output / f"{run_id}.json").get("pyramid"))
                except (OSError, ValueError):
                    counts[run_id] = None
            row["question_count"] = counts.get(run_id)
        return {**state, "rows": [{**with_latency_breakdown(row), **deepseek_flash_estimate(row)} for row in rows]}

    @router.get("/benchmarks/{batch_id}/results.csv")
    def benchmark_csv(batch_id: str, user=Depends(current_user)):
        path, _ = user_batch(user, batch_id)
        report = path / "results.json"
        if not report.exists() or batch_summary(path)["status"] != "finished":
            raise HTTPException(404, "Benchmark report not found.")
        stream = io.StringIO()
        write_results_csv(stream, read_json(report))
        return Response(stream.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="deckly-benchmark-{batch_id}.csv"'})

    def saved_benchmark_run(batch_id, run_id, user):
        path, output = user_batch(user, batch_id)
        rows = read_json(path / "results.json") if (path / "results.json").exists() else []
        row = next((item for item in rows if item["run_id"] == run_id and item["status"] in {"success", "fallback"}), None)
        if row is None:
            raise HTTPException(404, "Saved plan not found.")
        return path, output, row

    @router.get("/benchmarks/{batch_id}/plan/{run_id}/powerpoint")
    def benchmark_powerpoint(batch_id: str, run_id: str, user=Depends(current_user)):
        path, output, row = saved_benchmark_run(batch_id, run_id, user)
        target = output / f"{run_id}.json"
        if row["phase"] != "methods" or not target.is_file():
            raise HTTPException(404, "This benchmark run has no exported study slides.")
        result = restore_saved_slides(path, row, read_json(target))
        if not result.get("slides"):
            raise HTTPException(404, "This benchmark run has no exported study slides.")
        source = Path(result.get("source_name") or "study-slides").stem
        return powerpoint_download(result, f"{source}-{row['approach']}-{run_id[:8]}.pptx")

    def composition_files(batch_id, run_id, user):
        path, output, row = saved_benchmark_run(batch_id, run_id, user)
        source = output / f"{run_id}.json"
        if row["phase"] != "methods" or not source.is_file():
            raise HTTPException(404, "This run has no study slides.")
        return path, source, row, path / "composition" / run_id

    @router.get("/benchmarks/{batch_id}/plan/{run_id}/composition")
    def composition_status(batch_id: str, run_id: str, user=Depends(current_user)):
        _, _, _, folder = composition_files(batch_id, run_id, user)
        state = folder / "job.json"
        report = folder / "results.json"
        with JOB_LOCK:
            job = read_json(state) if state.exists() else {}
            if folder in COMPOSITION_ACTIVE:
                return {"status": "running", "message": job.get("message", "Composing slides…")}
        if job.get("status") == "failed":
            return job
        if report.exists():
            rows = read_json(report)
            return {"status": "finished", "rows": rows,
                    "current_layout": all(row.get("composition_revision") == COMPOSITION_REVISION for row in rows)}
        if job.get("status") == "running":
            return {"status": "interrupted", "message": "The server stopped during composition."}
        return {"status": "ready"}

    @router.post("/benchmarks/{batch_id}/plan/{run_id}/composition", status_code=202)
    def start_composition(batch_id: str, run_id: str, user=Depends(current_user)):
        path, source, row, folder = composition_files(batch_id, run_id, user)
        provider, model = row["benchmark_provider"], row["benchmark_model"]
        if (not llm.providers_status().get(provider) or not model or model in {"Local-only", "openrouter/free", "openrouter/auto"}
                or (provider == "openrouter" and not row["benchmark_endpoint"])):
            raise HTTPException(400, "Use a benchmark with a configured, pinned model to compare all slide methods.")
        pin = llm.PinnedModel(provider, model, row["benchmark_endpoint"],
                              max_output_tokens=row.get("max_output_tokens"),
                              retry_wait_limit=llm.rate_limit_wait_budget())
        job = folder / "job.json"

        def record(status, message, **progress):
            write_json(job, {"status": status, "message": message, **progress})

        def execute():
            try:
                result = restore_saved_slides(path, row, read_json(source))
                run_composition(result, folder, pin, on_wait=lambda name, delay, reason: record(
                    "running", **llm.provider_progress(name, delay, reason)))
                record("finished", "Slide composition complete.")
            except Exception:
                LOGGER.exception("Slide composition failed for run %s", run_id)
                record("failed", "Could not compare the slide composition methods.")
            finally:
                with JOB_LOCK:
                    COMPOSITION_ACTIVE.discard(folder)

        with JOB_LOCK:
            if folder in COMPOSITION_ACTIVE:
                raise HTTPException(409, "Slide composition is already running for this plan.")
            record("running", "Preparing slide composition…")
            COMPOSITION_ACTIVE.add(folder)
        WORKER.submit(execute)
        return {"status": "running", "message": "Preparing slide composition…"}

    @router.get("/benchmarks/{batch_id}/plan/{run_id}/composition/{artifact}")
    def composition_download(batch_id: str, run_id: str, artifact: str, user=Depends(current_user)):
        _, _, row, folder = composition_files(batch_id, run_id, user)
        report = folder / "results.json"
        if not report.is_file():
            raise HTTPException(404, "Slide composition results are unavailable.")
        if artifact == "results.csv":
            return Response(composition_csv(read_json(report)), media_type="text/csv",
                            headers={"Content-Disposition": 'attachment; filename="deckly-composition.csv"'})
        files = {f"{method}.pptx" for method in COMPOSITION_METHODS}
        if artifact not in files or not any(item.get("artifact") == artifact for item in read_json(report)):
            raise HTTPException(404, "This PowerPoint is unavailable.")
        source_name = Path(row.get("source_name") or "study-slides").stem
        return powerpoint_attachment((folder / artifact).read_bytes(), f"{source_name}-{artifact}")

    @router.get("/benchmarks/{batch_id}/plan/{run_id}")
    def benchmark_plan(batch_id: str, run_id: str, user=Depends(current_user)):
        path, output, row = saved_benchmark_run(batch_id, run_id, user)
        if row["phase"] == "methods":
            plan = read_json(output / f"{run_id}.json")
            plan_text = plan["plan_text"]
        else:
            suffix = f"-{row['max_output_tokens']}" if row["requested_planner"] == "llm" and row.get("max_output_tokens") else ""
            planner_file = path / f"planner-{row['requested_planner']}{suffix}.txt"
            if not planner_file.exists():
                planner_file = path / f"planner-{row['requested_planner']}.txt"
            plan_text = planner_file.read_text(encoding="utf-8")
            tree_path = output / f'{row["tree_run_id"]}.json'
            plan = read_json(tree_path) if tree_path.exists() else {}
        plan = restore_saved_slides(path, row, plan)
        slides = plan.get("slides", [])
        scenes, _ = compose(plan, "rules", {}) if slides else ([], 0)
        return {"plan_text": plan_text, "pyramid": plan.get("pyramid"), "slides": slides,
                "has_study_slides": bool(slides) and row["phase"] == "methods",
                "lesson_slides": lesson_cards(scenes, include_notes=True), "visuals": plan.get("visuals", [])}

    def pair_assets(user, batch_id, run_id, file):
        path, output = user_batch(user, batch_id)
        if batch_summary(path)["status"] != "finished":
            raise HTTPException(409, "Wait for this benchmark to finish.")
        if run_id:
            _, _, row, folder = composition_files(batch_id, run_id, user)
            report = folder / "results.json"
            if not report.is_file():
                raise HTTPException(400, "Benchmark the slide layouts before creating a review.")
            entries = read_json(report)
            if any(entry.get("composition_revision") != COMPOSITION_REVISION for entry in entries):
                raise HTTPException(400, "Rerun the layout benchmark to generate slides with the updated composer.")
            variants = []
            for entry in entries:
                method = entry["method"]
                if method not in COMPOSITION_METHODS or entry["status"] != "success":
                    continue
                artifact = folder / f"{method}.pptx"
                if entry.get("artifact") == artifact.name and artifact.is_file():
                    variants.append((COMPOSITION_METHODS[method], artifact.read_bytes()))

            def make_deck(variant):
                return variant[1]
        else:
            groups = {}
            for row in read_json(path / "results.json"):
                source = output / f'{row.get("run_id")}.json'
                if row["phase"] != "methods" or row["status"] != "success" or not source.is_file():
                    continue
                group = (row["repeat"], row.get("benchmark_provider"), row.get("benchmark_model"),
                         row.get("benchmark_endpoint"), row.get("max_output_tokens"), row.get("source_sha256"),
                         tuple(row["slides"]))
                groups.setdefault(group, {}).setdefault(row["approach"], (row, source))
            best = max(groups.values(), key=lambda group: (len(group), -next(iter(group.values()))[0]["repeat"]),
                       default={})
            if not best:
                raise HTTPException(400, "This benchmark has no successful slide variants.")
            row = next(iter(best.values()))[0]
            variants = [(method, data) for method, data in best.items()]

            def make_deck(variant):
                result_row, source = variant[1]
                plan = restore_saved_slides(path, result_row, read_json(source), original)
                if not plan.get("slides"):
                    raise ValueError("A saved run has no slides to export.")
                return powerpoint_download(plan, "review.pptx").body

        if len(variants) < 2:
            raise HTTPException(400, "A slide review needs two successful variants from the same benchmark repeat or layout comparison.")
        extension = Path(row["source_name"]).suffix.casefold()
        if extension not in REVIEW_FORMATS:
            raise HTTPException(400, "Choose a benchmark of PowerPoint slides or PDF pages.")
        checksum = row.get("source_sha256")
        if not checksum:
            raise HTTPException(400, "This older benchmark lacks a source fingerprint. Rerun it to create a matched review.")
        if file:
            suffix = Path(file.filename or "").suffix.casefold()
            payload = file.file.read(MAX_UPLOAD + 1)
            if (suffix != extension or len(payload) > MAX_UPLOAD or hashlib.sha256(payload).hexdigest() != checksum):
                raise HTTPException(400, "Choose the exact original file used in the benchmark.")
            original = path / f"original{extension}"
            temporary = path / f".original-{secrets.token_hex(8)}{extension}"
            try:
                temporary.write_bytes(payload)
                temporary.replace(original)
            finally:
                temporary.unlink(missing_ok=True)
        else:
            candidates = [path / f"original{extension}", SAMPLE.parent / Path(row["source_name"]).name]
            if user.get("dev_admin") and uploads() is not None:
                candidates.extend(sorted(uploads().glob(f"*{extension}")))
            original = next((candidate for candidate in candidates if candidate.is_file()
                             and hashlib.sha256(candidate.read_bytes()).hexdigest() == checksum), None)
            if original is None:
                raise HTTPException(428, "This older benchmark did not retain the original. Attach the original file once.")
        first, last = row["slides"]
        return f'{Path(row["source_name"]).stem} · slides {first}–{last}', (first, last), original, variants, make_deck

    register_pair_reviews(router, current_user=current_user, store=pair_store,
                          assets_root=lambda: output_root() / "slide-reviews" / "previews",
                          select_assets=pair_assets, get_study=get_study, write_json=write_json)

    @router.get("/reviews")
    def get_reviews(user=Depends(current_user)):
        with review_store() as checklist, pair_store() as pairs:
            rows = [row for db in (checklist, pairs)
                    for row in db.execute("SELECT * FROM review_studies WHERE owner=?", (user["id"],))]
        studies = [(row["id"], json.loads(row["manifest"]))
                   for row in sorted(rows, key=lambda row: row["created"], reverse=True)]
        return {"studies": [{"id": key, "title": manifest["title"], "kind": manifest.get("kind", "checklist")}
                            for key, manifest in studies]}

    @router.post("/reviews", status_code=201)
    def create_review(setup: ReviewSetup, user=Depends(current_user)):
        labels = [name.strip() for name in setup.reviewers]
        if (not setup.title.strip() or any(not label or len(label) > 80 for label in labels)
                or len({label.casefold() for label in labels}) != len(labels)):
            raise HTTPException(400, "Enter a study title and unique reviewer names.")
        if len({topic.benchmark_id for topic in setup.topics}) != len(setup.topics):
            raise HTTPException(400, "Select each benchmark once.")
        for topic in setup.topics:
            if not topic.title.strip() or any(not item.strip() or len(item) > 300
                                               for item in topic.concepts + topic.dependencies):
                raise HTTPException(400, "Use a topic title and short, nonempty checklist items.")
        root = output_root()
        manifest = review_manifest(root, user["id"], setup, legacy_root(), all_accounts=user.get("dev_admin", False))
        study_id = secrets.token_hex(8)
        with review_store() as db, db:
            db.execute("INSERT INTO review_studies VALUES (?, ?, ?, ?)",
                       (study_id, user["id"], utc_now(), json.dumps(manifest)))
            for label in labels:
                order = list(manifest["tasks"])
                random.SystemRandom().shuffle(order)
                db.execute("INSERT INTO review_invites(token, study_id, label, sequence) VALUES (?, ?, ?, ?)",
                           (secrets.token_urlsafe(24), study_id, label, json.dumps(order)))
        return {"id": study_id}

    @router.get("/reviews/{study_id}")
    def review_status(study_id: str, user=Depends(current_user)):
        with review_store() as db:
            row, manifest = get_study(db, study_id, user["id"])
            if manifest.get("kind") == "pairs":
                raise HTTPException(404, "Checklist review not found.")
            invites = db.execute("""
                SELECT label, token, submitted,
                    (SELECT count(*) FROM review_ratings WHERE token=review_invites.token) AS completed
                FROM review_invites WHERE study_id=? ORDER BY label
            """, (row["id"],)).fetchall()
            return {"id": row["id"], "title": manifest["title"], "total": len(manifest["tasks"]),
                    "reviewers": [dict(item) for item in invites]}

    @router.get("/reviews/{study_id}/results")
    def results(study_id: str, user=Depends(current_user)):
        with review_store() as db:
            _, manifest = get_study(db, study_id, user["id"])
            if manifest.get("kind") == "pairs":
                raise HTTPException(404, "Checklist review not found.")
            return review_results(db, study_id, manifest)

    @router.get("/reviews/{study_id}/results.csv")
    def download_results(study_id: str, user=Depends(current_user)):
        result = results(study_id, user)
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(("Topic", "Method", "Reviewer", "Curiosity", "Technical fidelity", "Grouping", "Answerability",
                         "Concepts", "Dependencies", "Evidence"))
        for row in result["results"]:
            for rating in row["ratings"]:
                cells = [row["topic"], row["method"], rating["reviewer"], rating.get("curiosity") or "",
                         rating["fidelity"], rating["grouping"],
                         ", ".join(rating["answers"]), ", ".join(rating["concepts"]),
                         ", ".join(rating["dependencies"]), rating["evidence"]]
                writer.writerow(["'" + cell if cell.lstrip().startswith(("=", "+", "-", "@")) else cell for cell in cells])
        return Response(stream.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="deckly-review.csv"'})

    @router.get("/reviewer")
    def reviewer(authorization: str = Header(default="")):
        with review_store() as db:
            invite, manifest, order = get_invite(db, authorization)
            rated = {row["task"] for row in db.execute("SELECT task FROM review_ratings WHERE token=?", (invite["token"],))}
            return {"title": manifest["title"], "reviewer": invite["label"], "submitted": bool(invite["submitted"]),
                    "tasks": [{"id": key, "topic": manifest["topics"][manifest["tasks"][key]["topic"]]["title"],
                               "topic_index": manifest["tasks"][key]["topic"],
                               "complete": key in rated} for key in order]}

    @router.get("/reviewer/tasks/{task_id}")
    def reviewer_task(task_id: str, preview: bool = False, authorization: str = Header(default="")):
        root = output_root()
        with review_store() as db:
            invite, manifest, order = get_invite(db, authorization)
            if task_id not in order:
                raise HTTPException(404, "Review item not found.")
            task = manifest["tasks"][task_id]
            topic, result, path = plan_for_task(root, invite["owner"], manifest, task, legacy_root())
            if preview:
                return {"plan_text": result["plan_text"], "tree": result["pyramid"]}
            saved = db.execute("SELECT rating FROM review_ratings WHERE token=? AND task=?",
                               (invite["token"], task_id)).fetchone()
            return {"title": topic["title"], "slides": topic["slides"], "concepts": topic["concepts"],
                    "dependencies": topic["dependencies"], "plan_text": result["plan_text"],
                    "tree": result["pyramid"], "questions": questions(result["pyramid"]),
                    "source": read_json(path / "source.json"), "rating": json.loads(saved["rating"]) if saved else None}

    @router.put("/reviewer/tasks/{task_id}")
    def save_rating(task_id: str, rating: Rating, authorization: str = Header(default="")):
        root = output_root()
        with review_store() as db, db:
            db.execute("BEGIN IMMEDIATE")
            invite, manifest, order = get_invite(db, authorization)
            if task_id not in order:
                raise HTTPException(404, "Review item not found.")
            if invite["submitted"]:
                raise HTTPException(409, "This review has already been submitted.")
            topic, result, _ = plan_for_task(root, invite["owner"], manifest, manifest["tasks"][task_id], legacy_root())
            validate_rating(rating, topic, result)
            db.execute("INSERT OR REPLACE INTO review_ratings VALUES (?, ?, ?)",
                       (invite["token"], task_id, rating.model_dump_json()))
        return {"saved": True}

    @router.post("/reviewer/submit")
    def submit_review(authorization: str = Header(default="")):
        with review_store() as db, db:
            db.execute("BEGIN IMMEDIATE")
            invite, _, order = get_invite(db, authorization)
            completed = db.execute("SELECT count(*) FROM review_ratings WHERE token=?", (invite["token"],)).fetchone()[0]
            if completed != len(order):
                raise HTTPException(400, "Save a rating for every plan before submitting.")
            db.execute("UPDATE review_invites SET submitted=1 WHERE token=?", (invite["token"],))
        return {"submitted": True}

    return router
