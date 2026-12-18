# Deckly technical walkthrough for the mid-defense

Start with the one-minute explanation, then learn the two method tables and the three meanings of coverage. The rest follows the data through the actual app and gives you precise answers for panel questions.

## One-minute explanation

> Deckly turns an uploaded lecture into an editable, question-led study deck. First, our Python code reads the file and gives each extracted piece an ID. That lets us trace material back to the original lecture. Second, the default method groups adjacent slides with similar vocabulary and asks a language model to arrange short group descriptions into a main question and supporting questions. Our code reconnects those questions to the original material and checks coverage. Third, a separate model pass writes the teaching slides from that plan and its source evidence. Our code checks the references, puts fuller material in speaker notes, and renders the same lesson in the browser and as editable PowerPoint. We have separate benchmarks for building the question plan and for turning a fixed plan into slides.

For the presentation example, ask how to find out whether students will pay for lunch delivery. The main question breaks into three smaller questions about the customers, how to take orders, and what evidence to collect. Taking paid orders on WhatsApp gives the answer. That is a simple illustration of the teaching structure used in the presentation. The saved live-demo deck uses the history lecture.

## 1. Browser, backend and job lifecycle

- The stack is plain HTML, CSS and JavaScript in `web/`; FastAPI and Uvicorn serve the pages and API from `app/server.py`; SQLite stores accounts, sessions and review records; the filesystem stores source files, outputs, model cache and most benchmark artifacts. The normal entry point in the launchers is `app.server:app`. The architecture document includes earlier proposals, and the startup code identifies the stack actually running.
- Home accepts drag/drop or a file picker. On submit, `web/app.js → initHome()` posts multipart data to `POST /api/deck-jobs` with `approach=hybrid` and `composer=teaching`. These mean Title Hybrid for the **question tree** and Teaching Narrative for the **renderable slides**. The endpoint itself defaults to Rules if a caller omits the composer. The browser has a compatibility fallback to the older synchronous `POST /api/run` when the job endpoint returns 404 or 405.
- `save_upload()` checks the extension and writes the original file under `data/uploads/<uuid>.<extension>` in 1 MiB chunks. It calculates the SHA-256 of the exact bytes as it writes. The UUID identifies the run, whereas the hash identifies the file content. A separate endpoint can detect an exact prior upload by hash. The normal Home request still creates a new run, and identical model prompts may hit the separate model cache.
- The job route creates an owner-scoped job JSON and returns HTTP 202 with its ID. FastAPI runs the work in a background task in the server process. A lock protects status writes and the in-memory set of active jobs. The browser stores the pending ID in session storage and polls about every 1.2 seconds. Polling can reconnect after a browser network interruption. The UI shows stages and retry countdowns rather than a percentage derived from provider work.
- Job states include queued, running, finished, failed and provider unavailable. A saved queued or running job absent from the active set is reported as interrupted after a restart. A fresh upload is needed to run it again. A 400 generally covers invalid input or an unreadable file, 502 covers a model-output failure, and 503 covers provider availability or a pinned-model mismatch. A failed generation still produces a metrics record when it reaches the instrumented pipeline.

Code: `web/app.js:178`, `app/server.py:255`, `app/server.py:274`, `app/server.py:329`, `app/server.py:403`.

## 2. Extraction and the source ID contract

The extractor returns four values: the source units, candidate defined terms, visuals, and a warning if relevant. Each text unit carries a logical source position, title, raw extracted text, and an ID such as `S4.2`. That means the second extracted unit on source slide or page 4. A unit is a parsing block, and its size depends on the file format.

| Input | Local processing and ID granularity | Boundaries |
| --- | --- | --- |
| PPTX | python-pptx reads shapes, recurses into grouped shapes, collects nonempty text from paragraph runs and joins readable table cells by row. Typically one unit per text/table shape and one per picture. Native slide title is stored as metadata. | Text from original speaker notes is outside this extraction path. Editable graphic structure, master-slide content, and animation semantics are outside the general source-unit guarantee. |
| PowerPoint pictures | RapidOCR runs locally on the embedded picture bytes. OCR text and the image's base64 data URL share the picture's source ID. If OCR finds nothing or fails, the source picture and a placeholder still carry the reference. | OCR reads visible text. Understanding what an unlabeled drawing means is a different task. |
| PPT | Converts to PPTX in a temporary directory with LibreOffice. If LibreOffice is absent, the Windows path can use installed PowerPoint. The resulting PPTX goes through the same parser. | Conversion depends on a locally installed tool. |
| PDF | pypdf extracts selectable text. Each page becomes one unit. Benchmark page ranges keep the original numbers. | Image-only pages get placeholders and a warning. There is no scanned-PDF OCR or dedicated PDF table reconstruction. Encrypted PDFs are rejected. |
| DOCX | python-docx walks top-level body blocks in document order. Paragraphs and nonempty table rows receive IDs under logical page 1. | Embedded images receive a warning and are outside extraction. The whole document is treated as one source range. |

