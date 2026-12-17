"""Build the Deckly Mid Defence demo video from real saved runs.

The video only shows work the app has already done: it finds the newest Business Plan runs through the
API, writes the narration from their real numbers, records each screen in Chrome with Playwright,
voices the narration with a Microsoft Edge neural voice and assembles a captioned 1080p MP4.

It never starts a paid run. Do the runs in the app first (see demo/README.md), then:

    python demo/build_demo_video.py --base http://127.0.0.1:8010

Stages can be repeated on their own: --stages plan,voice,record,assemble (default: all).
"""
import argparse
import asyncio
import json
import re
import subprocess
import time
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "demo" / "output"
SOURCE_DECK = ROOT / "samples" / "Business Plan.pptx"
SOURCE_NAME = SOURCE_DECK.name
VOICE = "en-US-AndrewNeural"
W, H = 1920, 1080
VIEWPORT = {"width": W, "height": H}
ZOOM = 1.5  # a 1280x720 layout, rendered sharply at 1080p
FONTS = Path("/usr/share/fonts/truetype/noto")
ORANGE, ORANGE_SOFT, CREAM, INK, MUTED, NAVY = "#f26b1d", "#ffe0bd", "#fff4e3", "#2b1d12", "#7a6653", "#13203a"
METHODS = {"single": "Single prompt", "stepwise": "Stepwise", "hybrid": "Title Hybrid",
           "embedding": "Embedding Hybrid", "retrieval": "Retrieval Hybrid", "chaptered": "Chaptered Hybrid",
           "local": "Local-only"}
TAIL = 0.7  # seconds of picture held after each narration segment


def font(size, weight="Regular"):
    return ImageFont.truetype(str(FONTS / f"NotoSans-{weight}.ttf"), size)


def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def media_seconds(path):
    probe = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", probe.stderr)
    if not match:
        raise RuntimeError(f"Could not read the duration of {path}")
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


# ----------------------------------------------------------------------------------------- plan

def api(base):
    client = httpx.Client(base_url=base, timeout=60)
    client.post("/api/auth/login", json={"email": "demo@deckly.local", "password": "local"}).raise_for_status()
    return client


def find_runs(client, allow_free):
    """Return the newest real runs of the Business Plan deck that the demo will show."""
    home = None
    for run in client.get("/api/history").json()["runs"]:
        if run.get("filename") != SOURCE_NAME or run.get("approach") != "retrieval":
            continue
        data = client.get(f"/api/history/{run['id']}").json()
        meta = data.get("meta") or {}
        paid = "openrouter_paid" in (meta.get("provider") or "")
        if meta.get("composer") == "teaching" and data["lesson_slides"][0].get("kind") == "opening" and (paid or allow_free):
            home = {"id": run["id"], "data": data, "paid": paid}
            break
    if home is None:
        raise SystemExit("No Business Plan run with Retrieval Hybrid + Teaching narrative on Home yet. See demo/README.md.")

    batch = None
    for item in client.get("/api/evaluation/benchmarks").json()["benchmarks"]:
        if (item.get("status") == "finished" and item.get("source_name") == SOURCE_NAME
                and set(item.get("methods", [])) >= set(METHODS)):
            batch = client.get(f"/api/evaluation/benchmarks/{item['id']}").json()
            break
    if batch is None:
        raise SystemExit("No finished 7-method Business Plan benchmark yet. See demo/README.md.")

    study = None
    for item in client.get("/api/evaluation/reviews").json()["studies"]:
        if item.get("kind") != "pairs":
            continue
        view = client.get(f"/api/evaluation/pair-reviews/{item['id']}").json()
        if view.get("batch_id") == batch["id"]:
            study = {"id": item["id"], "share": view.get("share"), "title": view.get("title")}
            break
    return home, batch, study


