# Small-Business Website Audit — Agent Guidelines

This is a genuine AI-powered small-business website audit and relationship-management
system. It discovers small businesses across the whole internet, researches their
websites, identifies real customer-journey problems, develops and verifies fixes
through a multi-stage AI quality-control pipeline, prepares personalised outreach,
tracks every interaction, monitors replies, and generates business-specific audit
PDFs.

## How to use — no terminal, just clicks

**Start once:**
```bash
cd /home/enzputim/auditing-business
./scripts/start-audit.sh
```

This runs the daily cycle (discovery, research, quality control, outreach drafting),
then opens the dashboard in your browser. From there you only ever need to:

| What you want | What you click |
|-------------|---------------|
| See new businesses found | Dashboard "Discoveries" table |
| Check for replies | "Sync Inbox" |
| Approve an outreach draft before it sends | Green **"Approve"** button |
| Reject a draft | Red **"Reject"** button |
| View a draft's full text | "View" button |
| Run the daily cycle again | "Run Daily Cycle Now" |

**Nothing sends automatically.** Every outreach email waits in "Awaiting Approval"
until you click Approve. Drafts are never counted as sent.

**Access from your phone:** The dashboard runs on your laptop's local network.
Open `http://100.115.92.26:5000` (your laptop's IP) from your phone's browser.

## Auto-start on boot

A cron `@reboot` job runs `./scripts/start-audit.sh` every time you turn the
laptop on. It:
1. Runs the daily audit cycle automatically
2. Starts the dashboard
3. Opens the dashboard in your browser

You only need to click "Approve" on drafts that need sending.

A separate cron job runs the daily cycle at 09:00 Europe/London every day.

OpenCode native automation is also configured (`small-business-audit-daily`,
cron `0 9 * * *` Europe/London) as a backup scheduler.

## Repository layout

```
src/              Application package (Python)
  app.py          CLI entry point (`python -m src.app <command>`)
  config.py       Configuration (loads .env, paths, AI/email/automation settings)
  db.py           SQLite connection, schema, migrations
  repositories.py Data-access layer (single source of truth)
  discovery.py    Business discovery — whole-internet Bing search + directories
  qualification.py Business qualification (small/independent, contact channel)
  research.py     Deep website crawling + evidence capture
  ai.py           Configurable AI provider layer (OpenCode primary, OpenRouter fallback)
  quality_control.py 5-stage QC: researcher → strategist → reviewer → recheck → selection
  outreach.py     Personalised outreach drafting + approval queue
  email_provider.py IMAP sync + SMTP send
  conversations.py Inbox sync, reply classification, conversation management
  pdf.py          Business-specific audit PDF generation (WeasyPrint) + QA
  automation.py   Daily scheduler
  backup.py       Backup / restore for the private database
  portfolio.py    Verified portfolio preview (review-required)
  dashboard_web.py Flask control panel UI (0.0.0.0:5000, phone-accessible)
tests/            Pytest suite (mock providers, no real email)
scripts/          Startup script (start-audit.sh)
originals/        16 original audit PDFs — PRESERVED, never overwritten
index.html        Public portfolio report — PRESERVED
audit-report.pdf  Portfolio PDF — PRESERVED
private/          Gitignored private data: DB, emails, generated PDFs, logs, backups
.env              Gitignored secrets (API keys, email password)
```

## Key principles (enforced by code + tests)

- **No CSV database.** SQLite under `private/audit.db` is the source of truth.
- **No fabricated results.** If an AI provider fails or returns malformed output, the stage stops safely. No invented findings.
- **Whole-internet discovery.** Uses Bing search across all configured industries/locations — not just a fixed list.
- **Drafts are not sends.** A draft is never counted as sent; a counter only increments on a confirmed provider send.
- **No automatic sending.** Outreach and replies require human approval (click "Approve" in the web UI) before any email is sent.
- **No private data in git.** `private/`, `.env`, `data/`, `emails/`, `logs/`, `pdfs/` are gitignored.
- **Preserve originals.** `originals/audits/*.pdf`, `index.html`, `audit-report.pdf` are never overwritten.
- **Every recommendation** must be grounded in observed website evidence, solve a real customer problem, and survive an independent adversarial review.

## CLI commands

```
python -m src.app init-db              # initialise SQLite DB + schema
python -m src.app web                  # start dashboard UI (0.0.0.0:5000)
python -m src.app run-daily            # execute the full daily routine
python -m src.app dashboard            # show current state / metrics
python -m src.app discover             # discover candidate businesses
python -m src.app qualify              # qualify new businesses
python -m src.app research <id>        # crawl a business website
python -m src.app qc <id>              # run multi-stage quality control
python -m src.app outreach <id> <fix>  # draft an outreach email
python -m src.app pdf <id>             # generate a business-specific audit PDF
python -m src.app sync-inbox           # synchronise and classify incoming replies
python -m src.app backup               # create a timestamped DB backup
python -m src.app restore <path>       # restore DB from a backup
python -m src.app portfolio            # generate verified portfolio preview
```

## Running tests

```
python -m pytest tests/ -q
```
Uses mock AI and email providers — no real email is sent, no external AI key required.

## Configuration (.env — gitignored, do not commit)

| Variable | Purpose |
|----------|---------|
| `AUDIT_OPENROUTER_API_KEY` | OpenRouter fallback key (if OpenCode provider is unavailable) |
| `AUDIT_AI_PROVIDER` | `opencode` (default) or `openrouter` |
| `AUDIT_EMAIL_ADDRESS` | Your email address (e.g. jules.renner@gmail.com) |
| `AUDIT_EMAIL_PASSWORD` | 16-char Gmail App Password (not your regular password) |
| `AUDIT_EMAIL_NAME` | Display name (e.g. Jules Renner) |
| `AUDIT_EMAIL_SMTP_HOST` | `smtp.gmail.com` |
| `AUDIT_EMAIL_SMTP_PORT` | `587` |
| `AUDIT_EMAIL_IMAP_HOST` | `imap.gmail.com` |
| `AUDIT_EMAIL_IMAP_PORT` | `993` |
| `AUDIT_EMAIL_SEND_ENABLED` | `true` to allow sending |
| `AUDIT_COUNTRIES` | Discovery countries (e.g. `GB,US`) |
| `AUDIT_CITIES` | Discovery cities |
| `AUDIT_INDUSTRIES` | Discovery industries |
| `AUDIT_AUTOMATION_CRON` | Daily schedule (default `0 9 * * *`) |
| `AUDIT_AUTOMATION_TZ` | Timezone (default `Europe/London`) |

No credentials are committed. Email credentials come from `.env`.

## AI quality-control stages

A → researcher (evidence-based candidate issues)
B → strategist (practical fixes)
C → adversarial reviewer (tries to disprove)
D → independent evidence recheck (revisits live pages)
E → final selection (max 3 strong, distinct recommendations)

## Preservation

Never modify `originals/audits/*.pdf`, `index.html`, or `audit-report.pdf`.
Generated audit PDFs go to `private/pdfs/` as separate versioned files.
