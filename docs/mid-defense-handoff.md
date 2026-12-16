# Mid-defense handoff

Open **Deckly-CS-Mid-Defense.pptx** to present and keep its PDF as an offline backup. The PowerPoint includes speaker notes. All deliverables are under `data/outputs/defense-final`.

1. Ask the panel to predict the Floyd–Warshall detour on slide 2.
2. Explain the two stages and the source IDs connecting them. Point out why slide composition gets its own comparison.
3. Show the token chart and composition table. Latency excludes failed attempts and retry waits. Use the benchmark CSVs for the underlying records.
4. Open Deckly from the demo slide. Show the short Floyd–Warshall run, its question pyramid, and Download PowerPoint. Keep **Floyd-Warshall-generated.pptx** open as the fallback.
5. Close with the evaluation boundary. The pilot materials are ready. Report student observations and Claude ratings only after collection.

| File | Purpose |
|---|---|
| Deckly-CS-Mid-Defense.pptx / PDF | Editable ten-slide presentation and backup |
| Floyd-Warshall-generated.pptx | Automatic export for the live CS demo |
| Floyd-Warshall-worked-lesson.pptx and Johnson-worked-lesson.pptx | Edited examples with a prediction and worked reveal |
| Creativity-generated.pptx and Raising-Funds-generated.pptx | Automatic examples from additional subjects |

After refreshing benchmark results, rebuild with `.venv/bin/python -m evaluation.defense_deck`.
