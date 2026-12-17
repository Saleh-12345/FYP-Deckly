# FYP mid-defense plan

**Supervisor check-in:** Thursday, December 17, 2026

**Defense:** Friday, December 18, 2026

**Demo:** Transform a short lecture live. Then open saved results for the longer sample deck and compare Single prompt, Stepwise, and Title Hybrid in Evaluation.

**APSP** means **All-Pairs Shortest Paths**. It asks for the shortest path between every pair of vertices in a graph. The 50-slide sample in [samples](../samples/) covers Floyd–Warshall and Johnson’s algorithms for this problem.

## Owners

1. **[Pipeline and models](mid-defense-pipeline.md):** Make all three methods work, measure the slow stages, and fix the largest bottleneck.
2. **[App and UI](mid-defense-app-ui.md):** Make uploading, reading the generated plan, reopening results, and comparing runs easy.
3. **[Evaluation and presentation](mid-defense-evaluation-presentation.md):** Own the defense slide deck, demo script, and rehearsal. Define the comparison, collect the evidence, and turn it into slides. Person 1 supplies the architecture diagram and method explanations. Person 2 supplies screenshots and the demo walkthrough.

Person 3 owns the presentation because they also own the evidence it presents. Start the slide outline on the first day and fill it in as results come back. If slide preparation competes for time, keep the evaluation to the two demo decks and one worked quality example.

## Daily jobs

| When | Person 1 · Pipeline and models | Person 2 · App and UI | Person 3 · Evaluation and presentation |
|---|---|---|---|
| **Wednesday 16** | Save a working short-deck run and capture the full-deck Single prompt baseline before tuning. Share the diagram and method status. Start or continue Hybrid. | Expose the generated plan and verify it can be reopened. Verify the fixed Title Hybrid upload flow and capture a screenshot of the saved plan. | Share the short deck, record the baseline and one quality example, and draft the three supervisor slides. |
| **Thursday 17 · Before the meeting** | Verify the exact saved run on the demo laptop and be ready to explain method status and any bottleneck. | Rehearse showing the saved plan. Have the screenshot handy. | Open the preview slides, confirm the run ID and metric row, and prepare one question for the supervisor. |
| **Thursday 17 · After the meeting** | Apply feedback that affects Friday. Finish Hybrid and validation, then test one speed improvement if time allows. | Finish the saved-run comparison and retry flow. Verify upload, Results, reopen, and Compare in Playwright. | Finish the benchmark, add evidence to the defense slides, export the PDF, and lead a timed rehearsal. Save results and exports on the demo laptop. |
| **Friday 18** | Check provider access and explain the three methods. | Drive the live upload and show the plan and comparison. | Present the evidence, coordinate handoffs, and have the PDF and saved results ready. |

## What to have ready for the supervisor

Have this ready **by Wednesday evening**, in case Thursday’s meeting is early.

1. **One working result.** Use a copy of slides 1–10 from the [50-slide source deck](../samples/Week_08_Floyd_Warshall_and_Johnson_APSP.pptx). Person 3 shares the exact short file. Person 1 shares the saved run ID, and Person 2 verifies the generated plan opens. Show one original slide next to its corresponding plan excerpt.
2. **One early metric row.** Person 3 records the method, actual model, cache state, elapsed time, request count, and input/output tokens where known. Use the clearly labeled short-deck run if the full-deck baseline is blocked. Say which methods are working and which are still in progress.
3. **Three preview slides and one question.** Person 3 shows the problem, the pipeline and method status, and the early result. Ask the supervisor what evidence would most strengthen Friday’s defense. Keep the saved run and screenshot ready for the short meeting.

After the check-in, record the supervisor’s feedback and pick the changes that matter for Friday. Complete the [run matrix and quality review](mid-defense-evaluation-presentation.md#2-run-and-label-the-comparison) with the time available. Record any blocked combination explicitly. Prioritize a usable demo, accurate comparison, and finished slides over extra UI polish or another optimization.

## What goes in the presentation

1. **Problem and goal.** Show why restructuring a lecture can make it easier to study.
2. **Architecture and methods.** Show extraction → question tree → slide plan and explain the three methods.
3. **Live demo.** Upload the short lecture and open the generated plan.
4. **Measured comparison.** Show time, request count, input and output tokens, cost where known, and source coverage. Identify the actual model and cache state for each run.
5. **Quality and limitations.** Show one before-and-after example, one weakness, and the next engineering step.

## Daily 10-minute catch-ups

Meet at the start of Wednesday. On Thursday, hold the team catch-up before the supervisor meeting. On Friday, meet just before the connectivity check. Person 3 keeps time and records decisions. Each person brings one run ID, screen, or slide to show.

| Time | What to cover |
|---|---|
| **0–3 min** | Each person takes one minute to show the checkpoint they completed and name their next one. |
| **3–8 min** | Make the day's decisions from the agenda below. |
| **8–10 min** | Record each handoff with an owner, due time, and link or run ID. Put anything that needs a longer discussion after the catch-up. |

| Day | Agenda for the five-minute discussion | Leave with |
|---|---|---|
| **Wednesday 16** | Confirm the short deck, baseline settings, Hybrid scope, and what each person must hand off for the supervisor. | A demo run owner, screenshot deadline, and the three-slide preview outline. |
| **Thursday 17** | Open the saved result, check the first metric row, and agree on the question for the supervisor. | A ready-to-show preview, speaking order, and a rehearsal time after the meeting. |
| **Friday 18** | Confirm connectivity, open the saved comparison and PDF, and review the speaking handoffs. | A decision to start with a live run or saved results. |

**First joint job:** Use Wednesday’s catch-up to agree on the short demo deck and who hands over the run ID, screenshot, and early metric row by that evening.
