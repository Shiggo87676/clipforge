# Deploy ClipForge to the cloud (multi-user)

This turns ClipForge from a local app into a hosted web app anyone can use.
It uses the **free tiers** of these services, so you can try it without paying.

## What you'll create (3 free accounts)

| Service | What it does | Free? |
|---|---|---|
| **Supabase** | Hosted PostgreSQL database | Yes (free tier) |
| **Cloudflare R2** | Store video/clip files | Yes (free tier) |
| **Resend** | Send real email verification codes | Yes (free tier) |
| **Railway or Render** | Host the Python server | Yes (trial/free credit) |

> You must create these accounts yourself (I can't create accounts for you).
> Each gives you a **secret key / connection string** you paste into `.env`.

---

## Step 1 — Supabase (database)

1. Go to https://supabase.com → **Sign up** (GitHub or email).
2. Click **New project** → name it `clipforge`, set a database password, pick a region.
3. When it's ready, go to **Settings → Database → Connection string** → copy the **URI** (looks like `postgresql://...`).
4. Paste it into `.env` as `DATABASE_URL`.
5. Run the schema once: open **SQL Editor**, paste the contents of `deploy/schema.sql`, and click **Run**.

## Step 2 — Cloudflare R2 (video storage)

1. Go to https://dash.cloudflare.com → **R2** → **Create bucket** named `clipforge`.
2. Go to **R2 → Manage R2 API Tokens** → create a token with read/write to that bucket.
3. Copy the **Access Key ID**, **Secret Access Key**, and the **endpoint URL** (looks like `https://<accountid>.r2.cloudflarestorage.com`).
4. Paste them into `.env` as `R2_*`.

## Step 3 — Resend (email verification)

1. Go to https://resend.com → **Sign up**.
2. Go to **API Keys** → create a key.
3. Paste it into `.env` as `RESEND_API_KEY`.
4. Add your domain (or use Resend's test domain) so it can send the codes.

## Step 4 — Groq (already have this)

Paste your existing Groq key into `.env` as `GROQ_API_KEY` (for fast cloud transcription).

---

## Step 5 — The one code change (SQLite → PostgreSQL)

The local app uses `sqlite3` in `backend/db.py`. For PostgreSQL, `connect()` needs to
use `psycopg` and read `DATABASE_URL`:

```python
import os
import psycopg
from psycopg.rows import dict_row

def connect():
    url = os.environ.get("DATABASE_URL")
    if url:  # cloud: PostgreSQL
        return psycopg.connect(url, row_factory=dict_row)
    # local: SQLite (current behavior)
    import sqlite3
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn
```

(When you're ready, I'll make this change and test it.)

## Step 6 — Deploy the server

**Option A — Railway (easiest):**
1. Go to https://railway.app → sign up with GitHub.
2. **New Project → Deploy from GitHub repo** → select your ClipForge repo.
3. Railway auto-detects the `deploy/Dockerfile` and builds it.
4. Add the env vars from `.env` under **Variables**.
5. Railway gives you a public URL — that's your live ClipForge.

**Option B — Render:**
1. Go to https://render.com → **New → Web Service** → connect GitHub.
2. Set build command `pip install -r deploy/requirements.txt`, start command `gunicorn backend.main:app -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000`.
3. Add the env vars, deploy.

## Step 7 — Optional: your own domain

Point `clipforge.com` (or any domain) at the Railway/Render URL, enable HTTPS, and set `ALLOWED_ORIGINS` to it.

---

## What still needs real code changes (I'll do when you're ready)

1. `db.py` → PostgreSQL driver (Step 5 above).
2. Upload video/clip files to **R2** instead of the local `work/` folder.
3. Send verification codes through **Resend** instead of showing them on screen.
4. Run transcription in a **background worker** (so long videos don't block requests).

These are the "production" pieces that turn the local logic into a real SaaS.

---

## Costs (free tier, then pay-as-you-go)

- Supabase: free (500 MB DB) → paid after that.
- R2: free (10 GB storage) → paid after that.
- Resend: free (100 emails/day) → paid after that.
- Railway: free trial credit → ~$5/month after.
