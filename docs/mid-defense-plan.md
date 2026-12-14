# FYP mid-defense plan

**Defense:** Friday, December 18, 2026  
**Demo:** Transform a short lecture live. Then open saved results for the longer sample deck and compare Single prompt, Stepwise, and Hybrid.

**APSP** means **All-Pairs Shortest Paths**. It asks for the shortest path between every pair of vertices in a graph. The 50-slide sample in [samples](../samples/) covers Floyd–Warshall and Johnson’s algorithms for this problem.

## Owners

1. **[Pipeline and models](mid-defense-pipeline.md):** Make all three methods work, measure the slow stages, and fix the largest bottleneck.
2. **[App and UI](mid-defense-app-ui.md):** Make uploading, reading the generated plan, reopening results, and comparing runs easy.
3. **[Evaluation and presentation](mid-defense-evaluation-presentation.md):** Own the defense slide deck, demo script, and rehearsal. Define the comparison, collect the evidence, and turn it into slides. Person 1 supplies the architecture diagram and method explanations. Person 2 supplies screenshots and the demo walkthrough.

Person 3 owns the presentation because they also own the evidence it presents. Start the slide outline on the first day and fill it in as results come back. If slide preparation competes for time, keep the evaluation to the two demo decks and one worked quality example.

## Daily jobs

| Day | Person 1 · Pipeline and models | Person 2 · App and UI | Person 3 · Evaluation and presentation |
|---|---|---|---|
| **Tuesday** | Save the baseline, check provider access, and get Hybrid running through the upload API. | Put method selection beside upload, show the plan, and verify retry and reopening saved runs. | Pick both decks, save the baseline run ID, draft the presentation and speaking order, and flag blocking issues. |
| **Wednesday** | Fix the largest measured slowdown. Save stage timings and the actual model used. | Build the saved-run comparison table and capture screenshots for the slides. | Run all three methods on the same decks and settings. Label cache hits and failures. Add the comparison and one before-and-after example to the slides. |
| **Thursday** | Fix blockers and verify the provider on the demo laptop and network. | Test upload → results → reopen → compare in Playwright. Verify that saved results open during a provider failure. | Finalize and export the slides as PDF, save the comparison and one successful result per method, and lead a timed rehearsal. |
| **Friday** | Check provider access before the defense and explain how the three methods differ. | Drive the live upload and show the plan and comparison. | Present the benchmark and its limits, coordinate handoffs, and have the PDF and saved results ready. |

## Shared inputs and handoffs

| When | Owner | What the team receives |
|---|---|---|
| **Tuesday catch-up** | Person 3, with Person 1 | Use the [50-slide source deck](../samples/Week_08_Floyd_Warshall_and_Johnson_APSP.pptx) for the benchmark and a copy containing slides 1–10 for the live demo. Confirm the method definitions and comparison fields. |
| **Tuesday, before tuning** | Person 1 and Person 3 | A baseline run ID, the app version and model settings, and one saved response Person 2 can build against. Person 1 also hands Person 3 the pipeline diagram and method explanations. |
| **Wednesday, before finishing the slides** | Person 3 and Person 2 | Person 3 shares the [six-run comparison and quality review](mid-defense-evaluation-presentation.md#2-run-and-label-the-comparison). Person 2 supplies screenshots of the upload, generated plan, and comparison. |
| **Thursday rehearsal** | All three | A tested demo laptop, saved result IDs, comparison export, presentation PDF, and a clear point at which to switch from the live upload to saved results. If a method is still blocked, have its failure and impact ready to explain. |

## What goes in the presentation

1. **Problem and goal.** Show why restructuring a lecture can make it easier to study.
2. **Architecture and methods.** Show extraction → question tree → slide plan and explain the three methods.
3. **Live demo.** Upload the short lecture and open the generated plan.
4. **Measured comparison.** Show time, request count, input and output tokens, cost where known, and source coverage. Identify the actual model and cache state for each run.
5. **Quality and limitations.** Show one before-and-after example, one weakness, and the next engineering step.

## Daily 10-minute catch-ups

Meet at the start of each day, or just before the connectivity check on Friday. Person 3 keeps time and records decisions. Each person brings one run ID, screen, or slide to show.

| Time | What to cover |
|---|---|
| **0–3 min** | Each person takes one minute to show the checkpoint they completed and name their next one. |
| **3–8 min** | Make the day's decisions from the agenda below. |
| **8–10 min** | Record each handoff with an owner, due time, and link or run ID. Put anything that needs a longer discussion after the catch-up. |

| Day | Agenda for the five-minute discussion | Leave with |
|---|---|---|
| **Tuesday 15** | Confirm the decks, Hybrid behavior, comparison fields, and speaking order. Check what each person needs to reach the first upload-to-plan result. | The short-deck owner, baseline run plan, required fields, and first handoffs. |
| **Wednesday 16** | Review the largest measured slowdown and the first comparison rows. Check what the slides still need. | The speed change to test, the remaining runs, and a screenshot deadline. |
| **Thursday 17** | Confirm the demo laptop and provider, inspect saved results, and agree when to switch to them during the live demo. | A rehearsal time, a fallback cue, and a list of issues to fix before freezing the build. |
| **Friday 18** | Confirm connectivity, open the saved comparison and PDF, and review the speaking handoffs. | A decision to start with a live run or saved results. |

**First joint job:** Use Tuesday’s catch-up to agree on the two decks, the Hybrid method, and the comparison columns.
