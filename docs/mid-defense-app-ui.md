# Person 2 · App and UI

[Back to the team plan](mid-defense-plan.md)

**Your job by Friday, December 18:** Make the full demo easy to operate. A presenter should be able to choose a method, upload a lecture, read the generated plan, reopen it, and compare it with another run.

DECKLY turns a PowerPoint into a question tree and a text slide plan. The API already returns the plan as `plan_text`. The Results page currently focuses on study cards, which let you browse the source content grouped under questions. Give the generated plan a visible place alongside those cards. The longer benchmark is a lecture on All-Pairs Shortest Paths (APSP).

Build on the [current frontend](../web/app.js) and [API](../app/server.py). Use a saved result to build the UI while Person 1 works on live model calls. Keep the layout, labels, and buttons consistent across the existing pages.

## Build and verify these screens

| Screen | What to build | How to verify it |
|---|---|---|
| **Upload** | Show the three methods and send the selected value as `approach` with the `.pptx` file to `POST /api/run`. Keep the selection visible while waiting. Show the server error and allow retry with the same input. | Use Person 3’s `samples/APSP_short.pptx`. Choose Stepwise and verify the request sends `stepwise`. Use a controlled error response in the browser test to check retry without spending provider quota. |
| **Results and reopen** | Display `plan_text` and the study cards from `slides`. Recover saved runs through `GET /api/history/{run_id}` so refreshing or reopening a saved result shows the same plan. | Save a run ID, reopen it from history, and refresh the result. Confirm the file, method, and plan still match the saved response. |
| **Comparison** | Use saved runs for the same input. Show method, total seconds, attempts, input/output tokens, cost, and source coverage. Show actual model IDs, failed attempts, and cache hits in the details. Use `GET /api/metrics` for request data and join on `run_id`. | Use Person 3’s three saved run IDs for the same deck. Check displayed values against the [benchmark fields](mid-defense-evaluation-presentation.md#3-fill-in-one-row-per-run). Show an unknown value as “Unknown” and a failed run as “Failed.” |

**Start locally** from the repo folder with `.venv/bin/python -m uvicorn app.server:app --port 8000`, then open `http://127.0.0.1:8000`. Ask Person 1 for a saved success and a failure response while provider testing is underway. For Thursday’s rehearsal, use the exact short deck and saved comparison IDs from Person 3. Capture the three screenshots Person 3 needs for the presentation.

## Daily checkpoints

- [ ] **Tuesday 15 · Get the main flow working.** Put the method selector next to upload and show the generated plan alongside the study cards. Use a saved result while Hybrid is being built. Show elapsed time and a clear error with a retry path. Verify saved results reopen. **Done when** you can show one upload, a readable plan, and a reopened result.
- [ ] **Wednesday 16 · Build the comparison view.** Put runs for the same deck side by side. Show time, provider requests, input and output tokens, cost where known, and coverage. Make the actual model, cache state, and failed attempts easy to inspect. Give Person 3 screenshots and a short walkthrough. **Done when** you can compare three saved results and tell which numbers are unknown.
- [ ] **Thursday 17 · Rehearse the browser flow.** Use Playwright on the demo laptop to test upload → Results → reopen → compare. Check that saved results are still reachable if the AI provider fails. Fix anything that interrupts the demo. **Done when** another team member can follow the walkthrough unaided.
- [ ] **Friday 18 · Drive the demo.** Upload the short deck, open the plan, and switch to the prepared comparison. If the live result exceeds the agreed wait, open the labeled saved run.

**Bring to each catch-up:** A page or screenshot you can show, the next UI checkpoint, and any API field or saved result you need.
