"""Small shared helpers: ffmpeg resolution and subprocess running."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


def get_ffmpeg() -> str:
    """Return a usable ffmpeg executable path.

    Resolution order: $FFMPEG_PATH -> imageio-ffmpeg's bundled binary -> PATH.
    """
    env = os.environ.get("FFMPEG_PATH")
    if env and Path(env).exists():
        return env
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise RuntimeError(
        "ffmpeg was not found. Either install ffmpeg, or `pip install imageio-ffmpeg` "
        "(the bundled binary will be used automatically)."
    )


def run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run a command, raising on failure with captured stderr for diagnostics."""
    proc = subprocess.run(
        args, cwd=str(cwd) if cwd else None, capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(args)}\n{proc.stderr[-2000:]}"
        )
    return proc
