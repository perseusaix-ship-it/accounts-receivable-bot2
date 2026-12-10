"""
Bot 2 — Accounts Receivable & Document-Chasing Agent (free scaffold).

$0/month local run. No paid calls by default.
Optional free-tier keys only, read from the environment:
  GEMINI_API_KEY  — Gemini 3.1 Flash-Lite free tier, polish wording only
  RESEND_API_KEY  — Resend free tier, approved-only sending only
No key in any file. No key is ever logged or returned.

Safety rules (non-negotiable):
- All amounts, dates, and aging are computed in code from the CSV.
  No LLM ever calculates a balance, late fee, or days overdue.
- VIP customers, balances >= $10,000, and disputes NEVER auto-send.
  They go to PENDING_APPROVAL and need a human approve call.
- Nothing in this file sends email on its own. Sending happens only
  in email_client.send_email(), only after an explicit approval,
  and only if RESEND_API_KEY is set.
- No live QBO/Xero/NetSuite, no Gmail OAuth (CASA audit trap).
  Invoices come from a CSV export.
"""
from __future__ import annotations

import csv
import json
import os
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel

from . import email_client, gemini_client

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
AUDIT_FILE = DATA / "audit.jsonl"
STATE_FILE = DATA / "state.json"

VIP_CAP = 10_000.00  # balances at/over this need human approval

app = FastAPI(
    title="Bot 2 — Accounts Receivable (free scaffold)",
    description="Draft-and-approve AR clerk. $0/month local. No auto-send without human approval.",
    version="0.1.0",
)

# ---------------------------------------------------------------- state

def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return {"approvals": {}, "promises": {}, "sent": []}


def _save_state(state: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2))


def _audit(action: str, invoice_id: str, detail: str = "") -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    rec = {
        "ts": datetime.utcnow().isoformat() + "Z",
        "action": action,
        "invoice_id": invoice_id,
        "detail": detail,
    }
    with open(AUDIT_FILE, "a") as f:
        f.write(json.dumps(rec) + "\n")


def _load_invoices() -> list[dict]:
    path = DATA / "sample_invoices.csv"
    if not path.exists():
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _load_customers() -> dict[str, dict]:
    path = DATA / "sample_customers.csv"
    out: dict[str, dict] = {}
    if not path.exists():
        return out
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            out[row["customer_id"]] = row
    return out


def _parse_date(s: str) -> date | None:
    try:
        return date.fromisoformat(s.strip())
    except Exception:
        return None


def _days_overdue(inv: dict, today: date | None = None) -> int:
    today = today or date.today()
    due = _parse_date(inv.get("due_date", ""))
    if not due:
        return 0
    return max(0, (today - due).days)


def _bucket(days: int) -> str:
    if days == 0:
        return "current"
    if days < 15:
        return "1-14_days"
    if days < 30:
        return "15-29_days"
    if days < 45:
        return "30-44_days"
    return "45+_days"


def _enrich(inv: dict) -> dict:
    customers = _load_customers()
    cust = customers.get(inv.get("customer_id", ""), {})
    days = _days_overdue(inv)
    amount = float(inv.get("amount", 0) or 0)
    vip = cust.get("vip", "").lower() == "true"
    dispute = inv.get("status", "").lower() == "disputed"
    missing_po = not (inv.get("po_number") or "").strip()
    missing_doc = not (inv.get("attachment") or "").strip()
    gated = vip or amount >= VIP_CAP or dispute
    return {
        **inv,
        "amount": amount,
        "customer_name": cust.get("customer_name", inv.get("customer_id", "")),
        "vip": vip,
        "dispute": dispute,
        "days_overdue": days,
        "bucket": _bucket(days),
        "missing_po": missing_po,
        "missing_attachment": missing_doc,
        "needs_human_approval": gated,
        "gate_reason": (
            "vip" if vip else ("amount>=10000" if amount >= VIP_CAP else ("dispute" if dispute else ""))
        ),
    }


