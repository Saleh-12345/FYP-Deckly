"""Compose teaching layouts from a fixed question plan and its source material."""

import json
import re
import textwrap
from collections import defaultdict
from dataclasses import dataclass, replace
from math import ceil
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from app import llm
from app.metrics import measure
from app.pipeline.slide_cards import make_slides, study_slides


METHODS = {"linear": "Linear export", "rules": "Rules", "single": "Single prompt", "hybrid": "Hybrid",
           "teaching": "Teaching briefs"}
SOURCE_ID = re.compile(r"S(\d+)\.(\d+)")
FORMULA = re.compile(r"[=∑∫√≤≥≠±×÷∂∇<>]|\b[OΘΩ]\s*\(")
WORDS = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
FACT_LIMIT = 145
PROSE_WORDS_PER_SLIDE = 38
PROSE_CHARS_PER_SLIDE = 245
BLOCKS_PER_SLIDE = 4
CODE_LINES_PER_SLIDE = 6
CODE = re.compile(r"^[ \t]*\d+[^\S\n]{2,}\S[^\n]*\n(?:[^\n]*\n)*?[ \t]*\d+[^\S\n]{2,}\S", re.MULTILINE)
ROLES = {
    "definition": ("Definition", re.compile(r"\b(?:definition|notation|what is)\b", re.I)),
    "example": ("Worked example", re.compile(r"\b(?:worked example|example|case study|walkthrough|dry run|in action)\b", re.I)),
    "procedure": ("Procedure", re.compile(r"\b(?:pseudocode|implementation|procedure|step.by.step)\b", re.I)),
    "comparison": ("Comparison", re.compile(r"\b(?:comparison|versus|trade.offs?|differences?)\b", re.I)),
    "limitations": ("Conditions and limits", re.compile(
        r"\b(?:properties|limits?|limitations?|caveats?|edge cases?|complexity|running time)\b", re.I)),
    "practice": ("Practice", re.compile(r"\b(?:practice|exercises?|quiz|try it)\b", re.I)),
}
REFERENCE = re.compile(
    r"\b(?:course (?:description|outline|objectives|outcomes)|team (?:members|develop)|"
    r"founder and CEO|about (?:the|our) team|contact (?:us|details)|acknowledg\w+)\b", re.IGNORECASE
)


class Direction(BaseModel):
    section: str
    layout: Literal["focus", "columns"]
    lead: str
    support: list[str] = Field(default_factory=list, max_length=4)
    headline: str = Field(default="", max_length=96)


class Directions(BaseModel):
    slides: list[Direction]


class TeachingBrief(BaseModel):
    section: str
    mode: Literal["explanation", "comparison", "worked_example"]
    takeaway: str
    evidence: list[str] = Field(min_length=1, max_length=2)


@dataclass(frozen=True)
class Fact:
    id: str
    source: str
    text: str
    kind: str = "text"
    label: str = ""
    related_sources: tuple[str, ...] = ()

    @property
    def sources(self):
        return tuple(dict.fromkeys((*self.related_sources, self.source)))


def _code_facts(section_id, uid, lines, start):
    groups = ceil(len(lines) / CODE_LINES_PER_SLIDE)
    size, remainder = divmod(len(lines), groups)
    index = 0
    for offset in range(groups):
        end = index + size + (offset < remainder)
        yield Fact(f"{section_id}F{start + offset}", uid, "\n".join(lines[index:end]), "code")
        index = end


def _is_equation(text):
    # A sentence that mentions a formula is still prose.
    prose = re.search(r"\b(?:and|or|if|only|where|for|then|otherwise|is|becomes|has|gives)\b", text, re.I)
    return bool(FORMULA.search(text) and not prose and len(text.split()) <= 18
                and not re.search(r"[.!?]$|[:,]\s+[A-Za-z]{3,}|\b[A-Za-z]{7,}\b", text))


def _claim_sentences(text):
    if len(text.split()) <= 21:
        return [text]
    # Split at full sentences. Keep dependent clauses and inequalities intact.
    sentences = re.split(r"(?<!\be\.g\.)(?<!\bi\.e\.)(?<=[.!?])\s+(?=[A-ZÀ-ÖØ-Þ])", text)
    return [re.sub(r"^(?:Idea|The main idea|In other words)\s*:\s*", "", sentence, flags=re.I)
            for sentence in sentences]


