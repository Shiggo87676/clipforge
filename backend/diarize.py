"""Optional speaker diarization (who is speaking when).

Requires the ``pyannote.audio`` package and a HuggingFace token with access to
``pyannote/speaker-diarization-3.1``. This module is only imported when the user
enables speaker labels, so ClipForge runs fine without it installed.
"""
from __future__ import annotations

from pathlib import Path


def diarize(audio_path: Path, token: str) -> list[dict]:
    """Return speaker turns as [{"start", "end", "speaker"}]."""
    try:
        from pyannote.audio import Pipeline
    except ImportError as exc:
        raise RuntimeError(
            "Speaker labels need the 'pyannote.audio' package. "
            "Install it with: pip install pyannote.audio"
        ) from exc

    try:
        pipeline = Pipeline.from_pretrained(
            "pyannote/speaker-diarization-3.1", token=token
        )
    except TypeError:
        pipeline = Pipeline.from_pretrained(
            "pyannote/speaker-diarization-3.1", use_auth_token=token
        )

    diarization = pipeline(str(audio_path))
    turns = []
    for turn, _, speaker in diarization.itertracks(yield_label=True):
        turns.append(
            {"start": round(turn.start, 3), "end": round(turn.end, 3), "speaker": speaker}
        )
    return turns


def speaker_for(start: float, end: float, turns: list[dict]) -> str | None:
    """Return the speaker with the most overlap over [start, end), or None."""
    best: str | None = None
    best_overlap = 0.0
    for t in turns:
        overlap = max(0.0, min(end, t["end"]) - max(start, t["start"]))
        if overlap > best_overlap:
            best_overlap = overlap
            best = t["speaker"]
    return best