def _draft_text(inv: dict) -> tuple[str, str]:
    """Deterministic template draft. Amounts/dates come from the invoice, in code."""
    e = _enrich(inv)
    days = e["days_overdue"]
    stage = "15-day" if days < 30 else ("30-day" if days < 45 else "45-day")
    subject = f"Invoice {e['invoice_id']} — {e['amount']:.2f} — {days} days overdue"
    lines = [
        f"Hello {e['customer_name']} team,",
        "",
        f"This is a friendly follow-up on invoice {e['invoice_id']} for ${e['amount']:.2f}, "
        f"due {e['due_date']}, now {days} days overdue ({stage} follow-up).",
    ]
    if e["missing_po"]:
        lines.append("Our records show no PO number on this invoice — please let us know if one is needed.")
    if e["missing_attachment"]:
        lines.append("We also note no delivery / POD document is attached — happy to resend it on request.")
    lines += [
        "",
        "Could you confirm a payment date, or let us know if anything is missing?",
        "",
        "Thank you,",
        "Accounts Receivable",
    ]
    return subject, "\n".join(lines)


# ---------------------------------------------------------------- models

class PromiseIn(BaseModel):
    promise_date: str
    note: str = ""


class SendIn(BaseModel):
    to_email: str
    from_email: str = "ar@billing.example.com"


# ---------------------------------------------------------------- routes

@app.get("/")
def root():
    return {
        "bot": "accounts-receivable",
        "name": "Bot 2 — Accounts Receivable, draft-and-approve",
        "cost": "$0/month, free tiers only",
        "docs": "/docs",
        "health": "/health",
        "invoices": "/invoices",
        "gate": "/gate",
        "audit": "/audit",
    }


@app.get("/health")
def health():
    return {"status": "ok", "bot": "accounts-receivable", "cost": "$0/month free tiers"}


@app.get("/status")
def status():
    """Which free-tier integrations are on. Never returns a key."""
    return {
        "gemini_enabled": gemini_client.is_enabled(),
        "gemini_model": gemini_client.MODEL if gemini_client.is_enabled() else None,
        "gemini_free_limit_per_day": 500,
        "email_enabled": email_client.is_enabled(),
        "email_provider": "resend_free" if email_client.is_enabled() else None,
        "email_free_limit_per_day": 100,
        "auto_send": False,
        "approval_gate_usd": VIP_CAP,
    }


@app.get("/invoices")
def list_invoices():
    return [_enrich(i) for i in _load_invoices()]


@app.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: str):
    for inv in _load_invoices():
        if inv["invoice_id"] == invoice_id:
            return _enrich(inv)
    raise HTTPException(404, "invoice not found")


@app.get("/invoices/{invoice_id}/draft")
def get_draft(invoice_id: str):
    for inv in _load_invoices():
        if inv["invoice_id"] == invoice_id:
            e = _enrich(inv)
            subject, text = _draft_text(inv)
            return {
                "invoice_id": invoice_id,
                "subject": subject,
                "draft": text,
                "days_overdue": e["days_overdue"],
                "bucket": e["bucket"],
                "missing_po": e["missing_po"],
                "missing_attachment": e["missing_attachment"],
                "needs_human_approval": e["needs_human_approval"],
                "gate_reason": e["gate_reason"],
                "status": "PENDING_APPROVAL" if e["needs_human_approval"] else "DRAFT_READY",
                "ai_polished": False,
            }
    raise HTTPException(404, "invoice not found")


