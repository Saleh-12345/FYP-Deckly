"""Quick slide reviews using private, rendered snapshots of the actual decks."""

import csv
import io
import json
import logging
import random
import secrets
import shutil
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from pypdf import PdfReader

from evaluation.run_all import utc_now


METRICS = ("engagement", "clarity", "study_preference")
ORIGINAL = "original"
FORMATS = {".ppt", ".pptx", ".pdf"}
WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="deckly-slide-review")
LOGGER = logging.getLogger(__name__)


class Vote(BaseModel):
    engagement: str
    clarity: str
    study_preference: str
    comment: str = Field(default="", max_length=750)


def rasterize(source, target, tools, selected_pages=None):
    """Render visible slides without exposing filenames, speaker notes or Office metadata."""
    office, poppler = tools
    target.mkdir()
    with TemporaryDirectory() as temporary:
        work = Path(temporary)
        pdf = source
        if source.suffix != ".pdf":
            # Include hidden source slides so the PDF lines up with PowerPoint's slide indices.
            export = 'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}'
            subprocess.run([office, f"-env:UserInstallation={(work / 'profile').as_uri()}",
                            "--headless", "--convert-to", export, "--outdir", str(work), str(source.resolve())],
                           check=True, capture_output=True, timeout=120)
            pdf = work / f"{source.stem}.pdf"
        with pdf.open("rb") as stream:
            total = len(PdfReader(stream).pages)
        first, last = selected_pages or (1, total)
        if not 1 <= first <= last <= total:
            raise ValueError("The rendered source does not contain the benchmarked slide range.")
        subprocess.run([poppler, "-f", str(first), "-l", str(last), "-scale-to", "1440",
                        "-png", str(pdf.resolve()), str(target / "page")],
                       check=True, capture_output=True, timeout=180)
    pages = sorted(target.glob("page-*.png"), key=lambda page: int(page.stem.rsplit("-", 1)[-1]))
    if len(pages) != last - first + 1:
        raise ValueError("Some slides could not be rendered.")
    for number, page in enumerate(pages, 1):
        page.rename(target / f"{number}.png")
    return len(pages)


def assignment(manifest, index, token):
    generated = manifest["generated"]
    matchups = manifest["matchups"]
    count = min(2, len(matchups))
    pairs = [matchups[(index * count + slot) % len(matchups)] for slot in range(count)]
    rng = random.Random(token)
    rng.shuffle(pairs)
    pairs.insert(0, [ORIGINAL, generated[index % len(generated)]])
    order = {}
    for pair in pairs:
        sides = list(pair)
        rng.shuffle(sides)
        order[secrets.token_hex(8)] = sides
    return order


def pending_pairs(order, completed):
    return sorted((task for task in order if task not in completed), key=lambda task: ORIGINAL not in order[task])