PowerPoint compatibility images can supply a visual fallback for graphics or equations whose structure the parser cannot read. LibreOffice can convert supported EMF/WMF visual assets for display. Visual retention and extracted text retention are measured separately. The raw upload stays on the server. Model requests include selected text, IDs, and in composition the image IDs and OCR descriptions. The shown path uses local parsing and OCR before sending prompt content to external providers.

Code: `app/pipeline/extract.py:20`, `app/pipeline/extract.py:38`, `app/pipeline/extract.py:112`, `app/pipeline/extract.py:143`, `app/pipeline/extract.py:230`, `app/pipeline/slide_visuals.py`.

## 3. Slides to plan and the seven available methods

A question pyramid is a tree. Each node has a question, a list of source IDs, and children. The root can also carry a short prediction setup. A tree answers “what should the learner figure out, and what questions support it?” The slide composer later decides what goes on each final slide.

| Method | Exactly what happens |
| --- | --- |
| Single prompt | The gateway sends all tagged text units to the model with `single.txt`. The model returns a complete tree containing source IDs. Coverage repair can add calls afterward. |
| Stepwise | The model uses `split.txt` on the full tagged source and returns groups. The second prompt, `layer.txt`, receives an indexed list of group questions and asks how to put them under higher-level questions. Code checks the returned indices and keeps unmentioned groups. An oversized second prompt can leave a flat tree. |
| Title Hybrid, the Home default | Code forms a profile for each source slide from its title and short excerpts. It compares adjacent profiles with Jaccard overlap, meaning shared terms divided by all distinct terms. At 0.18 or above, the next slide can join the group, up to four slides. One ordinary hierarchy request sees group IDs, titles and selected evidence. Code expands the model's group references back into original source IDs. |
| Embedding Hybrid | The same structure with a different grouping test. FastEmbed runs all-MiniLM-L6-v2 locally, turning each profile into a vector. Adjacent normalized vectors join at dot product 0.50 or higher. This can match related wording even when the two slides share few literal terms. Initial model loading and inference have a local time cost. |
| Retrieval Hybrid | Starts with embedding-based grouping. For each group's title query it searches excerpts from this upload or benchmark range, combining 70% vector similarity, 30% lexical overlap, and a 0.12 bonus for passages in the group. High-ranked snippets fit into the evidence budget. This can bring in a useful cross-reference while the source ID still belongs to its original group. |
| Chaptered Hybrid | Chooses contiguous chapters using section headings and low vocabulary overlap. On longer inputs the boundary logic normally works within 3–10 slides. It runs Title Hybrid per chapter and sends short chapter summaries to create a common opening. One chapter skips synthesis. Runs are sequential by default, with optional worker parallelism. Ordinary model-output errors can use local chapter or synthesis fallbacks. Provider unavailability and model mismatch can surface as failures. |
| Local-only | Uses Title Hybrid's local grouping and rule-based question generation, a local plan, and Rules composition when requested through the app. This gives a zero-provider-call baseline. |

In the Hybrid methods, profiles draw on up to eight deduplicated source lines per slide, with math-like lines prioritized. Each evidence string has a 360-character budget and includes up to three selected passages. The model returns a root and known group references such as `G2`. Hydration consumes each valid group at most once, disregards unknown references and keeps unused groups attached. The model arranges evidence, and the original texts and IDs stay in code. For oversized requests, the implementation can recursively split if a positive prompt-byte budget is explicitly enabled. Hybrid-like splits prefer slide boundaries. The default budget is zero, so prompt splitting is opt-in.

Code: `app/pipeline/run_deck.py:17`, `app/pipeline/single_prompt.py`, `app/pipeline/stepwise.py`, `app/pipeline/hybrid.py:52`, `app/pipeline/hybrid.py:169`, `app/pipeline/chaptered.py:21`.

