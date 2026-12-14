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

- [ ] **Tuesday 15 · Save the baseline and get Hybrid running.** Save a baseline run ID and test provider access from the demo laptop. Agree on the shared result fields with Person 2. Wire Hybrid into the upload API, then run all three methods on the short deck. Check for empty or truncated answers and invalid, missing, or duplicate IDs. Give Person 3 the baseline ID, model settings, and a simple pipeline diagram. **Done when** all three return a readable plan through the same API and the baseline timing is recorded.
- [ ] **Wednesday 16 · Improve the slowest stage.** Measure time spent extracting, building the question tree, repairing coverage, and producing the plan. If the plan call is the bottleneck, try generating it from the validated tree and source in code, with a small model call for transitions if needed. Give Person 3 the before-and-after run IDs, actual model, and any quality tradeoff. **Done when** the improvement and its effect are measurable.
- [ ] **Thursday 17 · Make failures predictable.** Test the provider on the demo network. Verify that a failed or timed-out call gives a clear outcome within the agreed demo wait. Fix blockers found in rehearsal. **Done when** the team has a tested model configuration and knows when to switch to saved results.
- [ ] **Friday 18 · Check and explain.** Run a short provider check before the defense. Explain what each method sends to the model and what actually improved.

**Bring to each catch-up:** A run ID, the slowest stage or current blocker, and what Person 2 or Person 3 needs from you next.
