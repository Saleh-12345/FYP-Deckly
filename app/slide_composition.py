"""Compose teaching layouts from a fixed question plan and its source material."""

import re
import textwrap
from collections import defaultdict
from dataclasses import dataclass, replace
from math import ceil
from typing import Literal

from pydantic import BaseModel, Field

from app.metrics import measure
from app.pipeline.slide_cards import make_slides, study_slides
from app.slide_orchestration import MODES, orchestrate


METHODS = {"linear": "Linear export", "rules": "Rules", "single": "Single prompt", "hybrid": "Hybrid",
           "teaching": "Teaching narrative"}
SOURCE_ID = re.compile(r"S(\d+)\.(\d+)")
FORMULA = re.compile(r"[=∑∫√≤≥≠±×÷∂∇<>]|\b[OΘΩ]\s*\(")
WORDS = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
FACT_LIMIT = 145
PROSE_WORDS_PER_SLIDE = 38
PROSE_CHARS_PER_SLIDE = 245
BLOCKS_PER_SLIDE = 4
CODE_LINES_PER_SLIDE = 6
CODE = re.compile(r"^[ \t]*\d+[^\S\n]{2,}\S[^\n]*\n(?:[^\n]*\n)*?[ \t]*\d+[^\S\n]{2,}\S", re.MULTILINE)
GENERIC_SETUP = re.compile(r"^(?:before the explanation, predict what causes|take a moment to consider)", re.I)
BRIDGE_WORDS = {"what", "when", "where", "which", "this", "does", "the", "and", "how", "can", "are", "why"}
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


def _text_key(text):
    return "".join(character for character in text.casefold() if character.isalnum())


def excerpt(text, width=FACT_LIMIT):
    return textwrap.shorten(text, width=width, placeholder="…")


def _facts(card, section_id, source):
    unique, facts = set(), []
    title_words = WORDS.findall(card["title"].casefold())
    has_code = any(CODE.search(text) for text in source.values())
    for uid, text in source.items():
        if not text or text.startswith(("[Image", "[No readable", "[No extractable")):
            continue
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if (3 <= len(lines) <= 7 and re.match(r"^(?:min|max)\s*:", lines[0], re.I)
                and any(re.match(r"^subject to\b", line, re.I) for line in lines[1:])):
            model = "\n".join(" ".join(line.split()) for line in lines)
            facts.append(Fact(f"{section_id}F{len(facts) + 1}", uid, model, "model"))
            continue
        if CODE.search(text):
            for routine in _code_routines(text):
                facts.extend(_code_facts(section_id, uid, routine, len(facts) + 1))
            continue
        for line in _related_lines(text):
            key = " ".join(line.casefold().split())
            if (key in unique or len(key) < 3 or _text_key(line) == _text_key(card["title"])
                    or (title_words and WORDS.findall(key) == title_words)):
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
        ocr = {_text_key(image["ocr_text"]) for image in section["images"] if image.get("ocr_text")}
        ordered = {uid: text for uid, text in sorted(source.items(), key=lambda item: (
            source_position(item[0]) if SOURCE_ID.fullmatch(item[0]) else (0, 0)))
            if uid not in visuals and _text_key(text) not in ocr}
        section["facts"] = _facts(section, section["id"], ordered)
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
        blocks.sort(key=lambda fact: (fact.kind not in {"code", "model"}, not (
                                          fact.kind == "equation" and len(fact.text.split()) >= 4),
                                      len(WORDS.findall(fact.text)) < 4,
                                      priority.get(fact.id, len(priority))))
    selected = []
    seen = set()
    words = chars = 0
    for fact in blocks:
        normalized = _text_key(fact.text)
        if normalized in seen:
            continue
        if fact.kind in {"code", "model"}:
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


def _slide_images(images):
    """Keep the instructional crops when the same slide includes spreadsheet chrome."""
    focused = []
    for image in images:
        text = image.get("ocr_text", "").casefold()
        if "excel" in text and "clipboard" in text and "paste" in text:
            continue
        focused.append(image)
    return focused or images


