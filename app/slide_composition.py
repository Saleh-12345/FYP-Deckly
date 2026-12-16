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


METHODS = {"linear": "Linear export", "rules": "Rules", "single": "Single prompt", "hybrid": "Hybrid"}
SOURCE_ID = re.compile(r"S(\d+)\.(\d+)")
FORMULA = re.compile(r"[=∑∫√≤≥≠±×÷∂∇<>]|\b[OΘΩ]\s*\(")
WORDS = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
FACT_LIMIT = 145
PROSE_WORDS_PER_SLIDE = 38
PROSE_CHARS_PER_SLIDE = 245
BLOCKS_PER_SLIDE = 3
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
LESSON_LABELS = {role: label for role, (label, _) in ROLES.items()} | {
    "opening": "Think first", "explanation": "Explanation", "visual": "Source visual",
    "recap": "Recap",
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
    visual_first: bool = False
    headline: str = Field(default="", max_length=96)


class Directions(BaseModel):
    slides: list[Direction]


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


def lesson_title(value, fallback="Core concept"):
    title = " ".join(str(value or "").split()).strip(" .:–—")
    if not title or title.endswith("?") or re.fullmatch(r"(?:slide|page) \d+", title, re.I):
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
    source_visuals = {visual["id"]: visual for visual in result.get("visuals") or []}
    sections, placed_visuals = [], set()
    for index, card in enumerate(cards, 1):
        if card.get("kind") == "opening":
            continue
        source, images, titles = {}, [], {}
        for number, item in enumerate(card.get("content") or [], 1):
            image_ids = [uid for uid in item.get("visual_ids", []) if uid in source_visuals]
            known_id = item.get("source_id")
            uid = known_id or (image_ids[0] if image_ids else f"C{index}.{number}")
            source[uid] = item.get("text", "").removeprefix("[Text recognized in image]\n")
            titles[uid] = item.get("source_title")
            for visual_id in image_ids:
                if visual_id not in placed_visuals:
                    images.append(source_visuals[visual_id])
                    placed_visuals.add(visual_id)
        question = card.get("question") or card.get("title") or ""
        usable_titles = list(dict.fromkeys(lesson_title(title, "") for title in titles.values() if title))
        usable_titles = [title for title in usable_titles if title]
        section = {"id": f"B{index}", "title": usable_titles[0] if usable_titles else lesson_title(
                   card.get("title"), "Core concept" if index <= 2 else f"Concept {index - 1}"),
                   "original_question": question, "source": source, "images": images,
                   "appendix": card.get("kind") == "appendix"}
        section["appendix"] |= (all(REFERENCE.search(title) for title in usable_titles)
                                if usable_titles else bool(REFERENCE.search(question)))
        pages = defaultdict(dict)
        for uid, value in sorted(source.items(), key=lambda item: source_position(item[0]) if SOURCE_ID.fullmatch(
                item[0]) else (0, 0)):
            pages[source_position(uid)[0]][uid] = value
        if ((len(source) >= 12 or len(usable_titles) > 1) and None not in pages and len(pages) > 1
                and all(source_position(image["id"])[0] in pages for image in images)):
            for page, items in sorted(pages.items()):
                title = next((lesson_title(titles[uid], "") for uid in items
                              if lesson_title(titles[uid], "")), section["title"])
                subset = {**section, "id": f"B{index}P{page}", "title": title, "source": items,
                          "images": [image for image in images if source_position(image["id"])[0] == page],
                          "appendix": section["appendix"] or bool(REFERENCE.search(title))}
                subset["facts"] = [fact for fact in _facts(subset, subset["id"], items) if fact.source not in source_visuals]
                sections.append(subset)
        elif source or images:
            ordered = {uid: text for page in pages.values() for uid, text in page.items()}
            section["facts"] = [fact for fact in _facts(section, section["id"], ordered)
                                if fact.source not in source_visuals]
            sections.append(section)
    for visual_id, visual in source_visuals.items():
        if visual_id not in placed_visuals:
            page = visual.get("slide") or source_position(visual_id)[0]
            section = next((item for item in sections if page is not None
                            and any(source_position(uid)[0] == page for uid in item["source"])), None)
            if section is None:
                section = {"id": f"V{len(sections) + 1}", "title": "Source visual", "source": {},
                           "original_question": "",
                           "facts": [], "images": [], "appendix": True}
                sections.append(section)
            section["images"].append(visual)
    return sections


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
                     support=[fact.id for fact in chosen], visual_first=not lead)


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


