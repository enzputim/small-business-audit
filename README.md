# Small-Business Website Audit Project

A persistent SQLite-backed application for finding small independent businesses,
researching their real websites, developing evidence-grounded fixes through a
five-stage AI quality-control pipeline, drafting personalised outreach for human
approval, tracking replies, and generating business-specific audit PDFs.

## Verified status in this environment

The code and automated tests are complete for the offline/mock workflow, but
external integrations are only as operational as their configured credentials
and available services:

| Area | State | Evidence / limitation |
|------|-------|-----------------------|
| Core workflow (discovery ingest, qualification, research, QC, outreach, conversations, PDF, backup, portfolio, dashboard) | Implemented and mock-tested | `python3 -m pytest tests/ -q` covers the workflow with isolated temp DB/private paths and mock AI/email/HTTP providers |
| Dashboard | Implemented and test-client verified; local server smoke-tested | Loopback no-login, LAN token, CSRF, one-click Send / Send All, request/queue panels, dossiers, Sync Gmail (Inbox + Sent) |
| PDF generation and QA | Working | WeasyPrint + pypdfium2 rendering/QA exercised in tests; default path builds from the immutable audit snapshot with zero live fetch/AI; versioned output under `private/pdfs/` |
| AI providers | Configured but not live-verified here | OpenCode/OpenRouter endpoints exist, but live chat calls could not complete (balance/budget); tests use deterministic `mock` provider. `opencode` also requires `AUDIT_OPENCODE_PASSWORD` or local service config |
| Email (IMAP/SMTP) | Configured but no live send/sync performed | No real email was sent or synced during hardening; provider logic is mock/IMAP/SMTP-stubbed-tested. Gmail Drafts mirror (append/fetch/delete), read-only Sent sync, and one-click send are covered with mock/fake IMAP tests. SMTP acceptance is recorded as `accepted`, never `delivered` |
| Discovery | Live providers implemented; only offline/mock-tested here | Requires operator-configured `AUDIT_DISCOVERY_SOURCES` and/or Bing web search; `AUDIT_DISCOVERY_OFFLINE=true` skips all live requests |
| Browser rendering / screenshots | Optional; unavailable here | Playwright Python module/browsers were not available; research falls back safely and records the limitation |
| Scheduling | Cron installed and active | `crontab -l` has `@reboot ./scripts/start-audit.sh` and daily `0 9 * * *` Europe/London; OpenCode native automation was removed/disabled |

## Setup and dashboard use

```bash
cd /home/enzputim/auditing-business
python3 -m pip install -r requirements.txt
python3 -m src.app init-db
./scripts/start-audit.sh
```

The dashboard binds to **http://127.0.0.1:5000** by default. When both the
configured host and request origin are loopback, local access is signed in
automatically with no token or login page (session cookies are HTTP-only and
POST actions still require a CSRF token). Phone/LAN access is **opt-in and
unencrypted HTTP**: set `AUDIT_DASHBOARD_HOST=0.0.0.0` in `.env` only on a
trusted network. LAN access requires the configured token from
`AUDIT_DASHBOARD_TOKEN` when it is a valid token value, otherwise a generated
token in `private/.dashboard_token`. A malformed configured token is ignored
safely and replaced by the generated token; tokens are never printed by the
startup script. The dashboard shows a warning when bound to a non-loopback
address. Set `AUDIT_DASHBOARD_LOOPBACK_NO_AUTH=false` to require a token even
on loopback. The startup script reads `.env` through the Python app rather
than shell-sourcing it.

The dashboard shows request usage (today/cap, tokens/cost, stage/status
breakdown, last 429, circuit state, sanitized recent attempts), the audit job
queue with deferred/blocked reasons and next retry, and a business dossier page
(`/business/<id>`) with profile/contact source, evidence quotes, fixes and
review/recheck, drafts, actual sent email, PDFs, replies, and impact events.
Only whitelisted sanitized fields are rendered.

From the dashboard:

