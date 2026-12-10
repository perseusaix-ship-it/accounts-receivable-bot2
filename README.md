# Bot II — Accounts Receivable & Document-Chasing Agent

**Standing owner rule (2026-12-10): NO code-only demos.** Every product must have a real human web page — headings, buttons, links, tables/forms a non-technical buyer can use — never just a line of JSON. If an API endpoint exists, the home page must still be a human UI that links to it. This applies to all products moving forward, not just Bot II. The Bot II home page (`GET /`) is a human page (invoice table, View draft buttons, pilot offer); `/invoices`, `/health`, `/gate`, and `/audit` still return JSON for developers.

**Mission:** Find and build AI agents that solve a real, paid problem for a real business, sell for real value, and earn profit over time.
**Persona:** Warren Buffett type elite businesswoman — disciplined, value first, long term, patient, honest about risk. Plain talk, numbers before hype.

## What Bot 2 does

For B2B firms, Bot 2 is an automated AR clerk that does the paperwork chasing humans hate:

1. Checks every invoice for a missing PO number or missing attachment (POD / BOL / signed delivery ticket).
2. Sends — in the paid version — polite follow-ups at 15, 30, and 45 days overdue.
   In this free scaffold, it **drafts** those follow-ups only. It never sends email on its own.
3. Retrieves requested documents (from a local folder in this scaffold, from Cloud Storage in the paid version).
4. Logs promise-to-pay dates, with a full audit trail.

## Buyer

CFOs, controllers, or owners of $5M–$40M B2B firms using QuickBooks Online, Xero, or NetSuite.
Target first pilots: wholesalers, commercial subcontractors, staffing firms, distributors.

## Price (paid version, as proposed by Gemini)

- $3,000–$5,000 setup + $1,200–$2,000/month, **or**
- $1,000 base + 1.5% of overdue 60+ day cash collected
- 30-day pilot: $1,000 flat, $3,000 guarantee — if it does not collect or unlock at least $3,000 in overdue cash in 30 days, refund the $1,000 in full.

**Hard rule from the owner (2026-12-09): cannot sell unless free to run.**
Free-to-run is required, not preferred. This scaffold is built to that rule: **$0/month to run locally.**

## What is built here

A minimal, local, $0 scaffold in `app/`:

- `app/main.py` — FastAPI app, no hard-coded credentials, no paid calls
- `app/gemini_client.py` — optional Gemini free-tier polish only, env-key only, soft-fails to templates when no key is set
- CSV invoice import (`data/sample_invoices.csv`) — no live QBO / Xero / NetSuite API
- Missing-PO check, in code, not by an LLM
- Aging buckets computed in code from invoice date + due date: current, 15, 30, 45+ days overdue
- Follow-up draft generator for 15 / 30 / 45 days — drafts only, never auto-sent
- Human approval gate: **VIP customers, balances ≥ $10,000, and any dispute never auto-send.** They go to `PENDING_APPROVAL` and need a human click.
- Promise-to-pay log and a JSON audit log (`data/audit.jsonl`)
- Zero LLM math: balances, late fees, and days overdue come from the CSV / accounting data only. Gemini, if enabled, may only polish wording — never numbers, dates, or amounts.

See `FREE-PLAN.md` for the full paid-part → free-replacement map and the $0/month math.

## What is NOT built

- No live QBO / Xero / NetSuite connection. Invoices come from a CSV export.
- No auto email sending by default. Optional Resend free tier (3,000/mo, 100/day) is wired as an *opt-in, human-approved only* sender in `app/email_client.py` — it is disabled unless `RESEND_API_KEY` is set in the environment **and** a draft has been approved. Postmark has only 100 free emails/month, so it is not the free default. No Gmail OAuth.
- AI at runtime is optional and free-tier only. If `GEMINI_API_KEY` is set in the environment, `POST /invoices/{id}/polish` may ask Gemini 3.1 Flash-Lite (free tier, 500/day) to polish draft wording only. If no key is set, the app works fully on deterministic templates. No key is ever in a file.
- No hosted database. State is local JSON files in `data/`.
- No multi-tenant auth, no Slack/Teams approval channel. Approval is a local API call.
- No invoice PDF parsing. Attachments are referenced by filename in the CSV; the file itself lives in a local folder.
- No deployment. This runs on `localhost` only. Google Cloud Run / Firestore Always Free is documented in `FREE-PLAN.md` as the $0 hosted option — it needs a billing account / card on file with Google, even at $0 usage, so that is a flagged caveat, not a hidden cost.

