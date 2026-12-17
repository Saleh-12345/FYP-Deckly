"""Build local chapters, then connect their question trees."""

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from app import llm
from app.metrics import measure
from app.pipeline import hybrid
from app.pipeline.curiosity import opening


MAX_CHAPTER_SLIDES = 10
MIN_CHAPTER_SLIDES = 3
SECTION_TITLE = re.compile(r"^\s*(?:chapter|part|section|module|unit)\s+(?:\d+|[ivxlcdm]+)\b", re.I)


def _chapters(units):
    slides = hybrid._source_slides(units)
    by_slide = {slide.number: [] for slide in slides}
    for unit in units:
        by_slide[unit["slide"]].append(unit)
    profiles = [hybrid.terms(slide.profile) for slide in slides]

    def section_start(index):
        title = slides[index].title
        return bool(SECTION_TITLE.match(title) and title.casefold() != slides[index - 1].title.casefold())

    def boundary(index):
        previous, following = profiles[index - 1:index + 1]
        similarity = len(previous & following) / max(1, len(previous | following))
        return (section_start(index), 1 - similarity, index)

    start = 0
    while start < len(slides):
        earliest = start + MIN_CHAPTER_SLIDES
        latest = min(start + MAX_CHAPTER_SLIDES, len(slides) - MIN_CHAPTER_SLIDES)
        if len(slides) - start > MAX_CHAPTER_SLIDES:
            end = max(range(earliest, latest + 1), key=boundary)
        else:
            end = next((index for index in range(earliest, latest + 1) if section_start(index)), len(slides))
        yield [unit for slide in slides[start:end] for unit in by_slide[slide.number]]
        start = end


def _chapter_tree(units, stats):
    try:
        return hybrid.build_pyramid(units, stats), None
    except (llm.ProviderUnavailable, llm.ModelMismatch):
        raise
    except llm.LLMError as exc:
        previous_groups = stats.get("group_count", 0)
        tree = hybrid.build_local_pyramid(units, stats)
        stats["group_count"] += previous_groups
        return tree, str(exc)


def _parallel_chapters(chapters, workers, stats):
    # Independent timings and contexts keep provider pins and retry budgets intact.
    budget = llm.PINNED.get().retry_wait_limit if llm.PINNED.get() else llm.rate_limit_wait_budget()
    child_stats = [{"rate_limit_wait_budget": budget / len(chapters), "_timeline": [],
                    "on_provider_wait": stats.get("on_provider_wait"),
                    "_stage": {"name": "chapter_generation", "child_seconds": 0.0}}
                   for _ in chapters]

    def build(units, child):
        started = time.perf_counter()
        try:
            return _chapter_tree(units, child)
        finally:
            child["_window"] = (started, time.perf_counter())

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            tasks = [pool.submit(copy_context().run, build, units, child)
                     for units, child in zip(chapters, child_stats)]
            return [task.result() for task in tasks]
    finally:
        work, wall = _parallel_retry_time(child_stats)
        stats.update(parallel_retry_work_seconds=work, parallel_retry_wall_seconds=wall)
        for child in child_stats:
            for key in ("requests", "retry_waits"):
                stats.setdefault(key, []).extend({**record, "chapter_stage": record.get("stage"),
                                                  "stage": "chapter_generation"}
                                                 for record in child.get(key, []))
            for key in ("calls", "tokens", "cache_hits", "group_count"):
                stats[key] = stats.get(key, 0) + child.get(key, 0)
            for provider in child.get("providers", []):
                if provider not in stats.setdefault("providers", []):
                    stats["providers"].append(provider)
        stats["requests"].sort(key=lambda request: request["started_at"])


def _parallel_retry_time(children):
    """Count only time when every active chapter was waiting or making a failed request."""
    events = []
    work = 0
    for child in children:
        start, end = child["_window"]
        events.extend(((start, 1, 0), (end, -1, 0)))
        for start, end, request in child["_timeline"]:
            if request is None or request["status"] != "success":
                events.extend(((start, 0, 1), (end, 0, -1)))
                work += end - start
    wall = active = blocked = 0
    previous = events[0][0]
    for point, running, waiting in sorted(events):
        if active and active == blocked:
            wall += point - previous
        active += running
        blocked += waiting
        previous = point
    return round(work, 4), round(wall, 4)


def _connect(units, chapters, trees, stats):
    question, setup = opening(units)
    summaries = [{"id": f"C{index}", "slides": [chapter[0]["slide"], chapter[-1]["slide"]],
                  "topic": (chapter[0].get("title") or "")[:100],
                  "question": tree["question"][:160],
                  "next_questions": [child["question"][:110] for child in tree["children"][:2]]}
                 for index, (chapter, tree) in enumerate(zip(chapters, trees), 1)]
    expected_ids = [summary["id"] for summary in summaries]

    def valid(value):
        if (not isinstance(value, dict) or not isinstance(value.get("question"), str)
                or not value["question"].strip().endswith("?")):
            return False
        entries = value.get("chapters")
        return (isinstance(entries, list) and len(entries) == len(expected_ids)
                and all(isinstance(entry, dict) and entry.get("id") == uid
                        and isinstance(entry.get("question"), str) and entry["question"].strip().endswith("?")
                        for entry, uid in zip(entries, expected_ids)))

    if stats["chapter_fallback_count"] < len(chapters):
        prompt = llm.prompt("connect_chapters.txt", CHAPTERS=json.dumps(summaries, ensure_ascii=False, separators=(",", ":")))
        try:
            with measure(stats, "chapter_synthesis"):
                if llm.prompt_exceeds_budget(prompt):
                    raise llm.PromptTooLarge("The chapter summaries exceed the configured prompt budget.")
                answer = llm.ask_json(prompt, "small", stats, validate=valid)
                if not valid(answer):
                    raise llm.LLMError("The chapter connection did not account for each chapter in order.")
            question = answer["question"]
            proposed_setup = answer.get("setup")
            if isinstance(proposed_setup, str) and proposed_setup.strip():
                setup = proposed_setup
            trees = [{**tree, "question": entry["question"]} for tree, entry in zip(trees, answer["chapters"])]
        except (llm.ProviderUnavailable, llm.ModelMismatch):
            raise
        except llm.LLMError as exc:
            stats["chapter_synthesis_fallback"] = str(exc)
    else:
        stats["chapter_synthesis_fallback"] = "All chapters used local grouping."
    return {"question": question, "setup": setup, "ids": [], "children": trees}


def build_pyramid(units, stats):
    with measure(stats, "chapter_segmentation"):
        chapters = list(_chapters(units))
    try:
        requested = int(os.getenv("DECKLY_CHAPTER_WORKERS", "1"))
    except ValueError:
        requested = 1
    workers = min(max(1, requested), 4, len(chapters))
    stats.update(chapter_count=len(chapters), chapter_workers=workers)
    with measure(stats, "chapter_generation"):
        results = (_parallel_chapters(chapters, workers, stats) if workers > 1
                   else [_chapter_tree(chapter, stats) for chapter in chapters])
    trees = [tree for tree, _ in results]
    failures = [error for _, error in results if error]
    stats["chapter_fallback_count"] = len(failures)
    if failures:
        stats["chapter_fallback_reason"] = failures[0]
    return trees[0] if len(trees) == 1 else _connect(units, chapters, trees, stats)
