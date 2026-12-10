"""
Optional Gemini free-tier polish — env key only, never in a file.

- Reads GEMINI_API_KEY from the environment only.
- Uses gemini-3.1-flash-lite only: free tier reported 500 requests/day,
  15 RPM, 250k TPM (Oct-Nov 2026 reports; check your own AI Studio
  Rate Limits page — limits vary by project, not guaranteed).
- Polishes wording ONLY. Never math, amounts, dates, or aging.
  The draft text, amounts, and due dates are computed in code first
  and passed in as finished facts. Gemini may rephrase, not recalculate.
- Soft-fails: no key / no httpx / quota hit -> returns None, caller
  falls back to the deterministic template. Nothing breaks.
- Local daily cap: 400 calls, below the 500/day free limit.
- Never logs or returns the key.
"""
from __future__ import annotations

import json
import os
import urllib.request
import urllib.error
from datetime import date

MODEL = "gemini-3.1-flash-lite"
MAX_CALLS_PER_DAY = 400
_STATE_FILE = os.path.join(os.path.dirname(__file__), "..", "data", ".gemini_usage.json")


def is_enabled() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


def _usage_today() -> int:
    try:
        with open(_STATE_FILE) as f:
            data = json.load(f)
        if data.get("date") == date.today().isoformat():
            return int(data.get("calls", 0))
    except Exception:
        pass
    return 0


def _record_call() -> None:
    try:
        os.makedirs(os.path.dirname(_STATE_FILE), exist_ok=True)
        with open(_STATE_FILE, "w") as f:
            json.dump({"date": date.today().isoformat(), "calls": _usage_today() + 1}, f)
    except Exception:
        pass


def polish_draft(draft_text: str, *, invoice_id: str) -> str | None:
    """Polish wording only. Returns polished text, or None to use the template."""
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return None
    if _usage_today() >= MAX_CALLS_PER_DAY:
        return None

    prompt = (
        "Polish the wording of this B2B accounts-receivable follow-up email. "
        "Keep it polite, short, and professional. "
        "Do NOT change any amount, date, invoice number, company name, or due date. "
        "Do NOT add any new facts, promises, or numbers. "
        "Return only the polished email text, nothing else.\n\n"
        f"Invoice: {invoice_id}\n\n{draft_text}"
    )
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 400},
    }).encode()

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
        f"?key={api_key}"
    )
    # NOTE: key is in the query string for the Google API call only, as
    # Google's REST API requires. It is never logged, stored, or returned.
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read())
        _record_call()
        return payload["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception:
        # Any failure (no network, 429 quota, bad key) -> template fallback.
        return None