## 4. Coverage, question cleanup and the text plan

1. **ID validation.** Traverse the returned tree and keep the first occurrence of each valid extracted ID. Count duplicates and invented IDs and remove those references. Compare the placed set with the set from extraction. If IDs are missing, give the model only those units and the existing questions. Accept a repair only when its ID is valid and unused and its destination is an existing question. Try up to three times with model methods and stop early if a round adds nothing. Local-only skips model repair.
2. **Question cleanup.** Replace generic, malformed or answer-giving opening questions in applicable cases. A source-grounded rules module can supply a replacement prompt, shorten redundant branching and collapse empty single-child nodes while retaining IDs. Some local heuristics are specific to shortest-path material. These are rules about question form and grounding signals, not a mathematical proof of conceptual disjointness.
3. **Source cards.** Code attaches the original text and linked visual IDs to each tree node. An opening card comes first. Units still unplaced in the tree are visible to the downstream pipeline through an appendix card and stay on the missing-ID report.
4. **Text plan.** A local planner turns Rules scenes into lines of text and references with fuller source notes. The older Single and Stepwise path can use a separate `plan.txt` model request and has a local fallback for ordinary model errors. The controlled benchmarks force the same local planner across methods. Home also uses the local text planner when it later runs the Teaching Narrative author.
5. **Fidelity check.** The formula detector looks for short text lines with mathematical symbols. Candidate definitions are bold spans found inside longer paragraph text. The checker normalizes whitespace and looks for the exact formula string and a case-insensitive match for each term in `plan_text`. Missing strings are reported. This detects some losses and some harmless rewrites. It cannot prove mathematical equivalence, validate the original lecture, or verify every paraphrased final slide.

Code: `app/pipeline/check_ids.py:66`, `app/pipeline/curiosity.py:88`, `app/pipeline/slide_cards.py:3`, `app/pipeline/slide_plan.py:40`, `app/pipeline/check_details.py:11`.

## 5. Plan to slides and Teaching Narrative

Composition reassembles evidence by original source page so text and images from that page can travel together even when they were assigned to different tree branches. Composition uses IDs such as `B2` for evidence sections. A section maps to underlying source-unit IDs such as `S4.2`. The stable source IDs are what make the output traceable.

| Composer | What decides the slide content |
| --- | --- |
| Linear export | Local baseline. Prioritizes straightforward source-order presentation and pagination. |
| Rules | Local evidence selection, source headings, layout heuristics, compact body blocks, and notes for dense details and longer code. Can produce simple prediction/reveal pairs or topic-specific worked examples when its rules match. |
| Single prompt | Model authors teaching slides from the saved question plan and evidence. Uses the largest chapter-size cap of the three model composers. Large inputs may still be chunked. |
| Hybrid | Model authors slides in smaller evidence batches. This name refers to composition, independent of Title Hybrid or Embedding Hybrid in the earlier tree stage. |
| Teaching Narrative | Model authoring prompt emphasizes a governing question, supporting claims, a thread across slides, and challenges, reveals and transfer where useful. This is the Home composer. |

The author sees the opening question, supporting questions, and text evidence with section IDs. The first authoring batch also gets an overview. Later batches receive the established answer and pillars when available. Chunk size is derived from the output-token limit and the method's cap. The model can return explanations, comparisons, processes, examples, challenges, reveals, recaps, source references, requested image IDs, choices and speaker notes. It may combine or skip topic sections in the visible sequence. Prediction/reveal is a teaching instruction, so inspect individual decks before claiming both are present.

Local normalization accepts recognized field aliases, drops entries without readable text, checks source identifiers, keeps up to two cited images per slide, and converts a comparison or process with too little content to a regular explanation. The audit records issues such as missing citations, repeated body text, unmatched numbers, or a missing challenge in a relevant batch. These are review signals. A slide may still render with an audit finding. An unreadable authoring chapter can leave the readable chapters intact, and a run with no usable authored slides fails. Older saved runs without authored scenes render with the deterministic Rules composer.

The layout aims for one or two substantial body points on ordinary slides and more for some process, recap and challenge layouts. It preserves fuller wording and cited source content in notes, keeps each section's exact text the first time that section is cited, and adds unshown source text to the last scene's notes. A valid overview map is shown at most once. A pillar bridge connects the lesson's answer to the supporting claim and its subclaims on the first eligible teaching slide for that pillar. Detail slides can stay diagram-free.