def narration(home, batch, study):
    data = home["data"]
    slides = data["lesson_slides"]
    question = slides[0]["title"]
    units = len(data.get("ids") or [])
    placed = units - len(data.get("missing") or [])
    rows = {row["approach"]: row for row in batch["rows"]
            if row.get("phase") == "methods" and row.get("status") in {"success", "fallback"}}
    full = sum((row.get("quality") or {}).get("source_coverage") == 1 for row in rows.values())
    cost = sum(row.get("paid_openrouter_cost_pkr") or 0 for row in rows.values())

    bench = [f"To choose a method fairly, the benchmark runs all {len(rows)} methods on the same extracted slides, "
             "with the same pinned model."]
    if full == len(rows):
        bench.append(f"Every method placed all {units} source units.")
    else:
        bench.append(f"{full} of {len(rows)} methods placed every source unit.")
    if retrieval := rows.get("retrieval"):
        calls = retrieval.get("request_count") or 0
        bench.append(f"Retrieval Hybrid needed {calls} model call{'s' if calls != 1 else ''} "
                     f"and about {round(retrieval.get('total_seconds') or 0)} seconds.")
    if single := rows.get("single"):
        cards = (single.get("quality") or {}).get("study_cards")
        if cards:
            bench.append(f"Single prompt produced only {cards} study cards, a much flatter pyramid.")
    if "local" in rows:
        bench.append("And Local-only built a complete pyramid with no model calls at all.")
    if cost:
        bench.append(f"The whole benchmark cost about {cost:.1f} rupees.")

    review_tail = ("Results are visible only to the study owner." if study else
                   "Results are visible only to the study owner.")
    return [
        {"id": "intro", "kind": "card",
         "text": "This is Deckly, our final year design project. Deckly takes the slides a lecturer already has, "
                 "and rebuilds them as a lesson driven by questions, without dropping any of the original content. "
                 "Let's walk through the whole system, step by step."},
        {"id": "problem", "kind": "card",
         "text": "Here is a real input: a twenty-six slide lecture on the business plan. Like most decks, it is a "
                 "checklist of topics: components, sections, and takeaways. Students get coverage, but no reason "
                 "to care. Deckly keeps this content, and changes its structure."},
        {"id": "upload", "kind": "browser",
         "text": "A student or lecturer signs in and uploads the deck. We use one pipeline everywhere in this demo. "
                 "Retrieval Hybrid builds the question pyramid. The Teaching narrative composer writes the slides. "
                 "And every model call is pinned to DeepSeek V4 Flash on OpenRouter, the same settings as the benchmark."},
        {"id": "pipeline", "kind": "card",
         "text": "Behind the scenes, Deckly extracts every text box, table and image, and reads text inside images "
                 "with local OCR. Related slides are grouped in code, and the model only arranges those groups into a "
                 "pyramid of questions. Code, not the model, then checks that every source unit is placed."},
        {"id": "result", "kind": "browser",
         "text": f"Here is the result. Instead of a title, the lesson opens with a question: {question} "
                 "It asks the learner to predict first. Next comes the answer, with a map of the reasons behind it. "
                 "Each reason opens with a small claim map that shows how it supports the answer. Original diagrams "
                 "come back where they teach something. And the lesson closes by restating the answer above its "
                 "pillars: the pyramid principle, from top to bottom."},
        {"id": "details", "kind": "browser",
         "text": "Below the slides is the full question pyramid, and the lesson downloads as an editable PowerPoint, "
                 "with the original wording kept in the speaker notes. The run details prove that nothing was lost: "
                 f"{placed} of {units} source units are placed, and time, tokens and cost are recorded for every stage."},
        {"id": "benchmark", "kind": "browser", "text": " ".join(bench)},
        {"id": "slides", "kind": "browser",
         "text": "Next, every method's plan is turned into slides by the same Teaching narrative composer, so any "
                 "difference in the slides comes from the pyramid, not from the writing step. The comparison view "
                 "puts two methods side by side."},
        {"id": "review", "kind": "browser",
         "text": "Finally, people judge the slides blind. Deckly renders every deck to images and hides which "
                 "method made it. Each reviewer opens a private link, sees two decks side by side, starting with the "
                 "original lecture, and votes on curiosity, clarity, and which one they would rather study from. "
                 + review_tail},
        {"id": "outro", "kind": "card",
         "text": "That is Deckly: the same content, restructured as questions, checked by code, and measured with "
                 "benchmarks and blind review. From coverage, to curiosity."},
    ]


