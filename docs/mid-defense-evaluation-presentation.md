# Person 3 · Evaluation and presentation

[Back to the team plan](mid-defense-plan.md)

**Your job by Friday, December 18:** Own the defense presentation, benchmark, demo script, and rehearsal. Turn the team's actual runs into a comparison you can explain and a slide deck you can present.

DECKLY restructures an existing lecture into a question-led slide plan. The defense needs to show the difference between Single prompt, Stepwise, and Hybrid and how each trades time and model usage for output quality. Use a short deck for the live demo and the 50-slide [APSP lecture](../samples/Week_08_Floyd_Warshall_and_Johnson_APSP.pptx) for the comparison. APSP means All-Pairs Shortest Paths, which asks for shortest paths between every pair of vertices in a graph.

## 1. Prepare the two input files on Tuesday

- **Full deck.** Use the original 50-slide APSP file without edits.
- **Short deck.** In PowerPoint or LibreOffice Impress, save a copy of the full deck as `samples/APSP_short.pptx`, keep slides 1–10, and verify the copy opens. These slides introduce APSP, Floyd–Warshall, its recurrence, pseudocode, and path recovery. Share that exact file with Persons 1 and 2 so every run uses the same input.
- **Server.** From the `FYP-Deckly` folder, ask Person 1 to confirm the provider configuration works on the demo laptop, then run `.venv/bin/python -m uvicorn app.server:app --port 8000`. Confirm `http://127.0.0.1:8000/api/health` responds. Keep provider credentials in the local environment file.

## 2. Run and label the comparison

**Tuesday baseline.** Run Single prompt on the full deck before tuning. Record the Git commit, any local changes, and the provider/model settings shared by Person 1. Keep the run even if it fails and use the short deck to check the upload flow while the blocker is investigated.

**Wednesday comparison.** Run these six combinations one at a time. Keep the app version, model configuration, and output settings fixed across the comparison. Log the actual model for every attempt because fallback routing can change it.

| Input | Single prompt | Stepwise | Hybrid |
|---|---|---|---|
| Short deck | `single` | `stepwise` | `hybrid` |
| Full deck | `single` | `stepwise` | `hybrid` |

Use the app’s upload form, or run this from the repo folder. Change `deck` and `method` for each combination. The command prints the returned JSON followed by the HTTP status.

```bash
deck='samples/Week_08_Floyd_Warshall_and_Johnson_APSP.pptx'
method='single'
curl -sS -w '\nHTTP %{http_code}\n' \
  -F "file=@$deck" -F "approach=$method" \
  http://127.0.0.1:8000/api/run
```

For a cold timing run, ask Person 1 to start the server with an empty, separate response cache for that run. Keep the existing cache and demo results intact. Confirm `cache_hits = 0` afterward. Label any run with a hit **warm/partial cache** and compare it separately. If Hybrid still returns HTTP 501 or a provider fails, retain that attempt and report it to Person 1. Repeat the failed combination after a fix if time and quota permit.

## 3. Fill in one row per run

Refresh the export with `.venv/bin/python -m app.metrics`. Open `data/outputs/reports/runs.csv` for totals and `requests.csv` for individual attempts. Both use `run_id`. On success, take the ID from the upload response. On a server-recorded failure, match the newest run by input filename, method, and start time. If the browser or server never recorded an attempt, log the failure with its timestamp and leave the run ID blank.

| Record | Where to get it |
|---|---|
| Deck, method, run ID, outcome, error | Upload response and the matching row in `runs.csv`. |
| Total seconds, request count, failed requests, average request seconds | `runs.csv` fields `total_seconds`, `request_count`, `failed_requests`, and `avg_seconds_per_request`. |
| Input and output tokens, cost, cache hits | `runs.csv`. If usage is missing for any request, label the token sums as partial. Record a blank cost as unknown and an explicit zero as $0. |
| Actual model, finish reason, and provider failures | `requests.csv`. If a response came from the cache and its model is missing, record “cached, model unknown.” |
| Source ID coverage | In `data/outputs/<run_id>.json`, calculate `(number of ids − number of missing) / number of ids`. Show counts, for example “97 of 100 placed.” For a failed run without a result, leave coverage blank. |

For the **speed claim**, compare the Tuesday baseline against a post-change run of the same method on the full deck. Use the same model/settings and cache condition for both if possible. If they differ, label the comparison as observational. Keep all six method/deck combinations in the table, including blocked runs, and state the number of runs. One run per combination gives a demo result, not a reliable latency estimate.

## 4. Review the plan and make the slides

Use **slides 6–9** from the original deck for the worked example. Open each successful full-deck result in the app or read `plan_text` from its saved JSON. Find the section that teaches the Floyd–Warshall recurrence and how to recover paths. Record the source slide number, the generated heading or excerpt, and a one-sentence reason for each rating.

| Check | Pass | Partial | Fail |
|---|---|---|---|
| **Source fidelity** | The recurrence and path-recovery explanation match the source. | One important detail is missing or unclear. | The plan contradicts the source or omits both ideas. |
| **Grouping** | Related steps appear under a useful question without unnecessary repetition. | There is a relevant question, but related steps are scattered or repeated. | The grouping obscures which steps belong to the algorithm. |
| **Learning order** | The plan explains what problem is being solved before the recurrence or pseudocode, then shows how paths are recovered. | The steps are present, but one transition is unclear. | The order makes the explanation hard to follow or a key step is absent. |

Put the before-and-after excerpt and one limitation on the slides alongside the measured comparison. Show the actual result, even if Hybrid is slower or a plan is incomplete. Person 1 supplies a pipeline diagram and a one-line explanation of each method. Person 2 supplies screenshots of upload, the generated plan, and the comparison. Keep the claims about engagement tied to what the team actually tested.

## Daily checkpoints

- [ ] **Tuesday 15 · Start the slides and benchmark.** Save the slides 1–10 copy, record the full-deck baseline run ID with Person 1, and draft the presentation outline and speaking order. Write the problem and approach slides, then add the pipeline diagram from Person 1. Try each available method and report blockers with the deck, method, run ID, and observed result. **Done when** everyone can open the slide draft and knows which evidence they owe you.
- [ ] **Wednesday 16 · Fill in the comparison.** Fill in all six cells in the run matrix with a run ID or a recorded blocker. Review slides 6–9 against each successful full-deck plan. **Done when** the comparison slide links to run IDs and the quality slide shows a source excerpt and plan excerpt.
- [ ] **Thursday 17 · Finish and rehearse.** Export the deck as PDF. Save the comparison and one usable output per method on the demo laptop. Lead a timed rehearsal and practice switching to saved results. **Done when** the team has rehearsed the speaking handoffs and the fallback once.
- [ ] **Friday 18 · Present the evidence.** Keep the PDF, comparison, and saved results ready. Explain the test conditions, what improved, and the limitations. Coordinate the handoff from the live demo to the comparison.

**Bring to each catch-up:** The latest slide or benchmark row, any missing input from a teammate, and the next item that needs evidence.