| Action | Effect |
|--------|--------|
| **Send** on a ready draft | One click / one POST records the human send decision and sends once through the configured provider; reports provider `accepted`, never claims delivery |
| **Send All Ready** | Sends ready drafts up to the daily cap, stopping and reporting when the cap or provider stops it |
| **Skip / Reject** | Rejects the draft without sending |
| **View** | Shows the full draft text and one-click Send/Reject actions |
| **Sync Gmail (Inbox + Sent)** | Syncs Sent first (records actual Gmail-sent content as `accepted` by `gmail_sent_sync`, deduped by Message-ID/custom header), then syncs/classifies inbox replies |
| **Sync Inbox Only** | Syncs and classifies replies without reading Sent |
| **Discover Businesses** | Runs discovery and ingests candidates |
| **Run Daily Cycle Now** | Runs the idempotent daily routine (never sends outreach; mirrors eligible drafts to Gmail Drafts) |

Nothing sends automatically. New drafts are created `ready_to_send` (legacy
`awaiting_approval` / `approved` rows are still treated as ready). One-click
**Send** and **Send All Ready** require an explicit human POST with CSRF; sends
are blocked for do-not-contact businesses, bounced/replied businesses for cold
outreach, duplicate sends, missing recipients, missing/unconfigured providers,
daily limits, or attachments outside `private/`. The legacy **Approve** and
**Send Approved** API actions remain available for compatibility, with approval
still separate from sending.

**Gmail Drafts mirror and Sent sync:** morning preparation syncs Sent first,
syncs inbox/replies, creates work within AI caps, then mirrors reply drafts
first (separate reply safety cap, default 5/day) and at most the remaining cold
allowance (default 3/day) of eligible initial drafts into Gmail Drafts. Skipped
cold backlog stays ready and waits for the next day. Each draft has a persisted
stable `Message-ID` shared by the mirrored draft and SMTP send, so Gmail edits
and Sent items are matched reliably. One-click Send refreshes the latest Gmail
draft content when available, sends once, records `accepted` (never
`delivered`), and removes the Gmail mirror; if deletion fails a cleanup marker
is retried on sync. Sending directly from Gmail is detected on the next Sent
sync, records the actual sent subject/body/recipient with source
`gmail_sent_sync`, and prevents a duplicate dashboard send. A mirror deleted
without sending is marked `missing` for manual decision and is not recreated
endlessly. Replies, DNC, or bounces cancel/remove unsent cold mirrors.

## What this is (and is not)

The old CSV-driven stub workflow and the old copied-PDF generator have been
replaced by `src/`. Discovery no longer invents businesses or uses placeholder
`example.com` sources; AI failures stop safely without fabricated findings;
conversation replies produce approval-queue drafts rather than automatic sends.

**Preserved assets (never overwritten):**
- `originals/audits/` — the 16 original business-specific audit PDFs
- `index.html` and `audit-report.pdf` — the public portfolio report
- `AUDIT_PROCESS.md`, `BUSINESS_FINDER.md`, `FIX_STANDARDS.md` — methodology

Generated audit PDFs, the database, emails, logs, screenshots and backups live
in the gitignored `private/` directory. Portfolio generation writes only a
preview under `private/` and never publishes or overwrites `index.html`.

## Application structure (`src/`)

| Module | Responsibility |
|--------|----------------|
| `app.py` | CLI entry point |
| `config.py` | Configuration (loads `.env`; no secrets stored in code) |
| `net.py` | SSRF-safe HTTP fetch, URL validation, placeholder-host rejection |
| `db.py` | SQLite schema, versioned migrations, transactions, integrity rules |
| `repositories.py` | Data-access layer (single source of truth) |
| `discovery.py` | Configured directory sources + Bing web search; offline mode; dedup |
| `qualification.py` | Small/independent evidence, contact channel, rejection reasons |
| `research.py` | Crawling (robots, depth/limit), evidence capture, optional browser render |
| `ai.py` | Provider abstraction (OpenCode/OpenRouter/mock), schemas, governed requests, budget, prompt-injection scrubbing |
| `ai_governor.py` / `ai_errors.py` | Central request governor (atomic caps, circuit breaker, attempt logging) and deferral errors |
| `jobs.py` | Durable resumable audit jobs and batched QC pipeline runner |
| `quality_control.py` | 5-stage evidence-first QC pipeline |
| `outreach.py` | Recipient resolution, drafting, Gmail mirror, one-click guarded send, Sent sync |
| `email_provider.py` | Read-only IMAP sync + SMTP send; mock/none providers |
| `conversations.py` | Inbox sync, rule-first reply classification, threading, bounces, refusal/DNC, snapshot-PDF reply drafts |
| `pdf.py` | Business-specific audit PDF generation from immutable snapshots (zero fetch/AI) + QA |
| `snapshots.py` | Immutable audit snapshot creation, parsing, verification |
| `impact.py` | Conservative observed-reply/bounce impact events and manual tags |
| `dossier.py` | Per-business dossier assembly and private JSON/Markdown export |
| `automation.py` | Locked, idempotent daily routine (cron is the sole scheduler) |
| `backup.py` | Consistent SQLite backup API snapshots + validated restore |
| `portfolio.py` | Conservative verified metrics + review-only preview |
| `dashboard_web.py` | Flask control panel (localhost default; loopback auto-login, LAN token + CSRF, one-click Send, dossiers) |

