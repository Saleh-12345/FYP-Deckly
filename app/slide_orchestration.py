"""Write an editable lesson from a saved question pyramid and its source evidence."""

import json
import re
from math import ceil
from dataclasses import dataclass, field

from app import llm
from app.metrics import measure

MODES = {
    "single": "Build one coherent teaching narrative. Choose the order of concepts and close the opening question.",
    "hybrid": "Start from the supplied question sequence. Where it helps learning, replace a source section with a diagram, a comparison, or a concrete example.",
    "teaching": "Build toward a decision or prediction where the evidence supports one. Give the learner a chance to commit, teach the reasoning in the reveal, and use a later slide to transfer it to a new situation.",
}
ROLES = {"explain", "compare", "process", "example", "challenge", "reveal", "recap"}
BODY_WORDS = 64
TITLE_WORDS = 14
PILLAR_WORDS = 8
NUMBER = re.compile(r"(?<!\w)[−-]?\d+(?:[.,]\d+)*(?:%)?")
PART_WORDS, PART_CHARS = 11, 72
CLAUSE_BREAK = re.compile(r"\s+(?:because|so that|so|which|while|whereas|but|by|through)\s+|\s*[,;:—–]\s+|\s+-\s+")
CONTENT_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
COMMON_WORDS = {"the", "and", "for", "with", "your", "you", "are", "this", "that", "from", "into", "will", "its",
                "their", "what", "how", "why", "who", "can", "all", "has", "have", "not", "but", "our", "out"}


@dataclass
class Block:
    text: str
    label: str = ""


@dataclass
class Slide:
    kind: str
    title: str
    sources: list[str]
    blocks: list[Block]
    images: list[str]
    hypothetical: bool
    review: list[tuple[str, str]]
    speaker_notes: str = ""
    pillar: str = ""
    spatial: str = ""
    bridge: dict = field(default_factory=dict)
    overview: dict = field(default_factory=dict)


def _first_field(value, *fields, default=None):
    return next((value[key] for key in fields if value.get(key) is not None), default)


def _list(value):
    return value if isinstance(value, list) else [] if value is None else [value]


def _section_refs(value, sources):
    aliases = {
        uid.upper(): section_id
        for section_id, section in sources.items()
        for uid in section["source"]
    }
    refs = []
    for ref in _list(value):
        if isinstance(ref, dict):
            ref = _first_field(ref, "id", "section", "source_id")
        if isinstance(ref, str):
            ref = ref.strip().strip("[]").strip().upper()
            ref = aliases.get(ref, ref)
        if ref not in refs:
            refs.append(ref)
    return refs


def _story_graph(value, *, title="", bridge=False):
    """A small claim map embedded in a slide: claim -> parts, optionally from a parent claim."""
    if not isinstance(value, dict):
        return {}
    def label(item, limit, chars):
        if isinstance(item, dict):
            item = _first_field(item, "claim", "text", "title", "label")
        return _short_label(item, limit, chars) if isinstance(item, str) and item.strip() else ""
    claim = label(_first_field(value, "claim", "title", "text"), 14, 95) or _short_label(title, 14, 95)
    parts = []
    for item in _list(_first_field(value, "parts", "children", "supports", "points", "then")):
        part = label(item, PART_WORDS, PART_CHARS)
        if part and part.casefold() not in {existing.casefold() for existing in parts}:
            parts.append(part)
    parts = parts[:3]
    if not bridge:
        return {"claim": claim, "parts": parts} if claim and len(parts) >= 2 else {}
    parent = label(_first_field(value, "parent", "from", "main", "parent_claim"), 13, 90)
    link = label(_first_field(value, "link", "relation", "connector", "because", "turn"), 4, 24)
    returns = label(_first_field(value, "return", "returns", "consequence", "therefore"), 16, 100)
    if not parent or not link or not claim or (not parts and not returns):
        return {}
    return {"parent": parent, "link": link, "claim": claim, "parts": parts, "return": returns}


