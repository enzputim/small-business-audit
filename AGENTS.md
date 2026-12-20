# Small-Business Website Audit — Agent Guidelines

This is a genuine AI-powered small-business website audit and relationship-management
system. It discovers small businesses from configured public sources, researches
their websites, identifies customer-journey problems, develops and verifies fixes
through a multi-stage AI quality-control pipeline, prepares personalised outreach,
tracks replies, and generates business-specific audit PDFs.

## How to use — no terminal, just clicks

**Start once:**

```bash
cd /home/enzputim/auditing-business
./scripts/start-audit.sh
```

This runs the idempotent daily cycle, starts the dashboard on localhost, and
prints sign-in instructions. From the dashboard you can:

| What you want | What you click |
|-------------|---------------|
| See new businesses found | Dashboard "New Discoveries" table |
| Check for replies | "Sync Inbox" |
| Record approval of an outreach draft | Green **"Approve"** button (does **not** send) |
| Send an approved draft | **"Send Approved"** (separate explicit action) |
| Reject a draft | Red **"Reject"** button |
| View a draft's full text | "View" button |
| Run the daily cycle again | "Run Daily Cycle Now" |
| Discover more candidates | "Discover Businesses" |

**Nothing sends automatically.** Drafts wait in "Awaiting Approval". Clicking
Approve records your decision only; sending requires the separate **Send
Approved** action and a configured provider. Drafts are never counted as sent.
SMTP/provider acceptance is recorded as `accepted`, never as delivery.

**Dashboard access:** The dashboard binds to `http://127.0.0.1:5000` by default
and requires the access token from `AUDIT_DASHBOARD_TOKEN` or
`private/.dashboard_token`. Session cookies are HTTP-only and POST actions
require a CSRF token. Phone/LAN access is opt-in: set
`AUDIT_DASHBOARD_HOST=0.0.0.0` only on a trusted network (the UI warns when
bound to a non-loopback address).

## Auto-start and scheduling

Cron is the **single authoritative scheduler**:

- A cron `@reboot` job runs `./scripts/start-audit.sh` at boot.
- A separate cron job runs `python3 -m src.app run-daily` at `0 9 * * *`
  `Europe/London`.
- OpenCode native automation is removed/disabled (`schedule_via_opencode()`
  returns None) so runs are not duplicated.
- `python3 -m src.app schedule` reports the active configuration honestly.

The daily cycle uses cross-process file locking plus an in-process lock,
persists run state, recovers interrupted runs, isolates stage failures, and
reports offline/unconfigured stages honestly.

## Repository layout

```
src/              Application package (Python)
  app.py          CLI entry point (`python3 -m src.app <command>`)
  config.py       Configuration (loads .env, paths, AI/email/automation settings)
  net.py          SSRF-safe HTTP fetching and URL/host validation
  db.py           SQLite connection, schema, migrations, transactions
  repositories.py Data-access layer (single source of truth)
  discovery.py    Configurable directory sources + Bing web search; offline mode
  qualification.py Business qualification (small/independent, contact channel)
  research.py     Deep website crawling, evidence capture, optional browser render
  ai.py           Provider layer (OpenCode/OpenRouter/mock), schemas, retries, budget
  quality_control.py 5-stage QC: researcher → strategist → reviewer → recheck → selection
  outreach.py     Personalised drafting, approval queue, guarded sending
  email_provider.py IMAP sync (read-only) + SMTP send (accepted-only), mock/none
  conversations.py Inbox sync, reply classification, threading, reply drafts
  pdf.py          Business-specific audit PDF generation (WeasyPrint) + QA
  automation.py   Locked, idempotent daily routine
  backup.py       Consistent SQLite backup API snapshots + validated restore
  portfolio.py    Verified portfolio metrics + review-only preview
  dashboard_web.py Flask control panel (localhost default, token + CSRF)
tests/            Isolated pytest suite (mock providers, no real email/network)
scripts/          Startup script (start-audit.sh)
originals/        16 original audit PDFs — PRESERVED, never overwritten
index.html        Public portfolio report — PRESERVED
audit-report.pdf  Portfolio PDF — PRESERVED
private/          Gitignored private data: DB, emails, generated PDFs, logs, backups
.env              Gitignored secrets (API keys, email password, dashboard token)
```