Code: `app/slide_composition.py:178`, `app/slide_composition.py:489`, `app/slide_orchestration.py:99`, `app/slide_orchestration.py:254`, `app/slide_orchestration.py:410`, `app/prompts/orchestrate_slides.txt`.

## 6. Results, storage, accounts and export

- `data/outputs/<id>.json` contains the question tree, source IDs and missing IDs, plan text, original-source cards, visuals, warnings, metadata, and authored scenes when produced. `<id>.meta.json` indexes the original filename, time and content hash. `<id>.metrics.json` records performance and failures. The job status file is under `data/outputs/deck-jobs/`. Saved decks filters main-scope Title Hybrid results, then the browser shows the newest result per filename.
- `GET /api/history/<id>` reopens the saved JSON and adapts its scenes into browser slide cards with notes. The browser displays one slide at a time, resolves visual IDs, renders maps, and provides arrow, keyboard and dot navigation. It also displays the collapsible question tree. Main browser playback uses data from the server, so saved runs open without a fresh model call.
- `GET /api/history/<id>/powerpoint` renders the saved scenes in memory with python-pptx, or makes Rules scenes for older results. It builds native PowerPoint text boxes, shapes and connectors, and uses embedded image objects for source pictures. It sizes and places images in defined regions, uses fit checks and notes for overflow, and writes original source IDs and notes into slide notes. Browser and PPTX share content and diagram data, with separate HTML and PowerPoint layout engines. Downloading is separate from generation and uses zero additional model calls.
- Accounts and sessions live in `data/app.db`. Normal password registration uses a random salt and scrypt, login checks it, and the server issues a random 14-day session token in an HttpOnly, SameSite=Lax cookie. The browser asks who it is through `/api/auth/me`. Direct loopback requests with a local hostname and without forwarding headers can use the shared local demo account. Google sign-in is disabled by the running `app.server` auth configuration.
- Job polling checks its owner. Normal evaluation work is scoped to the current account, with broader local demo admin visibility. Main saved history is shared by signed-in users in this build. Treat this as a local MVP when discussing storage and isolation. The health endpoint reports whether provider keys are configured. It does not exercise provider uptime.

Code: `app/server.py:46`, `app/server.py:151`, `app/server.py:203`, `app/accounts.py:23`, `app/local_guest.py:13`, `web/app.js:318`, `app/pptx_export.py:543`, `app/pptx_export.py:674`.

## 7. Gateway, retries and cost

- `app/llm.py` loads local environment configuration, fills prompt templates from `app/prompts/`, and sends HTTP requests through httpx. Gemini uses its native request/response format. OpenRouter, Groq, Mistral and OpenCode use chat-completion formats in this implementation. Both default routing lanes currently try OpenRouter, Gemini, Groq, Mistral, then OpenCode, skipping providers without configured keys.
- With multiple providers available, the gateway tries alternatives before waiting through transient failures. Rate limits, temporary server errors and transport failures can retry using the provider hint or backoff with jitter. The default provider retry-wait allowance is 120 seconds. Actual network request time and local work are separate from that allowance. Invalid credentials, exhausted quota and requests too large take different error paths.
- JSON mode asks for structured output. The parser can strip a code fence or recover a JSON object from surrounding text. The caller supplies schema/shape checks. A failed structure can trigger another attempt with feedback where supplied. Truncated output is flagged as unusable in tracked paths.
- Ordinary requests cache by SHA-256 of the lane plus complete prompt. That is why identical model inputs can open quickly after extraction. It differs from file duplicate detection and from provider-side cached input tokens. A pinned benchmark bypasses Deckly's response cache, checks the returned model and configured endpoint, and reports a mismatch rather than silently counting a substitute.
- The explicit paid DeepSeek route requires approval for that submission and a configured key. The run records provider-reported charges where available, including charge-bearing failed attempts. Cost with missing receipts is reported as partial or unavailable. The UI conversion uses 275 PKR per USD. Token-count comparisons and monetary comparisons answer different questions.

Code: `app/llm.py:49`, `app/llm.py:150`, `app/llm.py:198`, `app/llm.py:431`, `app/llm.py:532`, `app/metrics.py:15`.

## 8. Benchmarks, reviews and what the numbers mean

The engineering interface has Slides to plan, Plan to slides, Compare runs, and Reviews. The API prefix is `/api/evaluation`. New artifacts are saved under `data/evaluation/`; the app also reads older paths.