def _normalize_deck(value, sources):
    """Recover the usable teaching content and retain a record of any repairs."""
    raw_slides = _first_field(value, "slides", "deck", "lesson") if isinstance(value, dict) else value
    if raw_slides is None and isinstance(value, dict) and _first_field(value, "title", "headline"):
        raw_slides = [value]
    if isinstance(raw_slides, dict):
        raw_slides = raw_slides.get("slides") or [raw_slides]
    if not isinstance(raw_slides, list):
        return [], 0
    roles = {"explanation": "explain", "comparison": "compare", "workflow": "process",
             "procedure": "process", "worked_example": "example", "prediction": "challenge",
             "case_study": "example", "answer": "reveal", "summary": "recap",
             "introduction": "explain", "opening": "explain"}
    slides = []
    skipped = 0
    for item in raw_slides:
        if isinstance(item, str) and item.strip():
            item = {"body": item}
        if not isinstance(item, dict):
            skipped += 1
            continue
        review = []
        kind = _first_field(item, "kind", "role", "layout", "type", default="explain")
        kind = re.sub(r"[ -]+", "_", kind.strip().casefold()) if isinstance(kind, str) else ""
        kind = roles.get(kind, kind)
        if kind not in ROLES:
            kind = "explain"
            review.append(("layout", "An unknown layout was presented as an explanation."))
        raw_blocks = _list(_first_field(item, "blocks", "body", "content", "points", "bullets"))
        blocks = []
        for block in raw_blocks:
            if isinstance(block, dict):
                text = _first_field(block, "text", "body", "content", "description")
                label = _first_field(block, "label", "heading", "title", default="")
            else:
                text, label = block, ""
            if isinstance(text, str) and text.strip():
                blocks.append(Block(text.strip(), label.strip() if isinstance(label, str) else ""))
        if len(blocks) < len(raw_blocks):
            review.append(("format", "One or more empty or unreadable text blocks were omitted."))
        title = _first_field(item, "title", "headline", "heading", "question")
        title = title.strip() if isinstance(title, str) else ""
        if not title and not blocks:
            skipped += 1
            continue
        if not title:
            title = " ".join(blocks[0].text.split()[:8])
            review.append(("format", "A missing title was taken from the first text block."))
        if kind in {"compare", "process"} and len(blocks) < 2:
            kind = "explain"
            review.append(("layout", "A layout requiring several blocks was presented as an explanation."))
        refs = _section_refs(_first_field(item, "sources", "section_ids", "citations", "source_ids", "source", "section"), sources)
        known = [ref for ref in refs if isinstance(ref, str) and ref in sources]
        unknown = [str(ref) for ref in refs if ref not in known]
        if unknown:
            review.append(("citations", "Unknown source references omitted: " + ", ".join(unknown) + "."))
        if not known:
            review.append(("citations", "This slide has no valid source citation."))
        valid_visuals = {image["id"] for ref in known for image in sources[ref]["images"]}
        images = []
        for image in _list(_first_field(item, "images", "image_ids", "visuals")):
            if isinstance(image, dict):
                image = _first_field(image, "id", "image_id")
            if isinstance(image, str) and image.strip() in valid_visuals:
                if image.strip() not in images:
                    images.append(image.strip())
            else:
                review.append(("images", "An unavailable or uncited image was omitted."))
        if len(images) > 2:
            review.append(("images", "Extra images were omitted to leave room for slide text."))
        hypothetical = _first_field(item, "hypothetical", default=False)
        hypothetical = hypothetical is True or (isinstance(hypothetical, str) and hypothetical.strip().lower() in {"true", "yes"})
        notes = _first_field(item, "speaker_notes", "presenter_notes", "notes")
        notes = "\n".join(note.strip() for note in _list(notes) if isinstance(note, str) and note.strip())
        pillar = item.get("pillar")
        spatial = item.get("spatial")
        bridge = _story_graph(_first_field(item, "bridge"), title=title, bridge=True)
        overview = _story_graph(_first_field(item, "map", "overview", "claim_map", "answer_map"), title=title)
        if bridge:
            overview = {}
        slides.append(Slide(kind, title, known, blocks, images[:2], hypothetical, review, notes,
                            str(pillar).strip() if isinstance(pillar, (str, int)) else "",
                            spatial.strip().lower() if isinstance(spatial, str) else "", bridge, overview))
    return slides, skipped


def _words(text):
    return " ".join(text.split()).split()


def _short_label(text, limit, max_chars=110):
    line = " ".join(_words(text))
    def fits(value):
        return len(_words(value)) <= limit and len(value) <= max_chars
    if fits(line):
        return line
    # A complete leading clause reads better on a slide than a phrase cut off with an ellipsis.
    clause = ""
    for match in CLAUSE_BREAK.finditer(line):
        head = line[:match.start()].rstrip(" .,;:")
        if len(_words(head)) >= 3 and fits(head):
            clause = head
    if clause:
        return clause
    head = " ".join(_words(line)[:limit])
    if len(head) > max_chars:
        head = head[:max_chars + 1].rsplit(" ", 1)[0] or head[:max_chars]
    return head.rstrip(".,;: …") + "…"


