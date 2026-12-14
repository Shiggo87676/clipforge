"""Database layer for ClipForge.

Reads a ``DATABASE_URL`` environment variable to choose the backend:

- unset  -> local SQLite (zero dependencies, used on your computer)
- set    -> hosted PostgreSQL (used when deployed to the cloud)

The SQL is written with ``?`` placeholders (SQLite style) and translated to
``%s`` for PostgreSQL automatically, so the same queries work on both.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "clipforge.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value TEXT,
    PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    job_id TEXT UNIQUE NOT NULL,
    source TEXT,
    n_clips INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    rel TEXT NOT NULL,
    score INTEGER DEFAULT 0,
    text TEXT,
    start REAL DEFAULT 0,
    end REAL DEFAULT 0,
    thumb TEXT
);

CREATE TABLE IF NOT EXISTS verification_codes (
    email TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    expires_at REAL NOT NULL
);
"""


def _is_postgres() -> bool:
    return bool(os.environ.get("DATABASE_URL"))


def _q(sql: str) -> str:
    """Translate SQLite ``?`` placeholders to PostgreSQL ``%s`` when needed."""
    return sql.replace("?", "%s") if _is_postgres() else sql


def connect():
    url = os.environ.get("DATABASE_URL")
    if url:
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(url, row_factory=dict_row)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    if _is_postgres():
        return  # PostgreSQL schema is created via deploy/schema.sql
    with connect() as conn:
        conn.executescript(SCHEMA)


# --- Users / auth ---

def create_user(username: str, email: str, password_hash: str, salt: str, created_at: str) -> None:
    with connect() as conn:
        conn.execute(
            _q("INSERT INTO users (username, email, password_hash, salt, created_at) VALUES (?, ?, ?, ?, ?)"),
            (username, email, password_hash, salt, created_at),
        )


def get_user(username: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(_q("SELECT * FROM users WHERE username = ?"), (username,)).fetchone()
    return dict(row) if row else None


def get_user_by_email(email: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(_q("SELECT * FROM users WHERE email = ?"), (email,)).fetchone()
    return dict(row) if row else None


# --- Settings (key-value per user) ---

def set_setting(user_id: int, key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            _q("INSERT INTO settings (user_id, key, value) VALUES (?, ?, ?) "
               "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value"),
            (user_id, key, value),
        )


def get_settings(user_id: int) -> dict[str, str]:
    with connect() as conn:
        rows = conn.execute(_q("SELECT key, value FROM settings WHERE user_id = ?"), (user_id,)).fetchall()
    return {r["key"]: r["value"] for r in rows}


# --- Projects & clips ---

def add_project(user_id: int, job_id: str, source: str, n_clips: int, created_at: str, clips: list[dict]) -> None:
    with connect() as conn:
        cur = conn.execute(
            _q("INSERT INTO projects (user_id, job_id, source, n_clips, created_at) VALUES (?, ?, ?, ?, ?)"),
            (user_id, job_id, source, n_clips, created_at),
        )
        project_id = cur.lastrowid
        for c in clips:
            conn.execute(
                _q("INSERT INTO clips (project_id, rel, score, text, start, end, thumb) VALUES (?, ?, ?, ?, ?, ?, ?)"),
                (project_id, c["rel"], c["score"], c["text"], c["start"], c["end"], c["thumb"]),
            )


def list_projects(user_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            _q("SELECT * FROM projects WHERE user_id = ? ORDER BY created_at DESC"), (user_id,)
        ).fetchall()
    return [dict(r) for r in rows]


# --- Verification codes ---

def save_code(email: str, code: str, expires_at: float) -> None:
    with connect() as conn:
        conn.execute(
            _q("INSERT INTO verification_codes (email, code, expires_at) VALUES (?, ?, ?) "
               "ON CONFLICT(email) DO UPDATE SET code = excluded.code, expires_at = excluded.expires_at"),
            (email, code, expires_at),
        )


def get_code(email: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(_q("SELECT * FROM verification_codes WHERE email = ?"), (email,)).fetchone()
    return dict(row) if row else None


def delete_code(email: str) -> None:
    with connect() as conn:
        conn.execute(_q("DELETE FROM verification_codes WHERE email = ?"), (email,))


def first_user() -> dict | None:
    with connect() as conn:
        row = conn.execute(_q("SELECT * FROM users ORDER BY id LIMIT 1")).fetchone()
    return dict(row) if row else None


def update_user(user_id: int, username: str, email: str, password_hash: str, salt: str) -> None:
    with connect() as conn:
        conn.execute(
            _q("UPDATE users SET username=?, email=?, password_hash=?, salt=? WHERE id=?"),
            (username, email, password_hash, salt, user_id),
        )


def list_projects_full(user_id: int) -> list[dict]:
    with connect() as conn:
        projs = conn.execute(
            _q("SELECT * FROM projects WHERE user_id=? ORDER BY created_at DESC"), (user_id,)
        ).fetchall()
        out = []
        for p in projs:
            clips = conn.execute(
                _q("SELECT rel, score, text, start, end, thumb FROM clips WHERE project_id=?"),
                (p["id"],),
            ).fetchall()
            out.append({
                "job_id": p["job_id"],
                "created_at": p["created_at"],
                "source": p["source"],
                "n_clips": p["n_clips"],
                "clips": [dict(c) for c in clips],
            })
        return out


def delete_project(user_id: int, job_id: str) -> None:
    with connect() as conn:
        conn.execute(_q("DELETE FROM projects WHERE user_id=? AND job_id=?"), (user_id, job_id))


def delete_oldest_projects(user_id: int, keep: int) -> None:
    with connect() as conn:
        conn.execute(
            _q("DELETE FROM projects WHERE user_id=? AND id NOT IN "
               "(SELECT id FROM projects WHERE user_id=? ORDER BY created_at DESC LIMIT ?)"),
            (user_id, user_id, keep),
        )