- **Slides to plan.** Extract once and reuse the same input range, text, ID set and visuals across methods. Use one pinned generative model where applicable and the same local text planner. The harness rotates execution order over repeats, records failures, and exports JSON and CSV. Optional planner A/B holds the tree fixed and varies the text planner. Structure scoring measures placed IDs, duplicate and unknown IDs, verbatim evidence, formulas/terms, tree depth, slide splitting and source order changes.
- **Plan to slides.** Hold a saved tree and source snapshot fixed while varying composition. Render an actual PPTX for each method. Capture slide count and roles, citations, visible versus notes coverage, image placement and aspect ratio, text overflow, usage and latency. A provider failure does not produce a comparable deck. Same-page image context means a text item from that source page is nearby, and does not grade the explanation.
- **Blind visual review.** LibreOffice converts presentations to PDF and Poppler rasterizes slides into PNGs. Reviewers receive anonymized A/B images through a share flow. A/B sides are randomized and matchups rotate. The first comparison pairs the original with a variant, followed by up to two variant comparisons. People vote for A, B or tie on perceived engagement/curiosity, clarity and study preference. The organizer can export completed votes.
- **Checklist review.** Invited reviewers rate question answerability, concept coverage, prerequisite order, grouping, fidelity and curiosity. The API checks every required item and requests evidence references for issues. Results unlock after all invitees finish. Human ratings and a separate quiz or student pilot address questions that automatic engineering metrics cannot.
- **Time.** Wall time is the elapsed run duration. Provider time is time in HTTP attempts, including network and service time. Retry wait is separate. Adjusted benchmark latency subtracts failed-request time and retry waiting for eligible completed runs. Parallel chapters have additional overlap accounting. Tokens are taken from provider usage records. Failed requests sometimes lack usage, and zero recorded tokens on a cache hit or Local-only has a different meaning from missing usage.

Code: `app/evaluation_api.py:440`, `evaluation/run_all.py:146`, `evaluation/compose_benchmark.py:52`, `evaluation/score_structure.py:9`, `app/metrics.py:103`, `app/pair_review.py:39`, `app/evaluation_api.py:402`.

### Three meanings of coverage

| Metric | Meaning |
| --- | --- |
| Tree ID coverage | Distinct valid IDs placed in the question tree divided by extracted IDs. A placeholder may count as an extracted unit. |
| Source in notes or on slides | The renderer found a source unit associated with rendered content or notes. This is broader than what an audience sees on screen. |
| Source on slide, citation, and detail checks | Visible-source coverage uses renderer rules, including exact-match heuristics for authored text in applicable cases. A citation links a slide to evidence. Formula and bold-term checks are string checks against the text plan. Each checks a different part of traceability. |

## 9. Numbers to use in the room

- **Your presentation's Finance slide.** The saved Raising Funds comparison reported 7,999 versus 1,376 recorded input tokens, about 83% fewer for Embedding Hybrid. Both runs placed 88/88 extracted units. These are single runs. The displayed 151 of 223 seconds describes the Single run, and one run with retries does not establish typical performance.
- **A separate controlled example.** On Floyd–Warshall source slides 6–10, three completed runs per method on pinned Gemini 3.5 Flash-Lite gave these median recorded input-plus-output tokens and adjusted latency. Single 2,760 and 5.18 s. Stepwise 2,298 and 8.94 s. Title Hybrid 682 and 3.79 s. Embedding 443 and 6.09 s. Retrieval 495 and 3.94 s. Local-only recorded zero provider tokens and about 0.17 s. Embedding used about 84% fewer recorded tokens than Single here and took longer on the adjusted median. These figures measure the Slides-to-plan experiment.
- **Slide composition example.** On the saved Raising Funds plan, Linear yielded 64 slides and Rules yielded 30. Both retained 88/88 source units across slides and notes. Rules displayed 59/88 on slides under the renderer metric and kept same-page context beside or below 15/16 embedded finance images. Compare those counts with the full measurement definitions above. The saved model-based rows in that older comparison failed, so that table cannot rank their output quality.
- **Current demo verification.** The saved history input has five source slides, ten extracted IDs, zero missing tree IDs and seven authored teaching slides. I opened it through the API and parsed the actual 61,286-byte download. The PPTX contains seven slides with seven notes pages. This exercise used the saved output, so it does not verify a new live provider call.
- **Current engineering checks.** Running the existing Python unittest suite yielded 47 passing tests out of 48. The failure is `test_author_controls_slide_sequence_and_keeps_exact_source_in_notes`, where the test expects a slide-specific teaching audit entry that the current code did not emit. The saved demo download passed the separate smoke check.

