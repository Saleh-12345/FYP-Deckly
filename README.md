# DECKLY

DECKLY turns PowerPoint (`.ppt`/`.pptx`), PDF, and Word (`.docx`) lecture material into an engaging, question-led study deck. It extracts text, organizes the content into a question pyramid, checks that source units are not silently dropped, and saves each completed result for later viewing.

PowerPoint images are preserved and text in them is read locally with RapidOCR. PDF and DOCX text and tables are extracted; scanned PDF pages and embedded DOCX images are not OCR-processed. Legacy `.ppt` files are converted with LibreOffice or, on Windows, Microsoft PowerPoint.

## Quick start

The shortest setup is:

1. Install **Python 3.10 or newer**.
2. Download this project as a ZIP and extract it.
3. Add an API key to the project `.env` file.
4. Run `run.bat` on Windows or `run.sh` on macOS/Linux. The development server reloads when files in `app/` or `web/` change.
5. Open <http://localhost:8000>.

### Windows

1. Install Python from <https://www.python.org/downloads/>. During installation, enable **Add Python to PATH**.
2. Download the repository as a ZIP, then extract it to a normal folder such as `Desktop\Deckly-MVP`.
3. Open the extracted project folder.
4. Copy `.env.example` and rename the copy to `.env`.
5. Open `.env`, paste your key, and keep the model defaults:

   ```dotenv
   GEMINI_API_KEY=your_real_google_api_key
   GROQ_API_KEY=
   MISTRAL_API_KEY=
   OPENCODE_API_KEY=

   GEMINI_MODEL=gemini-3.8-flash
   GROQ_MODEL=qwen/qwen3.8-27b
   MISTRAL_MODEL=mistral-small-latest
   OPENCODE_MODEL=deepseek-v4.1-flash-free
   ```

6. Double-click `run.bat`.

The launcher creates `.venv`, installs the Python packages, and opens the app at <http://localhost:8000>. Keep the terminal window open while using DECKLY.
The sign-in page remains in place, but local sign-ins accept any non-empty username and password and use the same shared account and database. This applies only to loopback connections; do not expose a locally hosted server to a network.

### macOS or Linux

1. Install Python 3.10 or newer.
2. Extract the project ZIP.
3. Open a terminal in the extracted project folder.
4. Create the environment file:

   ```bash
   cp .env.example .env
   ```

5. Open `.env` and set at least `GEMINI_API_KEY`.
6. Make the launcher executable and start it:

   ```bash
   chmod +x run.sh
   ./run.sh
   ```

7. Open <http://localhost:8000>.

### Manual start

Use this method if you prefer commands or use an IDE:

**Windows**

```bat
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m uvicorn app.server:app --host 127.0.0.1 --port 8000
```

**macOS/Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
pip install -r requirements.txt
python3 -m uvicorn app.server:app --host 127.0.0.1 --port 8000
```

Then open <http://localhost:8000>.

For automatic reload during development, add `--reload --reload-dir app --reload-dir web` to the Uvicorn command. Keep that terminal open while using the app.

## API keys

### Paid DeepSeek through OpenRouter

Paste a separate OpenRouter key into `OPENROUTER_PAID_API_KEY` in the server’s `.env` file, then reload the page. Paid DeepSeek runs are fixed to `deepseek/deepseek-v4.1-flash-1214`. Create deck uses DeepSeek’s endpoint. Benchmarks let you pin an explicit OpenRouter endpoint.

Choose **OpenRouter · paid DeepSeek** and enter the approval password `approve` each time you submit an upload, benchmark batch, or layout benchmark. A batch approval covers the selected methods, repeats, and any planner comparison in that submission. The CLI prompts for the same password. Deckly records OpenRouter’s reported request charges in USD and PKR at 275 PKR/USD, including charges returned for attempts with invalid or truncated output. If any attempt has no reported charge, the UI labels the amount as a subtotal or unavailable.

At least one provider key is required. Google Gemini is the recommended starting key:

| Provider | API key page | Purpose |
| --- | --- | --- |
| Google AI Studio / Gemini | <https://aistudio.google.com/apikey> | Main text-generation provider |
| Groq | <https://console.groq.com/keys> | Optional fast fallback |
| Mistral | <https://console.mistral.ai/api-keys> | Optional fallback |
| OpenCode | <https://opencode.ai/auth> | Optional fallback (OpenAI-compatible Console API) |

The `.env` file format is:

```dotenv
GEMINI_API_KEY=
GROQ_API_KEY=
MISTRAL_API_KEY=
OPENCODE_API_KEY=