@app.post("/invoices/{invoice_id}/polish")
def polish_invoice(invoice_id: str):
    """Optional Gemini free-tier wording polish. Template is the fallback."""
    for inv in _load_invoices():
        if inv["invoice_id"] == invoice_id:
            subject, text = _draft_text(inv)
            polished = gemini_client.polish_draft(text, invoice_id=invoice_id)
            if polished is None:
                return {
                    "invoice_id": invoice_id,
                    "subject": subject,
                    "draft": text,
                    "ai_polished": False,
                    "reason": "gemini_not_enabled_or_unavailable — template draft returned",
                }
            _audit("polish", invoice_id, "gemini-3.1-flash-lite wording polish")
            return {"invoice_id": invoice_id, "subject": subject, "draft": polished, "ai_polished": True}
    raise HTTPException(404, "invoice not found")


@app.post("/invoices/{invoice_id}/approve")
def approve_invoice(invoice_id: str):
    """Human approval. Logs only — sends nothing."""
    if not any(i["invoice_id"] == invoice_id for i in _load_invoices()):
        raise HTTPException(404, "invoice not found")
    state = _load_state()
    state["approvals"][invoice_id] = {"approved_at": datetime.utcnow().isoformat() + "Z", "by": "human"}
    _save_state(state)
    _audit("approve", invoice_id, "human approved draft; nothing sent")
    return {"invoice_id": invoice_id, "status": "APPROVED", "sent": False}


@app.post("/invoices/{invoice_id}/send")
def send_invoice(invoice_id: str, body: SendIn):
    """Approved-only send via Resend free tier. Disabled without a key."""
    inv = next((i for i in _load_invoices() if i["invoice_id"] == invoice_id), None)
    if not inv:
        raise HTTPException(404, "invoice not found")
    e = _enrich(inv)
    state = _load_state()
    if invoice_id not in state.get("approvals", {}):
        raise HTTPException(400, "draft must be approved first — call POST /approve")
    if e["needs_human_approval"]:
        # Even with approval, VIP / >=$10k / dispute sends are recorded
        # as human-approved, but the caller must have approved explicitly.
        # The approval record above is that explicit approval.
        pass
    subject, text = _draft_text(inv)
    result = email_client.send_email(to=body.to_email, subject=subject, text=text, from_addr=body.from_email)
    if result.get("sent"):
        state["sent"].append({"invoice_id": invoice_id, "to": body.to_email, "at": datetime.utcnow().isoformat() + "Z"})
        _save_state(state)
        _audit("send", invoice_id, f"sent via resend free to {body.to_email}")
    return {"invoice_id": invoice_id, **result}


@app.post("/invoices/{invoice_id}/promise-to-pay")
def promise_to_pay(invoice_id: str, body: PromiseIn):
    if not any(i["invoice_id"] == invoice_id for i in _load_invoices()):
        raise HTTPException(404, "invoice not found")
    if not _parse_date(body.promise_date):
        raise HTTPException(400, "promise_date must be YYYY-MM-DD")
    state = _load_state()
    state["promises"][invoice_id] = {"promise_date": body.promise_date, "note": body.note}
    _save_state(state)
    _audit("promise-to-pay", invoice_id, f"{body.promise_date} {body.note}")
    return {"invoice_id": invoice_id, "promise_date": body.promise_date, "logged": True}


@app.get("/gate")
def gate():
    """Everything currently held for human approval."""
    return [e for e in (_enrich(i) for i in _load_invoices()) if e["needs_human_approval"]]


@app.get("/audit")
def audit():
    if not AUDIT_FILE.exists():
        return []
    return [json.loads(line) for line in AUDIT_FILE.read_text().splitlines() if line.strip()]


@app.post("/invoices/upload")
async def upload_invoices(file: UploadFile = File(...)):
    """Upload a replacement CSV (same columns as sample_invoices.csv). Local only."""
    content = await file.read()
    try:
        text = content.decode("utf-8")
        rows = list(csv.DictReader(text.splitlines()))
        if not rows or "invoice_id" not in rows[0]:
            raise HTTPException(400, "CSV must have an invoice_id column")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"bad CSV: {exc}")
    (DATA / "sample_invoices.csv").write_text(text)
    _audit("upload", "csv", f"{len(rows)} invoices imported")
    return {"imported": len(rows)}