def _corner_example(section):
    values = []
    column = None
    for uid, text in section["source"].items():
        matches = re.findall(r"(?m)^\s*Z\s*([A-Z])\s*=\s*(-?\d+(?:\.\d+)?)\s*$", text)
        if "objective function" in text.casefold() and 3 <= len({name for name, _ in matches}) == len(matches) <= 6:
            values = [(name, float(value), value) for name, value in matches]
            column = uid
            break
    if not values or "corner" not in " ".join(section["source"].values()).casefold():
        return None
    objective = next(((uid, text.strip()) for uid, text in section["source"].items()
                      if re.fullmatch(r"Z\s*=\s*[^\n]{3,90}", text.strip())), None)
    if not objective:
        return None
    best = max(score for _, score, _ in values)
    winners = [name for name, score, _ in values if score == best]
    return {"values": [(name, value) for name, _, value in values], "winners": winners,
            "formula": objective[1], "sources": [column, objective[0]]}


def _question_adds_context(question, title):
    keywords = lambda text: set(WORDS.findall(text.casefold())) - BRIDGE_WORDS
    return bool(keywords(question) - keywords(title))


def _merge_empty_dividers(sections):
    by_page = {section["page"]: section for section in sections if section["page"] is not None}
    kept = []
    for section in sections:
        if section["facts"] or section["images"] or section["page"] is None:
            kept.append(section)
            continue
        page = section["page"]
        neighbor = next((other for number in (page + 1, page - 1) if (other := by_page.get(number))
                         and (other["facts"] or other["images"])
                         and _text_key(other["title"]) == _text_key(section["title"])), None)
        if neighbor:
            neighbor.setdefault("divider_notes", {}).update(section["source"])
        else:
            kept.append(section)
    return kept


def _local_challenge(section):
    """Turn explicit term-to-definition pairs into a decision with a verifiable answer."""
    pairs = []
    for fact in section["facts"]:
        label, separator, definition = fact.text.partition(":")
        if (separator and fact.kind == "text" and 1 <= len(label.split()) <= 4
                and 4 <= len(definition.split()) <= 14 and not re.search(r"[?!.]", label)):
            pairs.append((label.strip(), definition.strip().rstrip(".!?"), fact))
    if len({label.casefold() for label, _, _ in pairs}) < 3:
        return None
    for label, definition, fact in pairs:
        if label.casefold() in definition.casefold():
            continue
        options = [item[0] for item in pairs if item[0] != label][:2]
        # Put the correct term in source order, without a fixed correct position.
        choices = [item[0] for item in pairs if item[0] in {*options, label}]
        if len(choices) != 3:
            continue
        return {
            "question": "Which option matches this description?",
            "situation": definition[0].upper() + definition[1:] + ".",
            "choices": choices,
            "answer": f"{label}: {definition}.",
            "fact": fact,
        }
    return None


def _featured_explanation(scene, text, facts):
    if not text or not facts:
        return
    refs = list(dict.fromkeys(uid for fact in facts for uid in fact.sources))
    scene["takeaway"] = {"text": text, "sources": refs}
    # Preserve formulas and source illustrations. Use the remaining space for evidence
    # that adds something to the takeaway.
    scene["facts"] = [fact for fact in scene["facts"] if _text_key(fact.text) != _text_key(text)][:2]


def _challenge_slide(title, challenge):
    return {"layout": "challenge", "role": "challenge", "title": title,
            "setup": challenge.get("situation"), "choices": challenge.get("choices", [])}


