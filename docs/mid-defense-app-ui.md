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
| **Comparison** | Use saved runs for the same input. Show method, total seconds, attempts, input/output tokens, cost, and source coverage. Show actual model IDs, failed attempts, and cache hits in the details. Use `GET /api/metrics` for request data and join on `run_id`. | Use Person 3’s saved run IDs for the same deck. Mark a method with no result as pending or blocked. Check displayed values against the [benchmark fields](mid-defense-evaluation-presentation.md#3-fill-in-one-row-per-run). Show an unknown value as “Unknown” and a failed run as “Failed.” |

**Start locally** from the repo folder with `.venv/bin/python -m uvicorn app.server:app --port 8000`, then open `http://127.0.0.1:8000`. Ask Person 1 for a saved success and a failure response while provider testing is underway. For Thursday’s supervisor meeting, use the exact short deck and one saved run ID from Person 3. Use the full comparison for the rehearsal after the meeting. Capture the three screenshots Person 3 needs for the presentation.

## Daily checkpoints

- [ ] **Wednesday 16 · Make the supervisor demo usable.** Put the method selector beside upload and show the generated plan beside the study cards. Use Person 1’s saved run if live calls are slow. Reopen that exact result from history and capture a screenshot for Person 3. **Done when** a teammate can upload the short deck or reopen the saved result and find its slide plan.
- [ ] **Thursday 17 · Show the plan, then finish comparison and recovery.** Before the meeting, rehearse opening the saved plan and switching to the screenshot if needed. After the meeting, show saved runs for the same deck side by side, including timings, requests, tokens, cost, and coverage. Verify elapsed time, retry, and reopen. Run the upload → Results → reopen → compare flow in Playwright on the demo laptop. **Done when** the defense flow works and Person 3 has comparison screenshots.
- [ ] **Friday 18 · Drive the demo.** Upload the short deck, open the plan, and switch to the prepared comparison. If the live result exceeds the agreed wait, open the labeled saved run.

**Bring to each catch-up:** A page or screenshot you can show, the next UI checkpoint, and any API field or saved result you need.
