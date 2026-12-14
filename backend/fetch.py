"""Source acquisition: local file passthrough or URL download via yt-dlp."""
from __future__ import annotations

from pathlib import Path

from .util import get_ffmpeg

COOKIES_FILE = Path(__file__).resolve().parent.parent / "cookies.txt"


def _cookies_file() -> Path | None:
    """Return a cookies.txt path for yt-dlp, from the local file or the database."""
    if COOKIES_FILE.exists():
        return COOKIES_FILE
    try:
        import tempfile

        from . import db

        u = db.first_user()
        if u:
            content = db.get_settings(u["id"]).get("youtube_cookies")
            if content:
                tmp = Path(tempfile.gettempdir()) / "clipforge_cookies.txt"
                tmp.write_text(content, encoding="utf-8")
                return tmp
    except Exception:
        pass
    return None


def is_url(value: str) -> bool:
    return value.startswith(("http://", "https://", "www."))


def resolve_source(value: str, dest_dir: Path, progress=None) -> Path:
    """Return a local video path for a file path or a URL."""
    dest_dir.mkdir(parents=True, exist_ok=True)

    if not is_url(value):
        p = Path(value).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"Source not found: {p}")
        return p

    return download(value, dest_dir, progress=progress)


def download(url: str, dest_dir: Path, name: str = "source", progress=None) -> Path:
    import yt_dlp

    def _hook(d: dict) -> None:
        if progress is None:
            return
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                pct = int(d.get("downloaded_bytes", 0) / total * 100)
                progress(f"downloading {pct}%")
            else:
                progress("downloading")
        elif d.get("status") == "finished":
            progress("downloading 100%")

    outtmpl = str(dest_dir / f"{name}.%(ext)s")
    opts = {
        "outtmpl": outtmpl,
        "format": (
            "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
            "best[height<=720][ext=mp4]/best[height<=720]/best"
        ),
        "merge_output_format": "mp4",
        "ffmpeg_location": get_ffmpeg(),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "retries": 10,
        "fragment_retries": 10,
        "socket_timeout": 60,
        "progress_hooks": [_hook],
    }
    cookies = _cookies_file()
    if cookies:
        opts["cookiefile"] = str(cookies)
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(url, download=True)

    matches = sorted(dest_dir.glob(f"{name}.*"))
    if not matches:
        raise RuntimeError("Download completed but no output file was found.")
    return matches[0]