def _visible_excerpt(text, limit, max_chars):
    """Keep a complete sentence, never a mid-sentence trailing excerpt."""
    words = _words(text)
    if len(words) <= limit and len(text) <= max_chars:
        return text, False
    sentences = re.split(r"(?<=[.!?])\s+", text)
    if len(sentences) > 1 and len(_words(sentences[0])) >= 5:
        return sentences[0], True
    return text, True


def _visible_evidence(slide):
    """Keep one or two substantive explanatory points; preserve unabridged prose in notes."""
    # Processes and recaps can use three parallel steps. A decision gets its
    # situation plus choices; a normal teaching slide carries two real points.
    maximum = 3 if slide.spatial in {"flow", "timeline", "fork"} else {"process": 3, "recap": 3, "challenge": 4}.get(slide.kind, 2)
    bridged = bool(slide.bridge or slide.overview)
    evidence = []
    remaining = BODY_WORDS
    moved = 0
    for block in slide.blocks:
        label = _short_label(block.label, 5, 42)
        label_changed = label != block.label
        per_point = 22 if slide.kind == "challenge" and not evidence else 26 if bridged else 28
        available = min(per_point, remaining - len(_words(label)))
        text = " ".join(_words(block.text))
        if len(evidence) == maximum or remaining <= 0 or len(_words(label)) > remaining or available < 4:
            moved += 1
            continue
        text, shortened = _visible_excerpt(text, available, 210)
        if shortened or label_changed:
            moved += 1
        if not text:
            moved += 1
            continue
        evidence.append({"label": label, "text": text})
        remaining -= len(_words(text)) + len(_words(label))
    return evidence, moved


def _deck_spine(value, sources):
    if not isinstance(value, dict):
        return None
    spine = _first_field(value, "pyramid", "spine", "throughline")
    if not isinstance(spine, dict) or not isinstance(spine.get("answer"), str) or not spine["answer"].strip():
        return None
    pillars, details = [], []
    for item in _list(_first_field(spine, "pillars", "reasons")):
        if isinstance(item, dict):
            label = _first_field(item, "claim", "title", "text")
            question = _first_field(item, "question", default="")
            relation = _first_field(item, "relation", "link", default="")
            parts = []
            for raw_part in _list(_first_field(item, "parts", "children", "supports", "points")):
                raw_part = _first_field(raw_part, "claim", "text", "title") if isinstance(raw_part, dict) else raw_part
                part = _short_label(raw_part, PART_WORDS, PART_CHARS) if isinstance(raw_part, str) and raw_part.strip() else ""
                if part and part.casefold() not in {existing.casefold() for existing in parts}:
                    parts.append(part)
            returns = _first_field(item, "return", "returns", "consequence", default="")
            detail = {
                "question": question.strip() if isinstance(question, str) else "",
                "relation": _short_label(relation, 4, 24) if isinstance(relation, str) and relation.strip() else "",
                "parts": parts[:3],
                "return": _short_label(returns, 16, 100) if isinstance(returns, str) and returns.strip() else "",
            }
        else:
            label, detail = item, {"question": "", "relation": "", "parts": [], "return": ""}
        if not isinstance(label, str) or not label.strip() or label.strip().casefold() in {
                existing.casefold() for existing in pillars}:
            continue
        claim = label.strip()
        pillars.append(claim)
        details.append({"claim": claim, **detail})
        if len(pillars) == 3:
            break
    refs = _section_refs(spine.get("sources"), sources)
    return {"answer": spine["answer"].strip(), "pillars": pillars,
            "pillar_details": details,
            "sources": [ref for ref in refs if isinstance(ref, str) and ref in sources]}


def _pillar_claim(reference, spine):
    if not spine or not reference:
        return ""
    key = str(reference).casefold().removeprefix("pillar ").strip()
    labels = {claim.casefold(): claim for claim in spine["pillars"]}
    labels.update({str(index): claim for index, claim in enumerate(spine["pillars"], 1)})
    return labels.get(key, "")