def stage_plan(args):
    client = api(args.base)
    home, batch, study = find_runs(client, args.allow_free)
    if study is None:
        print("Note: no blind pair review for this benchmark yet; the review scene will show the setup page only.")
    plan = {"base": args.base, "home_run": home["id"], "home_paid": home["paid"], "batch": batch["id"],
            "study": study, "scenes": narration(home, batch, study),
            "home_slides": [{"kind": s.get("kind"), "title": s.get("title"), "bridge": bool(s.get("bridge")),
                             "overview": bool(s.get("overview")),
                             "image": any(item.get("visual_ids") for item in s.get("content", []))}
                            for s in home["data"]["lesson_slides"]],
            "runs": {row["approach"]: row["run_id"] for row in batch["rows"]
                     if row.get("phase") == "methods" and row.get("status") in {"success", "fallback"}}}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    words = sum(len(scene["text"].split()) for scene in plan["scenes"])
    print(f"Plan: home run {home['id']} ({'paid' if home['paid'] else 'free lane'}), benchmark {batch['id']}, "
          f"study {study['id'] if study else '-'}; {words} narration words")


# ---------------------------------------------------------------------------------------- voice

async def speak(text, mp3, rate):
    import edge_tts
    words = []
    with mp3.open("wb") as audio:
        async for chunk in edge_tts.Communicate(text, VOICE, rate=rate, boundary="WordBoundary").stream():
            if chunk["type"] == "audio":
                audio.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                words.append({"start": chunk["offset"] / 1e7, "end": (chunk["offset"] + chunk["duration"]) / 1e7,
                              "text": chunk["text"]})
    return words


