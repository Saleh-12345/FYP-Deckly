# Deckly mid-defense pilot

The pilot uses Floyd–Warshall slides 6–10 and Johnson slides 20–26. The generated lessons use the saved Embedding Hybrid question pyramids. The preparation command verifies the original PowerPoint against the benchmark, builds editable PowerPoints from the same source IDs, and renders both versions to PDF for review.

```bash
.venv/bin/python -m evaluation.mid_defense prepare
.venv/bin/python -m evaluation.mid_defense report
```

Files go to `data/outputs/mid-defense`. LibreOffice renders the PDFs. The coordinator keeps `coordinator-key.json`, `assignments.csv`, and the answer key below. Share only the assigned PDFs and their questions. Re-running preparation preserves entered CSV responses. The filled `technical-evidence.csv` contains coverage, latency, and estimated cost for the six existing runs. Student and Claude scores belong in the separate recording sheets.

The two `*-demo.pptx` files are eight-slide, edited examples with a prediction, worked reveal, and application exercise. Use them in the presentation and describe the editorial work. The coded pilot files contain the automatically rendered Deckly artifacts and matched original slides.

## Student sessions

Recruit 8–12 students for about 12 minutes each. Participation is optional. Use the assigned participant code. For a smaller pilot, fill groups of four from the start of `assignments.csv` so each format runs first and each topic appears in each format. Every participant studies both topics, each in a different format.

Give the student four minutes per PDF. After each PDF, close it and give them two minutes to complete the interest rating and that topic’s three questions. Use the same procedure and time for both PDFs. Read the instructions aloud in the same way each time. Collect the rating before the quiz.

Ask after each PDF. **How much did you want to keep reading to understand why the method works?** Choose 1 (very little), 2, 3, 4, or 5 (very much).

| Topic | Questions given to students |
|---|---|
| Floyd–Warshall | **1.** When considering one more intermediate vertex, which two candidate distances does the recurrence compare? **2.** What does a negative entry on the final distance matrix’s diagonal indicate? **3.** The current distance from A to C is 9. The distances from A to B and B to C are 3 and 4. If B becomes an allowed intermediate vertex, what distance does the update give and why? |
| Johnson | **1.** Which algorithm computes the vertex potentials used before Dijkstra? **2.** Why does Johnson’s reweighting preserve the order of routes between the same two endpoints? **3.** One A-to-C route has one edge with weight 4. Another has two edges with weights 1 and 2. If you add 2 to every edge, which route becomes cheaper, and was it cheaper before? |

### Answer key for grading

Award 1 for each correct answer, otherwise 0. Grade against the answers with the format key concealed. The third answer is the application score.

- Floyd–Warshall 1. Keep the previous A-to-C distance or add the two previous subpath distances via the new vertex.
- Floyd–Warshall 2. The graph contains a negative-weight cycle.
- Floyd–Warshall 3. The update is 7 because the route through B costs 3 + 4 and is cheaper than 9.
- Johnson 1. Bellman–Ford from the added source vertex.
- Johnson 2. The intermediate potential terms cancel. All routes with the same endpoints gain the same endpoint-dependent offset.
- Johnson 3. The one-edge route becomes cheaper (6 versus 7). The two-edge route was cheaper originally (3 versus 4).

Enter one row per PDF in `pilot-responses.csv`. Record the participant code, artifact code, interest rating, and binary scores for `q1`, `q2`, and `application`. Report how many completed paired sessions rated Deckly higher, the same, or lower, and include quiz and application scores. Treat the result as an exploratory comparison on two lessons.

## Claude comparison

Upload the **same original PDF** to Deckly and to a fresh Claude session for each topic. Use the same brief below for the Claude sessions. Allow the normal file and artifact tools available in the session and log the model shown in the interface, any follow-up, and any manual edits. Use the same task and time budget for Deckly and Claude. Start timing from submitting the input and stop when an editable, presentable deck opens and passes the checks below. Include corrections and waits. Keep the actual files and responses even when an attempt runs out of time.

> Turn the attached lesson into an editable PowerPoint for a short, self-paced study session. Begin with a concrete question the student can make a prediction about. Reveal the reasoning in stages, include a worked example and an application check, and cover the important source concepts in a sensible order. Preserve technical claims, formulas, and diagrams accurately. Use concise slides and source-page references. Put supporting detail in an appendix where useful. Return a presentation that can be opened and used directly.

Ask two reviewers to score both outputs for each topic using anonymous artifact codes and shuffled order. Provide the original source as a reference. Use the same checklist and record evidence by slide or page. Test usability separately by opening each deck and checking for clipped content, unreadable text, or missing visuals.

| Check | How to record it |
|---|---|
| Required concepts | Count listed concepts clearly present in the teaching slides. Record concepts present only in the appendix in evidence. |
| Technical fidelity | Count major errors that change the meaning of an algorithm, formula, example, or conclusion. Cite the problematic excerpt. |
| Answerability | 0 means the questions substantially exceed the evidence, 1 means mixed, and 2 means the deck answers its important questions. |
| Learning order | 0 means prerequisites are substantially out of order, 1 means mixed, and 2 means the reasoning follows a clear dependency sequence. |
| Curiosity | 0 means a topic label or recall prompt, 1 means a relevant question with little tension, and 2 means a grounded problem the learner can attempt before the reveal. |
| Workflow | Record elapsed seconds, manual edits, and whether the editable deck opened and passed the usability checks. |

Use these fixed concepts when scoring.

- **Floyd–Warshall:** allowed intermediate vertices and the distance matrix; minimum of keeping the distance or routing through the new vertex; recurrence initialization and loop order; predecessor-based path recovery; negative-cycle diagonal test.
- **Johnson:** why negative edges require reweighting before Dijkstra; same-endpoint path shifts and preservation of shortest paths; Bellman–Ford potentials from the added source; Dijkstra from each original vertex; conversion back to original distances.

Enter reviewer scores in `artifact-ratings.csv` and timed runs in `workflow.csv`. The comparison measures the workflows used in the session. Keep the exact model and input in the record. Engineering benchmark token and latency numbers can accompany the artifact results as separate measurements. When the PDF is used as the live input for Deckly, record the resulting run as such. The supplied pilot artifacts use the verified original PowerPoint so they retain the full extracted source structure.

## Defense handoff

Show the original section, the generated opening slide, one source trace, and the editable download. Present the student sample size and matched results, the blind quality comparison, and observed time to a usable deck. The included coordinator manifest identifies the generated runs and original slide ranges. Empty sheets mean evidence collection is pending.