def _first_branch_bridge(spine, claim, bridged):
    """Attach the stored parent-to-pillar link to the first teaching slide of that branch."""
    if not spine or not claim or claim.casefold() in bridged:
        return {}
    detail = next((item for item in spine.get("pillar_details", [])
                   if item["claim"].casefold() == claim.casefold()), None)
    if not detail or not detail["relation"] or not (detail["parts"] or detail["return"]):
        return {}
    return {"parent": _short_label(spine["answer"], 13, 90), "link": detail["relation"],
            "claim": _short_label(claim, 14, 95), "parts": list(detail["parts"]), "return": detail["return"]}


def _source_overview(sections):
    overview = []
    for section in sections:
        sample = next((text for text in section["source"].values()
                       if len(_words(text)) >= 5 and not text.startswith("[")), "")
        overview.append([section["id"], section["title"], _short_label(sample, 14)])
    return overview


def _evidence_payload(sections):
    payload = []
    for section in sections:
        seen = set()
        evidence = []
        for uid, text in section["source"].items():
            normalized = " ".join(text.casefold().split())
            if not normalized or normalized in seen or text.startswith(("[Image", "[No readable", "[No extractable")):
                continue
            seen.add(normalized)
            evidence.append({"text": text, "source": uid})
        payload.append({"id": section["id"], "topic": section["title"],
                        "evidence": evidence,
                        "visuals": [{"id": image["id"], "description": image.get("ocr_text", "")[:160]}
                                    for image in section["images"]]})
    return payload


def _audit_draft(slides, sources, target, *, expects_challenge):
    """Annotate the draft. Findings never decide whether to render it."""
    chapter_notes = []
    if len(slides) > target:
        chapter_notes.append(("length", f"The model authored {len(slides)} slides for a target of {target}."))
    if expects_challenge and not any(slide.kind == "challenge" for slide in slides):
        chapter_notes.append(("teaching", "The chapter has no learner challenge."))
    seen = set()
    for slide in slides:
        key = tuple(re.sub(r"\W+", " ", block.text.casefold()).strip() for block in slide.blocks)
        if key and key in seen:
            slide.review.append(("repetition", "The body repeats the wording of an earlier slide."))
        seen.add(key)
        evidence = " ".join(text for ref in slide.sources
                            for text in [sources[ref]["title"], *sources[ref]["source"].values()])
        shown_numbers = set(NUMBER.findall(" ".join([slide.title, *(f"{b.label} {b.text}" for b in slide.blocks)])))
        unmatched = shown_numbers - set(NUMBER.findall(evidence))
        if unmatched and not slide.hypothetical:
            slide.review.append(("numbers", "Numbers absent from cited source text: " + ", ".join(sorted(unmatched))
                                 + ". Check whether they are derived, hypothetical, or incorrect."))
    return chapter_notes


