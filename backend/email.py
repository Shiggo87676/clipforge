"""Send verification emails via Resend (with a local on-screen fallback)."""
from __future__ import annotations

import os


def resend_enabled() -> bool:
    return bool(os.environ.get("RESEND_API_KEY"))


def send_verification(email: str, code: str) -> bool:
    """Email a verification code. Returns True if actually sent, False if not configured."""
    key = os.environ.get("RESEND_API_KEY")
    if not key:
        return False
    from_email = os.environ.get("RESEND_FROM", "ClipForge <onboarding@resend.dev>")
    try:
        import requests

        r = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "from": from_email,
                "to": [email],
                "subject": "Your ClipForge verification code",
                "html": (
                    f"<p>Your ClipForge verification code is:</p>"
                    f"<h2 style='letter-spacing:4px'>{code}</h2>"
                    f"<p>It expires in 10 minutes.</p>"
                ),
            },
            timeout=30,
        )
        r.raise_for_status()
        return True
    except Exception:
        return False
