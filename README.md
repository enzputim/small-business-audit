# Small-Business Website Audit Project

A genuine AI-powered small-business website audit and relationship-management
system. It discovers suitable small businesses **across the whole internet**,
researches their websites thoroughly, identifies real customer-journey problems,
develops and verifies practical fixes through a multi-stage AI quality-control
pipeline, prepares personalised outreach, tracks every interaction, monitors
incoming replies, and generates a complete business-specific PDF audit when a
business expresses interest.

## How to use — no terminal, just clicks

**1. One-time setup:**
```bash
cd /home/enzputim/auditing-business
python3 -m src.app init-db
```

**2. Start the system:**
```bash
./scripts/start-audit.sh
```

This runs the daily cycle, starts the dashboard, and opens it in your browser.

**3. Open the dashboard:**
- On your laptop: http://127.0.0.1:5000
- From your phone: http://100.115.92.26:5000 (your laptop's local IP)

From the dashboard you only ever need to click **"Approve"** on outreach drafts.
Nothing sends automatically.

## Auto-start on boot

When you turn the laptop on, a cron `@reboot` job automatically:
1. Runs the daily audit cycle (discovery, research, QC, drafting)
2. Starts the dashboard
3. Opens the dashboard in your browser

A separate cron runs the daily cycle at 09:00 Europe/London every day.

OpenCode native automation is also configured as a backup scheduler.

## What this is (and is not)

This is a working application, not placeholder scripts. The previous stub agents
(CSV-driven, homepage-only checks, drafts counted as sent, outgoing-folder
"response" checks, PDFs copied from `audit-report.pdf`) have been replaced with
a persistent SQLite-backed system.

**Preserved assets (never overwritten):**
- `originals/audits/` — the 16 original business-specific audit PDFs
- `index.html` and `audit-report.pdf` — the public portfolio report
- `AUDIT_PROCESS.md`, `BUSINESS_FINDER.md`, `FIX_STANDARDS.md` — methodology

**New output goes elsewhere:** generated audit PDFs, the database, emails, logs
and backups live in the gitignored `private/` directory.

## Application structure (`src/`)

| Module | Responsibility |
|--------|----------------|
| `app.py` | CLI entry point |
| `config.py` | Configuration (loads `.env`) |
| `db.py` | SQLite connection, schema, migrations |
| `repositories.py` | Data-access layer (single source of truth) |
| `discovery.py` | Whole-internet Bing search + directory discovery |
| `qualification.py` | Qualification: small/independent, contact channel |
| `research.py` | Deep website crawling + evidence capture |
| `ai.py` | Configurable AI provider (OpenCode primary, OpenRouter fallback) |
| `quality_control.py` | 5-stage QC pipeline |
| `outreach.py` | Personalised outreach drafting + approval queue |
| `email_provider.py` | IMAP sync + SMTP send |
| `conversations.py` | Inbox sync, reply classification, conversations |
| `pdf.py` | Business-specific audit PDF generation (WeasyPrint) + QA |
| `automation.py` | Daily scheduler |
| `backup.py` | Backup / restore |
| `portfolio.py` | Verified portfolio preview |
| `dashboard_web.py` | Flask control panel UI (0.0.0.0:5000) |

## Running tests

```
python -m pytest tests/ -q
```
Uses mock AI and email providers — no real email is sent.

## Daily automation

- **Boot:** `@reboot` cron runs `./scripts/start-audit.sh`
- **Daily:** cron at `0 9 * * *` Europe/London runs the daily cycle
- **Manual:** Click "Run Daily Cycle Now" in the dashboard, or `python3 -m src.app run-daily`

## Configuration (`.env` — gitignored)

Set these in `.env` before sending real email:

| Variable | Example |
|----------|---------|
| `AUDIT_EMAIL_ADDRESS` | `jules.renner@gmail.com` |
| `AUDIT_EMAIL_PASSWORD` | 16-char Gmail App Password |
| `AUDIT_EMAIL_NAME` | `Jules Renner` |
| `AUDIT_EMAIL_SMTP_HOST` | `smtp.gmail.com` |
| `AUDIT_EMAIL_SEND_ENABLED` | `true` |
| `AUDIT_OPENROUTER_API_KEY` | OpenRouter fallback key |

## AI quality-control

Every recommendation passes 5 stages: researcher → strategist → adversarial
reviewer → evidence recheck → final selection (max 3 strong fixes). Failed AI
providers stop safely — no fabricated results.

## Repository hygiene

`.env`, `private/`, `data/`, `emails/`, `logs/`, `pdfs/` are gitignored. No
contact details, correspondence, tokens, or database files are committed.