def _chapters(sections, method):
    pin = llm.PINNED.get()
    limit = pin.max_output_tokens if pin and pin.max_output_tokens else 8000
    # The cap is shared with the pyramid benchmark. Smaller chapters leave room
    # for the model to author complete slides under that same cap.
    width = max(2, min({"single": 24, "hybrid": 12, "teaching": 16}[method], limit // 175))
    count = ceil(len(sections) / width)
    length, remainder = divmod(len(sections), count)
    start = 0
    for index in range(count):
        end = start + length + (index < remainder)
        yield sections[start:end]
        start = end


def _content_words(text):
    return {word for word in CONTENT_WORD.findall(text.casefold()) if word not in COMMON_WORDS}


def _teaching_diagrams(section):
    """Source visuals that carry the section's own content, such as a labelled cycle or framework.

    Photos, logos and book covers have no readable labels or labels unrelated to the slide text,
    so they stay in the original deck rather than decorating the lesson.
    """
    images = section["images"]
    ocr = {" ".join(image.get("ocr_text", "").casefold().split()) for image in images}
    text = " ".join(value for uid, value in section["source"].items()
                    if uid not in {image["id"] for image in images}
                    and " ".join(value.casefold().split()) not in ocr and not value.startswith("["))
    words = _content_words(text)
    # A slide whose only text is its title is carried by its picture.
    title_only = 0 < len(_words(text)) <= 6
    diagrams = []
    for image in images:
        labels = _content_words(image.get("ocr_text", ""))
        if len(labels) >= 3 and (len(labels & words) >= 2 or title_only):
            diagrams.append(image)
    return diagrams


def _opening_scene(root):
    """Open on the lesson's governing question and its think-first prompt, before any answer."""
    question = " ".join(str(root.get("question") or "").split())
    if not question.endswith("?"):
        return None
    return {"layout": "opening", "role": "opening", "title": question,
            "setup": " ".join(str(root.get("setup") or "").split()), "notes": {}, "images": []}


def _closing_scene(spine, scenes):
    """Close the pyramid: restate the answer above the pillars that were taught."""
    if not spine or len(spine["pillars"]) < 2 or (scenes and scenes[-1]["role"] in {"recap", "argument"}):
        return None
    return {"layout": "authored", "role": "argument", "title": _short_label(spine["answer"], TITLE_WORDS),
            "authored_blocks": [{"label": "", "text": _short_label(claim, PART_WORDS, PART_CHARS)}
                                for claim in spine["pillars"]],
            "hypothetical": False, "spatial": "", "pillar": "", "bridge": {}, "overview": {},
            "notes": {}, "images": [], "section_refs": list(spine["sources"]),
            "presenter_notes": "Return to the opening question.\nAnswer: " + spine["answer"]
                               + "\n" + "\n".join(f"- {claim}" for claim in spine["pillars"]),
            "review_notes": [], "evidence_refs": []}


def orchestrate(result, sections, method, stats):
    """Let the model write the narrative, using local code for validation and fit only."""
    usable = [section for section in sections if section["source"] or section["images"]]
    candidates = [section for section in usable if not section["appendix"]] or usable
    if not candidates:
        raise ValueError("The saved plan has no source evidence to compose.")
    root = result.get("pyramid") or {}
    context = {"question": root.get("question"), "opening_setup": root.get("setup"),
               "branches": [item.get("question") for item in root.get("children", [])]}
    chapter_groups = list(_chapters(candidates, method))
    all_sources = {section["id"]: section for section in candidates}
    spine = None
    scenes = []
    cited_sections = set()
    note_sections = set()
    review_notes = []
    bridged_pillars = set()
    overview_placed = False
    used_images = set()
    technical_error = None
    for index, chapter in enumerate(chapter_groups, 1):
        sources = {section["id"]: section for section in chapter}
        limit = max(3, len(chapter) + max(1, len(chapter) // 6))
        needs_challenge = method == "teaching" and index == 1 and len(chapter) >= 3
        instruction = (f"Part {index} of {len(chapter_groups)}. Aim for no more than {limit} concise slides. "
                       "Continue the same lesson across parts.")
        if needs_challenge:
            instruction += " Let the learner make a specific prediction before the first discovery."
        chapter_context = dict(context)
        if index == 1:
            instruction += " Establish the governing question and answer, then teach its supporting ideas."
            chapter_context["deck_overview"] = _source_overview(candidates)
        if spine:
            chapter_context["established_pyramid"] = spine
        prompt = llm.prompt(
            "orchestrate_slides.txt", MODE=MODES[method] + " " + instruction,
            PYRAMID=json.dumps(chapter_context, ensure_ascii=False, separators=(",", ":")),
            EVIDENCE=json.dumps(_evidence_payload(chapter), ensure_ascii=False, separators=(",", ":")),
        )
        def usable_response(value):
            return bool(_normalize_deck(value, sources)[0])

        try:
            with measure(stats, "composition_model"):
                value = llm.ask_json(
                    prompt, "deck", stats, validate=usable_response,
                    validation_feedback=lambda: "Return a slides array with readable slide titles or body text.",
                )
            slides, skipped = _normalize_deck(value, sources)
            if not slides:
                raise llm.LLMError("No usable slides were returned.")
        except (llm.ModelMismatch, llm.RunCancelled):
            raise
        except llm.LLMError as exc:
            technical_error = exc
            review_notes.append({"code": "chapter_missing", "chapter": index,
                                 "message": f"No slides could be read for this chapter. {exc}"})
            if isinstance(exc, llm.ProviderUnavailable):
                if not scenes:
                    raise
                break
            continue

        if spine is None:
            spine = _deck_spine(value, all_sources)
        findings = _audit_draft(slides, sources, limit, expects_challenge=needs_challenge)
        if skipped:
            findings.append(("format", f"{skipped} slide entries had no readable title or body and were omitted."))
        review_notes.extend({"code": code, "chapter": index, "message": message} for code, message in findings)

        with measure(stats, "placement"):
            for slide in slides:
                blocks, moved = _visible_evidence(slide)
                headline = _short_label(slide.title, TITLE_WORDS)
                if moved or headline != slide.title:
                    slide.review.append(("density", "Full wording is available in the speaker notes."))
                cited_sections.update(slide.sources)
                evidence = [sources[ref] for ref in slide.sources]
                visuals = {image["id"]: image for section in evidence for image in section["images"]}
                notes = {}
                for section in evidence:
                    if section["id"] not in note_sections:
                        notes.update(section.get("divider_notes", {}))
                        notes.update(section["source"])
                        note_sections.add(section["id"])
                pillar = _pillar_claim(slide.pillar, spine)
                teaching_kind = slide.kind in {"explain", "compare", "process", "example"}
                bridge = dict(slide.bridge) if teaching_kind else {}
                if bridge and spine and not pillar:
                    bridge = {}
                branch_key = (pillar or bridge.get("claim", "")).casefold()
                if bridge and branch_key in bridged_pillars:
                    bridge = {}
                if not bridge and pillar and teaching_kind:
                    bridge = _first_branch_bridge(spine, pillar, bridged_pillars)
                if bridge:
                    bridged_pillars.add(branch_key)
                overview = dict(slide.overview)
                if overview and overview_placed:
                    overview = {}
                presenter_notes = []
                if slide.speaker_notes:
                    presenter_notes.append(slide.speaker_notes)
                if bridge:
                    line = f"Claim map: {bridge['parent']} —{bridge['link']}→ {bridge['claim']}"
                    if bridge["parts"]:
                        line += " → " + "; ".join(bridge["parts"])
                    if bridge.get("return"):
                        line += f". {bridge['return']}"
                    presenter_notes.append(line)
                if overview:
                    overview_placed = True
                    line = f"Answer map: {overview['claim']} → " + "; ".join(overview["parts"])
                    presenter_notes.append(line)
                if slide.blocks:
                    original = [slide.title, *(f"{block.label}: {block.text}" if block.label else block.text
                                                for block in slide.blocks)]
                    presenter_notes.append("Full authored wording\n" + "\n".join(original))
                review_notes.extend({"code": code, "slide": len(scenes) + 1, "chapter": index, "message": message}
                                    for code, message in slide.review)
                if pillar:
                    presenter_notes.insert(0, f"Supports: {pillar}")
                images = [visuals[uid] for uid in slide.images if uid not in used_images]
                if (not images and not bridge and not overview
                        and slide.kind in {"explain", "example", "compare", "process", "reveal"}):
                    # Authors often skip visuals. Restore a labelled source diagram the slide already cites.
                    diagram = next((image for section in evidence for image in _teaching_diagrams(section)
                                    if image["id"] not in used_images), None)
                    if diagram:
                        images = [diagram]
                        presenter_notes.append(f"Source diagram {diagram['id']} restored from the original deck.")
                used_images.update(image["id"] for image in images)
                scenes.append({
                    "layout": "authored", "role": slide.kind, "title": headline,
                    "authored_blocks": blocks, "hypothetical": slide.hypothetical,
                    "spatial": slide.spatial or {"compare": "contrast", "process": "flow"}.get(slide.kind, ""),
                    "pillar": pillar or slide.pillar,
                    "bridge": bridge, "overview": overview,
                    "notes": notes, "images": images,
                    "section_refs": slide.sources, "presenter_notes": "\n\n".join(presenter_notes),
                    "review_notes": [message for _, message in slide.review],
                    "evidence_refs": list(dict.fromkeys(uid for section in evidence for uid in section["source"])),
                })
    if not scenes:
        raise llm.LLMError(f"Slide authoring returned no readable slides: {technical_error or 'empty response'}")
    if spine:
        summary = [f"Governing question: {root.get('question') or ''}", f"Answer: {spine['answer']}", *spine["pillars"]]
        scenes[0]["presenter_notes"] += "\n\nLesson pyramid\n" + "\n".join(summary)
    stats["composition_review_notes"] = review_notes
    # Keep unchosen evidence available without turning it into extra slide clutter.
    source_ids = {uid for scene in scenes for uid in scene["notes"]}
    unshown = {uid: text for section in sections
               for uid, text in {**section.get("divider_notes", {}), **section["source"]}.items()
               if uid not in source_ids}
    if unshown:
        scenes[-1]["notes"].update(unshown)
    if closing := _closing_scene(spine, scenes):
        scenes.append(closing)
    if opening := _opening_scene(root):
        scenes.insert(0, opening)
        for note in review_notes:
            if "slide" in note:
                note["slide"] += 1
    stats["composition_candidate_sections"] = len(candidates)
    stats["authored_sections_cited"] = len(cited_sections)
    stats["authored_slides"] = sum(scene["layout"] == "authored" for scene in scenes)
    return scenes, 0
