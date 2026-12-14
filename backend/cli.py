"""Headless CLI entry: python -m backend.cli <video_or_url> [--out out --n 5]."""
from __future__ import annotations

import argparse
from pathlib import Path

from .fetch import resolve_source
from .pipeline import process


def main() -> None:
    ap = argparse.ArgumentParser(description="ClipForge — turn a long video into shorts.")
    ap.add_argument("source", help="Local video path or URL")
    ap.add_argument("--out", default="out", help="Output directory")
    ap.add_argument("--n", type=int, default=5, help="Number of clips")
    ap.add_argument("--model", default="tiny", help="Whisper model size")
    ap.add_argument("--no-captions", action="store_true")
    ap.add_argument("--no-face-track", action="store_true")
    ap.add_argument("--all", action="store_true", help="Clip the whole video (ignore --n)")
    args = ap.parse_args()

    src = resolve_source(args.source, Path.cwd() / ".clipforge_tmp")
    result = process(
        Path(src),
        Path(args.out),
        n_clips=args.n,
        model_size=args.model,
        add_captions=not args.no_captions,
        face_track=not args.no_face_track,
        cover_all=args.all,
    )
    for c in result["clips"]:
        print(f"[{c['score']:>2}] {c['start']:>7.2f}-{c['end']:>7.2f}s  "
              f"{c['rel']:>28}  {c['text'][:70]}")
    print(f"\nDone. {len(result['clips'])} clips written to {args.out}")


if __name__ == "__main__":
    main()