def lesson_title(value, fallback=""):
    title = " ".join(str(value or "").split()).strip(" .:–—")
    if not title or title.endswith("?") or re.fullmatch(r"(?:slide|page|concept|key idea|section) \d+|core concept|key idea", title, re.I):
        return fallback
    return excerpt(title, 105)


def source_position(uid):
    match = SOURCE_ID.fullmatch(uid)
    return tuple(map(int, match.groups())) if match else (None, None)


def excerpt(text, width=FACT_LIMIT):
    return textwrap.shorten(text, width=width, placeholder="…")


def _facts(card, section_id, source):
    unique, facts = set(), []
    title_words = WORDS.findall(card["title"].casefold())
    has_code = any(CODE.search(text) for text in source.values())
    for uid, text in source.items():
        if not text or text.startswith(("[Image", "[No readable", "[No extractable")):
            continue
        if CODE.search(text):
            for routine in _code_routines(text):
                facts.extend(_code_facts(section_id, uid, routine, len(facts) + 1))
            continue
        for line in _related_lines(text):
            key = " ".join(line.casefold().split())
            if key in unique or len(key) < 3 or (title_words and WORDS.findall(key) == title_words):
                continue
            if not WORDS.search(line) and (not FORMULA.search(line) or line in {"×", "÷"}):
                continue
            if has_code and ROLES["procedure"][1].search(card["title"]) and not CODE.search(line) and len(line.split()) <= 4:
                # Short labels around an extracted pseudocode block already appear in the code.
                continue
            unique.add(key)
            for claim in _claim_sentences(line):
                kind = "equation" if _is_equation(claim) else "text"
                facts.append(Fact(f"{section_id}F{len(facts) + 1}", uid, claim, kind))
    return facts


def _code_routines(text):
    # Join source wraps before splitting so a numbered step stays intact.
    lines = []
    for line in text.splitlines():
        starts_routine = re.match(r"^[A-Z][A-Z-]+\(", line)
        if lines and starts_routine:
            yield lines
            lines = []
        if not re.match(r"^\s*\d+\s{2,}", line) and not starts_routine and lines:
            lines[-1] += " " + line.strip()
        else:
            lines.append(line)
    if lines:
        yield lines


def _related_lines(text):
    lines = [line.strip(" •\t") for line in text.splitlines() if line.strip()]
    grouped = []
    for line in lines:
        if grouped and (line.startswith(("+", "−", "⇒", "≥", "≤", "(edge weight"))
                        or re.match(r"^[a-z].*[a-z]$", line) and not FORMULA.search(line)
                        and len(grouped[-1].split()) <= 4 and not grouped[-1].endswith((".", "?", "!"))
                        and not FORMULA.search(grouped[-1])
                        or grouped[-1].endswith(":") and not re.match(r"^(?:\d+[.)]|case \d+)", line, re.I)):
            grouped[-1] += " " + line
        else:
            grouped.append(line)
    return grouped


