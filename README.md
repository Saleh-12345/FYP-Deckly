# DECKLY

Upload a lecture .pptx, get a question-led slide plan and a check that no slide unit was dropped. Text embedded in slide images is OCRed locally with RapidOCR; original images and diagrams are shown with the result and included in its standalone HTML download.

## Run it
1. Install Python 3.10 or newer.
2. Open `.env` in the project folder and set `GEMINI_API_KEY=your_real_key`. You can get a key from Google AI Studio. Optional fallback keys can be set as `GROQ_API_KEY` and `MISTRAL_API_KEY`. If `.env` already exists but is empty, edit it directly; the launcher only creates it when it is missing.
3. Windows: double-click `run.bat`. Mac/Linux: `./run.sh`.
4. The browser opens at http://localhost:8000.

## Where things are
- `web/` the pages (Home, Engineering)
- `app/server.py` the web routes
- `app/llm.py` free model calls with fallback, retry cap and cache
- `app/pipeline/` extract, build the pyramid, check coverage, write the plan
- `app/prompts/` the prompts, as plain text
- `evaluation/` scoring scripts and gold sets
- `docs/decision_log.md` design decisions

Status: Single prompt and Stepwise work. Hybrid is not built yet.