GEMINI_MODEL=gemini-3.8-flash
GROQ_MODEL=qwen/qwen3.8-27b
MISTRAL_MODEL=mistral-small-latest
OPENCODE_MODEL=deepseek-v4.1-flash-free
```

The model values are optional overrides and already default to the values shown. The OpenCode provider defaults to the free `deepseek-v4.1-flash-free` model. OpenCode's free-tier models are only available inside OpenCode itself; if your key is used outside OpenCode and gets HTTP 403, set `OPENCODE_MODEL` to a paid model such as `deepseek-v4.1-flash`. Never upload `.env`, paste API keys into GitHub issues, or commit real keys.

Free provider limits and model availability change. DECKLY uses cached responses and switches between configured providers when a provider fails or has no available key.

## Using DECKLY

1. Open <http://localhost:8000>.
2. Choose or drag a `.ppt`, `.pptx`, `.pdf`, or `.docx` file onto the upload area.
3. **Create deck** uses **Title Hybrid** by default. Open **Generation method** to choose another method.
4. Click **Create study deck** to open the question pyramid and PowerPoint preview.
5. Use **Saved decks** to reopen an existing deck. From a study deck, choose **Inspect this run** for source coverage, model, and timing. Open **Advanced diagnostics** for the source IDs and raw metrics.

Long decks can take a minute or more. Original uploads are stored in `data/uploads/`; main results are stored in `data/outputs/`. **Saved decks** lists only the Title Hybrid result for each upload. New benchmarks use `data/evaluation/`. Existing benchmarks and review records remain readable under `data/outputs/`.

Git tracks `data/uploads/`, `data/outputs/`, and `data/evaluation/` so their contents can be shared with repository collaborators: commit and push new files, then collaborators can pull them. This is not automatic live sync. Uploads and generated results may contain source material, so only commit them if everyone with repository access should see them. The account/session database (`data/app.db`) and cache remain local and are not tracked.

## What happens to a deck

1. `app/pipeline/extract.py` reads text and tables from supported files; PowerPoint images are also preserved and OCR-processed.
2. Each unit receives a stable ID such as `S4.2` (slide 4, unit 2).
3. Title Hybrid groups adjacent slides using titles and shared terms, then builds a question-led pyramid.
4. `app/pipeline/check_ids.py` rechecks every unit ID and attempts to place missing units.
5. `app/pipeline/check_details.py` compares formulas and bold terms with the generated plan.
6. `app/pipeline/slide_plan.py` creates a slide-by-slide plan.
7. `app/server.py` saves and serves the result, while `web/` provides the browser interface.

**Chaptered Hybrid** is an optional method for longer lectures. It finds boundaries in the original slide order, builds a Title Hybrid question tree within each chapter, then uses short chapter summaries to connect the trees under one opening question. Short inputs with one chapter skip the connecting call. If a model call fails, Deckly keeps the affected chapter or opening usable with local rules and records the fallback in the benchmark.

If an image contains text, RapidOCR attempts to recognize it. If OCR fails or no text is available, the original image is still preserved and a warning or placeholder is included instead of silently discarding it.

## Project structure

```text
Deckly-MVP/
├── app/
│   ├── server.py             FastAPI routes and saved-run history
│   ├── llm.py                Provider fallback, retries, JSON parsing, cache
│   ├── pipeline/             Extraction, pyramid, coverage and slide-plan code
│   └── prompts/              Editable text prompts
├── web/
│   ├── index.html            Upload page
│   ├── result.html           Generated-slide viewer
│   ├── engineering.html      Coverage and engineering details
│   ├── style.css
│   └── app.js
├── evaluation/
│   ├── run_all.py            Run approaches across evaluation decks
│   ├── score_structure.py    Structure metrics
│   └── score_engagement.py   Engagement scoring
├── data/
│   ├── uploads/              Original files uploaded to the main workflow
│   ├── evaluation/           Evaluation-page benchmarks, plans, and reviews
│   ├── outputs/              Main Title Hybrid JSON results and metrics
│   ├── decks/                Input decks for manual testing
│   └── cache/                Cached model responses
├── docs/
│   └── decision_log.md       Project decisions
├── requirements.txt          Main application dependencies
├── .env.example              API-key template
├── run.bat                   Windows launcher
└── run.sh                    macOS/Linux launcher
```

## Development

### Three-person work split

- **Pipeline team member:** `app/pipeline/` and `app/prompts/`
- **Backend/UI team member:** `app/server.py`, `app/llm.py`, and `web/`
- **Evaluation team member:** `evaluation/`

Before starting new work:

```bash
git pull
```

After making changes:

```bash
git add .
git commit -m "Describe the change"
git push
```

Keep `.env`, `.venv/`, `data/cache/`, and `data/app.db` out of Git. Commit files from the three shared data folders only when they should be visible to repository collaborators.

### API

The backend exposes:

| Endpoint | Method | Purpose |
| --- | --- | --- |
| `/api/health` | GET | Check provider API-key status |
| `/api/run` | POST | Upload `.ppt`, `.pptx`, `.pdf`, or `.docx` and run a transformation |
| `/api/history` | GET | List main-scope Title Hybrid transformations |
| `/api/history/{run_id}` | GET | Open a saved transformation by ID |

Run health checks after setup:

```text
http://localhost:8000/api/health
http://localhost:8000/docs
```

`/docs` opens the interactive FastAPI API documentation.

On Results, **Download PowerPoint** exports the saved study slides as an editable deck. It places the opening question and prediction before the source material and paginates long content.

## Evaluation

The [mid-defense pilot](docs/mid-defense-pilot.md) includes the preparation commands, answer key, and comparison protocol for two sample lessons.

Build the editable CS mid-defense presentation and worked examples with `.venv/bin/python -m evaluation.defense_deck`. The packet uses saved benchmark results and labels provider failures. It keeps the edited worked lessons separate from automatic study exports.

In **Benchmarks & reviews → Plan to slides**, choose the saved question pyramids and slide composers to compare. Linear export and Rules are local baselines. Single Prompt, Hybrid, and Teaching Narrative use the pinned model to write a sequence of slides with editable titles and teaching blocks. The model uses the question pyramid to build one recurring situation. Child questions become discoveries that change the opening decision, and the last part returns to that decision with an answer. The benchmark tracks the question links and whether the model marked a payoff. Short evidence stays on the projected slides. Fuller reasoning and source text go in speaker notes. The model can combine sections, vary teaching formats, and omit images. Teaching Narrative favors decisions, reveals, and transfer examples. The benchmark records model calls, cost, authored slides, citation coverage, render overflow, and teaching moves. Use blind review to measure engagement.

To compare chaptering against its closest baseline, run the same full slide range with `--methods hybrid chaptered`. Chapters run one at a time by default. Set `DECKLY_CHAPTER_WORKERS=2` for a separate parallel run when the provider's quota allows it. Record the worker count with the results. With parallel chapters, adjusted latency excludes time when every active chapter was blocked on provider waits or failed requests. Provider attempt and wait totals can overlap across chapters.

New study decks default to model authored slides when a model is selected. Local-only and older saved decks use Rules. The composer uses source headings, keeps diagrams on the same page as their explanation, and puts dense details and complete pseudocode in speaker notes. PowerPoint compatibility graphics can preserve equations and diagrams that the text extractor cannot read. LibreOffice converts embedded Windows metafiles to PNG for slide previews. The comparison reports visible-source coverage, coverage including notes, image retention, latency, and token usage.

Open **Benchmarks & reviews → Compare runs** to put two runs from the same benchmark side by side. The question pyramids appear first, with controls for the full slide plans and metrics. **Run benchmark** lets you upload a supported file or select an APSP sample section, then choose the methods and an explicit model. Deckly detects the full slide or page range. Choose **Edit range** to benchmark a section. Word documents are processed as one document. Older saved runs keep their original questions.

Under **Benchmarks & reviews → Reviews**, choose a finished benchmark and click **Create review**. **Compare runs** also offers a shortcut for the selected benchmark. This uses successful methods from one repeat, exported with the default slide composer. To compare layout methods on a fixed plan, use **Create blind layout review** under **Plan to slides** after benchmarking the composers. Slide previews require LibreOffice and Poppler’s `pdftoppm` on the server. Older benchmarks may ask for the exact original PowerPoint or PDF once.

Copy the share link from **Reviews**. It works without an account on any device that can reach the Deckly server. The first comparison pairs the original with a variant. Up to two variant-versus-variant comparisons follow. The review randomizes A/B placement and rotates the matchups across reviewers. Reviewers browse the rendered slides and pick A, B, or a tie for curiosity, clarity, and study preference. These votes measure perceived quality. The study owner can see totals and export a CSV as reviews finish.

The checklist form under **Reviews → Advanced reviews** supports topics with required concepts and learning dependencies. It gives each reviewer a separate link and unlocks its results once all invited reviewers submit.

Install the project requirements. The embedding methods load MiniLM through FastEmbed on first use and cache its model files in `data/cache/embeddings`.

To reproduce the Floyd–Warshall subsection comparison with a configured Gemini key:

```bash
.venv/bin/python -m evaluation.run_all samples/Week_08_Floyd_Warshall_and_Johnson_APSP.pptx \
  --slides 6-10 --provider gemini --model gemini-3.5-flash-lite \
  --max-output-tokens 1800 --repeats 3 --planner-ab
