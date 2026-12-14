"""Speech-to-text with word-level timestamps (faster-whisper)."""
from __future__ import annotations

from pathlib import Path


def transcribe(
    audio_path: Path,
    model_size: str = "tiny",
    device: str = "cpu",
    compute_type: str = "int8",
    language: str | None = None,
) -> tuple[list[dict], dict]:
    """Transcribe a 16 kHz mono WAV.

    Returns (segments, meta) where each segment is:
        {"start": float, "end": float, "text": str,
         "words": [{"start": float, "end": float, "word": str}, ...]}
    """
    from faster_whisper import WhisperModel

    model = WhisperModel(model_size, device=device, compute_type=compute_type, local_files_only=True)
    segments, info = model.transcribe(
        str(audio_path),
        word_timestamps=True,
        vad_filter=False,
        language=language,
        beam_size=5,
    )

    result: list[dict] = []
    for seg in segments:
        words = [
            {"start": w.start, "end": w.end, "word": w.word.strip()}
            for w in (seg.words or [])
            if w.word.strip()
        ]
        if not seg.text.strip():
            continue
        result.append(
            {
                "start": round(seg.start, 3),
                "end": round(seg.end, 3),
                "text": seg.text.strip(),
                "words": words,
            }
        )

    meta = {
        "language": getattr(info, "language", None),
        "duration": round(getattr(info, "duration", 0.0), 3),
    }
    return result, meta


def transcribe_groq(
    audio_path: Path,
    api_key: str,
    model: str = "whisper-large-v3-turbo",
    language: str | None = None,
) -> tuple[list[dict], dict]:
    """Transcribe via Groq's hosted Whisper (fast, cloud GPU). Returns the same
    shape as :func:`transcribe`."""
    import time as _time

    import requests

    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    data: list = [
        ("model", model),
        ("response_format", "verbose_json"),
        ("timestamp_granularities[]", "word"),
    ]
    if language:
        data.append(("language", language))

    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with open(audio_path, "rb") as fh:
                resp = requests.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    files={"file": fh},
                    data=data,
                    timeout=600,
                )
            resp.raise_for_status()
            js = resp.json()
            break
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            last_err = exc
            if attempt < 2:
                _time.sleep(2 * (attempt + 1))
    else:
        raise RuntimeError(f"Could not reach Groq after 3 tries: {last_err}") from last_err

    # Groq returns word-level timestamps in top-level "words" (segments is null),
    # so we rebuild segments by grouping those words.
    words = [
        {"start": round(float(w["start"]), 3), "end": round(float(w["end"]), 3),
         "word": (w.get("word") or "").strip()}
        for w in (js.get("words") or [])
        if (w.get("word") or "").strip()
    ]
    result = _split_words_into_segments(words)

    meta = {
        "language": js.get("language"),
        "duration": round(float(js.get("duration", 0.0)), 3),
    }
    return result, meta


def _split_words_into_segments(words: list[dict], max_words: int = 18, max_gap: float = 0.8) -> list[dict]:
    segs: list[dict] = []
    cur: list[dict] = []
    for w in words:
        if cur and (len(cur) >= max_words or w["start"] - cur[-1]["end"] > max_gap):
            segs.append(_mk_seg(cur))
            cur = []
        cur.append(w)
    if cur:
        segs.append(_mk_seg(cur))
    return segs


def _mk_seg(ws: list[dict]) -> dict:
    return {
        "start": ws[0]["start"],
        "end": ws[-1]["end"],
        "text": " ".join(x["word"] for x in ws),
        "words": ws,
    }