## Free-tier API keys — update 2026-12-09 23:38 EST

The owner clarified: **API keys ARE allowed, but only free stuff.** The owner will set up the keys. Keys go via secure storage / environment variables only — never in chat, never in a code file.

See `FREE-KEYS.md` for the exact list. In short, only 1 key is required, 1 is optional:

1. **Required (for AI polish): `GEMINI_API_KEY`** — Google AI Studio, free tier, no card. Model used: `gemini-3.1-flash-lite` (500 requests/day free, per Oct/Nov 2026 reports — check your own AI Studio Rate Limits page, limits vary by project).
2. **Optional (for approved sending only): `RESEND_API_KEY`** — Resend free tier, 3,000 emails/month, 100/day, no expiry reported. No key = drafts only, human sends manually. That is still a complete $0 product.

No other keys are needed for this scaffold. No paid keys, no spending.

## Blockers — parts with no free route

See `FREE-PLAN.md` § "Blockers". In short:

1. **Fully automated email sending at pilot scale has no reliable $0 route.** The free scaffold drafts only; a human sends from the client's own mailbox. That is the honest limit.
2. **Live accounting sync** without polling / paid tiers: free only via manual CSV export. Live webhooks are free in the APIs themselves, but wiring them needs a hosted, always-on endpoint — not $0 in practice for a pilot.
3. **Multi-tenant Gmail OAuth** reading client inboxes triggers a CASA security audit (thousands per year). Do not build it. Use CSV + client-sent email instead.
4. **QBO Custom Fields** need Intuit Silver ($300/mo). Avoided here by using the Memo field / local state.

Until those are resolved, Bot 2 can be sold only as a **draft-and-approve** tool, not as a fully automated sender. Do not promise auto-sending for $0.

## How to test locally for $0

```bash
cd ~/workspace/bots/accounts-receivable
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # leave keys blank for template-only mode
# Optional, free-tier only: export GEMINI_API_KEY="..." in your shell,
# or set it in your secure store — never paste a real key into a file
# or into chat. See FREE-KEYS.md.
uvicorn app.main:app --reload --port 8002
```

Then open http://127.0.0.1:8002/docs

Try:
1. `GET /invoices` — see the 6 sample invoices, aging, and missing-PO flags.
2. `GET /invoices/INV-1003/draft` — 45-day draft, VIP / $10,000+ gate will hold it.
3. `POST /invoices/INV-1001/approve` — human approves a draft (logs only, sends nothing).
4. `POST /invoices/INV-1002/promise-to-pay` with a date — logs the promise.
5. `GET /audit` — see every action logged.

No account, no API key, no internet call is made by the app itself.

## Earlier Gemini stacks — conflicts on record

Two conflicting paid stacks were proposed by Gemini on 2026-12-09, neither independently verified:

- **(A)** Direct QBO/Xero/NetSuite, Postmark Basic, Cloudflare R2, Claude Haiku 5.5 + Sonnet 5.5, Render + Postgres — $33/mo standalone, $15.42/mo at 10 clients.
- **(B)** Google Cloud Run + Firestore + GCS, Gemini 3.1 Flash-Lite + 3.8 Flash, Postmark — $13.63–$17.23/mo per client, max ~$29.

This scaffold picks **neither** as final. It replaces every paid part with a $0 local equivalent. The owner must pick a canonical paid stack later — only if a paid route is ever approved. Until then, free is the stack.

## Files

| File | Purpose |
|---|---|
| `README.md` | This file |
| `FREE-PLAN.md` | Paid → free map, $0 math, limits, blockers |
| `FREE-KEYS.md` | Exact free keys the owner needs to create, where, and how to pass them safely |
| `app/main.py` | FastAPI scaffold, all logic |
| `app/gemini_client.py` | Optional Gemini free-tier polish, env-key only |
| `app/email_client.py` | Optional Resend free-tier send, approved-only, disabled without a key |
| `app/__init__.py` | Package marker |
| `requirements.txt` | fastapi + uvicorn + httpx (httpx only for optional Gemini/Resend calls) |
| `data/sample_invoices.csv` | 6 sample invoices for local testing |
| `data/sample_customers.csv` | Sample customers, VIP flags, caps |
| `run_local.sh` | One-command local run |
| `.env.example` | Empty placeholders — no secrets, ever |

## Safety rules (non-negotiable)

- VIP, balance ≥ $10,000, or dispute → human approval only.
- Gemini / any LLM never calculates balances, late fees, or days overdue.
- No email is ever sent by this code.
- No credentials in code, files, or git history.
