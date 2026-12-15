"""FastAPI web app: serves the UI and drives the clipping pipeline."""
from __future__ import annotations

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

import hashlib
import io
import json
import os
import secrets
import threading
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from . import db
from . import email as email_service
from . import storage
from .fetch import resolve_source
from .pipeline import CAPTION_PRESETS, process
from .score import HOOK_WORDS
from .titles import generate_title
from .video import burn_captions, make_captions_ass

BASE = Path(__file__).resolve().parent.parent
FRONTEND = BASE / "frontend"
WORK = BASE / "work"

SIZES = {
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
}

app = FastAPI(title="ClipForge")

jobs: dict[str, dict] = {}
lock = threading.Lock()
_caption_jobs: dict[str, dict] = {}


def _hf_token() -> str | None:
    tok = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if tok:
        return tok.strip()
    p = BASE / ".hf_token"
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    return None


def _groq_key() -> str | None:
    tok = os.environ.get("GROQ_API_KEY")
    if tok:
        return tok.strip()
    p = BASE / ".groq_key"
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    return None


COOKIES_FILE = BASE / "cookies.txt"


SETTINGS_FILE = BASE / "settings.json"
AUTH_FILE = BASE / "auth.json"
HISTORY_FILE = BASE / "history.json"


def _uid() -> int | None:
    u = db.first_user()
    return u["id"] if u else None


def _hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 100_000).hex()


def _load_settings() -> dict:
    uid = _uid()
    kv = db.get_settings(uid) if uid else {}
    social = {}
    try:
        social = json.loads(kv.get("social") or "{}")
    except Exception:
        social = {}
    return {
        "username": kv.get("username", ""),
        "email": kv.get("email", ""),
        "language": kv.get("language", "en"),
        "social": social,
        "clips_made": int(kv.get("clips_made", "0") or "0"),
    }


def _save_settings(data: dict) -> None:
    uid = _uid()
    if not uid:
        return
    db.set_setting(uid, "username", str(data.get("username", "")))
    db.set_setting(uid, "email", str(data.get("email", "")))
    db.set_setting(uid, "language", str(data.get("language", "en")))
    db.set_setting(uid, "social", json.dumps(data.get("social") or {}))
    db.set_setting(uid, "clips_made", str(data.get("clips_made", 0)))


def _bump_clips(n: int) -> None:
    s = _load_settings()
    s["clips_made"] = int(s.get("clips_made", 0)) + n
    _save_settings(s)


def _load_auth() -> dict:
    u = db.first_user()
    if not u:
        return {}
    return {"username": u["username"], "email": u["email"], "salt": u["salt"], "hash": u["password_hash"]}


def _save_auth(data: dict) -> None:
    u = db.first_user()
    if u:
        db.update_user(u["id"], data["username"], data.get("email", ""), data["hash"], data["salt"])
    else:
        db.create_user(data["username"], data.get("email", ""), data["hash"], data["salt"], datetime.now().isoformat(timespec="seconds"))


def _load_history() -> list[dict]:
    uid = _uid()
    return db.list_projects_full(uid) if uid else []


def _append_history(entry: dict) -> None:
    uid = _uid()
    if not uid:
        return
    db.delete_project(uid, entry["job_id"])
    db.add_project(uid, entry["job_id"], entry["source"], entry["n_clips"], entry["created_at"], entry["clips"])
    db.delete_oldest_projects(uid, 50)


def _job_or_history(job_id: str) -> dict | None:
    with lock:
        job = jobs.get(job_id)
    if job:
        return job
    for h in _load_history():
        if h.get("job_id") == job_id:
            return {
                "status": "done",
                "job_id": job_id,
                "result": {"clips": h.get("clips", []), "meta": {}, "n_candidates": 0},
            }
    return None


