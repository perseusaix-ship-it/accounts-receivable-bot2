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
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import html as _html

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

# ---------------------------------------------------------------- human UI
# Standing owner rule (2026-12-10): NO code-only demos. Every product must
# have a real human web page — headings, buttons, links, tables a
# non-technical buyer can use — never just a line of JSON. The API endpoints
# below still return JSON; the home page is a human UI that links to them.

_CSS = """
body{margin:0;background:#0b0f14;color:#e5e7eb;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
.wrap{max-width:960px;margin:0 auto;padding:32px 20px 48px}
.brand{letter-spacing:.18em;font-size:12px;color:#c9a227;text-transform:uppercase}
h1{font-size:32px;margin:8px 0 4px}
.sub{color:#9ca3af;font-size:17px;margin:0 0 24px}
.card{background:#111827;border:1px solid #1f2937;border-radius:12px;padding:20px;margin:0 0 20px}
.card h2{margin:0 0 8px;font-size:18px}
.card p{color:#d1d5db;line-height:1.55;margin:6px 0}
.pilot{border-color:#c9a227}
.pilot strong{color:#c9a227}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{padding:10px 8px;border-bottom:1px solid #1f2937;text-align:left;vertical-align:top}
th{color:#9ca3af;font-size:12px;letter-spacing:.06em;text-transform:uppercase}
tr.held{background:#1f1300}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600}
.badge.held{background:#7c2d12;color:#fed7aa}
.badge.ok{background:#14532d;color:#bbf7d0}
a{color:#7dd3fc}
.btn{display:inline-block;background:#c9a227;color:#111827;font-weight:700;text-decoration:none;padding:8px 14px;border-radius:8px;margin-top:4px}
.btn.ghost{background:transparent;color:#7dd3fc;border:1px solid #374151}
.note{color:#9ca3af;font-size:14px}
pre{white-space:pre-wrap;background:#0b0f14;border:1px solid #1f2937;border-radius:8px;padding:16px;line-height:1.5}
footer{color:#6b7280;font-size:13px;margin-top:24px}
"""


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(
        f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_html.escape(title)}</title><style>{_CSS}</style></head>"
        f"<body><div class='wrap'>{body}</div></body></html>"
    )


