# Quick Start Guide — Small Business Website Audit System

## Overview
This system automates the entire process of:
1. **Discovering** small businesses from public sources
2. **Qualifying** them (small, independent, contactable)
3. **Researching** their websites deeply
4. **Auditing** via 5-stage AI quality control
5. **Drafting** personalized outreach for human approval
6. **Sending** via Gmail (one-click, guarded)
7. **Tracking** replies and impact
8. **Generating** business-specific audit PDFs

## One-Command Start
```bash
cd /home/enzputim/auditing-business
./scripts/start-audit.sh
```

This runs the daily cycle and starts the dashboard at **http://127.0.0.1:5000**

## Dashboard — What You Can Do
| Action | How |
|--------|-----|
| See new businesses | "New Discoveries" table |
| Check replies & sent mail | "Sync Gmail (Inbox + Sent)" |
| Send a ready draft | Green **"Send"** button |
| Send all ready drafts | **"Send All Ready"** |
| Skip/reject a draft | Red **"Skip / Reject"** |
| View full draft | "View" button |
| Open business dossier | Click business name |
| Run daily cycle now | "Run Daily Cycle Now" |
| Discover more | "Discover Businesses" |

## Key Principles (What Makes This Different)

### 🛑 Nothing Sends Automatically
- Drafts are created `ready_to_send` and wait for **your click**
- **Send** = one POST records decision + delivers once via SMTP
- Drafts are **never** counted as sent
- SMTP acceptance = `accepted` (never `delivered`)

### 📧 Gmail Mirror & Sent Sync
- Daily routine: Sync Sent → Sync replies → Mirror drafts to Gmail Drafts
- Cold outreach cap: **3/day** (configurable)
- Reply cap: **5/day** (separate)
- Each draft has a **stable Message-ID** shared with SMTP send
- One-click Send refreshes Gmail-edited content, removes mirror

### 📄 Immutable Snapshots = PDF Truth
- Stage E creates append-only `audit_snapshots` (DB triggers block updates/deletes)
- PDF generation uses latest snapshot — **zero live fetch, zero AI**
- Re-audits append new snapshots, preserve old ones

### 🤖 Rule-First Replies
- Obvious replies (PDF request, unsubscribe, OOO, bounce) = **zero AI**
- Only genuinely ambiguous replies use AI (max 1 call/day within cap)
- Positive replies → attach snapshot PDF → draft threaded reply → mirror for Send

### 🎯 Impact Honesty
- Automatic events: only from **observed** replies/bounces
- Manual tags: labelled `source=manual`
- **Never** claim delivery without explicit evidence

## Configuration (.env — Never Committed)
```bash
# AI Provider
AUDIT_AI_PROVIDER=openrouter
AUDIT_OPENROUTER_API_KEY=sk-...
AUDIT_AI_PRIMARY_MODEL=openrouter/z-ai/glm-5.3:free

# Email (Gmail)
AUDIT_EMAIL_PROVIDER=imap_smtp
AUDIT_EMAIL_ADDRESS=you@gmail.com
AUDIT_EMAIL_PASSWORD=app_password
AUDIT_EMAIL_SEND_ENABLED=true

# Discovery
AUDIT_DISCOVERY_WEB_SEARCH=true
AUDIT_MAX_NEW_PROSPECTS=10

# Dashboard
AUDIT_DASHBOARD_HOST=127.0.0.1
AUDIT_DASHBOARD_PORT=5000

# Outreach Caps
AUDIT_MAX_COLD_OUTREACH_PER_DAY=3
AUDIT_MAX_REPLIES_PER_DAY=5
AUDIT_MAX_OUTREACH_PER_DAY=5
```

## CLI Commands
```bash
python3 -m src.app init-db           # Initialize database
python3 -m src.app web               # Start dashboard
python3 -m src.app run-daily         # Run daily cycle
python3 -m src.app dashboard         # Show metrics
python3 -m src.app discover          # Discover businesses
python3 -m src.app qualify           # Qualify new
python3 -m src.app research <id>     # Research one business
python3 -m src.app qc <id>           # Run 5-stage QC
python3 -m src.app outreach <id> <fix>  # Draft outreach
python3 -m src.app pdf <id>          # Generate PDF
python3 -m src.app sync-inbox        # Sync replies
python3 -m src.app sync-sent         # Sync Gmail Sent
python3 -m src.app prepare-drafts    # Mirror to Gmail Drafts
python3 -m src.app requests          # AI usage stats
python3 -m src.app schedule          # Show cron config
python3 -m src.app backup            # Backup DB
python3 -m src.app portfolio         # Portfolio preview
```

## Repository Structure
```
src/                 # Application code
tests/               # Isolated pytest suite (mock providers)
scripts/             # start-audit.sh
originals/           # 16 original audit PDFs (PRESERVED)
index.html           # Public portfolio report (PRESERVED)
audit-report.pdf     # Portfolio PDF (PRESERVED)
private/             # Gitignored: DB, emails, PDFs, logs
.env                 # Gitignored: secrets
ai_training/         # AI training materials (this folder)
```

## Running Tests
```bash
python3 -m pytest tests/ -q
python3 -m compileall -q src
```

## Scheduling (Cron is Authoritative)
- `@reboot` → `./scripts/start-audit.sh`
- Daily 09:00 Europe/London → `python3 -m src.app run-daily`
- OpenCode native automation **disabled** to prevent duplicates

## Preservation Rules
- **Never modify**: `originals/audits/*.pdf`, `index.html`, `audit-report.pdf`
- Generated PDFs → `private/pdfs/` (versioned)
- Portfolio output → `private/` (preview only)
- Dossier exports → `private/dossiers/`

## Need Help?
- Check dashboard "AI Request Usage" for budget/queue status
- Check "Audit Job Queue" for blocked/deferred jobs
- Business dossier has full history: evidence, fixes, reviews, drafts, PDFs, replies