## Key principles (enforced by code + tests)

- **No CSV database.** SQLite under `private/audit.db` is the single source of truth.
- **No fabricated results.** If an AI provider fails, exceeds budget, or returns malformed/ungrounded output, the stage stops safely. No invented findings or placeholder sources.
- **Discovery is honest.** Only operator-configured public sources and optional web search are used; placeholder `example.com` hosts are rejected. `AUDIT_DISCOVERY_OFFLINE=true` performs no live requests and says so.
- **Evidence-first recommendations.** Every fix must be grounded in observed page evidence, solve a real customer problem, survive adversarial review and a fresh live recheck, and pass final selection (max 3).
- **Drafts are not sends.** Approval and sending are separate explicit actions; drafts are never counted as sent, and sending is blocked by DNC, unapproved status, missing recipients, provider/configuration issues, limits, or unsafe attachments.
- **No automatic sending.** Outreach and replies require human approval and an explicit send action before any email is sent.
- **Delivery honesty.** Provider/SMTP acceptance is recorded as `accepted` with no delivery claim; only explicit delivery evidence can mark delivered.
- **Prompt-injection resistance.** Website content is untrusted: sanitised and wrapped before being embedded in AI prompts.
- **No private data in git.** `private/`, `.env`, `data/`, `emails/`, `logs/`, `pdfs/` are gitignored.
- **Preserve originals.** `originals/audits/*.pdf`, `index.html`, `audit-report.pdf` are never overwritten. Generated PDFs go to versioned files under `private/pdfs/`; portfolio output is a preview only and never auto-published.
- **Network safety.** URL validation blocks placeholder hosts, credentials in URLs, and private/loopback/link-local addresses by default; redirects are validated hop-by-hop; response size and crawl bounds are capped.

## CLI commands

```
python3 -m src.app init-db                    # initialise/migrate SQLite DB
python3 -m src.app web                        # start dashboard (127.0.0.1:5000 default)
python3 -m src.app run-daily                  # execute the idempotent daily routine
python3 -m src.app dashboard                  # show current state / metrics
python3 -m src.app discover                   # discover candidate businesses
python3 -m src.app qualify                    # qualify new businesses
python3 -m src.app research <id>              # crawl a business website
python3 -m src.app qc <id>                    # run five-stage quality control
python3 -m src.app outreach <id> <fix>        # draft and queue outreach for approval
python3 -m src.app pdf <id>                   # generate + QA a business-specific audit PDF
python3 -m src.app sync-inbox                 # sync and classify incoming replies
python3 -m src.app schedule                   # show authoritative scheduling config
python3 -m src.app backup                     # create a consistent DB backup
python3 -m src.app restore <path>             # validate and restore DB from a backup
python3 -m src.app portfolio                  # generate verified portfolio preview
python3 -m src.app snapshot                   # snapshot current published portfolio
```

## Running tests

```bash
python3 -m pytest tests/ -q
python3 -m compileall -q src
```

`tests/conftest.py` isolates private paths to temp directories, forces mock AI
and email providers, enables offline discovery, and blocks live `requests.get`
calls. Tests require no external API key and send no real email. CI runs the
same suite plus byte-compilation; flake8 error-gate and advisory mypy are
configured in `.github/workflows/test.yml`.

## Configuration (.env — gitignored, do not commit)