def _image_context(visual, facts):
    page, position = source_position(visual["id"])
    if page is None:
        return None
    candidates = [fact for fact in facts if source_position(fact.source)[0] == page and fact.kind != "code"]
    if not candidates:
        return None
    keywords = set(WORDS.findall(visual.get("ocr_text", "").casefold()))
    caption = max(candidates, key=lambda fact: (
        len(keywords.intersection(WORDS.findall(fact.text.casefold()))),
        _strength(fact),
        -abs(source_position(fact.source)[1] - position),
    ))
    return replace(caption, text=excerpt(caption.text, 108))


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
    return replace(block, text=excerpt(opening, PROSE_CHARS_PER_SLIDE - 22), label="Source excerpt")


def _teaching_groups(facts):
    """Use a density budget before rendering, keeping complete claims together."""
    group, words, chars = [], 0, 0
    for block in _teaching_blocks(facts):
        if block.kind != "code":
            block = _fit_long_claim(block)
        body = visible_body(block)
        block_words = len(body.split())
        block_chars = len(body)
        new_topic = re.search(r"^Case \d+:|\bin action$", block.text, re.I)
        if group and (block.kind == "code" or new_topic or sum(fact.kind != "heading" for fact in group) == BLOCKS_PER_SLIDE
                      or words + block_words > PROSE_WORDS_PER_SLIDE or chars + 1 + block_chars > PROSE_CHARS_PER_SLIDE):
            yield group
            group, words, chars = [], 0, 0
        if block.kind == "code":
            yield [block]
            continue
        if new_topic:
            group.append(replace(block, kind="heading"))
        else:
            group.append(block)
            words += block_words
            chars += block_chars + 1
    if group:
        yield group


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


def _title_for_group(title, facts, index):
    first = facts[0].text
    if re.match(r"^Case \d+:", first, re.I):
        return lesson_title(first, title)
    if re.search(r"\bin action$", first, re.I) and len(first.split()) < 9:
        return lesson_title(first, title)
    if facts[0].kind == "code":
        lines = first.splitlines()
        if re.fullmatch(r"[A-Z][A-Z-]+\(.*\)", lines[0]):
            return lesson_title(lines[0], title)
        numbers = [match[1] for line in lines if (match := re.match(r"^\s*(\d+)\s", line))]
        if numbers:
            label = f"lines {numbers[0]}–{numbers[-1]}" if len(numbers) > 1 else f"line {numbers[0]}"
            return f"{title} · {label}"
    if index and facts[0].label and len(facts[0].label) >= 8:
        return lesson_title(facts[0].label, title)
    return f"{title} (continued)" if index else title


def _shortest_path_example(section):
    """Instantiate an extracted min-via-k rule with clearly hypothetical distances."""
    for fact in section["facts"]:
        if not re.search(r"dij\(k\)\s*=\s*min\s*\(.*dik\(k[−-]1\).*dkj\(k[−-]1\)", fact.text):
            continue
        direct, first_leg, second_leg = 10, 3, 4
        via = first_leg + second_leg
        return fact, {"layout": "lesson", "title": "A route through k can shorten the distance", "role": "example",
                "question": f"Would you keep the current distance of {direct} or go through k?",
                "comparison": True,
                "facts": [
                    Fact("", fact.source, f"i → j: {direct}", label="Current route"),
                    Fact("", fact.source, f"i → k → j: {first_leg} + {second_leg} = {via}", label="Through k"),
                    Fact("", fact.source, f"min({direct}, {via}) = {min(direct, via)}", "equation", "New distance")
                ],
                "presenter_notes": f"Compare the current distance of {direct} with the sum of both legs through k. "
                                   f"Record {min(direct, via)}. If the detour costs more, keep {direct}."}
    return None


def _recap(opening, closing_candidates, core_rule):
    if not opening or len(closing_candidates) < 2:
        return None
    terms = set(WORDS.findall(opening["title"].casefold()))
    selected = sorted(closing_candidates, key=lambda fact: (
        len(terms.intersection(WORDS.findall(fact.text.casefold()))), _strength(fact)), reverse=True)
    candidates = _distinct_support(None, [*([core_rule] if core_rule else []), *selected])
    takeaways = next(_teaching_groups(candidates), [])
    if not takeaways:
        return None
    return {"layout": "lesson", "role": "recap", "title": "Key takeaways", "facts": takeaways,
            "question": opening["title"]}


