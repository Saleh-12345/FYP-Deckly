# Person 2 · App and UI

[Back to the team plan](mid-defense-plan.md)

**Your job by Friday, December 18:** Make the full demo easy to operate. Home uses Title Hybrid for uploads; the Evaluation page lets a presenter compare methods. The presenter should be able to upload a lecture, read the generated plan, and reopen it.

DECKLY turns a PowerPoint into a question tree and a text slide plan. The API already returns the plan as `plan_text`. The Results page currently focuses on study cards, which let you browse the source content grouped under questions. Give the generated plan a visible place alongside those cards. The longer benchmark is a lecture on All-Pairs Shortest Paths (APSP).

Build on the [current frontend](../web/app.js) and [API](../app/server.py). Use a saved result to build the UI while Person 1 works on live model calls. Keep the layout, labels, and buttons consistent across the existing pages.

## Build and verify these screens

| Screen | What to build | How to verify it |
|---|---|---|
| **Upload** | Accept one supported file at Home and run the fixed Title Hybrid approach through `POST /api/run`. Show the server error and allow retry with the same input. | Use Person 3’s `samples/APSP_short.pptx`. Verify result metadata says `hybrid` and Previous Uploads contains only main-scope Title Hybrid runs. Use a controlled error response to check retry without spending provider quota. |
| **Results and reopen** | Display `plan_text` and the study cards from `slides`. Recover main-scope Title Hybrid runs through `GET /api/history/{run_id}` so reopening shows the same plan. | Save a run ID, reopen it from Previous Uploads, and confirm the file and plan match the saved response. |
| **Evaluation comparison** | Keep benchmark/review state in the separate Evaluation storage scope. After calculation, show metrics for every applied method, including failed attempts; keep plan comparisons available for successful methods. | Run a benchmark with multiple methods. Confirm every applied method appears in the metrics table and its outcome is shown. |

**Start locally** from the repo folder with `.venv/bin/python -m uvicorn app.server:app --port 8000`, then open `http://127.0.0.1:8000`. Ask Person 1 for a saved success and a failure response while provider testing is underway. For Thursday’s supervisor meeting, use the exact short deck and one saved run ID from Person 3. Use the full comparison for the rehearsal after the meeting. Capture the three screenshots Person 3 needs for the presentation.

## Daily checkpoints

- [ ] **Wednesday 16 · Make the supervisor demo usable.** Show the fixed Title Hybrid method and generated plan beside the study cards. Use Person 1’s saved run if live calls are slow. Reopen that exact result from main history and capture a screenshot for Person 3. **Done when** a teammate can upload the short deck or reopen the saved result and find its slide plan.
- [ ] **Thursday 17 · Show the plan, then finish comparison and recovery.** Before the meeting, rehearse opening the saved plan and switching to the screenshot if needed. After the meeting, show saved runs for the same deck side by side, including timings, requests, tokens, cost, and coverage. Verify elapsed time, retry, and reopen. Run the upload → Results → reopen → compare flow in Playwright on the demo laptop. **Done when** the defense flow works and Person 3 has comparison screenshots.
- [ ] **Friday 18 · Drive the demo.** Upload the short deck, open the plan, and switch to the prepared comparison. If the live result exceeds the agreed wait, open the labeled saved run.

**Bring to each catch-up:** A page or screenshot you can show, the next UI checkpoint, and any API field or saved result you need.