def _migrate_json_to_db() -> None:
    """One-time migration: copy legacy JSON files into the database (files kept as backup)."""
    db.init_db()
    if db.first_user() is None and AUTH_FILE.exists():
        try:
            a = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
            if a.get("username"):
                db.create_user(a["username"], a.get("email", ""), a.get("hash", ""), a.get("salt", ""), datetime.now().isoformat(timespec="seconds"))
        except Exception:
            pass
    uid = _uid()
    if uid is None:
        return
    if SETTINGS_FILE.exists() and not db.get_settings(uid):
        try:
            _save_settings(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
    if HISTORY_FILE.exists() and not db.list_projects(uid):
        try:
            for h in json.loads(HISTORY_FILE.read_text(encoding="utf-8")):
                db.add_project(uid, h.get("job_id", ""), h.get("source", ""), h.get("n_clips", 0), h.get("created_at", ""), h.get("clips", []))
        except Exception:
            pass


try:
    _migrate_json_to_db()
except Exception:
    pass


def _reword(text: str, start: float, end: float) -> list[dict]:
    words = text.split()
    if not words:
        return []
    total = max(end - start, 0.1)
    step = total / len(words)
    out = []
    t = start
    for w in words:
        out.append({"start": round(t, 3), "end": round(min(t + step * 0.82, end), 3), "word": w})
        t += step
    return out


@app.get("/")
def index() -> FileResponse:
    return FileResponse(FRONTEND / "index.html")


@app.post("/api/process")
async def api_process(
    url: str = Form(""),
    file: UploadFile = File(None),
    n_clips: int = Form(5),
    model: str = Form("tiny"),
    cover_all: bool = Form(False),
    clip_length: int = Form(45),
    aspect: str = Form("9:16"),
    caption_style: str = Form("default"),
    highlight: bool = Form(True),
    speaker_labels: bool = Form(False),
    provider: str = Form("local"),
    api_key: str = Form(""),
):
    job_id = uuid.uuid4().hex
    job_dir = WORK / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    source: str | Path
    is_url = False
    if file is not None and file.filename:
        safe = Path(file.filename).name
        source = job_dir / f"upload_{safe}"
        with open(source, "wb") as fh:
            fh.write(await file.read())
    elif url.strip():
        source = url.strip()
        is_url = True
    else:
        return JSONResponse({"error": "Provide a video file or a URL."}, status_code=400)

    with lock:
        jobs[job_id] = {"status": "queued", "job_id": job_id, "stage": "starting"}
    key = api_key.strip() or _groq_key()
    if api_key.strip():
        (BASE / ".groq_key").write_text(api_key.strip(), encoding="utf-8")

    size = SIZES.get(aspect, SIZES["9:16"])
    threading.Thread(
        target=_run,
        args=(job_id, source, is_url, n_clips, model, cover_all, clip_length, size, caption_style, highlight, speaker_labels, _hf_token(), provider, key),
        daemon=True,
    ).start()
    return {"job_id": job_id}


def _set_stage(job_id: str, stage: str) -> None:
    with lock:
        job = jobs.get(job_id)
        if job is not None:
            job["stage"] = stage


def _upload_to_r2(out: Path, job_id: str, result: dict) -> None:
    """Upload generated clips + thumbnails to R2 if configured."""
    if not storage.r2_enabled():
        return
    for c in result["clips"]:
        for rel in (c["rel"], c["thumb"]):
            p = out / rel
            if p.is_file():
                try:
                    storage.upload_file(str(p), f"{job_id}/{rel}")
                except Exception:
                    pass


def _run(job_id: str, source, is_url: bool, n_clips: int, model: str, cover_all: bool, clip_length: int, size: tuple[int, int], caption_style: str, highlight: bool, speaker_labels: bool, hf_token: str | None, provider: str, api_key: str | None) -> None:
    try:
        with lock:
            jobs[job_id]["status"] = "running"

        if is_url:
            _set_stage(job_id, "downloading")
            src = resolve_source(source, WORK / job_id, progress=lambda s: _set_stage(job_id, s))
        else:
            src = Path(source)

        out = WORK / job_id / "out"
        result = process(
            src,
            out,
            n_clips=n_clips,
            model_size=model,
            cover_all=cover_all,
            clip_length=clip_length,
            size=size,
            caption_style=caption_style,
            highlight=highlight,
            speaker_labels=speaker_labels,
            hf_token=hf_token,
            provider=provider,
            api_key=api_key,
            progress=lambda s: _set_stage(job_id, s),
        )
        with lock:
            jobs[job_id] = {"status": "done", "job_id": job_id, "result": result}
        _bump_clips(len(result["clips"]))
        source_name = str(source) if is_url else Path(source).name
        _append_history({
            "job_id": job_id,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "source": source_name[:200],
            "n_clips": len(result["clips"]),
            "clips": [
                {"rel": c["rel"], "score": c["score"], "text": c["text"],
                 "start": c["start"], "end": c["end"], "thumb": c["thumb"]}
                for c in result["clips"]
            ],
        })
        _upload_to_r2(out, job_id, result)
    except Exception as exc:  # noqa: BLE001
        with lock:
            jobs[job_id] = {"status": "error", "job_id": job_id, "error": str(exc)}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    with lock:
        job = jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "Unknown job id."}, status_code=404)
    return job


@app.get("/api/clips/{job_id}/{name:path}")
def get_clip(job_id: str, name: str):
    root = (WORK / job_id / "out").resolve()
    target = (root / name).resolve()
    if not str(target).startswith(str(root)) or not target.is_file():
        return JSONResponse({"error": "Not found."}, status_code=404)
    media = "image/jpeg" if target.suffix.lower() in (".jpg", ".jpeg") else "video/mp4"
    return FileResponse(target, media_type=media, filename=target.name)


