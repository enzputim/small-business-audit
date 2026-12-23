# Running Audits — Step-by-Step Workflow

## Complete Automated Cycle (Daily)

The daily routine runs automatically via cron at 09:00 Europe/London:

```bash
# Manual trigger (same as cron)
python3 -m src.app run-daily
```

**What it does (in order, with locking & recovery):**
1. **Sync Gmail Sent** — Records actual sent emails as `accepted` (deduped by Message-ID)
2. **Sync Inbox** — Fetches & classifies replies (rule-first, minimal AI)
3. **Discover** — Finds new candidates from configured sources
4. **Qualify** — Filters for small/independent + contactable
5. **Research** — Crawls qualified business websites
6. **Quality Control** — Runs 5-stage pipeline on researched businesses
7. **Create Snapshots** — Immutable records for approved fixes
8. **Generate PDFs** — Business-specific audit PDFs from snapshots
9. **Draft Outreach** — Personalized cold emails for approved fixes
10. **Mirror to Gmail Drafts** — Reply drafts first (cap 5), then cold (cap 3)
11. **Process Job Queue** — Pumps any deferred jobs under caps

**If interrupted:** Run again — it recovers from persistent run state.

## Manual Step-by-Step (For Control/Debugging)

### 1. Discover Businesses
```bash
python3 -m src.app discover
```
- Uses `AUDIT_DISCOVERY_SOURCES` + optional Bing search
- Creates `businesses` rows with `status='discovered'`
- Check dashboard "New Discoveries" table

### 2. Qualify Candidates
```bash
python3 -m src.app qualify
```
- Verifies: small/independent, contact channel accessible
- Updates status: `qualified` or `rejected` (with reason)
- Only `qualified` businesses proceed

### 3. Research a Business
```bash
python3 -m src.app research <business_id>
```
- Deep crawl (respects `AUDIT_CRAWL_LIMIT`/`DEPTH`)
- Captures evidence (quotes + hashes)
- Creates `research_runs`, `pages`, `evidence` records
- Optional browser render (Playwright)

### 4. Run Quality Control (5 Stages)
```bash
python3 -m src.app qc <business_id>
# Force new snapshot version:
python3 -m src.app qc <business_id> --force
```
**Stages:**
| Stage | AI Call | Purpose |
|-------|---------|---------|
| A: Researcher | Yes | Find evidence-grounded issues |
| B: Strategist | Yes | Develop practical fixes |
| C: Reviewer | Yes | Adversarial disproof |
| D: Recheck | Yes | Fresh live verification |
| E: Selection | **No** | Deterministic top-3 distinct |

- Stages A-D batched (4 requests typical)
- Hard cap: 7 requests/business including outreach
- If < 3 verified fixes → `audited_partial` (no cold outreach)
- Success → creates immutable `audit_snapshot`

### 5. Draft Outreach
```bash
python3 -m src.app outreach <business_id> <fix_id>
```
- Creates personalized draft from fix + business context
- Status: `awaiting_approval` (legacy) → treated as `ready_to_send`
- Shows in dashboard "Ready to Send" table

### 6. Send Outreach (Human Action Required)
**Option A: Dashboard** — Click green **"Send"** button
**Option B: CLI** — Not directly exposed (use dashboard)
**Option C: Send All** — Dashboard **"Send All Ready"**

**What happens on Send:**
1. Records human send decision (CSRF-protected POST)
2. Sends once via configured SMTP provider
3. Records `accepted` (provider acceptance, NOT delivery)
4. Removes Gmail Draft mirror (retries cleanup on sync if failed)
5. Updates draft status: `sent`, `send_status='accepted'`

### 7. Generate PDF
```bash
python3 -m src.app pdf <business_id>
```
- Uses **latest immutable snapshot** (zero live fetch, zero AI)
- Runs QA (WeasyPrint render + pypdfium2 verification)
- Output: versioned PDF under `private/pdfs/`
- Dashboard shows QA pass/fail

### 8. Handle Replies
```bash
# Manual sync (dashboard has "Sync Gmail (Inbox + Sent)")
python3 -m src.app sync-inbox
python3 -m src.app sync-sent
```
**Reply classification (rule-first, zero AI for obvious):**
| Type | Action |
|------|--------|
| Request PDF | Attach snapshot PDF, draft threaded reply, mirror for Send |
| Unsubscribe/Refusal | Mark `do_not_contact`, cancel cold mirrors |
| Out-of-office/Auto-reply/Bounce | Record, cancel cold mirrors |
| Clear interest/decline | Mark conversation, cancel cold mirrors |
| Ambiguous | One AI call (within daily cap), else manual review |

### 9. Check Impact
```bash
python3 -m src.app dashboard
```
Shows:
- Observed replies/bounces → automatic impact events
- Manual tags → `source=manual`
- **Never** claims delivery without explicit evidence