def captions(words, script):
    """Group spoken words into short caption lines, keeping the script's punctuation."""
    tokens = script.split()
    timed = []
    position = 0
    for word in words:
        # Show the script token (with its punctuation) that matches this spoken word.
        token = word["text"]
        for index in range(position, min(position + 4, len(tokens))):
            if re.sub(r"\W", "", tokens[index]).casefold() == re.sub(r"\W", "", word["text"]).casefold():
                token, position = tokens[index], index + 1
                break
        timed.append((word["start"], word["end"], token))
    sentences, current = [], []
    for item in timed:
        current.append(item)
        if item[2].endswith((".", "?", "!", ":")):
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    lines = []
    for sentence in sentences:
        length = len(" ".join(token for *_, token in sentence))
        pieces = max(1, -(-length // 58))
        target = length / pieces
        chunk = []
        for item in sentence:
            chunk.append(item)
            text = " ".join(token for *_, token in chunk)
            if len(text) >= target * .85 and pieces > 1 and item is not sentence[-1]:
                lines.append((chunk[0][0], chunk[-1][1], text))
                chunk, pieces = [], pieces - 1
                remaining = sentence[sentence.index(item) + 1:]
                target = len(" ".join(token for *_, token in remaining)) / max(1, pieces)
        if chunk:
            lines.append((chunk[0][0], chunk[-1][1], " ".join(token for *_, token in chunk)))
    return lines


def ass_file(lines, path):
    def stamp(seconds):
        centis = round(seconds * 100)
        return f"{centis // 360000}:{centis // 6000 % 60:02d}:{centis // 100 % 60:02d}.{centis % 100:02d}"
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\nWrapStyle: 0\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Caption,Noto Sans,46,&H00FFFFFF,&H00FFFFFF,&H00000000,&H9A1D120D,1,0,0,0,100,100,0,0,3,14,0,2,"
        "120,120,46,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    events = "".join(f"Dialogue: 0,{stamp(a)},{stamp(b + .15)},Caption,,0,0,0,,{text}\n" for a, b, text in lines)
    path.write_text(header + events, encoding="utf-8")


def stage_voice(args):
    plan = json.loads((OUT / "plan.json").read_text(encoding="utf-8"))
    voice_dir = OUT / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)
    for scene in plan["scenes"]:
        mp3 = voice_dir / f"{scene['id']}.mp3"
        words = asyncio.run(speak(scene["text"], mp3, args.rate))
        ass_file(captions(words, scene["text"]), voice_dir / f"{scene['id']}.ass")
        scene["seconds"] = round(media_seconds(mp3), 2)
        print(f"voice {scene['id']}: {scene['seconds']} s")
    (OUT / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Narration total: {sum(s['seconds'] + TAIL for s in plan['scenes']):.0f} s")


# --------------------------------------------------------------------------------------- record

CURSOR = """
(() => {
  if (window.__demoCursor) return; window.__demoCursor = true;
  const add = () => {
    document.documentElement.style.zoom = '__ZOOM__';
    const dot = document.createElement('div');
    dot.id = 'demo-cursor';
    Object.assign(dot.style, {position: 'fixed', left: '-40px', top: '-40px', width: '22px', height: '22px',
      borderRadius: '50%', background: 'rgba(242,107,29,.85)', border: '3px solid #fff',
      boxShadow: '0 2px 10px rgba(0,0,0,.35)', zIndex: 2147483647, pointerEvents: 'none',
      transform: 'translate(-50%,-50%)', transition: 'width .12s, height .12s'});
    document.documentElement.append(dot);
    addEventListener('mousemove', e => { dot.style.left = e.clientX + 'px'; dot.style.top = e.clientY + 'px'; }, true);
    addEventListener('mousedown', () => { dot.style.width = dot.style.height = '34px'; }, true);
    addEventListener('mouseup', () => { dot.style.width = dot.style.height = '22px'; }, true);
  };
  document.readyState === 'loading' ? addEventListener('DOMContentLoaded', add) : add();
})();
"""


class Scene:
    """Pace one recorded scene to its narration length."""

    def __init__(self, page, seconds):
        self.page, self.seconds, self.started = page, seconds, None

    def begin(self, lead_from):
        self.started = time.monotonic()
        return self.started - lead_from

    def until(self, fraction):
        """Wait until this fraction of the narration has elapsed."""
        remaining = self.started + self.seconds * fraction - time.monotonic()
        if remaining > 0:
            self.page.wait_for_timeout(remaining * 1000)

    def point(self, locator, click=False, pause=350):
        locator.scroll_into_view_if_needed()
        box = locator.bounding_box()
        if box:
            self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=22)
            self.page.wait_for_timeout(pause)
        if click:
            locator.click()

    def scroll_to(self, locator, offset=90):
        self.page.evaluate("([el, offset]) => window.scrollTo({top: el.getBoundingClientRect().top + scrollY - offset,"
                           " behavior: 'smooth'})", [locator.element_handle(), offset])
        self.page.wait_for_timeout(700)


def scene_upload(scene, page, plan):
    page.goto(f"{plan['base']}/index.html")
    page.wait_for_selector("#drop")
    page.evaluate("localStorage.removeItem('cne:method:v2')")
    lead = scene.begin(scene.opened)
    page.wait_for_timeout(600)
    scene.point(page.locator("#drop"))
    page.set_input_files("#file", str(SOURCE_DECK))
    scene.until(.22)
    scene.point(page.locator("#generation-summary"), click=True)
    scene.scroll_to(page.locator("#generation-summary"), 40)
    scene.point(page.locator('#home-methods input[value="retrieval"]'))
    scene.until(.48)
    scene.point(page.locator("#home-composer"))
    scene.until(.66)
    page.wait_for_selector("#home-provider-options:not([hidden])")
    scene.point(page.locator("#home-provider"))
    page.select_option("#home-provider", "openrouter_paid")
    scene.until(.86)
    scene.point(page.locator("#run"))
    return lead


def scene_result(scene, page, plan):
    page.goto(f"{plan['base']}/result.html?run={plan['home_run']}")
    page.wait_for_selector("#result-slides:not([hidden])")
    page.evaluate("document.getElementById('result-pyramid').open = false")
    page.wait_for_timeout(300)
    lead = scene.begin(scene.opened)
    scene.scroll_to(page.locator("#result-slides"), 10)
    slides = plan["home_slides"]
    picks = [0, 1]
    for test in (lambda s: s["bridge"], lambda s: s["image"]):
        index = next((i for i, s in enumerate(slides) if i not in picks and test(s)), None)
        if index is not None:
            picks.append(index)
    picks = sorted(set(picks)) + [len(slides) - 1]
    current = 0
    for number, target in enumerate(picks):
        scene.until(.04 + .92 * number / len(picks))
        next_button = page.locator("#next-slide")
        while current < target:
            if current == target - 1:
                scene.point(next_button, pause=150)
            next_button.click()
            current += 1
            page.wait_for_timeout(90)
    return lead


def scene_details(scene, page, plan):
    page.goto(f"{plan['base']}/result.html?run={plan['home_run']}")
    page.wait_for_selector("#result-pyramid:not([hidden])")
    page.evaluate("document.getElementById('result-pyramid').open = true")
    lead = scene.begin(scene.opened)
    scene.scroll_to(page.locator("#result-pyramid"), 60)
    page.evaluate("document.querySelectorAll('#result-tree details').forEach(d => d.open = true)")
    scene.until(.18)
    page.mouse.wheel(0, 260)
    scene.until(.30)
    scene.point(page.locator("#download-powerpoint"))
    scene.until(.42)
    page.goto(f"{plan['base']}/Engineering.html?run={plan['home_run']}")
    page.wait_for_selector("#run-info:not([hidden])")
    scene.scroll_to(page.locator("#run-coverage-heading"), 30)
    scene.point(page.locator("#summary"))
    scene.until(.66)
    scene.point(page.locator("#advanced-diagnostics > summary"), click=True)
    scene.scroll_to(page.locator("#ledger"), 160)
    scene.until(.84)
    page.mouse.wheel(0, 300)
    return lead


def choose_report(page, batch):
    page.wait_for_selector(f'#evaluation-report option[value="{batch}"]', state="attached")
    page.select_option("#evaluation-report", batch)
    page.wait_for_timeout(1500)


def scene_benchmark(scene, page, plan):
    page.goto(f"{plan['base']}/Engineering.html?evaluation#benchmarks")
    page.wait_for_selector("#evaluation-run-form")
    page.wait_for_timeout(1200)
    lead = scene.begin(scene.opened)
    form = page.locator("#evaluation-run-form")
    scene.scroll_to(page.locator("#evaluation-benchmarks"), 20)
    form.locator('input[name="file"]').set_input_files(str(SOURCE_DECK))
    page.wait_for_timeout(900)
    for box in form.locator('#evaluation-methods input[type="checkbox"]').all():
        if not box.is_checked():
            box.check()
            page.wait_for_timeout(120)
    scene.until(.16)
    provider = form.locator('select[name="provider"]')
    scene.point(provider)
    provider.select_option("openrouter_paid")
    scene.until(.30)
    page.goto(f"{plan['base']}/Engineering.html?evaluation#compare")
    choose_report(page, plan["batch"])
    page.locator('#comparison-views [data-view="metrics"]').click()
    page.wait_for_timeout(1200)
    scene.scroll_to(page.locator("#comparison-views"), 20)
    scene.until(.62)
    page.mouse.wheel(0, 320)
    scene.until(.82)
    page.mouse.wheel(0, 320)
    return lead


def scene_slides(scene, page, plan):
    page.goto(f"{plan['base']}/Engineering.html?evaluation#plan-to-slides")
    page.wait_for_selector("#composition-run-form")
    page.wait_for_selector(f'#composition-run-form select[name="batch"] option[value="{plan["batch"]}"]',
                           state="attached")
    page.select_option('#composition-run-form select[name="batch"]', plan["batch"])
    page.wait_for_timeout(2000)
    lead = scene.begin(scene.opened)
    scene.scroll_to(page.locator("#composition-plans"), 140)
    scene.until(.18)
    results = page.locator("#composition-results")
    if results.is_visible():
        scene.scroll_to(results, 20)
    scene.until(.45)
    page.goto(f"{plan['base']}/Engineering.html?evaluation#compare")
    choose_report(page, plan["batch"])
    page.locator('#comparison-views [data-view="plan"]').click()
    runs = plan["runs"]
    if "single" in runs:
        page.select_option("#comparison-left", runs["single"])
    if "retrieval" in runs:
        page.select_option("#comparison-right", runs["retrieval"])
    page.wait_for_timeout(2500)
    scene.scroll_to(page.locator("#comparison-panes"), 10)
    for fraction in (.68, .80, .90):
        scene.until(fraction)
        for side in ("left", "right"):
            button = page.locator(f"#comparison-content-{side} .slide-nav-arrow.next")
            if button.count() and button.first.is_enabled():
                button.first.click()
    return lead


def scene_review(scene, page, plan):
    study = plan.get("study")
    page.goto(f"{plan['base']}/Engineering.html?evaluation#reviews")
    page.wait_for_selector("#evaluation-reviews:not([hidden])")
    page.wait_for_timeout(1500)
    if study:
        page.wait_for_selector(f'#evaluation-study option[value="{study["id"]}"]', state="attached")
        page.select_option("#evaluation-study", study["id"])
        page.wait_for_timeout(1500)
    lead = scene.begin(scene.opened)
    scene.scroll_to(page.locator("#evaluation-blind-setup"), 20)
    scene.until(.12)
    scene.scroll_to(page.locator("#evaluation-study-panel"), 20)
    scene.until(.26)
    if not study:
        return lead
    page.goto(f"{plan['base']}/Engineering.html#pairs={study['id']}.{study['share']}")
    start = page.locator("#pair-start")
    start.wait_for(state="visible")
    scene.point(start, click=True)
    page.wait_for_selector("#pair-work:not([hidden])")
    page.wait_for_timeout(2000)
    scene.scroll_to(page.locator("#pair-panes"), 10)
    scene.until(.50)
    for deck in (0, 1):
        nav = page.locator(f'.pair-deck[data-deck="{deck}"] .pair-slide-nav button').last
        scene.point(nav, click=True, pause=200)
        page.wait_for_timeout(700)
    scene.until(.68)
    questions = page.locator("#pair-questions fieldset")
    scene.scroll_to(questions.first, 120)
    for index, choice in enumerate(("b", "b", "b")):
        option = questions.nth(index).locator(f'input[value="{choice}"]')
        scene.point(option.locator(".."), click=True, pause=250)
        scene.until(.74 + .07 * index)
    scene.point(page.locator("#pair-next"))
    return lead


RECORDERS = {"upload": scene_upload, "result": scene_result, "details": scene_details,
             "benchmark": scene_benchmark, "slides": scene_slides, "review": scene_review}


def stage_record(args):
    from playwright.sync_api import sync_playwright
    plan = json.loads((OUT / "plan.json").read_text(encoding="utf-8"))
    video_dir = OUT / "video"
    video_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=not args.headed)
        login = browser.new_context()
        login.request.post(f"{plan['base']}/api/auth/login", data={"email": "demo@deckly.local", "password": "local"})
        state = login.storage_state()
        login.close()
        for scene in plan["scenes"]:
            if scene["kind"] != "browser" or (args.only and scene["id"] not in args.only):
                continue
            seconds = scene["seconds"] + TAIL
            context = browser.new_context(viewport=VIEWPORT, storage_state=state,
                                          record_video_dir=str(video_dir / scene["id"]),
                                          record_video_size={"width": W, "height": H})
            context.add_init_script(CURSOR.replace("__ZOOM__", str(ZOOM)))
            page = context.new_page()
            pacer = Scene(page, seconds)
            pacer.opened = time.monotonic()
            lead = RECORDERS[scene["id"]](pacer, page, plan)
            pacer.until(1.0)
            page.wait_for_timeout(400)
            video = page.video
            context.close()
            target = video_dir / f"{scene['id']}.webm"
            Path(video.path()).replace(target)
            scene["lead"] = round(lead, 2)
            print(f"recorded {scene['id']}: lead {lead:.1f} s")
        browser.close()
    (OUT / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")


# ----------------------------------------------------------------------------------------- cards

def wrap(draw, text, face, width):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=face) <= width:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + [line] if line else lines