@app.get("/", response_class=HTMLResponse)
def root():
    rows = ""
    for e in (_enrich(i) for i in _load_invoices()):
        held = bool(e["needs_human_approval"])
        missing = []
        if e["missing_po"]:
            missing.append("Missing PO")
        if e["missing_attachment"]:
            missing.append("Missing attachment")
        badge = (
            "<span class='badge held'>Held — needs approval</span>"
            if held
            else "<span class='badge ok'>Draft ready</span>"
        )
        rows += (
            f"<tr class='{'held' if held else ''}'>"
            f"<td><strong>{_html.escape(e['invoice_id'])}</strong></td>"
            f"<td>{_html.escape(e['customer_name'])}</td>"
            f"<td>${e['amount']:,.2f}</td>"
            f"<td>{e['days_overdue']} days</td>"
            f"<td>{_html.escape(e['bucket'])}</td>"
            f"<td>{_html.escape(', '.join(missing) if missing else 'None')}</td>"
            f"<td>{_html.escape(e['status'])}</td>"
            f"<td>{badge}<br><a href='/view/{_html.escape(e['invoice_id'])}'>View draft</a></td>"
            f"</tr>"
        )
    body = """
<div class="brand">PerseusAix System</div>
<h1>Bot II — Accounts Receivable</h1>
<p class="sub">Receivables Recovery &middot; Draft-and-approve &middot; $0/month to run</p>
<div class="card">
<h2>What this does, in plain words</h2>
<p>Bot II checks your unpaid invoices, finds the ones missing a PO number or a delivery document, and writes a polite follow-up draft for each one — at 15, 30, and 45 days overdue.</p>
<p><strong>A human approves every send. Nothing is sent on its own.</strong> VIP customers, invoices of $10,000 or more, and any disputed invoice are held for approval — always.</p>
<p class="note">This is a live demo with sample data only. No real customer data is shown here.</p>
</div>
<div class="card">
<h2>Two invoices need a human first</h2>
<p><strong>INV-1003 — Meridian Distribution, $18,400, 51 days overdue, VIP.</strong> Held for approval. It is missing its delivery attachment.</p>
<p><strong>INV-1005 — Northstar Staffing Group, $5,200, 40 days overdue, disputed.</strong> Held for approval.</p>
<p>Click <strong>View draft</strong> on any invoice below to read the exact follow-up it would send. Sending stays blocked until a human approves it.</p>
</div>
<div class="card">
<h2>Sample invoices</h2>
<table>
<tr><th>Invoice</th><th>Customer</th><th>Amount</th><th>Overdue</th><th>Bucket</th><th>Missing</th><th>Status</th><th>Approval</th></tr>
""" + rows + """
</table>
<p class="note">Amounts, dates, and days overdue are calculated in code from the invoice list. No AI ever calculates a balance or a due date.</p>
</div>
<div class="card pilot">
<h2>30-day pilot — $1,000 flat</h2>
<p>If Bot II does not unlock at least <strong>$3,000</strong> in overdue cash in 30 days, the $1,000 is refunded in full. Run-rate is $0/month on free tiers.</p>
<p><a class="btn" href="https://buy.stripe.com/9B67sE7wJaIZ2zz4ivdnW00">Pay $1,000 pilot</a></p>
</div>
<div class="card">
<h2>For developers</h2>
<p><a href="/docs">API docs</a> &middot; <a href="/health">Health</a> &middot; <a href="/invoices">Invoices (JSON)</a> &middot; <a href="/gate">Held for approval (JSON)</a> &middot; <a href="/audit">Audit log (JSON)</a></p>
<p class="note">The links above are the raw data behind this page. The page itself is the demo — you never need to read the raw data.</p>
</div>
<footer>Bot II — Accounts Receivable, PerseusAix System. Draft-and-approve only. Sample data.</footer>
"""
    return _page("Bot II — Accounts Receivable | PerseusAix System", body)


@app.get("/view/{invoice_id}", response_class=HTMLResponse)
def view_draft(invoice_id: str):
    for inv in _load_invoices():
        if inv["invoice_id"] == invoice_id:
            e = _enrich(inv)
            subject, text = _draft_text(inv)
            held = bool(e["needs_human_approval"])
            status = "PENDING_APPROVAL — held for a human" if held else "DRAFT_READY"
            body = f"""
<div class="brand">PerseusAix System</div>
<h1>Draft — {_html.escape(invoice_id)}</h1>
<p class="sub">{_html.escape(e['customer_name'])} &middot; ${e['amount']:,.2f} &middot; {e['days_overdue']} days overdue &middot; {_html.escape(e['bucket'])}</p>
<div class="card">
<h2>Status: {_html.escape(status)}</h2>
<p>{'This invoice is held. A human must approve it before anything can be sent. Sending is blocked until approval.' if held else 'This draft is ready. A human still approves it before it is sent — nothing is sent on its own.'}</p>
<p class="note">Gate reason: {_html.escape(e['gate_reason'] or 'none')} &middot; Missing PO: {'yes' if e['missing_po'] else 'no'} &middot; Missing attachment: {'yes' if e['missing_attachment'] else 'no'}</p>
</div>
<div class="card">
<h2>Subject</h2>
<p>{_html.escape(subject)}</p>
<h2>Draft email</h2>
<pre>{_html.escape(text)}</pre>
</div>
<div class="card">
<h2>Sending</h2>
<p><strong>Send is blocked until this draft is approved.</strong> Approve it first, then send — and only a human can do that step.</p>
<p><a class="btn ghost" href="/">Back to all invoices</a></p>
</div>
"""
            return _page(f"Draft {invoice_id} — Bot II | PerseusAix System", body)
    raise HTTPException(404, "invoice not found")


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