## Running tests

```bash
python3 -m pytest tests/ -q
python3 -m compileall -q src
```

The test suite is fully isolated: `tests/conftest.py` redirects private data to
temporary directories, forces mock AI/email providers and offline discovery,
and blocks live `src.net.requests.get` calls. No real email is sent and no
external API key is required. Tests cover network safety, discovery/ingest
dedup, qualification, research, AI schema/retry/budget/prompt-injection safety,
five-stage QC, outreach approval/send safeguards, email threading, conversation
routing, PDF traceability/QA/versioning, dashboard auth/CSRF, automation
locking/recovery/idempotency, backup/restore, portfolio metrics and an E2E
mock workflow. CI runs the same suite plus byte-compilation; flake8 error-gate
and advisory mypy are configured in `.github/workflows/test.yml`.

## Daily automation

Cron is the **single authoritative scheduler**:

- **Boot:** `@reboot` runs `./scripts/start-audit.sh`
- **Daily:** cron runs `python3 -m src.app run-daily` at 09:00
  `Europe/London` (`CRON_TZ=Europe/London`)
- **Manual:** dashboard **Run Daily Cycle Now** or `python3 -m src.app run-daily`
- **Inspect config:** `python3 -m src.app schedule`

OpenCode native automation is not configured; `schedule_via_opencode()` is
disabled to prevent duplicate runs. The daily routine uses an in-process lock
plus a file lock under `private/`, records persistent run state, recovers
interrupted `started` runs, isolates stage failures, and reports offline or
unconfigured stages honestly.

## Configuration (`.env` — gitignored, do not commit)

