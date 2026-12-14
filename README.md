# ClipForge

A local, OpusClip-style MVP: turn a long video into short, captioned, vertical
(9:16) clips. It transcribes with word-level timestamps, scores and picks the
best moments, cuts them, reframes to portrait, and burns in animated captions.

This is an original implementation — it does not use OpusClip's code or service.

## What it does

1. **Input** — a local video file or a URL (YouTube/Vimeo/etc. via yt-dlp).
2. **Transcribe** — [faster-whisper](https://github.com/SYSTRAN/faster-whisper) with word timestamps (CPU).
3. **Score & pick** — groups the transcript into candidate moments and scores them
   0–99 (hook phrases + speech density). Set `CLIPFORGE_LLM_API_KEY` to swap in an
   OpenAI-compatible LLM scorer.
4. **Cut** — extracts each chosen moment with ffmpeg.
5. **Reframe** — crops to 9:16 and scales to 1080×1920, centering the speaker's face
   when OpenCV is installed, otherwise center-crop.
6. **Captions** — burns in karaoke-style word-highlighted captions (ASS → ffmpeg).
7. **Export** — a simple web UI shows the clips with scores, previews, and downloads.

## Requirements

- Python 3.10+
- ffmpeg — either on `PATH`, or just `pip install imageio-ffmpeg` (bundled binary).

## Install

```bash
cd clipforge
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
# optional, for face-tracked reframe:
pip install opencv-python-headless
```

The first transcription downloads a Whisper model (~75 MB for `tiny`) from
Hugging Face; keep `--model tiny` until you want higher accuracy.

## Run the web app

```bash
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000, drop a video or paste a URL, and click **Make clips**.

## Run headless (CLI)

```bash
python -m backend.cli "https://www.youtube.com/watch?v=..." --out out --n 5
python -m backend.cli "C:\path\to\video.mp4" --out out --n 8 --model small
```

## Optional: LLM scoring

```bash
# PowerShell
$env:CLIPFORGE_LLM_API_KEY = "..."
$env:CLIPFORGE_LLM_BASE     = "https://api.openai.com/v1"   # or any compatible base
$env:CLIPFORGE_LLM_MODEL    = "gpt-4o-mini"
```

Without these, scoring uses the built-in heuristic.

## Layout

```
clipforge/
├── backend/
│   ├── main.py        # FastAPI app + job queue
│   ├── cli.py         # headless entry point
│   ├── pipeline.py    # orchestrator
│   ├── transcribe.py  # faster-whisper
│   ├── score.py       # moment selection + scoring
│   ├── video.py       # ffmpeg cut/reframe/captions
│   ├── fetch.py       # local file / URL download
│   └── util.py
├── frontend/index.html
└── requirements.txt
```

## Known limits (this is the MVP)

- Heuristic scorer is a rough approximation of a "virality score".
- Reframe falls back to center-crop without `opencv-python-headless`.
- No social publishing, scheduling, templates, B-roll, or account features.
- Single-machine, in-process job queue (no scale-out).
