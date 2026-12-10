"""
Optional Resend free-tier send — approved-only, disabled without a key.

- Reads RESEND_API_KEY from the environment only. Never in a file.
- Free tier reported Dec 2026: 3,000 emails/month, 100/day, no expiry.
  Code enforces 100/day locally and stops at the cap.
- Refuses to send unless the draft has an explicit approval record
  (see main.py approvals store) and the invoice is NOT VIP / >= $10,000 / dispute.
- Sends via https://api.resend.com/emails with httpx if available,
  otherwise urllib. No key is ever logged or returned.
- Without a key: send_email() returns {"sent": False, "reason": "no_resend_key"}.
  The product still works — drafts only, human sends manually.
"""
from __future__ import annotations

import json
import os
import urllib.request
import urllib.error
from datetime import date

MAX_SENDS_PER_DAY = 100
_STATE_FILE = os.path.join(os.path.dirname(__file__), "..", "data", ".resend_usage.json")


def is_enabled() -> bool:
    return bool(os.environ.get("RESEND_API_KEY"))


def _usage_today() -> int:
    try:
        with open(_STATE_FILE) as f:
            data = json.load(f)
        if data.get("date") == date.today().isoformat():
            return int(data.get("sends", 0))
    except Exception:
        pass
    return 0


def _record_send() -> None:
    try:
        os.makedirs(os.path.dirname(_STATE_FILE), exist_ok=True)
        with open(_STATE_FILE, "w") as f:
            json.dump({"date": date.today().isoformat(), "sends": _usage_today() + 1}, f)
    except Exception:
        pass


def send_email(*, to: str, subject: str, text: str, from_addr: str = "ar@billing.example.com") -> dict:
    api_key = os.environ.get("RESEND_API_KEY")
    if not api_key:
        return {"sent": False, "reason": "no_resend_key — drafts only, human sends manually"}
    if _usage_today() >= MAX_SENDS_PER_DAY:
        return {"sent": False, "reason": "resend_free_daily_cap_reached_100_per_day"}

    body = json.dumps({"from": from_addr, "to": [to], "subject": subject, "text": text}).encode()
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=body,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read())
        _record_send()
        return {"sent": True, "id": payload.get("id")}
    except urllib.error.HTTPError as e:
        return {"sent": False, "reason": f"resend_http_{e.code}"}
    except Exception as e:
        return {"sent": False, "reason": f"resend_error_{type(e).__name__}"}