def compose(result, method, stats):
    """Compose a lesson from its question plan and source evidence."""
    if method not in METHODS:
        raise ValueError("Unknown slide composition method.")
    sections = _merge_empty_dividers(_sections(result))
    if method in MODES:
        return orchestrate(result, sections, method, stats)
    cards = study_slides(result)
    opening = cards[0] if cards and cards[0].get("kind") == "opening" else None
    corner_examples = {section["id"]: example for section in sections if (example := _corner_example(section))}
    with measure(stats, "layout"):
        directions = {section["id"]: _draft(section) for section in sections}
    scenes = []
    used_questions = set()
    if opening:
        setup = opening.get("setup") or ""
        title = opening["title"]
        if method != "linear" and corner_examples and any("simplex" in section["title"].casefold() for section in sections):
            title = "How does Simplex find the best corner?"
            setup = "Predict what you need to compare at each feasible corner. Then check the worked example and follow how Simplex moves from corner to corner."
        scenes.append({"layout": "opening", "role": "opening", "title": title,
                       "setup": "" if GENERIC_SETUP.match(setup) else setup})
        used_questions.add(opening["title"])
    if method == "linear":
        sections.sort(key=lambda section: (section["page"] is None, section["page"] or 0))
    next_transition = 0
    challenge_budget = max(1, len(sections) // 9)
    challenge_count = 0
    with measure(stats, "placement"):
        for index, section in enumerate(sections):
            draft = directions[section["id"]]
            title = lesson_title(draft.headline, section["title"])
            evidence = " ".join([section["title"], *(fact.text for fact in section["facts"])])
            if set(re.findall(r"\d+(?:\.\d+)?", title)) - set(re.findall(r"\d+(?:\.\d+)?", evidence)):
                title = section["title"]

            candidates = [fact for fact in section["facts"] if _text_key(fact.text) != _text_key(title)]
            images = _slide_images(section["images"]) if method != "linear" else section["images"]
            preferred = [draft.lead, *draft.support]
            facts = _compact_facts(candidates, preferred, linear=method == "linear",
                                   has_images=bool(images))
            scene = {
                "layout": "lesson", "title": title, "role": _role(title, facts) if facts else "explanation",
                "facts": facts, "notes": {**section.get("divider_notes", {}), **section["source"]}, "images": images,
                "appendix": section["appendix"],
            }
            if draft.layout == "columns" and scene["role"] == "comparison" and len(facts) == 2 and not scene["images"]:
                scene["comparison"] = True
            else:
                order = {fact.id: index for index, fact in enumerate(candidates)}
                facts.sort(key=lambda fact: order[fact.id])
            question = section["original_question"]
            if method != "linear" and question.endswith("?") and question != title:
                scene["original_question"] = question
                if (question not in used_questions and index >= next_transition and not section["appendix"]
                        and _question_adds_context(question, title)):
                    scene["question"] = question
                    used_questions.add(question)
                    next_transition = index + 3
            if (method == "rules" and not section["appendix"] and section["id"] not in corner_examples
                    and challenge_count < challenge_budget and (challenge := _local_challenge(section))):
                _featured_explanation(scene, challenge["answer"], [challenge["fact"]])
                scene.update(question=None, role="reveal", comparison=False)
                scenes.append(_challenge_slide(f"Which option fits? · {title}", challenge))
                challenge_count += 1
            if method != "linear" and (example := corner_examples.get(section["id"])):
                scene.update(title="Compare the objective at each corner", role="example",
                             question="Which candidate has the highest objective value?",
                             facts=[], images=[], worked_example=example)
            scenes.append(scene)
    stats["challenge_reveal_pairs"] = challenge_count
    return scenes, 0


def lesson_cards(scenes, *, include_notes=False):
    """Send the PowerPoint teaching sequence to the browser."""
    cards = []
    for scene in scenes:
        role = scene.get("role", "explanation")
        facts = scene.get("facts", [])
        content = [{"text": fact.text, "source_id": fact.source, "source_ids": fact.sources,
                    "label": fact.label, "format": fact.kind}
                   for fact in facts if fact.text != scene["title"]]
        content.extend({"text": block["text"], "label": block.get("label"), "format": "text"}
                       for block in scene.get("authored_blocks", []))
        content.extend({"text": "", "source_id": visual["id"], "visual_ids": [visual["id"]]}
                       for visual in scene.get("images", []))
        card = {"kind": "appendix" if scene.get("appendix") else role, "title": scene["title"],
                "question": scene.get("question"), "setup": scene.get("setup"), "content": content}
        if scene.get("worked_example"):
            card["worked_example"] = scene["worked_example"]
        if scene.get("takeaway"):
            card["takeaway"] = scene["takeaway"]["text"]
        if scene.get("choices"):
            card["choices"] = scene["choices"]
        if scene.get("hypothetical"):
            card["hypothetical"] = True
        if scene.get("bridge"):
            card["bridge"] = scene["bridge"]
        if scene.get("overview"):
            card["overview"] = scene["overview"]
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
