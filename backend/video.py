"""ffmpeg operations: audio extraction, cutting, 9:16 reframe, caption burn-in."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from .util import get_ffmpeg, run

_FF: str | None = None


def _ff() -> str:
    global _FF
    if _FF is None:
        _FF = get_ffmpeg()
    return _FF


def extract_audio(video: Path, out_wav: Path) -> Path:
    """Extract 16 kHz mono PCM audio for transcription."""
    run([_ff(), "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
         "-c:a", "pcm_s16le", str(out_wav)])
    return out_wav


def compress_audio(wav: Path, out_mp3: Path) -> Path:
    """Compress a WAV to a small mono MP3 for faster, more reliable cloud upload."""
    run([_ff(), "-y", "-i", str(wav), "-vn", "-ac", "1", "-ar", "16000",
         "-c:a", "libmp3lame", "-b:a", "64k", str(out_mp3)])
    return out_mp3


def cut_clip(video: Path, start: float, end: float, out: Path) -> Path:
    """Extract [start, end) as an H.264/AAC MP4."""
    dur = max(end - start, 0.1)
    run([_ff(), "-y", "-ss", f"{start:.3f}", "-i", str(video), "-t", f"{dur:.3f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-c:a", "aac", "-movflags", "+faststart", str(out)])
    return out


def _probe_size(video: Path) -> tuple[int, int]:
    proc = subprocess.run([_ff(), "-i", str(video)], capture_output=True, text=True)
    m = re.search(r"(\d{2,5})x(\d{2,5})", proc.stderr)
    if not m:
        return 1920, 1080
    return int(m.group(1)), int(m.group(2))


def _probe_duration(video: Path) -> float:
    proc = subprocess.run([_ff(), "-i", str(video)], capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", proc.stderr)
    if not m:
        return 5.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def extract_thumbnail(clip: Path, out: Path, t: float | None = None) -> Path:
    """Save one JPEG frame from the clip (defaults to one third of the way in)."""
    if t is None:
        t = _probe_duration(clip) / 3
    run([_ff(), "-y", "-ss", f"{t:.2f}", "-i", str(clip),
         "-frames:v", "1", "-q:v", "3", str(out)])
    return out


def reframe(clip: Path, out: Path, width: int = 1080, height: int = 1920,
            face_cx: float | None = None) -> Path:
    """Crop to the target aspect ratio and scale, centering on face_cx if given."""
    iw, ih = _probe_size(clip)
    target_ar = width / height
    src_ar = iw / ih

    if src_ar >= target_ar:
        crop_h = ih
        crop_w = min(round(ih * target_ar), iw)
        max_x = iw - crop_w
        if face_cx is not None:
            x = int(round(face_cx * iw - crop_w / 2))
        else:
            x = max_x // 2
        x = max(0, min(x, max_x))
        vf = f"crop={crop_w}:{crop_h}:{x}:0,scale={width}:{height}:flags=lanczos"
    else:
        crop_w = iw
        crop_h = min(round(iw / target_ar), ih)
        max_y = ih - crop_h
        y = max_y // 2
        vf = f"crop={crop_w}:{crop_h}:0:{y},scale={width}:{height}:flags=lanczos"

    run([_ff(), "-y", "-i", str(clip), "-vf", vf,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-c:a", "aac", "-movflags", "+faststart", str(out)])
    return out


def face_center_x(clip: Path, samples: int = 6) -> float | None:
    """Return average horizontal center of the largest detected face (0..1), or None."""
    try:
        import cv2  # type: ignore
    except Exception:
        return None

    cascade = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    detector = cv2.CascadeClassifier(cascade)
    if detector.empty():
        return None

    tmp = clip.parent / "_frames"
    tmp.mkdir(exist_ok=True)
    try:
        run([_ff(), "-y", "-i", str(clip), "-vf", "fps=1,scale=320:-1",
             "-frames:v", str(samples), str(tmp / "f%d.jpg")])
        centers = []
        for img in sorted(tmp.glob("f*.jpg")):
            gray = cv2.cvtColor(cv2.imread(str(img)), cv2.COLOR_BGR2GRAY)
            faces = detector.detectMultiScale(gray, 1.2, 5)
            if len(faces):
                x, y, w, h = max(faces, key=lambda r: r[2] * r[3])
                centers.append((x + w / 2) / gray.shape[1])
        if not centers:
            return None
        return sum(centers) / len(centers)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --- captions ---

def _ts(sec: float) -> str:
    sec = max(sec, 0.0)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _escape_ass(text: str) -> str:
    return text.replace("{", "\\{").replace("}", "\\}")


ASS_COLORS = {
    "white": "&H00FFFFFF",
    "yellow": "&H0000FFFF",
    "green": "&H0000FF00",
    "cyan": "&H00FFFF00",
    "pink": "&H00B469FF",
}

_ASS_ALIGN = {"bottom": 2, "middle": 5, "top": 8}
_ASS_MARGIN = {"bottom": 240, "middle": 0, "top": 140}


def make_captions_ass(
    words: list[dict],
    ass_path: Path,
    width: int = 1080,
    height: int = 1920,
    color: str = "white",
    font_size: int = 64,
    position: str = "bottom",
    highlight_words: set | None = None,
    highlight_color: str = "yellow",
) -> Path:
    """Write an ASS file with karaoke-style word highlighting and styling options.

    ``words`` must already be shifted so times are relative to the clip start.
    """
    # Group words into caption lines (~4s or 7 words, split on gaps).
    lines: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        if cur and (
            w["start"] - cur[0]["start"] > 4.0
            or len(cur) >= 7
            or w["start"] - cur[-1]["end"] > 0.8
        ):
            lines.append(cur)
            cur = []
        cur.append(w)
    if cur:
        lines.append(cur)

    primary = ASS_COLORS.get(color, ASS_COLORS["white"])
    hl = ASS_COLORS.get(highlight_color, ASS_COLORS["yellow"])
    align = _ASS_ALIGN.get(position, 2)
    margin = _ASS_MARGIN.get(position, 240)

    events = []
    for line in lines:
        start = line[0]["start"]
        end = max(w["end"] for w in line) + 0.4
        parts = []
        for w in line:
            dur = max(int((w["end"] - w["start"]) * 1000), 20)
            tok = _escape_ass(w["word"])
            key = w["word"].strip().strip(".,!?;:").lower()
            if highlight_words and key in highlight_words:
                parts.append(f"{{\\kf{dur}}}{{\\c{hl}&}}{tok}{{\\c{primary}&}}")
            else:
                parts.append(f"{{\\kf{dur}}}{tok}")
        text = "".join(parts)
        events.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Active,,0,0,0,,{text}")

    body = "\n".join(events)
    style = (
        f"Style: Active,Arial,{font_size},{primary},&H00707070,&H00000000,"
        f"&H80000000,-1,0,0,0,100,100,0,0,1,3,1,{align},100,100,{margin},1"
    )
    ass = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{style}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
{body}
"""
    ass_path.write_text(ass, encoding="utf-8")
    return ass_path


def burn_captions(clip: Path, ass_path: Path, out: Path) -> Path:
    """Burn an ASS subtitle file into a copy of the clip."""
    # Run from the ass directory so the filter arg is a plain filename, but pass
    # absolute input/output paths so a changed cwd does not break them.
    clip_abs = str(Path(clip).resolve())
    out_abs = str(Path(out).resolve())
    run([_ff(), "-y", "-i", clip_abs, "-vf", "ass=" + ass_path.name,
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22",
         "-c:a", "copy", out_abs], cwd=ass_path.parent)
    return out