def register_pair_reviews(router, *, current_user, store, assets_root, select_assets, get_study, write_json):
    def study_dir(study_id):
        return assets_root() / study_id

    def render_state(study_id, *, running=False):
        state = study_dir(study_id) / "render.json"
        if state.is_file():
            value = json.loads(state.read_text(encoding="utf-8"))
            if value["status"] != "rendering" or running:
                return value
        return {"status": "rendering"} if running else {"status": "unavailable"}

    def render(folder, variants, original, slide_range, tools, make_deck):
        progress = folder / "render.json"
        try:
            with TemporaryDirectory() as temporary:
                work = Path(temporary)
                decks = {ORIGINAL: original}
                for key, artifact in variants.items():
                    deck = work / f"{key}.pptx"
                    deck.write_bytes(make_deck(artifact))
                    decks[key] = deck
                counts = {}
                with ThreadPoolExecutor(max_workers=3) as conversion:
                    pending = {
                        conversion.submit(rasterize, source, folder / key, tools,
                                          slide_range if key == ORIGINAL else None): key
                        for key, source in decks.items()
                    }
                    write_json(progress, {"status": "rendering", "rendered": 0, "decks": len(decks)})
                    for task in as_completed(pending):
                        counts[pending[task]] = task.result()
                        write_json(progress, {"status": "rendering", "rendered": len(counts), "decks": len(decks)})
            write_json(progress, {"status": "ready", "counts": counts})
        except Exception:
            LOGGER.exception("Could not render slide review %s", folder.name)
            for key in (ORIGINAL, *variants):
                target = folder / key
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
            write_json(progress, {"status": "failed",
                                  "message": "A deck could not be rendered. Check the original file and try creating the review again."})
        finally:
            active.discard(folder.name)

    def participant(db, authorization):
        token = authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else ""
        session = db.execute("""
            SELECT i.*, s.manifest FROM review_invites i
            JOIN review_studies s ON s.id=i.study_id WHERE token=?
        """, (token,)).fetchone()
        if session:
            manifest = json.loads(session["manifest"])
            if manifest.get("kind") == "pairs":
                return session, json.loads(session["sequence"])
        raise HTTPException(404, "This review session could not be found.")

    active = set()

    @router.post("/benchmarks/{batch_id}/pair-review", status_code=202)
    def create(batch_id: str, run_id: str = Form(default=""), file: UploadFile | None = File(None),
               execution: str = Form(default=""), user=Depends(current_user)):
        args = (user, batch_id, run_id, file)
        title, slide_range, original, variants, make_deck = (
            select_assets(*args, execution) if execution else select_assets(*args)
        )
        office = shutil.which("soffice") or shutil.which("libreoffice")
        poppler = shutil.which("pdftoppm")
        if not office or not poppler:
            raise HTTPException(503, "Slide reviews require LibreOffice and Poppler (pdftoppm) on the server.")
        study_id = secrets.token_hex(16)
        folder = study_dir(study_id)
        folder.mkdir(parents=True)
        artifacts = {secrets.token_hex(8): artifact for artifact in variants}
        generated = list(artifacts)
        random.SystemRandom().shuffle(generated)
        matchups = list(combinations(generated, 2))
        random.SystemRandom().shuffle(matchups)
        manifest = {
            "kind": "pairs", "title": title, "slides": slide_range, "share": secrets.token_urlsafe(24),
            "generated": generated, "matchups": matchups, "batch_id": batch_id, "run_id": run_id,
            "labels": {ORIGINAL: "Original", **{key: artifact[0] for key, artifact in artifacts.items()}},
        }
        with store() as db, db:
            db.execute("INSERT INTO review_studies VALUES (?, ?, ?, ?)",
                       (study_id, user["id"], utc_now(), json.dumps(manifest)))
        active.add(study_id)
        WORKER.submit(render, folder, artifacts, original, slide_range, (office, poppler), make_deck)
        return {"id": study_id}

    def owner_view(study_id, owner, include_votes=False):
        with store() as db:
            _, manifest = get_study(db, study_id, owner)
            if manifest.get("kind") != "pairs":
                raise HTTPException(404, "Slide review not found.")
            counts = db.execute("""
                SELECT COUNT(*) AS started, COALESCE(SUM(submitted), 0) AS finished
                FROM review_invites WHERE study_id=?
            """, (study_id,)).fetchone()
            result = {"title": manifest["title"], "batch_id": manifest["batch_id"], "slides": manifest["slides"],
                      **render_state(study_id, running=study_id in active), **dict(counts)}
            if result["status"] in {"ready", "rendering"}:
                result["share"] = manifest["share"]
            if not include_votes:
                return result
            labels = manifest["labels"]
            votes = []
            rows = db.execute("""
                SELECT i.label, i.sequence, r.task, r.rating FROM review_invites i
                JOIN review_ratings r USING(token)
                WHERE i.study_id=? AND i.submitted=1 ORDER BY i.rowid, r.rowid
            """, (study_id,)).fetchall()
            for row in rows:
                sides = json.loads(row["sequence"])[row["task"]]
                vote = json.loads(row["rating"])
                group = "Original vs variant" if ORIGINAL in sides else "Variant vs variant"
                votes.append({"reviewer": row["label"], "group": group, "slide_a": labels[sides[0]],
                              "slide_b": labels[sides[1]], **{key: labels.get(vote[key], "Tie") for key in METRICS},
                              "comment": vote["comment"], "_pair": tuple(sorted(sides))})
            grouped = defaultdict(list)
            for vote in votes:
                grouped[vote.pop("_pair")].append(vote)
            result["summary"] = [
                {"group": group[0]["group"], "first": labels[pair[0]], "second": labels[pair[1]], "votes": len(group),
                 **{key: dict(Counter(vote[key] for vote in group)) for key in METRICS}}
                for pair, group in grouped.items()
            ]
            return {**result, "votes": votes}

    @router.get("/pair-reviews/{study_id}")
    def status(study_id: str, user=Depends(current_user)):
        return owner_view(study_id, user["id"], include_votes=True)

    @router.get("/pair-reviews/{study_id}/results.csv")
    def export(study_id: str, user=Depends(current_user)):
        result = owner_view(study_id, user["id"], include_votes=True)
        columns = ["reviewer", "group", "slide_a", "slide_b", *METRICS, "comment"]
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["benchmark_id", "section", *columns])
        for vote in result["votes"]:
            cells = [result["batch_id"], result["title"], *(vote[key] for key in columns)]
            writer.writerow(["'" + cell if cell.lstrip().startswith(("=", "+", "-", "@")) else cell for cell in cells])
        return Response(buffer.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="deckly-slide-review.csv"'})

    def shared_study(db, study_id, authorization):
        row = db.execute("SELECT manifest FROM review_studies WHERE id=?", (study_id,)).fetchone()
        manifest = json.loads(row["manifest"]) if row else {}
        share = manifest.get("share")
        if not share or not secrets.compare_digest(authorization.encode(), f"Bearer {share}".encode()):
            raise HTTPException(404, "This slide review link could not be found.")
        return manifest

    @router.get("/pair-reviewer/{study_id}/availability")
    def availability(study_id: str, authorization: str = Header(default="")):
        with store() as db:
            shared_study(db, study_id, authorization)
        return {"status": render_state(study_id, running=study_id in active)["status"]}

    @router.post("/pair-reviewer/{study_id}/join", status_code=201)
    def join(study_id: str, authorization: str = Header(default="")):
        with store() as db, db:
            db.execute("BEGIN IMMEDIATE")
            manifest = shared_study(db, study_id, authorization)
            if render_state(study_id)["status"] != "ready":
                raise HTTPException(409, "The slides are still being prepared.")
            count = db.execute("SELECT count(*) FROM review_invites WHERE study_id=?", (study_id,)).fetchone()[0]
            token = secrets.token_urlsafe(24)
            db.execute("INSERT INTO review_invites(token, study_id, label, sequence) VALUES (?, ?, ?, ?)",
                       (token, study_id, f"Reviewer {count + 1}", json.dumps(assignment(manifest, count, token))))
        return {"token": token}

    @router.get("/pair-reviewer")
    def reviewer(authorization: str = Header(default="")):
        with store() as db:
            invite, order = participant(db, authorization)
            completed = {row["task"] for row in db.execute("SELECT task FROM review_ratings WHERE token=?",
                                                           (invite["token"],))}
        counts = render_state(invite["study_id"])["counts"]
        # Bring the baseline forward for existing invitations with an unanswered original pair.
        pending = pending_pairs(order, completed)
        return {"completed": len(completed), "total": len(order), "submitted": bool(invite["submitted"]),
                "pairs": [{"id": task, "pages": [counts[asset] for asset in order[task]]}
                          for task in pending]}

    @router.get("/pair-reviewer/{task_id}/slide/{side}/{page}")
    def slide(task_id: str, side: int, page: int, authorization: str = Header(default="")):
        with store() as db:
            invite, order = participant(db, authorization)
        if task_id not in order or side not in (0, 1) or page < 1:
            raise HTTPException(404, "Slide not found.")
        path = study_dir(invite["study_id"]) / order[task_id][side] / f"{page}.png"
        if not path.is_file():
            raise HTTPException(404, "Slide not found.")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, no-store"})

    @router.put("/pair-reviewer/{task_id}")
    def vote(task_id: str, vote: Vote, authorization: str = Header(default="")):
        with store() as db, db:
            db.execute("BEGIN IMMEDIATE")
            invite, order = participant(db, authorization)
            if task_id not in order:
                raise HTTPException(404, "This comparison could not be found.")
            completed = {row["task"] for row in db.execute("SELECT task FROM review_ratings WHERE token=?",
                                                           (invite["token"],))}
            if task_id in completed:
                return {"saved": True}
            if task_id != pending_pairs(order, completed)[0]:
                raise HTTPException(409, "Finish the current comparison first.")
            choices = {"a": order[task_id][0], "b": order[task_id][1], "tie": "tie"}
            if any(getattr(vote, key) not in choices for key in METRICS):
                raise HTTPException(400, "Choose A, B or a tie for each question.")
            result = {key: choices[getattr(vote, key)] for key in METRICS}
            result["comment"] = vote.comment.strip()
            db.execute("INSERT INTO review_ratings VALUES (?, ?, ?)",
                       (invite["token"], task_id, json.dumps(result)))
            if len(completed) + 1 == len(order):
                db.execute("UPDATE review_invites SET submitted=1 WHERE token=?", (invite["token"],))
        return {"saved": True}
