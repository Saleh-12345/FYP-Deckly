"""Group source slides locally and let the model write the question hierarchy."""
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from app import llm
from app.metrics import measure
from app.pipeline.check_ids import items
from app.pipeline.curiosity import opening, question_for
from app.pipeline.extract import MATH


EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
MAX_GROUP_SLIDES = 4
EVIDENCE_CHARS = 360
STOP_WORDS = set("a an and are as at by for from how in is it of on or that the this to what when which with".split())


@dataclass
class Slide:
    number: int
    title: str
    ids: list[str]
    excerpts: list[str]

    @property
    def profile(self):
        return f"{self.title}\n{' '.join(self.excerpts)[:EVIDENCE_CHARS]}"


@lru_cache(maxsize=1)
def _encoder():
    from fastembed import TextEmbedding

    return TextEmbedding(EMBEDDING_MODEL, cache_dir=str(llm.CACHE_DIR / "embeddings"), threads=2)


def embed(texts, stats):
    stats["embedding_model"] = EMBEDDING_MODEL
    with measure(stats, "embedding"):
        try:
            return list(_encoder().embed(texts, batch_size=32))
        except Exception as exc:
            raise llm.LLMError(f"Could not initialize or run {EMBEDDING_MODEL}: {exc}") from exc


def terms(text):
    return set(re.findall(r"[^\W_]{2,}", text.casefold())) - STOP_WORDS


def _source_slides(units):
    by_slide = defaultdict(list)
    for unit in units:
        by_slide[unit["slide"]].append(unit)
    slides = []
    for number, entries in by_slide.items():
        title = next((u["title"] for u in entries if u.get("title")), f"Slide {number}")
        fragments = [line.strip() for entry in entries for line in entry["text"].splitlines()]
        excerpts = list(dict.fromkeys(line[:240] for line in fragments
                                      if len(line.split()) >= 3 and line != title and not line.startswith("[")))
        # A recurring formula can be buried in a densely laid-out slide.
        excerpts.sort(key=lambda line: not bool(MATH.search(line)))
        slides.append(Slide(number, title, [entry["id"] for entry in entries], excerpts[:8]))
    return slides


def _group(slides, vectors):
    groups = [[slides[0]]]
    for i, slide in enumerate(slides[1:], 1):
        if vectors is None:
            left = terms(slides[i - 1].profile)
            right = terms(slide.profile)
            similar = len(left & right) / max(1, len(left | right)) >= 0.18
        else:
            similar = float(vectors[i - 1] @ vectors[i]) >= 0.50
        if len(groups[-1]) < MAX_GROUP_SLIDES and similar:
            groups[-1].append(slide)
        else:
            groups.append([slide])
    return groups


def _evidence(fragments):
    selected = []
    remaining = EVIDENCE_CHARS
    for fragment in dict.fromkeys(fragments):
        if len(fragment) + 2 <= remaining:
            selected.append(fragment)
            remaining -= len(fragment) + 2
        if len(selected) >= 3:
            break
    return " | ".join(selected)


def _retrieved_evidence(groups, slides, stats):
    # Index the uploaded deck section only. Retrieval can supply cross-references
    # while the original grouping still owns every source ID exactly once.
    passages = [(slide.number, text) for slide in slides for text in slide.excerpts]
    if not passages:
        return [""] * len(groups)
    queries = [" ".join(slide.title for slide in group) for group in groups]
    vectors = embed(queries + [text for _, text in passages], stats)
    passage_vectors = vectors[len(queries):]
    passage_terms = [terms(text) for _, text in passages]
    evidence = []
    for group, query, vector in zip(groups, queries, vectors):
        slides_in_group = {slide.number for slide in group}
        keywords = terms(query)
        scored = []
        for (number, text), passage_vector, words in zip(passages, passage_vectors, passage_terms):
            lexical = len(keywords & words) / max(1, len(keywords))
            score = 0.7 * float(vector @ passage_vector) + 0.3 * lexical
            if number in slides_in_group:
                score += 0.12
            scored.append((score, f"[Slide {number}] {text}"))
        evidence.append(_evidence(text for _, text in sorted(scored, reverse=True)))
    return evidence


def _has_hierarchy(value, group_ids):
    def contains_group(node):
        return isinstance(node, dict) and (
            any(isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"] in group_ids
                for entry in items(node.get("groups")))
            or any(contains_group(branch) for branch in items(node.get("children")))
        )

    return (isinstance(value, dict) and isinstance(value.get("question"), str)
            and bool(value["question"].strip()) and contains_group(value))


def _hydrate(answer, groups):
    remaining = {
        f"G{i}": (i, {"question": question_for(group[0].title, group[0].profile.casefold()),
                      "ids": [uid for s in group for uid in s.ids], "children": []})
        for i, group in enumerate(groups, 1)
    }
    def place_groups(branch):
        children = []
        for entry in items(branch.get("groups")):
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                continue
            placement = remaining.pop(entry["id"], None)
            if placement:
                order, node = placement
                question = entry.get("question")
                if isinstance(question, str) and question.strip():
                    node["question"] = question.strip()
                children.append((order, node))
        for subbranch in items(branch.get("children")):
            if not isinstance(subbranch, dict):
                continue
            placements = place_groups(subbranch)
            if placements:
                children.append((min(order for order, _ in placements),
                                 {"question": str(subbranch.get("question") or "What connects these ideas?"),
                                  "ids": [], "children": [node for _, node in placements]}))
        return children

    branches = place_groups(answer)
    if remaining:
        branches.extend(remaining.values())
        branches.sort(key=lambda item: item[0])
    return {"question": answer["question"], "setup": answer.get("setup"),
            "ids": [], "children": [node for _, node in branches]}


def _build(units, stats, *, semantic=False, retrieval=False, local=False):
    with measure(stats, "local_grouping"):
        slides = _source_slides(units)
        vectors = embed([slide.profile for slide in slides], stats) if semantic else None
        groups = _group(slides, vectors)
    if local:
        stats["group_count"] = len(groups)
        question, setup = opening(units)
        return _hydrate({"question": question, "setup": setup}, groups)
    with measure(stats, "evidence_selection"):
        evidence = _retrieved_evidence(groups, slides, stats) if retrieval else [
            _evidence(text for slide in group for text in slide.excerpts) for group in groups]
        descriptions = []
        for i, (group, excerpt) in enumerate(zip(groups, evidence), 1):
            titles = "; ".join(slide.title[:120] for slide in group)
            descriptions.append(f"G{i} (slides {group[0].number}–{group[-1].number}): {titles}\nEvidence: {excerpt}")
        prompt = llm.prompt("hybrid.txt", GROUPS="\n\n".join(descriptions))
    with measure(stats, "model_hierarchy"):
        if llm.prompt_exceeds_budget(prompt):
            raise llm.PromptTooLarge("The group descriptions exceed the configured prompt budget.")
        group_ids = {f"G{i}" for i in range(1, len(groups) + 1)}
        answer = llm.ask_json(prompt, "small", stats, validate=lambda value: _has_hierarchy(value, group_ids))
    stats["group_count"] = stats.get("group_count", 0) + len(groups)
    return _hydrate(answer, groups)


def build_pyramid(units, stats):
    return _build(units, stats)


def build_embedding_pyramid(units, stats):
    return _build(units, stats, semantic=True)


def build_retrieval_pyramid(units, stats):
    return _build(units, stats, semantic=True, retrieval=True)


def build_local_pyramid(units, stats):
    return _build(units, stats, local=True)