```

Every method receives the same extracted slide IDs and uses the local slide-plan renderer. The benchmark bypasses Deckly's response cache, pins every generative call and checks the returned model ID. Local-only makes no generative calls. For OpenRouter, pass an explicit model and `--endpoint` to restrict routing to one provider. Temporary rate limits, server errors and timeouts retry the current request using the provider's retry delay or exponential backoff. A provider can remain unreachable for up to 120 seconds by default. Normal processing time is separate from this retry allowance. Set `LLM_RATE_LIMIT_WAIT_SECONDS` for Home and Evaluation, or pass `--retry-wait-limit` in the benchmark CLI. Evaluation reports provider wait and failed request time separately from adjusted latency, while elapsed time includes both. If the provider cannot recover within the retry allowance, its row is recorded as **Provider unavailable** and excluded from completed-method scores.

`--planner-ab` also times the local and LLM planners on the same saved question tree. Evaluation-page benchmark results appear in **Engineering** and under `data/evaluation/<owner-id>/benchmarks/<benchmark-id>/`. The JSON includes per-attempt provider timing, retry waits, and the slowest stage. The quality scores measure ID coverage, exact source retention, and tree structure. Review the saved plans to assess teaching order and the usefulness of the questions.

Elapsed time includes provider attempts and waits. Latency excludes failed attempt time and retry waits and is blank for failed runs. The benchmark summary provides median elapsed time, median latency, and median rate-limit wait for completed runs.

The metrics table and benchmark CSV estimate DeepSeek Flash cost in Pakistani rupees (PKR) using the recorded tokens and benchmark timestamp to choose peak or off-peak rates. The conversion uses PKR 275 per USD. Reported cache hits use the discounted rate. When cache data is missing, the estimate prices input at the cache-miss rate. Partial estimates cover only attempts with recorded usage. The original provider cost appears separately. [DeepSeek pricing](https://api-docs.deepseek.com/quick_start/pricing/)

## Troubleshooting

### The launcher opens an error or says Python was not found

- Confirm Python 3.10+ is installed.
- On Windows, enable **Add Python to PATH** or reinstall Python with that option.
- Try the manual start commands.

### “No API keys found”

1. Make sure the file is named `.env`, not `.env.txt`.
2. Put a real key after `GEMINI_API_KEY=`.
3. Remove placeholder or quotation text.
4. Restart the app after changing `.env`.

### All providers fail

- Check the provider dashboard for quota or account restrictions.
- Add another provider key to `.env`.
- Try again later if the provider is rate-limited.
- Model names can change; override `GEMINI_MODEL`, `GROQ_MODEL`, `MISTRAL_MODEL`, or `OPENCODE_MODEL` if a provider reports that the configured model is unavailable.

### The browser does not open

Keep the terminal running and manually visit <http://localhost:8000>. To stop the server, press `Ctrl+C`.

### Port 8000 is already in use

Stop the other process or start DECKLY on another port:

```bash
python -m uvicorn app.server:app --port 8001
```

Then open <http://localhost:8001>.

### OCR is slow or missing

RapidOCR and ONNX Runtime are installed from `requirements.txt`. The first OCR run may take longer while the local engine initializes. OCR is optional: original images remain available even when text recognition is unsuccessful.

### A file type cannot be read

- `.ppt` conversion requires LibreOffice installed and available as `soffice` or `libreoffice` on `PATH`, or Microsoft PowerPoint on Windows; alternatively save the file as `.pptx`.
- PDF extraction reads selectable text. Scanned/image-only pages are reported but are not OCR-processed.
- DOCX extraction reads document paragraphs and tables. Embedded images are reported but are not extracted.


## Full-context provider evaluation and metrics

OpenRouter is tried first when OPENROUTER_API_KEY is configured in .env.
The default OPENROUTER_MODEL is openrouter/free. Only :free
models or openrouter/free are accepted for this provider. Actual availability
and account quotas still require a live request. Existing providers remain fallbacks.

LLM_PROMPT_BYTE_BUDGET defaults to 0, which sends full prompts. A positive
value opts into byte-budget splitting. A unit that exceeds that budget raises
an error rather than being shortened.

Every upload-handler pipeline attempt writes data/outputs/<id>.metrics.json,
including failed runs. Successful results also include meta.metrics, shown on
the Engineering page. Metrics include all HTTP attempts and retries, cache hits,
provider/model, prompt bytes, provider-reported input/output/reasoning/total tokens,
request durations, total pipeline duration, average request duration, average RPM
and input TPM, and peak rolling 60-second request/input/total-token counts.
These rates cover the current run only, not all account traffic. Token counts
unavailable after a failed request remain unknown and are counted separately.
Total tokens may include reasoning tokens beyond visible output.

Each attempt retains rate-limit and Retry-After headers where supplied.
cost_usd is provider-reported when available, or zero for the enforced free
OpenRouter route. Other unpriced calls remain unknown. known_cost_usd sums
available costs; aggregate cost_usd stays null when any attempt has unknown cost.
Local cached responses count separately and make no new inference request.

Provider references checked on 2026-12-12:
- https://openrouter.ai/api/v1/models
- https://openrouter.ai/collections/free-models
- https://ai.google.dev/gemini-api/docs/rate-limits


### Browse saved metrics

Run `.venv/bin/python -m app.metrics` from the project directory to refresh
`data/outputs/reports/README.md` (readable table), `runs.csv` (one row per run),
and `requests.csv` (one row per HTTP attempt). Open the CSVs in a spreadsheet
and filter by run_id, provider, model, status or http_status. Empty cells mean
unknown. Raw records remain in `data/outputs/*.metrics.json`.
`GET /api/metrics` returns the saved metrics, including failed runs.
New records include the source filename, approach, start time, outcome and error.
Older records may lack these fields.