def _sections(result):
    cards = study_slides(result)
    if result.get("ids") and result.get("pyramid") and any(
        not item.get("source_id") for card in cards for item in card.get("content", [])
    ):
        # Older saves contain the source IDs in the tree and the text in matching card order.
        skeleton = make_slides(result["pyramid"], [{"id": uid, "text": ""} for uid in result["ids"]], [])
        if len(skeleton) == len(cards) and all(
            draft.get("title") == saved.get("title")
            and len(draft.get("content", [])) == len(saved.get("content", []))
            for draft, saved in zip(skeleton, cards)
        ):
            cards = [
                {**saved, "content": [
                    {**original, "source_id": original.get("source_id") or reference["source_id"]}
                    for original, reference in zip(saved["content"], draft["content"])
                ]}
                for saved, draft in zip(cards, skeleton)
            ]
    visuals = {visual["id"]: visual for visual in result.get("visuals") or []}
    pages = {}

    def page_section(key, question="", appendix=False):
        return pages.setdefault(key, {
            "id": f"B{len(pages) + 2}", "page": key if isinstance(key, int) else None,
            "original_question": question, "source": {}, "titles": {}, "images": {}, "appendix": appendix,
        })

    for index, card in enumerate(cards, 1):
        if card.get("kind") == "opening":
            continue
        question = card.get("question") or card.get("title") or ""
        items = []
        for number, item in enumerate(card.get("content") or [], 1):
            image_ids = [uid for uid in item.get("visual_ids", []) if uid in visuals]
            uid = item.get("source_id") or next(iter(image_ids), f"C{index}.{number}")
            items.append((uid, item, image_ids))
        if not items:
            page_section(f"C{index}", question)
        for uid, item, image_ids in sorted(items, key=lambda entry: tuple(value or 0 for value in source_position(entry[0]))):
            page = source_position(uid)[0]
            section = page_section(page if page is not None else f"C{index}",
                                   question, card.get("kind") == "appendix")
            section["source"][uid] = item.get("text", "").removeprefix("[Text recognized in image]\n")
            if title := lesson_title(item.get("source_title")):
                section["titles"][uid] = title
            section["images"].update((image_id, visuals[image_id]) for image_id in image_ids)
    for uid, visual in visuals.items():
        page = visual.get("slide") or source_position(uid)[0]
        section = page_section(page if page is not None else uid)
        section["images"][uid] = visual

    for section in pages.values():
        source = section["source"]
        title = next(iter(section.pop("titles").values()), "") or lesson_title(section["original_question"])
        if not title:
            first_line = next((line.strip() for uid, text in source.items() if uid not in visuals
                               for line in text.splitlines() if line.strip() and not line.startswith("[")), "")
            heading = first_line.split(".", 1)[0] if not FORMULA.search(first_line) else first_line
            title = lesson_title(excerpt(heading, 60)) or section["original_question"] or "Lecture material"
        section["title"] = title
        section["appendix"] |= bool(REFERENCE.search(title))
        section["images"] = list(section["images"].values())
        ordered = dict(sorted(source.items(), key=lambda item: source_position(item[0])
                              if SOURCE_ID.fullmatch(item[0]) else (0, 0)))
        section["facts"] = [fact for fact in _facts(section, section["id"], ordered) if fact.source not in visuals]
    return list(pages.values())


def _strength(fact):
    # Prefer a complete explanation or a formula over labels, slide titles, and fragments.
    words = fact.text.split()
    return (len(words) >= 6, fact.text.endswith((".", "?", ")")), min(len(words), 18))


def _distinct_support(lead, candidates):
    chosen = []
    seen = [set(WORDS.findall(lead.text.casefold()))] if lead else []
    for fact in candidates:
        words = set(WORDS.findall(fact.text.casefold()))
        if fact == lead or fact in chosen or any(
            len(words) >= 3 and len(words & previous) / max(1, len(words | previous)) >= .66
            for previous in seen
        ):
            continue
        chosen.append(fact)
        seen.append(words)
        if len(chosen) == 4:
            break
    return chosen


def _draft(section):
    facts = section["facts"]
    question = set(WORDS.findall(section["original_question"].casefold()))
    lead = max(facts, key=lambda fact: (
        len(question.intersection(WORDS.findall(fact.text.casefold()))), _strength(fact)), default=None)
    formulas = [fact for fact in facts if FORMULA.search(fact.text) and "…" not in fact.text and fact != lead]
    # Give each represented source page a chance before picking more lines from the same page.
    by_page = defaultdict(list)
    for fact in facts:
        if fact != lead and fact not in formulas:
            page = source_position(fact.source)[0]
            by_page[page].append(fact)
    best_by_page = [max(group, key=_strength) for group in by_page.values()]
    priority = [*formulas, *best_by_page, *sorted(facts, key=_strength, reverse=True)]
    chosen = _distinct_support(lead, priority)
    layout = "columns" if len(chosen) >= 4 and not section["images"] else "focus"
    return Direction(section=section["id"], layout=layout, lead=lead.id if lead else "",
                     support=[fact.id for fact in chosen])


