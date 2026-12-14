"""Auto title / description / hashtags for a clip (uses an LLM)."""
from __future__ import annotations

import json


def generate_title(
    text: str,
    api_key: str,
    base_url: str = "https://api.groq.com/openai/v1",
    model: str = "qwen/qwen3.8-27b",
) -> dict:
    import time as _time

    import requests

    prompt = (
        "You write social-video metadata. Given a short-video transcript, reply with "
        "exactly one JSON object with keys: title (a catchy short title), description "
        "(one sentence), hashtags (a string of 3-5 hashtags). No other text.\n\n"
        f"Transcript: {text[:1500]}"
    )

    last_err: Exception | None = None
    for attempt in range(3):
        try:
            r = requests.post(
                base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.7,
                    "max_tokens": 220,
                },
                timeout=60,
            )
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"].strip()
            break
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            last_err = exc
            if attempt < 2:
                _time.sleep(1.5 * (attempt + 1))
    else:
        raise RuntimeError(f"Could not reach Groq after 3 tries: {last_err}") from last_err

    # Extract the JSON object even if the model added surrounding text.
    start = content.find("{")
    end = content.rfind("}")
    if start != -1 and end != -1 and end > start:
        content = content[start:end + 1]
    try:
        return json.loads(content)
    except Exception:
        return {"title": "", "description": content, "hashtags": ""}