## Dashboard Operations

### Access
- Local: `http://127.0.0.1:5000` (auto-login, no token)
- LAN: Requires `AUDIT_DASHBOARD_TOKEN` (or generated in `private/.dashboard_token`)

### Key Panels
| Panel | Shows |
|-------|-------|
| New Discoveries | Recently found candidates |
| Ready to Send | Drafts awaiting your click |
| AI Request Usage | Today/cap, tokens, cost, stage breakdown, 429s, circuit state |
| Audit Job Queue | Deferred/blocked jobs with reasons & next retry |

### Business Dossier (Click business name)
Complete history:
- Profile & contact source
- Snapshot (evidence, fixes, reviews, rechecks)
- Drafts & sent emails
- Generated PDFs
- Replies with raw headers
- Impact events
- Export JSON/Markdown
- Manual impact tags

## Common Workflows

### "I want to audit a specific business I know"
```bash
# 1. Add to discovery sources or manually insert into DB
# 2. Qualify
python3 -m src.app qualify
# 3. Research
python3 -m src.app research <id>
# 4. QC
python3 -m src.app qc <id>
# 5. PDF
python3 -m src.app pdf <id>
# 6. Outreach (if approved fixes)
python3 -m src.app outreach <id> <fix_id>
# 7. Send via dashboard
```

### "I want to send more cold emails today"
```bash
# Check current cap usage
python3 -m src.app dashboard
# Cap is 3/day cold — wait for midnight UTC or adjust AUDIT_MAX_COLD_OUTREACH_PER_DAY in .env
```

### "A reply came in, I want to respond"
1. Dashboard → "Sync Gmail (Inbox + Sent)"
2. Check "Replies" table or business dossier
3. If positive reply → draft will be mirrored to Gmail Drafts
4. Click "Send" on the reply draft

### "I need to re-audit a business"
```bash
python3 -m src.app qc <business_id> --force
# Creates new snapshot version, preserves old
python3 -m src.app pdf <business_id>
# Generates new PDF version
```

### "Something went wrong, I want to debug"
```bash
# Check AI usage
python3 -m src.app requests

# Check job queue
python3 -m src.app dashboard  # see "Audit Job Queue" panel

# Inspect database
sqlite3 private/audit.db ".tables"
sqlite3 private/audit.db "SELECT * FROM ai_request_log ORDER BY created_at DESC LIMIT 20;"

# Check logs
tail -f private/logs/startup.log
tail -f private/logs/dashboard.log
tail -f private/logs/cron.log
```

## Configuration Tweaks

### Increase Daily Caps
```bash
# In .env
AUDIT_MAX_COLD_OUTREACH_PER_DAY=5
AUDIT_MAX_REPLIES_PER_DAY=10
AUDIT_MAX_OUTREACH_PER_DAY=10
```

### Use Different AI Model
```bash
# In .env
AUDIT_AI_PRIMARY_MODEL=openrouter/anthropic/claude-3.5-sonnet
AUDIT_AI_FIX_MODEL=openrouter/anthropic/claude-3.5-sonnet
AUDIT_AI_REVIEWER_MODEL=openrouter/anthropic/claude-3.5-sonnet
```

### Enable Cost Caps
```bash
# In .env (for paid models)
AUDIT_AI_MAX_COST_PER_BUSINESS=0.50
AUDIT_AI_MAX_DAILY_BUDGET=10.00
```

### Offline Mode (No Live Requests)
```bash
# In .env
AUDIT_DISCOVERY_OFFLINE=true
AUDIT_AI_PROVIDER=mock
AUDIT_EMAIL_PROVIDER=mock
```

## Troubleshooting

| Problem | Solution |
|---------|----------|
| "Database locked" | Wait for cron job to finish, or check `private/automation.lock` |
| "AI budget exceeded" | Check `python3 -m src.app requests`, adjust caps or wait for reset |
| "No contact found" | Business rejected in qualification — check `rejected_reason` |
| "PDF generation failed" | Check WeasyPrint deps, try `python3 -m src.app pdf <id>` manually |
| "Gmail sync failed" | Check `.env` credentials, try `python3 -m src.app sync-inbox` manually |
| "Dashboard not accessible" | Check `AUDIT_DASHBOARD_HOST/PORT`, token in `private/.dashboard_token` |

## Safety Checks Before Sending

The system blocks sends for:
- ✅ Do-not-contact businesses
- ✅ Bounced/replied cold targets
- ✅ Duplicate sends (same Message-ID)
- ✅ Missing recipients
- ✅ Missing/unconfigured email provider
- ✅ Daily caps exceeded
- ✅ Attachments outside `private/`
- ✅ `AUDIT_EMAIL_SEND_ENABLED=false`

**You are the final gate** — one click Send = your explicit decision.