def _model_directions(sections, drafts, method, stats):
    payload = []
    for section in sections:
        draft = drafts[section["id"]]
        facts = section["facts"]
        if method == "hybrid":
            suggested = {draft.lead, *draft.support}
            # Send the rules selection and two alternatives, with shorter excerpts.
            facts = [fact for fact in facts if fact.id in suggested] + [
                fact for fact in sorted(facts, key=_strength, reverse=True) if fact.id not in suggested][:2]
        payload.append({
            "section": section["id"], "topic": section["title"],
            "question": excerpt(section["original_question"], 170),
            "facts": [[fact.id, excerpt(fact.text, 105 if method == "hybrid" else 230)] for fact in facts],
            "images": [image["id"] for image in section["images"]],
            **({"draft": [draft.layout, draft.lead, *draft.support]} if method == "hybrid" else {}),
        })
    prompt = llm.prompt("compose_slides.txt", MODE="Refine the draft array [layout, lead, ...support]." if method == "hybrid"
                        else "Choose the layout and evidence from scratch.",
                        SECTIONS=json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    if llm.prompt_exceeds_budget(prompt):
        raise llm.PromptTooLarge("The composition prompt exceeds the configured budget. Try Rules or Hybrid.")
    allowed = {item["section"]: {fact[0] for fact in item["facts"]} for item in payload}

    def valid(value):
        try:
            proposed = Directions.model_validate(value).slides
        except ValidationError:
            return False
        return bool(proposed) and any(
            direction.section in allowed and direction.lead in allowed[direction.section]
            for direction in proposed
        )

    answer = Directions.model_validate(llm.ask_json(prompt, "small", stats, validate=valid))
    directions = drafts.copy()
    repaired = set(allowed)
    for direction in answer.slides:
        if direction.section not in repaired:
            continue
        ids = allowed[direction.section]
        if direction.lead not in ids or any(uid not in ids for uid in direction.support):
            continue
        directions[direction.section] = direction
        repaired.remove(direction.section)
    return directions, len(repaired)


def _brief_payload(section, draft):
    facts = [fact for fact in section["facts"] if fact.kind != "code"]
    suggested = {draft.lead, *draft.support}
    priority = sorted(facts, key=lambda fact: (fact.id in suggested, _strength(fact)), reverse=True)
    selected = {fact.id for fact in priority[:16]}
    return {"section": section["id"], "topic": section["title"],
            "question": excerpt(section["original_question"], 145),
            "facts": [[fact.id, excerpt(fact.text, 190)] for fact in facts if fact.id in selected]}


def _parse_briefs(value, payload, sections):
    if not isinstance(value, dict) or not isinstance(value.get("briefs"), list):
        return {}
    allowed = {item["section"]: {fact[0] for fact in item["facts"]} for item in payload}
    accepted = {}
    for item in value["briefs"]:
        try:
            brief = TeachingBrief.model_validate(item)
        except ValidationError:
            continue
        ids = [brief.takeaway, *brief.evidence]
        if (brief.section in accepted or len(set(ids)) != len(ids)
                or not set(ids) <= allowed.get(brief.section, set())):
            continue
        if brief.mode != "explanation" and len(brief.evidence) != 2:
            continue
        if brief.mode == "worked_example":
            section = sections[brief.section]
            facts = [fact.text for fact in section["facts"] if fact.id in ids]
            signposted = ROLES["example"][1].search(section["title"]) or any(
                ROLES["example"][1].search(fact.text) and len(fact.text.split()) < 9 for fact in section["facts"])
            worked_numbers = re.search(r"\d+\s*[-+×÷*/]\s*\d+\s*=", " ".join(facts))
            if not (signposted or worked_numbers):
                continue
        accepted[brief.section] = brief
    return accepted


def _model_teaching_briefs(sections, drafts, stats):
    lookup = {section["id"]: section for section in sections}
    payload = [_brief_payload(section, drafts[section["id"]]) for section in sections]

    def request(batch):
        prompt = llm.prompt("teaching_briefs.txt", SECTIONS=json.dumps(batch, ensure_ascii=False, separators=(",", ":")))
        if llm.prompt_exceeds_budget(prompt):
            if len(batch) == 1:
                stats.setdefault("teaching_brief_error", "A teaching section exceeded the prompt budget.")
                return {}
            mid = len(batch) // 2
            return {**request(batch[:mid]), **request(batch[mid:])}
        try:
            answer = llm.ask_json(prompt, "small", stats, validate=lambda value: bool(_parse_briefs(value, batch, lookup)))
        except (llm.ProviderUnavailable, llm.ModelMismatch):
            raise
        except llm.LLMError as exc:
            stats.setdefault("teaching_brief_error", str(exc))
            return {}
        return _parse_briefs(answer, batch, lookup)

    briefs = {}
    for start in range(0, len(payload), 4):
        briefs.update(request(payload[start:start + 4]))
    return briefs


def _teaching_blocks(facts):
    """Join a short heading to its explanation so it reads as one block."""
    index = 0
    while index < len(facts):
        current = facts[index]
        index += 1
        if index < len(facts):
            following = facts[index]
            same_page = source_position(current.source)[0] == source_position(following.source)[0]
            if (same_page and current.kind == "equation" and following.kind == "text"
                    and re.match(r"^(?:running time|space\b|negative edges|on the diagonal)", following.text)):
                yield replace(current, label=following.text, related_sources=following.sources)
                index += 1
                continue
            if same_page and current.kind == following.kind == "equation" and re.fullmatch(r"k\s*(?:=|≥)\s*[01]", current.text):
                yield replace(following, label=current.text, related_sources=current.sources)
                index += 1
                continue
            cue = (len(current.text.split()) <= 5 and re.match(r"^[A-Z]", current.text)
                   and not re.search(r"[.!?)]$|^Case \d+:|\bin action$", current.text, re.I))
            if same_page and current.text == "Step" and following.text == "Cost":
                index += 1
                continue
            if same_page and current.kind == "text" and re.match(r"^[OΘΩ]\(", following.text):
                yield replace(following, label=current.text, related_sources=current.sources)
                index += 1
                continue
            if (cue and current.kind == "text" and following.kind != "code"
                    and same_page
                    and not re.search(r"^Case \d+:|\bin action$", following.text, re.I)):
                yield replace(following, label=current.text.rstrip(":"), related_sources=current.sources)
                index += 1
                continue
        yield current


def visible_body(fact):
    return f"{fact.label}\n{fact.text}" if fact.label else fact.text


def _fit_long_claim(block):
    """Keep a verbatim excerpt when the source supplies one unusually long sentence."""
    body = visible_body(block)
    if len(body) <= PROSE_CHARS_PER_SLIDE and len(body.split()) <= PROSE_WORDS_PER_SLIDE:
        return block
    # Preserve full equations where they can be rendered as one isolated block.
    if block.kind == "equation":
        return block
    opening = " ".join(block.text.split()[:30])
    if len(opening) < len(block.text):
        opening += "…"
    return replace(block, text=excerpt(opening, PROSE_CHARS_PER_SLIDE - 22))


def _compact_facts(facts, selected_ids, *, linear=False, has_images=False):
    blocks = list(_teaching_blocks(facts))
    if not linear:
        priority = {uid: index for index, uid in enumerate(selected_ids)}
        blocks.sort(key=lambda fact: (fact.kind != "code", not FORMULA.search(fact.text),
                                      priority.get(fact.id, len(priority))))
    selected = []
    seen = set()
    words = chars = 0
    for fact in blocks:
        normalized = "".join(character for character in fact.text.casefold() if character.isalnum())
        if normalized in seen:
            continue
        if fact.kind == "code":
            if not selected:
                selected.append(fact)
                break
            continue
        fitted = _fit_long_claim(fact)
        body = visible_body(fitted)
        if words + len(body.split()) > PROSE_WORDS_PER_SLIDE or chars + len(body) > PROSE_CHARS_PER_SLIDE:
            continue
        selected.append(fitted)
        seen.add(normalized)
        words += len(body.split())
        chars += len(body) + 1
        if len(selected) == BLOCKS_PER_SLIDE - int(has_images):
            break
    return selected


def _role(title, facts):
    if any(fact.kind == "code" for fact in facts):
        return "procedure"
    if any(ROLES["example"][1].search(fact.text) and len(fact.text.split()) < 9 for fact in facts):
        return "example"
    if role := next((role for role, (_, pattern) in ROLES.items() if pattern.search(title)), None):
        return role
    if re.match(r"^Let .+\b(?:denote|be|represent)\b|^.+\bis defined as\b", facts[0].text):
        return "definition"
    return "explanation"


def compose(result, method, stats):
    """Compose a lesson from its question plan and source evidence."""
    if method not in METHODS:
        raise ValueError("Unknown slide composition method.")
    sections = _sections(result)
    cards = study_slides(result)
    opening = cards[0] if cards and cards[0].get("kind") == "opening" else None
    with measure(stats, "layout"):
        directions = {section["id"]: _draft(section) for section in sections}
    model_sections = [section for section in sections if section["facts"] and not section["appendix"]]
    if method == "hybrid":
        model_sections = [section for section in model_sections if section["images"] or len(section["facts"]) > 8]
    if method == "teaching":
        model_sections = [section for section in model_sections
                          if sum(fact.kind != "code" for fact in section["facts"]) >= 2
                          and (section["images"] or len(section["facts"]) >= 6)]
    stats["composition_candidate_sections"] = len(model_sections) if method not in {"rules", "linear"} else 0
    repairs = 0
    briefs = {}
    applied = 0
    if method not in {"rules", "linear"} and model_sections:
        with measure(stats, "composition_model"):
            if method == "teaching":
                briefs = _model_teaching_briefs(model_sections, directions, stats)
            else:
                directions, repairs = _model_directions(model_sections, directions, method, stats)

    scenes = []
    used_questions = set()
    if opening:
        scenes.append({"layout": "opening", "role": "opening", "title": opening["title"],
                       "setup": opening.get("setup")})
        used_questions.add(opening["title"])
    if method == "linear":
        sections.sort(key=lambda section: (section["page"] is None, section["page"] or 0))
    next_transition = 0
    with measure(stats, "placement"):
        for index, section in enumerate(sections):
            draft = directions[section["id"]]
            title = lesson_title(draft.headline, section["title"])
            evidence = " ".join([section["title"], *(fact.text for fact in section["facts"])])
            if set(re.findall(r"\d+(?:\.\d+)?", title)) - set(re.findall(r"\d+(?:\.\d+)?", evidence)):
                title = section["title"]

            candidates = [fact for fact in section["facts"] if fact.text != title]
            preferred = [draft.lead, *draft.support]
            brief = briefs.get(section["id"])
            if brief:
                preferred = ([brief.takeaway, *brief.evidence] if brief.mode == "explanation"
                             else [*brief.evidence, brief.takeaway])
            facts = _compact_facts(candidates, preferred, linear=method == "linear",
                                   has_images=bool(section["images"]))
            scene = {
                "layout": "lesson", "title": title, "role": _role(title, facts) if facts else "explanation",
                "facts": facts, "notes": section["source"], "images": section["images"],
                "appendix": section["appendix"],
            }
            selected_ids = {fact.id for fact in facts}
            if brief and brief.takeaway in selected_ids and selected_ids.intersection(brief.evidence):
                scene["teaching_mode"] = brief.mode
                order = {uid: index for index, uid in enumerate(preferred)}
                facts.sort(key=lambda fact: order.get(fact.id, len(order)))
                scene["comparison"] = (brief.mode == "comparison" and not scene["images"]
                                       and set(brief.evidence) <= selected_ids)
                if brief.mode == "worked_example":
                    scene["role"] = "example"
                applied += 1
            elif draft.layout == "columns" and scene["role"] == "comparison" and len(facts) == 2 and not scene["images"]:
                scene["comparison"] = True
            elif method in {"rules", "linear"}:
                order = {fact.id: index for index, fact in enumerate(candidates)}
                facts.sort(key=lambda fact: order[fact.id])
            question = section["original_question"]
            if method != "linear" and question.endswith("?") and question != title:
                scene["original_question"] = question
                if question not in used_questions and index >= next_transition and not section["appendix"]:
                    scene["question"] = question
                    used_questions.add(question)
                    next_transition = index + 3
            scenes.append(scene)
    if method == "teaching":
        stats["teaching_briefs_applied"] = applied
        repairs = len(model_sections) - applied
    return scenes, repairs


def lesson_cards(scenes, *, include_notes=False):
    """Send the same teaching sequence to the browser that Rules exports to PowerPoint."""
    cards = []
    for scene in scenes:
        role = scene.get("role", "explanation")
        facts = scene.get("facts", [])
        content = [{"text": fact.text, "source_id": fact.source, "source_ids": fact.sources,
                    "label": fact.label, "format": fact.kind}
                   for fact in facts if fact.text != scene["title"]]
        content.extend({"text": "", "source_id": visual["id"], "visual_ids": [visual["id"]]}
                       for visual in scene.get("images", []))
        card = {"kind": "appendix" if scene.get("appendix") else role, "title": scene["title"],
                "question": scene.get("question"), "setup": scene.get("setup"), "content": content}
        if include_notes:
            source_notes = scene.get("notes", {})
            if source_notes or scene.get("presenter_notes"):
                card["notes"] = [{"text": text, "source_id": uid} for uid, text in source_notes.items()
                                 if text.strip() and text.strip() != scene["title"]]
                if scene.get("presenter_notes"):
                    card["notes"].insert(0, {"text": scene["presenter_notes"]})
            if scene.get("original_question") and scene["original_question"] != scene.get("question"):
                card.setdefault("notes", []).insert(0, {"text": scene["original_question"]})
        cards.append(card)
    return cards
