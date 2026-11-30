# AIGTM: AI go-to-market operating system

A multi-client platform that turns GTM strategy into one connected, live workflow:

**Buying signals → Opportunities → Search confidence → Accounts → Decision makers → Scoring → Outreach → Content → Leads → Sales handover → Performance**

Based on the EvolvWorks AI GTM Setup Workbook method. Every client (workspace) has its own ICP, offer, signal sources, scoring model, channel rules, research instructions, users and data. Nothing client-specific is hard-coded.

## Modules

| # | Module | What it does |
|---|---|---|
| 1 | Client setup | Guided configuration plus an AI setup assistant that turns plain language (and the client's website) into a structured config |
| 2 | Buying signals | Live engine: news search + RSS/regulator feeds → classified signals with source URL, publication and detection dates, evidence quote, relevance and next action. On-demand, daily or weekly |
| 3 | Opportunities | Opportunity briefs (what happened, why it matters, problem, offer, why a buyer, impact, approach, evidence) with a status and rationale, never a number |
| 4 | Search confidence | Evidence scoring (authority, freshness, cross-source confirmation, relevance, completeness, extraction reliability) → Verified / Strongly supported / Partially verified / Unverified / Conflicting. Account bands Low/Medium/High with the next step |
| 5 | Accounts | Accounts discovered from signals or added by hand, lists and research projects, website research with a source link for each fact, ecosystem map |
| 6 | Decision makers | Buying-committee coverage. People come from the company's own leadership pages (each name checked against the page) or are added with a source link. Never invented; unverified people are never shown as verified |
| 7 | Scoring | Seven configurable weighted factors, tiers and SLAs, a full explanation for every score. Hot needs a High confidence band |
| 8 | Outreach | Personalised sequences (6-step email + LinkedIn cadence) citing the real signal. Channel rules per region are enforced. A person approves every message |
| 9 | Content | LinkedIn posts, emails, landing pages, sales briefs, account content, campaign concepts, built from research with sources; no invented proof points |
| 10 | Leads | One lead per contact, stages, activity history, follow-ups, owners, CSV export |
| 11 | Sales handover | Auto-compiled card when a lead is Qualified; sales can accept, reject or request more qualification |
| 12 | Governance & stack | Roles (owner, admin, analyst, sales, viewer), AI provider/model and monthly limits, blocked sources, approval workflow, retention, webhooks, tech stack, data quality, audit log |
| 13 | 30-60-90 planner | AI roadmap from objectives and live pipeline numbers, with editable statuses |

**Facts vs inference:** what a fetched source says is stored as a fact with its link. Anything the AI concludes is stored and shown as inference.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
export ANTHROPIC_API_KEY=...        # optional but recommended; OPENAI_API_KEY also supported
.venv/bin/python -m app.main        # http://127.0.0.1:8100
```

On a fresh install one starter workspace is created and scanned live. The first login is `DEMO_EMAIL` (default `demo@aigtm.local`) with password `DEMO_PASSWORD`, or a generated one written to `demo-credentials.txt` (git-ignored). Change the email and password any time under **Edit profile** in the sidebar.

Without an AI key the platform runs in **rule-based mode**: signals are still fetched live with real links, but classification uses keyword rules and company names are marked as guesses. Add a key for full-quality research, briefs, outreach and handovers.

## Deploy on Google Cloud

The production app runs on Cloud Run (asia-south1, Mumbai) with Cloud SQL Postgres, behind a global HTTPS load balancer and Identity-Aware Proxy.

1. Build and deploy from source: `gcloud run deploy aigtm --source . --region asia-south1` (use the flags for ingress, access and instance settings in the deployment notes).
2. Set secrets and environment variables in Secret Manager / the service settings, never in the repository: `DATABASE_URL`, `ANTHROPIC_API_KEY` (and optionally `OPENAI_API_KEY`), `DEMO_PASSWORD`, `AIGTM_SECURE_COOKIES=1`, `AIGTM_ALLOW_SIGNUP=0`, `AIGTM_BASE_URL`.
3. Open the service URL through IAP and sign in.

## Running a live client walkthrough

1. Before the call, switch to the client's workspace and click **Scan now**.
2. On **Buying signals**, verify the best ones and **☆ Pin** them; the ★ Pinned filter shows them first.
3. During the call, click **Scan now** to show fresh live results arriving.
4. Walk one account end to end: signal → opportunity → confidence → account → decision makers → score → outreach (approve) → lead → qualified → handover.

## Architecture

- `app/main.py`: FastAPI routes, auth and role checks
- `app/db.py`: tenant-scoped storage (SQLite by default; Postgres via `DATABASE_URL`)
- `app/sources.py`: news search, RSS/Atom, company page fetch
- `app/ai.py`: Claude (default `claude-opus-5-5`, with server-side refusal fallback) and OpenAI fallback
- `app/intelligence.py`: signals, confidence, accounts, opportunities, decision makers, scoring
- `app/engagement.py`: outreach, leads, handover, content, planner, setup assistant, metrics, webhooks
- `app/jobs.py`: background jobs and the scan scheduler (in-process; swap for Redis/RQ when running several instances)
- `static/`: the dashboard (plain JS, no build step)

## Known limits

- Production runs on Postgres (Cloud SQL). SQLite is the default for local development.
- Sending email or LinkedIn messages happens in your own tools; the platform tracks approval, sending and replies, and fires webhooks.
- Contact databases (Apollo, ZoomInfo, Sales Navigator) are not connected yet; people come from company websites or manual entry with a source.