| Variable | Purpose |
|----------|---------|
| `AUDIT_AI_PROVIDER` | `opencode` (default), `openrouter`, or `mock` |
| `AUDIT_OPENCODE_PASSWORD` / `AUDIT_OPENCODE_BASE_URL` | OpenCode local service auth/endpoint |
| `AUDIT_OPENROUTER_API_KEY` / `AUDIT_OPENROUTER_BASE_URL` | OpenRouter fallback |
| `AUDIT_AI_PRIMARY_MODEL` / `AUDIT_AI_FIX_MODEL` / `AUDIT_AI_REVIEWER_MODEL` | Model selection |
| `AUDIT_AI_MAX_COST_PER_BUSINESS` / `AUDIT_AI_MAX_DAILY_BUDGET` | AI cost caps |
| `AUDIT_AI_MAX_RETRIES` / `AUDIT_AI_TIMEOUT` / `AUDIT_AI_RETRY_BACKOFF` | Retry/timeout settings |
| `AUDIT_EMAIL_PROVIDER` | `none` (default), `imap_smtp`, or `mock` |
| `AUDIT_EMAIL_ADDRESS` / `AUDIT_EMAIL_NAME` | Sender identity |
| `AUDIT_EMAIL_PASSWORD` | App password (never logged) |
| `AUDIT_EMAIL_IMAP_HOST` / `AUDIT_EMAIL_IMAP_PORT` | Read-only inbox sync |
| `AUDIT_EMAIL_SMTP_HOST` / `AUDIT_EMAIL_SMTP_PORT` | Outbound SMTP |
| `AUDIT_EMAIL_SEND_ENABLED` | Explicit gate for real SMTP sending |
| `AUDIT_DISCOVERY_SOURCES` | JSON list of directory sources (objects/URLs) |
| `AUDIT_DISCOVERY_WEB_SEARCH` | Enable/disable Bing web-search discovery |
| `AUDIT_DISCOVERY_OFFLINE` | `true` skips all live discovery requests |
| `AUDIT_COUNTRIES` / `AUDIT_CITIES` / `AUDIT_INDUSTRIES` | Discovery query dimensions |
| `AUDIT_MAX_NEW_PROSPECTS` / `AUDIT_CRAWL_LIMIT` / `AUDIT_CRAWL_DEPTH` | Discovery/crawl bounds |
| `AUDIT_REQUEST_TIMEOUT` / `AUDIT_REQUEST_DELAY` / `AUDIT_USER_AGENT` | HTTP fetch controls |
| `AUDIT_RESPECT_ROBOTS` | Respect robots.txt (default true) |
| `AUDIT_ALLOW_PRIVATE_NETWORK` | Default false (SSRF protection) |
| `AUDIT_DASHBOARD_HOST` / `AUDIT_DASHBOARD_PORT` | Default `127.0.0.1:5000` |
| `AUDIT_DASHBOARD_TOKEN` | Dashboard access token (else generated under `private/`) |
| `AUDIT_MAX_OUTREACH_PER_DAY` | Daily accepted-send limit |
| `AUDIT_PDF_REVALIDATE` | Revalidate evidence before generating PDF (default true) |
| `AUDIT_PORTFOLIO_PUBLISH` | Must remain false; preview never publishes |
| `AUDIT_AUTOMATION_CRON` / `AUDIT_AUTOMATION_TZ` | Schedule metadata |

No credentials are committed. Email credentials come from `.env` or the runtime
environment and are never written to logs or events.

## Integration status (this environment)

- Core application + offline/mock workflow: implemented and tested.
- Dashboard: test-client tested and local-server smoke-tested; requires token.
- PDF generation/QA with WeasyPrint/pypdfium2: working in tests.
- Cron scheduling: installed/active; OpenCode native automation removed/disabled.
- Live AI calls: not verified here (OpenCode balance and OpenRouter budget
  unavailable); mock provider used by tests.
- Live email send/sync: not performed; IMAP/SMTP code is stubbed/mock-tested.
- Browser rendering/screenshots: Playwright unavailable; research records the
  limitation and relies on HTTP inspection.
- Live discovery: requires configured sources and/or Bing; tested offline/mock.

## AI quality-control stages

A → researcher (evidence-based candidate issues grounded in inspected pages)
B → strategist (practical fixes with owner verification)
C → adversarial reviewer (tries to disprove the issue/fix)
D → independent evidence recheck (revisits live pages in a fresh session)
E → final selection (max 3 strong, distinct recommendations)

## Preservation

Never modify `originals/audits/*.pdf`, `index.html`, or `audit-report.pdf`.
Generated audit PDFs go to `private/pdfs/` as separate versioned files; portfolio
previews are written under `private/` for review only.