@app.post("/api/caption/{job_id}/{name:path}")
async def add_caption(job_id: str, name: str, request: Request):
    data = await request.json()
    style = data.get("style", "default")
    text = (data.get("text") or "").strip()
    highlight = bool(data.get("highlight", True))

    root = (WORK / job_id / "out").resolve()
    clip_dir = (root / Path(name).parent).resolve()
    if not str(clip_dir).startswith(str(root)):
        return JSONResponse({"error": "Bad path."}, status_code=400)

    words_path = clip_dir / "words.json"
    if not words_path.exists():
        return JSONResponse({"error": "Caption data not found."}, status_code=404)

    cap_id = secrets.token_hex(8)
    _caption_jobs[cap_id] = {"status": "processing"}

    def _work() -> None:
        try:
            info = json.loads(words_path.read_text(encoding="utf-8"))
            w = info.get("w", 1080)
            h = info.get("h", 1920)
            orig = info.get("words", [])
            s0 = orig[0]["start"] if orig else 0.0
            e0 = orig[-1]["end"] if orig else 3.0
            words = _reword(text, s0, e0) if text else orig
            if not words:
                _caption_jobs[cap_id] = {"status": "error", "error": "No caption words."}
                return

            ref = clip_dir / "reframed.mp4"
            if not ref.exists():
                # Clips made without captions were renamed to clip_XX.mp4; use that instead.
                ref = root / name
            if not ref.exists():
                _caption_jobs[cap_id] = {"status": "error", "error": "Source clip not found."}
                return

            cap = CAPTION_PRESETS.get(style, CAPTION_PRESETS["default"])
            ass = clip_dir / "captions_cap.ass"
            make_captions_ass(
                words, ass, w, h,
                color=cap["color"], font_size=cap["font_size"], position=cap["position"],
                highlight_words=HOOK_WORDS if highlight else None,
            )
            out_v = clip_dir / (Path(name).stem + "_cap.mp4")
            burn_captions(ref, ass, out_v)
            if not out_v.exists() or out_v.stat().st_size == 0:
                out_v.unlink(missing_ok=True)
                _caption_jobs[cap_id] = {"status": "error", "error": "Caption rendering failed."}
                return
            _caption_jobs[cap_id] = {"status": "done", "rel": out_v.relative_to(root).as_posix()}
        except Exception as exc:  # noqa: BLE001
            _caption_jobs[cap_id] = {"status": "error", "error": str(exc)[:300]}

    threading.Thread(target=_work, daemon=True).start()
    return {"ok": True, "caption_id": cap_id}


@app.get("/api/caption/status/{caption_id}")
def caption_status(caption_id: str):
    j = _caption_jobs.get(caption_id)
    if not j:
        return JSONResponse({"error": "Unknown caption job."}, status_code=404)
    return j


@app.get("/api/download/{job_id}")
def download_all(job_id: str):
    job = _job_or_history(job_id)
    if not job or job.get("status") != "done":
        return JSONResponse({"error": "Job not ready."}, status_code=404)

    root = (WORK / job_id / "out").resolve()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for c in job["result"]["clips"]:
            p = (root / c["rel"]).resolve()
            if p.is_file():
                zf.write(p, arcname=p.name)
    buf.seek(0)
    return Response(
        buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=clipforge_clips.zip"},
    )


@app.post("/api/titles/{job_id}/{name:path}")
async def clip_titles(job_id: str, name: str):
    job = _job_or_history(job_id)
    if not job or job.get("status") != "done":
        return JSONResponse({"error": "Job not ready."}, status_code=404)

    text = next((c["text"] for c in job["result"]["clips"] if c["rel"] == name), None)
    if text is None:
        return JSONResponse({"error": "Clip not found."}, status_code=404)

    key = _groq_key()
    if not key:
        return JSONResponse(
            {"error": "Add a Groq API key first (Transcription > key)."}, status_code=400
        )
    try:
        return generate_title(text, key)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/api/settings")
def get_settings():
    s = _load_settings()
    s["plan"] = "Free (local)"
    s["has_key"] = bool(_groq_key())
    return s


@app.get("/api/history")
def get_history():
    return _load_history()


@app.get("/api/queue")
def get_queue():
    with lock:
        active = [j for j in jobs.values() if j.get("status") in ("queued", "running")]
        return [
            {"job_id": j["job_id"], "status": j["status"], "stage": j.get("stage", "")}
            for j in active
        ]


