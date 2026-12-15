# Person 1 · Pipeline and models

[Back to the team plan](mid-defense-plan.md)

**Your job by Friday, December 18:** Make all three methods generate a usable study plan, measure where time goes, and ship one improvement you can explain with before-and-after numbers.

DECKLY reads a PowerPoint, assigns IDs to the extracted content, builds a tree of study questions, and creates a slide plan. Single prompt and Stepwise already exist. Hybrid is still a placeholder. The longer benchmark deck covers All-Pairs Shortest Paths (APSP), the problem of finding shortest paths between all pairs of vertices in a graph.

## What each method should do

| Method | What it does |
|---|---|
| Single prompt | Send the full source to the model to build the question tree in one pass. Keep this as the baseline. |
| Stepwise | Ask the model to group the source units, then send a smaller set of group descriptions back to build the higher-level questions. |
| Hybrid | Propose groups in code using slide titles, section boundaries, or text similarity. Send compact descriptions to the model to refine the hierarchy and write questions. Keep the full source linked by ID. |

All three should return the same result fields, including the question tree, slide plan, source coverage, and run metrics. Start in [the pipeline](../app/pipeline/run_deck.py), [provider client](../app/llm.py), and [metrics code](../app/metrics.py).

## How to test and hand off your work

1. **Keep a baseline before changing the pipeline.** Use `single` on the original full deck. Person 3 prepares the slides 1–10 copy for quick tests. Use the [same upload steps and run matrix](mid-defense-evaluation-presentation.md#2-run-and-label-the-comparison) so the results can be joined by run ID. Keep the actual model and settings with each result.
2. **Make Hybrid independently testable.** Register `hybrid` in `APPROACHES` in [`run_deck.py`](../app/pipeline/run_deck.py). Start with adjacent slides and their titles to form candidate groups. Give each group a short description and an ID. Ask the model to organize those groups into questions, then map the group IDs back to the original source IDs in code. Test that each source ID is placed once or explicitly reported as unplaced. Keep the existing `pyramid`, `plan_text`, `slides`, `ids`, `missing`, and `meta.metrics` fields usable by the frontend.
3. **Measure the stages separately.** Add elapsed seconds for extraction, tree generation, coverage repair, and slide-plan generation to the saved metrics. Include the durations and outcomes of provider attempts. Verify that invalid or empty model output leads to a bounded retry or a clear error. Compare timing and coverage before and after changing the slowest stage. If a local plan replaces an LLM plan, record which path ran so Person 3 can compare quality as well.
4. **Hand off evidence.** Give Person 2 one successful and one failed response to build against, plus the names of any new fields. Give Person 3 the run IDs, model settings, and a diagram with four boxes showing extraction, question tree, validation, and plan generation. Say which part of each method runs in code and which part calls the model.

For a fresh response cache, use this temporary server from the repo folder. Start it once per cold measurement, send one upload, then stop it with Ctrl+C before the next measurement. This keeps the usual cache intact and writes run results to the usual output directory. Start with the normal server stopped so port 8000 is available.

```bash
.venv/bin/python - <<'PYTHON'
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from app import llm
from app.server import app

with TemporaryDirectory(prefix="deckly-benchmark-") as cache:
    llm.CACHE_DIR = Path(cache)
    uvicorn.run(app, host="127.0.0.1", port=8000)
PYTHON
```

## Daily checkpoints

- [ ] **Wednesday 16 · Get a baseline and one working demo.** Test the provider from the demo laptop and save a successful short-deck run with a readable plan. Capture the full-deck Single prompt baseline before tuning, or record its failure with a run ID. Give Person 2 the short-run ID and Person 3 the baseline metrics and four-box pipeline diagram. Then wire in Hybrid and smoke-test it on the short deck. **Done when** the supervisor demo has a saved plan and can show what each method currently does, including any blocker.
- [ ] **Thursday 17 · Show the current pipeline, then finish the critical work.** Before the meeting, verify that the short deck and saved run open on the demo laptop. Explain the current method status and the slowest stage you can substantiate. After the meeting, fix any demo blocker and finish Hybrid and the shared output checks. Use stage timings to test one speed change if time remains. **Done when** Person 3 has result IDs for the three methods or a specific failure for each blocked method, plus the settings used.
- [ ] **Friday 18 · Check and explain.** Run a short provider check before the defense. Explain what each method sends to the model and report the measured change and any quality tradeoff.

**Bring to each catch-up:** A run ID, the slowest stage or current blocker, and what Person 2 or Person 3 needs from you next.
