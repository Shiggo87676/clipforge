"""Moment selection: group transcript segments into candidate clips and score them.

The scorer is deliberately heuristic so the MVP runs with zero external API
configuration. If ``CLIPFORGE_LLM_API_KEY`` is set, each candidate is also passed
to an OpenAI-compatible chat endpoint and that score (0-99) replaces the heuristic.
"""
from __future__ import annotations

import os

HOOK_WORDS = {
    "how to", "secret", "best", "worst", "mistake", "top", "why", "you need",
    "never", "always", "insane", "crazy", "huge", "free", "the truth",
    "nobody", "everyone", "changed", "game changer", "game-changer", "stop",
    "don't", "hack", "tip", "trick", "watch this", "listen", "imagine",
    "what if", "reveal", "proven", "results", "finally", "easy", "simple",
    "fast", "warning", "this is why", "the real reason", "nothing beats",
}

FILLER_WORDS = {
    "um", "uh", "er", "ah", "erm", "hmm", "uhh", "umm", "em", "eh",
}


def build_candidates(segments: list[dict], target_sec: float = 45.0, max_gap: float = 1.5) -> list[dict]:
    """Greedily merge consecutive segments into non-overlapping ~45s candidates."""
    candidates: list[dict] = []
    current: list[dict] = []

    for seg in segments:
        if not current:
            current = [seg]
            continue
        dur = seg["end"] - current[0]["start"]
        gap = seg["start"] - current[-1]["end"]
        if dur <= target_sec * 1.35 or gap <= max_gap:
            current.append(seg)
        else:
            candidates.append(_candidate_from(current))
            current = [seg]
    if current:
        candidates.append(_candidate_from(current))
    return [c for c in candidates if c["duration"] >= 10.0]


def _candidate_from(segs: list[dict]) -> dict:
    start = segs[0]["start"]
    end = segs[-1]["end"]
    words = [w for s in segs for w in s["words"]]

    # Build text with speaker prefixes on speaker changes.
    parts: list[str] = []
    last: str | None = None
    for s in segs:
        spk = s.get("speaker")
        if spk and spk != last:
            parts.append(f"{spk}: {s['text']}")
            last = spk
        else:
            parts.append(s["text"])
    text = " ".join(parts)

    return {
        "start": round(start, 3),
        "end": round(end, 3),
        "duration": round(end - start, 3),
        "text": text.strip(),
        "words": words,
    }


def heuristic_score(candidate: dict) -> int:
    text = candidate["text"].lower()
    dur = max(candidate["duration"], 1.0)
    word_count = len(candidate["words"]) or len(text.split())
    hooks = sum(1 for k in HOOK_WORDS if k in text)
    density = word_count / dur  # words per second; silence-heavy windows score low

    s = 0.0
    s += min(word_count, 60) / 60 * 40     # enough substance
    s += min(hooks, 6) / 6 * 25            # hooky phrasing
    s += min(density, 3.0) / 3.0 * 20      # speech density vs dead air
    return int(round(min(99.0, s)))


def llm_score(text: str) -> int | None:
    """Optional LLM scoring via an OpenAI-compatible chat-completions endpoint."""
    api_key = os.environ.get("CLIPFORGE_LLM_API_KEY")
    base_url = os.environ.get("CLIPFORGE_LLM_BASE", "https://api.openai.com/v1")
    model = os.environ.get("CLIPFORGE_LLM_MODEL", "gpt-4o-mini")
    if not api_key:
        return None
    try:
        import requests

        prompt = (
            "You score short-video clip potential. Rate 0-99 based on hook strength, "
            "clarity, and standalone shareability. Reply with only an integer.\n\n"
            f"Transcript: {text[:1200]}"
        )
        r = requests.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "max_tokens": 8,
            },
            timeout=30,
        )
        r.raise_for_status()
        raw = r.json()["choices"][0]["message"]["content"].strip()
        digits = "".join(ch for ch in raw if ch.isdigit())
        if not digits:
            return None
        return max(0, min(99, int(digits)))
    except Exception:
        return None


def score_candidates(candidates: list[dict]) -> list[dict]:
    """Score candidates and return them sorted best-first (score desc)."""
    scored = []
    for c in candidates:
        score = llm_score(c["text"]) if os.environ.get("CLIPFORGE_LLM_API_KEY") else None
        if score is None:
            score = heuristic_score(c)
        c["score"] = score
        scored.append(c)
    scored.sort(key=lambda c: c["score"], reverse=True)
    return scored