@app.post("/api/settings")
async def save_settings(request: Request):
    data = await request.json()
    s = _load_settings()
    s["username"] = (data.get("username") or "").strip()
    s["email"] = (data.get("email") or "").strip()
    s["language"] = data.get("language") or "en"
    social = s.get("social") or {}
    social["tiktok"] = (data.get("tiktok") or "").strip()
    social["youtube"] = (data.get("youtube") or "").strip()
    social["instagram"] = (data.get("instagram") or "").strip()
    s["social"] = social
    _save_settings(s)
    return {"ok": True}


@app.post("/api/key")
async def save_key(request: Request):
    data = await request.json()
    key = (data.get("key") or "").strip()
    if key:
        (BASE / ".groq_key").write_text(key, encoding="utf-8")
        return {"ok": True, "set": True}
    return {"ok": True, "set": False}


def _get_cookies_content() -> str | None:
    uid = _uid()
    if not uid:
        return None
    return db.get_settings(uid).get("youtube_cookies")


@app.get("/api/cookies/status")
def cookies_status():
    return {"has_cookies": bool(_get_cookies_content())}


@app.post("/api/cookies")
async def upload_cookies(file: UploadFile = File(...)):
    content = (await file.read()).decode("utf-8", errors="ignore")
    uid = _uid()
    if not uid:
        return JSONResponse({"error": "Not logged in."}, status_code=400)
    db.set_setting(uid, "youtube_cookies", content)
    return {"ok": True}


@app.get("/api/version")
def version():
    return {"version": "cookies-db-v2"}


@app.post("/api/logout")
def logout():
    try:
        (BASE / ".groq_key").unlink()
    except FileNotFoundError:
        pass
    s = _load_settings()
    s["username"] = ""
    s["email"] = ""
    s["social"] = {"tiktok": "", "youtube": "", "instagram": ""}
    _save_settings(s)
    return {"ok": True}


@app.post("/api/reset")
def reset():
    import shutil

    for p in (BASE / ".groq_key", SETTINGS_FILE, AUTH_FILE, HISTORY_FILE):
        try:
            p.unlink()
        except FileNotFoundError:
            pass
    db.init_db()
    with db.connect() as conn:
        for t in ("clips", "projects", "settings", "verification_codes", "users"):
            conn.execute(f"DELETE FROM {t}")
    shutil.rmtree(WORK, ignore_errors=True)
    return {"ok": True}


@app.get("/api/auth/status")
def auth_status():
    a = _load_auth()
    return {"has_user": bool(a.get("username")), "username": a.get("username", "")}


@app.post("/api/auth/request-code")
async def auth_request_code(request: Request):
    data = await request.json()
    email = (data.get("email") or "").strip()
    if "@" not in email or "." not in email:
        return JSONResponse({"error": "Enter a valid email address."}, status_code=400)
    code = f"{secrets.randbelow(1000000):06d}"
    db.save_code(email, code, time.time() + 600)
    print(f"[ClipForge] Verification code for {email}: {code}", flush=True)
    emailed = email_service.send_verification(email, code)
    return {"ok": True, "code": code if not emailed else None, "emailed": emailed}


@app.post("/api/auth/signup")
async def auth_signup(request: Request):
    data = await request.json()
    username = (data.get("username") or "").strip()
    email = (data.get("email") or "").strip()
    password = data.get("password") or ""
    code = (data.get("code") or "").strip()
    if len(username) < 2 or len(password) < 4:
        return JSONResponse({"error": "Username (2+ chars) and password (4+ chars) required."}, status_code=400)
    if _load_auth().get("username"):
        return JSONResponse({"error": "An account already exists. Log in instead."}, status_code=400)
    v = db.get_code(email)
    if not v or v.get("code") != code or time.time() > v.get("expires_at", 0):
        return JSONResponse({"error": "Invalid or expired verification code."}, status_code=400)
    salt = secrets.token_hex(16)
    _save_auth({"username": username, "email": email, "salt": salt, "hash": _hash_password(password, salt)})
    db.delete_code(email)
    return {"ok": True, "username": username}


@app.post("/api/auth/login")
async def auth_login(request: Request):
    data = await request.json()
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    a = _load_auth()
    if not a.get("username"):
        return JSONResponse({"error": "No account yet. Create one first."}, status_code=400)
    if a.get("username") != username:
        return JSONResponse({"error": "Wrong username or password."}, status_code=401)
    if _hash_password(password, a.get("salt", "")) != a.get("hash"):
        return JSONResponse({"error": "Wrong username or password."}, status_code=401)
    return {"ok": True, "username": username}


@app.post("/api/auth/logout")
def auth_logout():
    return {"ok": True}