| Variable | Purpose |
|----------|---------|
| `AUDIT_OPENCODE_PASSWORD` | OpenCode local service password (or local service config) |
| `AUDIT_OPENCODE_BASE_URL` | OpenCode local API endpoint (default `http://127.0.0.1:49374`) |
| `AUDIT_AI_PROVIDER` | `opencode` (default), `openrouter`, or `mock` |
| `AUDIT_AI_PRIMARY_MODEL` / `AUDIT_AI_FIX_MODEL` / `AUDIT_AI_REVIEWER_MODEL` | Model selection |
| `AUDIT_AI_MAX_COST_PER_BUSINESS` / `AUDIT_AI_MAX_DAILY_BUDGET` | Optional per-business and daily dollar cost caps; set `0` to disable cost caps for free models (request caps still apply) |
| `AUDIT_AI_DAILY_REQUEST_LIMIT` / `AUDIT_AI_MAX_REQUESTS_PER_BUSINESS` | Hard daily (default 50) and per-business (default 7) request caps |
| `AUDIT_AI_MAX_OUTPUT_REPAIRS` | Counted output-repair attempts cap (default 1) |
| `AUDIT_AI_MAX_RETRIES` / `AUDIT_AI_TIMEOUT` / `AUDIT_AI_RETRY_BACKOFF` | Retry/timeout controls |
| `AUDIT_AI_REASONING_EFFORT` | Reasoning effort (`low`/`medium`/`high`; default `low`) for OpenRouter reasoning models |
| `AUDIT_OPENROUTER_API_KEY` / `AUDIT_OPENROUTER_BASE_URL` | OpenRouter fallback credentials/endpoint |
| `AUDIT_EMAIL_PROVIDER` | `none` (default), `imap_smtp`, or `mock` |
| `AUDIT_EMAIL_ADDRESS` / `AUDIT_EMAIL_NAME` | Sender identity |
| `AUDIT_EMAIL_PASSWORD` | App password (never logged) |
| `AUDIT_EMAIL_IMAP_HOST` / `AUDIT_EMAIL_IMAP_PORT` | Read-only inbox sync |
| `AUDIT_EMAIL_SMTP_HOST` / `AUDIT_EMAIL_SMTP_PORT` | Outbound SMTP |
| `AUDIT_EMAIL_SEND_ENABLED` | Explicit gate for real SMTP sending |
| `AUDIT_DISCOVERY_SOURCES` | JSON list of directory source objects/URLs; placeholder hosts rejected |
| `AUDIT_DISCOVERY_WEB_SEARCH` | Enable/disable Bing web-search discovery |
| `AUDIT_DISCOVERY_OSM` | Enable/disable OpenStreetMap Nominatim map discovery (opt-in, default off) |
| `AUDIT_DISCOVERY_OSM_ENDPOINT` | Nominatim search endpoint (default `https://nominatim.openstreetmap.org/search`) |
| `AUDIT_DISCOVERY_OFFLINE` | `true` makes no live discovery requests and says so |
| `AUDIT_DISCOVERY_AI_SCORING` | Opt-in single batched AI discovery scoring call (default false = zero AI) |
| `AUDIT_COUNTRIES` / `AUDIT_CITIES` / `AUDIT_INDUSTRIES` | Optional discovery search hints; leave unset/empty for no geographic or industry restriction. Qualification/preflight still decides fit and requires a usable public email |
| `AUDIT_MAX_NEW_PROSPECTS` / `AUDIT_CRAWL_LIMIT` / `AUDIT_CRAWL_DEPTH` | Bounds |
| `AUDIT_REQUEST_TIMEOUT` / `AUDIT_REQUEST_DELAY` / `AUDIT_USER_AGENT` | Fetch controls |
| `AUDIT_RESPECT_ROBOTS` | Respect robots.txt (default true) |
| `AUDIT_ALLOW_PRIVATE_NETWORK` | Disabled by default; SSRF protection blocks private/loopback hosts |
| `AUDIT_DASHBOARD_HOST` / `AUDIT_DASHBOARD_PORT` | Default `127.0.0.1:5000`; LAN requires explicit opt-in |
| `AUDIT_DASHBOARD_TOKEN` | Access token; otherwise generated under `private/.dashboard_token` |
| `AUDIT_DASHBOARD_LOOPBACK_NO_AUTH` | Auto-sign-in on loopback (default true); POST actions still require CSRF |
| `AUDIT_MAX_OUTREACH_PER_DAY` | Overall daily provider-accepted send limit (default 5) |
| `AUDIT_MAX_COLD_OUTREACH_PER_DAY` | Daily cold-draft mirror and send cap (default 3) |
| `AUDIT_MAX_REPLIES_PER_DAY` | Separate reply safety cap (default 5) |
| `AUDIT_PDF_REVALIDATE` | Explicitly revalidate live evidence before PDF generation (default false) |
| `AUDIT_PDF_FROM_SNAPSHOT` | Default PDF path uses the latest immutable snapshot (default true) |
| `AUDIT_PORTFOLIO_PUBLISH` | Must remain false; preview never publishes |
| `AUDIT_AUTOMATION_CRON` / `AUDIT_AUTOMATION_TZ` | Schedule metadata (cron is authoritative) |

No credentials are committed. `.env`, `private/`, `data/`, `emails/`, `logs/`,
`pdfs/` and ignored legacy files are not tracked.

## AI quality-control

Every recommendation passes five stages:

1. **Researcher** — candidate issues grounded in inspected pages
2. **Strategist** — practical fixes with customer benefit and verification
3. **Adversarial reviewer** — attempts to disprove the issue/fix
4. **Independent recheck** — revisits live evidence in a fresh session
5. **Selection** — deterministic, zero-AI selection of at most 3 strong,
   distinct approved fixes; successful selection creates an immutable audit
   snapshot used by PDFs and dossiers

Website content is treated as untrusted and wrapped/scrubbed before prompting.
Malformed outputs, provider failures, budget exhaustion or failed fresh
rechecks stop safely: no fabricated findings or approved fixes. Stages A–D are
batched (four AI requests typical; hard cap seven per business including
outreach and retries) and every provider attempt is logged by the request
governor. A business with fewer than three verified fixes is marked
`audited_partial` and gets no cold outreach draft.

## Repository hygiene

`.env`, `private/`, `data/`, `emails/`, `logs/`, `pdfs/` are gitignored. No
contact details, correspondence, tokens, or database files are committed.