def compose(result, method, stats):
    """Compose a lesson from its question plan and source evidence."""
    if method not in {"rules", "single", "hybrid"}:
        raise ValueError("Unknown slide composition method.")
    sections = _sections(result)
    cards = study_slides(result)
    opening = cards[0] if cards and cards[0].get("kind") == "opening" else None
    with measure(stats, "layout"):
        directions = {section["id"]: _draft(section) for section in sections}
    model_sections = [section for section in sections if section["facts"] and not section["appendix"]]
    if method == "hybrid":
        model_sections = [section for section in model_sections if section["images"] or len(section["facts"]) > 8]
    stats["composition_candidate_sections"] = len(model_sections) if method != "rules" else 0
    repairs = 0
    if method != "rules" and model_sections:
        with measure(stats, "composition_model"):
            directions, repairs = _model_directions(model_sections, directions, method, stats)

    scenes = []
    used_questions = set()
    if opening:
        scenes.append({"layout": "opening", "role": "opening", "title": opening["title"],
                       "setup": opening.get("setup")})
        used_questions.add(opening["title"])
    all_facts = [fact for section in sections for fact in section["facts"]]
    references, note_only, closing_candidates = [], {}, []
    core_rule = None
    with measure(stats, "placement"):
        for section in sections:
            draft = directions[section["id"]]
            lookup = {fact.id: fact for fact in section["facts"]}
            facts = section["facts"]
            title = lesson_title(draft.headline, section["title"])
            evidence = " ".join([section["title"], *(fact.text for fact in facts)])
            if set(re.findall(r"\d+(?:\.\d+)?", title)) - set(re.findall(r"\d+(?:\.\d+)?", evidence)):
                title = section["title"]
            notes = section["source"]
            visuals = [{"layout": "visual", "role": "visual", "title": title, "visual": image,
                        "caption": _image_context(image, all_facts)} for image in section["images"]]
            if not facts and not visuals and notes:
                # A source title or a placeholder is already accounted for in notes.
                note_only.update(notes)
                continue
            groups = list(_teaching_groups(facts))
            group = [{"layout": "lesson", "role": _role(title, chunk),
                      "title": _title_for_group(title, chunk, index), "facts": chunk}
                     for index, chunk in enumerate(groups)]
            for scene in group:
                if scene["role"] == "comparison" and draft.layout == "columns" and len(scene["facts"]) == 2:
                    scene["comparison"] = True
            if len(visuals) == 1 and len(groups) == 1 and len(facts) == 1 and not draft.visual_first:
                visuals[0]["lead"] = facts[0]
                group = visuals
            elif draft.visual_first:
                group = visuals + group
            else:
                group.extend(visuals)
            if not group:
                continue
            group[0]["notes"] = notes
            question = section["original_question"]
            if question.endswith("?") and question not in used_questions and not section["appendix"]:
                group[0]["question"] = question
                used_questions.add(question)
            for scene in group:
                scene["appendix"] = section["appendix"]
            if section["appendix"]:
                references.extend(group)
                continue
            scenes.extend(group)
            if lead := lookup.get(draft.lead):
                if len(lead.text) < 200 and len(lead.text.split()) >= 5:
                    closing_candidates.append(lead)
            if not core_rule and (worked := _shortest_path_example(section)):
                core_rule, example = worked
                scenes.append(example)
    if note_only:
        if not scenes:
            scenes.append({"layout": "opening", "role": "opening", "title": "Source notes",
                           "setup": "Open the speaker notes for source details."})
        scenes[0]["notes"] = {**scenes[0].get("notes", {}), **note_only}
    if recap := _recap(opening, closing_candidates, core_rule):
        scenes.append(recap)
    scenes.extend(references)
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
        if scene["layout"] == "visual":
            visual = scene["visual"]
            content = [{"text": fact.text, "source_id": fact.source}
                       for fact in dict.fromkeys([scene.get("lead"), scene["caption"]]) if fact]
            content.append({"text": "", "source_id": visual["id"], "visual_ids": [visual["id"]]})
        card = {"kind": "appendix" if scene.get("appendix") else role, "title": scene["title"],
                "topic": "Reference" if scene.get("appendix") else LESSON_LABELS[role],
                "question": scene.get("question"), "setup": scene.get("setup"), "content": content}
        if include_notes:
            source_notes = scene.get("notes", {})
            if source_notes or scene.get("presenter_notes"):
                card["notes"] = [{"text": text, "source_id": uid} for uid, text in source_notes.items()
                                 if text.strip() and text.strip() != scene["title"]]
                if scene.get("presenter_notes"):
                    card["notes"].insert(0, {"text": scene["presenter_notes"]})
        cards.append(card)
    return cards