def card_base(dark=False):
    image = Image.new("RGB", (W, H), NAVY if dark else CREAM)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, W, 14), fill=ORANGE)
    draw.text((120, 980), "Deckly · FYDP Mid Defence · SEECS, NUST", font=font(30, "SemiBold"),
              fill="#c8d0e0" if dark else MUTED)
    return image, draw


def card_intro(path, plan):
    image, draw = card_base(dark=True)
    draw.text((120, 250), "Deckly", font=font(150, "Bold"), fill="white")
    y = 450
    for line in wrap(draw, "From Coverage to Curiosity: applying the Pyramid Principle to lecture structuring",
                     font(54, "SemiBold"), 1500):
        draw.text((120, y), line, font=font(54, "SemiBold"), fill=ORANGE_SOFT)
        y += 74
    draw.text((120, y + 40), "Omer Farooq  ·  Abrar Butt  ·  M. Abdullah Saleh", font=font(40), fill="white")
    draw.text((120, y + 100), "Supervisor: Syed Imran Ali   ·   Co-supervisor: Hafiz Bilal Ali", font=font(34),
              fill="#c8d0e0")
    image.save(path)


def card_problem(path, plan):
    image, draw = card_base()
    draw.text((120, 70), "The input: a real 26-slide lecture", font=font(64, "Bold"), fill=INK)
    draw.text((120, 165), "Business Plan  ·  a checklist of topics", font=font(38), fill=MUTED)
    thumbs = sorted((OUT / "source").glob("page-*.png"), key=lambda p: int(p.stem.split("-")[1]))
    cols, tw = 6, 262
    th = round(tw * 9 / 16)
    for index, thumb in enumerate(thumbs[:24]):
        x, y = 120 + (index % cols) * (tw + 18), 250 + (index // cols) * (th + 18)
        with Image.open(thumb) as slide:
            image.paste(slide.convert("RGB").resize((tw, th)), (x, y))
        draw.rectangle((x, y, x + tw, y + th), outline="#e0cfb4", width=2)
    image.save(path)


def card_pipeline(path, plan):
    image, draw = card_base()
    draw.text((120, 70), "What happens after Upload", font=font(64, "Bold"), fill=INK)
    steps = [("Extract", "text, tables,\nimages + OCR"), ("Group", "related slides,\nin code"),
             ("Pyramid", "groups become\nquestions"), ("Check", "every unit\nplaced once"),
             ("Compose", "teaching\nslides"), ("Export", "cards and\nPowerPoint")]
    box_w, gap, top = 244, 43, 320
    for index, (title, body) in enumerate(steps):
        x = 120 + index * (box_w + gap)
        code = index in (0, 1, 3, 5)
        draw.rounded_rectangle((x, top, x + box_w, top + 290), radius=26, fill="white" if code else ORANGE_SOFT,
                               outline=ORANGE if not code else "#e0cfb4", width=4)
        draw.text((x + 24, top + 30), title, font=font(40, "Bold"), fill=INK)
        draw.multiline_text((x + 24, top + 104), body, font=font(28), fill=MUTED, spacing=10)
        draw.text((x + 24, top + 228), "code" if code else "model", font=font(26, "SemiBold"),
                  fill=MUTED if code else ORANGE)
        if index < len(steps) - 1:
            ax = x + box_w + 10
            draw.polygon([(ax, top + 131), (ax + 22, top + 145), (ax, top + 159)], fill=ORANGE)
    draw.text((120, 720), "Pinned model: DeepSeek V4 Flash on OpenRouter  ·  same settings on Home, benchmark and review",
              font=font(34, "SemiBold"), fill=INK)
    image.save(path)


def card_outro(path, plan):
    image, draw = card_base(dark=True)
    draw.text((120, 200), "From coverage to curiosity", font=font(88, "Bold"), fill="white")
    points = ["Same lecture content, restructured as a question pyramid",
              "Completeness checked by code: every source unit placed",
              "Measured: pinned benchmark across seven methods",
              "Judged: blind side-by-side review against the original"]
    for index, point in enumerate(points):
        y = 400 + index * 100
        draw.ellipse((124, y + 16, 148, y + 40), fill=ORANGE)
        draw.text((180, y), point, font=font(46), fill="white")
    image.save(path)


CARDS = {"intro": card_intro, "problem": card_problem, "pipeline": card_pipeline, "outro": card_outro}


def render_source_thumbnails():
    target = OUT / "source"
    if any(target.glob("page-*.png")):
        return
    target.mkdir(parents=True, exist_ok=True)
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(target), str(SOURCE_DECK)],
                   check=True, capture_output=True, timeout=240)
    pdf = target / f"{SOURCE_DECK.stem}.pdf"
    subprocess.run(["pdftoppm", "-scale-to", "480", "-png", str(pdf), str(target / "page")], check=True, timeout=240)


