# Mid Defence demo video

`build_demo_video.py` records the real app and narrates it with an AI voice (Microsoft Edge neural voice
`en-US-AndrewNeural`). It only shows runs that already exist. It never starts a paid run.

## 1. Do the runs in the app (one pipeline everywhere)

Use the same settings on every page: **Retrieval Hybrid** for the question pyramid, **Teaching narrative**
for the slides, and **OpenRouter · paid DeepSeek** (`deepseek/deepseek-v4.1-flash-1214`, 8000 output tokens).
Sign in on localhost so every run belongs to the shared local account that the recorder uses.

1. **Create deck**: upload `samples/Business Plan.pptx`. Generation method is Retrieval Hybrid and Slide
   composer is "Model authored lesson" (both defaults). Choose *OpenRouter · paid DeepSeek*, enter the approval
   password and create the deck.
2. **Benchmarks & reviews → Slides to plan**: upload the same file, slides 1–26, tick all seven methods,
   provider *OpenRouter · paid DeepSeek*, endpoint `deepseek`, run.
3. **Plan to slides**: choose that benchmark. All seven plans and *Teaching narrative* are preselected. Run it.
4. **Reviews**: choose the benchmark and create the blind slide review. Wait until its slides finish rendering.

## 2. Build the video

```bash
pip install -r demo/requirements.txt
python -m playwright install ffmpeg      # once: lets Playwright save screen video
python demo/build_demo_video.py --base http://127.0.0.1:8000
```

The result is `demo/output/deckly-mid-defence-demo.mp4` (1080p, about 3½ minutes, burned-in captions).
Narration is generated from the runs' real numbers, so rebuild after new runs. Useful options:
`--stages record,assemble` to re-record without new voice, `--only result review` to re-record two scenes,
`--rate +5%` for a faster voice, `--headed` to watch the recording.
The voice step sends the narration text, and nothing else, to Microsoft's text-to-speech service.
