"""End-to-end pipeline: audio -> transcribe -> score -> cut -> reframe -> captions."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from .diarize import diarize, speaker_for
from .score import FILLER_WORDS, HOOK_WORDS, build_candidates, score_candidates
from .transcribe import transcribe, transcribe_groq
from .video import (
    burn_captions,
    compress_audio,
    cut_clip,
    extract_audio,
    extract_thumbnail,
    face_center_x,
    make_captions_ass,
    reframe,
)

DEFAULT_SIZE = (1080, 1920)  # 9:16

CAPTION_PRESETS = {
    "default": {"color": "white", "font_size": 64, "position": "bottom"},
    "big": {"color": "yellow", "font_size": 96, "position": "bottom"},
    "minimal": {"color": "white", "font_size": 48, "position": "bottom"},
    "top": {"color": "white", "font_size": 64, "position": "top"},
    "neon": {"color": "green", "font_size": 72, "position": "bottom"},
}


def process(
    video: Path,
    out_dir: Path,
    n_clips: int = 5,
    model_size: str = "tiny",
    add_captions: bool = False,
    face_track: bool = True,
    size: tuple[int, int] = DEFAULT_SIZE,
    cover_all: bool = False,
    caption_style: str = "default",
    highlight: bool = True,
    trim_silence: bool = True,
    clip_length: int = 45,
    speaker_labels: bool = False,
    hf_token: str | None = None,
    provider: str = "local",
    api_key: str | None = None,
    progress=None,
) -> dict:
    """Run the full clipping pipeline and return a result dict."""
    def _prog(msg: str) -> None:
        if progress:
            progress(msg)

    out_dir.mkdir(parents=True, exist_ok=True)

    _prog("transcribing")
    audio = out_dir / "audio.wav"
    extract_audio(video, audio)

    if provider == "groq":
        if not api_key:
            raise RuntimeError(
                "Cloud transcription needs a Groq API key. Paste it in the app, "
                "or set GROQ_API_KEY / a '.groq_key' file."
            )
        groq_audio = out_dir / "audio_groq.mp3"
        compress_audio(audio, groq_audio)
        segments, meta = transcribe_groq(groq_audio, api_key)
    else:
        segments, meta = transcribe(audio, model_size=model_size)
    if not segments:
        raise RuntimeError("No speech was detected; nothing to clip.")

    if speaker_labels:
        _prog("labeling speakers")
        if not hf_token:
            raise RuntimeError(
                "Speaker labels need a HuggingFace token. Set the HF_TOKEN "
                "environment variable, or put the token in a '.hf_token' file "
                "in the ClipForge folder."
            )
        turns = diarize(audio, hf_token)
        for seg in segments:
            seg["speaker"] = speaker_for(seg["start"], seg["end"], turns)

    _prog("scoring")
    candidates = build_candidates(segments, target_sec=float(clip_length))
    scored = score_candidates(candidates)

    chosen = list(scored) if cover_all else scored[:n_clips]
    chosen.sort(key=lambda c: c["start"])

    clips = []
    for i, c in enumerate(chosen, 1):
        _prog(f"making clip {i}/{len(chosen)}")
        cd = out_dir / f"clip_{i:02d}"
        cd.mkdir(exist_ok=True)

        cut_start = c["start"]
        cut_end = c["end"]
        if trim_silence and c["words"]:
            cut_start = max(c["start"], c["words"][0]["start"] - 0.3)
            cut_end = min(c["end"], c["words"][-1]["end"] + 0.5)

        raw = cd / "raw.mp4"
        cut_clip(video, cut_start, cut_end, raw)

        ref = cd / "reframed.mp4"
        fc = face_center_x(raw) if face_track else None
        reframe(raw, ref, size[0], size[1], face_cx=fc)

        final = cd / f"clip_{i:02d}.mp4"
        clip_words = [
            {"start": w["start"] - cut_start, "end": w["end"] - cut_start,
             "word": w["word"]}
            for w in c["words"]
            if w["start"] >= cut_start - 0.05 and w["end"] <= cut_end + 0.05
        ]
        if trim_silence:
            clip_words = [
                w for w in clip_words
                if w["word"].strip().strip(".,!?;:").lower() not in FILLER_WORDS
            ]

        (cd / "words.json").write_text(
            json.dumps({"words": clip_words, "w": size[0], "h": size[1]}),
            encoding="utf-8",
        )

        if add_captions and clip_words:
            ass = cd / "captions.ass"
            cap = CAPTION_PRESETS.get(caption_style, CAPTION_PRESETS["default"])
            make_captions_ass(
                clip_words, ass, size[0], size[1],
                color=cap["color"], font_size=cap["font_size"], position=cap["position"],
                highlight_words=HOOK_WORDS if highlight else None,
            )
            burn_captions(ref, ass, final)
        else:
            shutil.move(str(ref), str(final))

        thumb = cd / "thumb.jpg"
        extract_thumbnail(final, thumb)

        clips.append(
            {
                "index": i,
                "start": round(cut_start, 2),
                "end": round(cut_end, 2),
                "score": c["score"],
                "text": c["text"],
                "file": str(final),
                "rel": final.relative_to(out_dir).as_posix(),
                "thumb": thumb.relative_to(out_dir).as_posix(),
            }
        )

    return {
        "clips": clips,
        "meta": meta,
        "n_candidates": len(candidates),
    }