# -------------------------------------------------------------------------------------- assemble

def stage_assemble(args):
    plan = json.loads((OUT / "plan.json").read_text(encoding="utf-8"))
    render_source_thumbnails()
    parts = OUT / "parts"
    parts.mkdir(parents=True, exist_ok=True)
    listing = []
    for scene in plan["scenes"]:
        seconds = scene["seconds"] + TAIL
        voice = OUT / "voice" / f"{scene['id']}.mp3"
        subs = (OUT / "voice" / f"{scene['id']}.ass").as_posix().replace(":", r"\:")
        fade = f"fade=t=in:st=0:d=0.35,fade=t=out:st={seconds - .35:.2f}:d=0.35"
        if scene["kind"] == "card":
            still = parts / f"{scene['id']}.png"
            CARDS[scene["id"]](still, plan)
            video_in = ["-loop", "1", "-framerate", "30", "-t", f"{seconds:.2f}", "-i", str(still)]
            prep = "scale=1920:1080,format=yuv420p"
        else:
            video_in = ["-ss", f"{scene.get('lead', 0):.2f}", "-i", str(OUT / "video" / f"{scene['id']}.webm")]
            prep = (f"scale=1920:1080,fps=30,tpad=stop_mode=clone:stop_duration={seconds:.2f},"
                    f"trim=duration={seconds:.2f},setpts=PTS-STARTPTS,format=yuv420p")
        out = parts / f"{scene['id']}.mp4"
        subprocess.run([ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", *video_in, "-i", str(voice),
                        "-filter_complex",
                        f"[0:v]{prep},{fade},subtitles=filename='{subs}':fontsdir='{FONTS}'[v];"
                        f"[1:a]apad=whole_dur={seconds:.2f},afade=t=out:st={seconds - .25:.2f}:d=0.25[a]",
                        "-map", "[v]", "-map", "[a]", "-t", f"{seconds:.2f}", "-r", "30",
                        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", str(out)], check=True)
        listing.append(f"file '{out.as_posix()}'")
        print(f"assembled {scene['id']} ({seconds:.1f} s)")
    (parts / "list.txt").write_text("\n".join(listing) + "\n", encoding="utf-8")
    final = OUT / args.name
    subprocess.run([ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", str(parts / "list.txt"), "-c", "copy", "-movflags", "+faststart", str(final)], check=True)
    print(f"Video: {final} ({media_seconds(final):.0f} s)")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="http://127.0.0.1:8000", help="Running Deckly server")
    parser.add_argument("--stages", default="plan,voice,record,assemble")
    parser.add_argument("--only", nargs="*", help="Record only these browser scenes")
    parser.add_argument("--rate", default="+0%", help="Voice speed, e.g. +5%%")
    parser.add_argument("--headed", action="store_true", help="Show the browser while recording")
    parser.add_argument("--allow-free", action="store_true", help="Accept a free-lane Home run (dry runs only)")
    parser.add_argument("--name", default="deckly-mid-defence-demo.mp4")
    args = parser.parse_args()
    stages = {"plan": stage_plan, "voice": stage_voice, "record": stage_record, "assemble": stage_assemble}
    for name in args.stages.split(","):
        stages[name](args)


if __name__ == "__main__":
    main()