Sources in the repository: `docs/latex/SDS.tex:617`, `data/outputs/benchmarks/13c80c47fa4d/results.json`, `data/outputs/evaluation/3/benchmarks/7f6ee6e5d314/composition/1d20ccf00ec240b7bfcb54a8e6ec4617/results.json`, `docs/demo-plan.md`.

## 10. Short answers to likely panel questions

**What did you build beyond calling a model?** Local format parsing and OCR, a source-ID and repair contract, four hybrid grouping strategies plus baselines, local rendering and PowerPoint export, provider resilience, instrumentation and a controlled evaluation workspace.

**Why put a model after grouping?** A compact description is enough to propose an organizing question and relationships. Python has the exact texts and IDs already and can restore them without paying to regenerate or trust copies of those texts.

**Why divide the system at the question plan?** The first task is choosing what a learner needs to understand. The second task is choosing what to show on each slide. The intermediate representation lets us compare one stage while controlling the other.

**How do you address hallucinations?** We restrict what the model sees to upload evidence and instructions, validate references, flag some unsupported numbers, and retain the originals so a human can check wording. Source attribution and factual correctness are separate levels of evidence.

**What does 100% coverage really mean?** Every unit our extractor identified was placed by the tree or retained under the reported slide/notes metric. Give the denominator, the artifact and the metric in the same sentence.

**Can you guarantee MECE?** We can enforce non-duplicated assignment of extracted IDs and report omissions, with an appendix fallback. Semantic overlap, missing prerequisites, and teaching quality require review.

**Is Retrieval Hybrid RAG?** It uses retrieval-augmented prompting over the uploaded lecture. The searchable passages are extracted locally. It does not search the web or use a persistent cross-course knowledge base.

**What if the internet stops working?** Saved decks and downloads work from local files once the app is running. Local-only with Rules can generate without a provider. A new default Teaching Narrative run needs a configured provider or a usable cached response for each call.

**What can we defend today?** We measured cost-related usage, latency, source traceability, rendered files and selected layout measures on saved runs. The human review tools are implemented. Demonstrating improved learning requires student outcomes from a separate study.

**How should I demo it under time pressure?** Open the saved result first as a fallback. Show the main question, one pillar bridge, speaker notes, then Download PowerPoint. End at Run details and identify the source coverage and stage timings. Use `docs/demo-plan.md` for the sample filename and the direct saved-result URL.

## 11. How to explain the slides in your defense copy

| Slide | What to say if questioned |
| --- | --- |
| 2–3 | The WhatsApp lunch-delivery case is adapted from the Business Plan lecture. Explain a root question and its three supporting questions, then point out that Deckly can keep references to the lecture material under those questions. Save the answer for the closing slide. |
| 4, Architecture | The six boxes show the core methods. The current repository also has Chaptered Hybrid as an optional seventh method. The Home button uses one preset, Title Hybrid plus Teaching Narrative. The “append” arrow means unmatched source content goes to the appendix/source notes and the ID is still reported as missing from the tree. |
| 5, SRS and SDS | The SRS describes what the product should do and the SDS describes how it does it. For a concrete chain, trace the source coverage requirement to `ensure_all_placed()`, the synthetic missing-ID repair test, and the observed coverage field in a saved benchmark. The requirements count and pass labels on the slide describe the documented project snapshot. |
| 6, Tests and metrics | “No content invented” describes rejection of unknown or repeated source identifiers. It does not certify every model sentence. “Key material survives” is the exact-match check against the plan. The slide's 27-test figure is a snapshot. The current checkout discovered 48 tests, and 47 passed. |
| 7, Contributions and progress | For the restructuring work, describe grouping and hydration. For the gateway, describe fallback and model pinning. For metrics, explain elapsed time versus adjusted benchmark latency. For export, explain how we render saved scene data into native editable PowerPoint objects. |
| 8, Reveal | Take real orders on WhatsApp. A survey measures stated interest. Paid orders show actual willingness to pay in this trial. Customer feedback helps decide what to change. |

Requirements and design references: `docs/latex/SRS.tex:445`, `docs/latex/SDS.tex:191`, `tests/test_pipeline_benchmark.py`.
