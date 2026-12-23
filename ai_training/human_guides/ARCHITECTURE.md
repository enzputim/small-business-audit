# System Architecture — Deep Dive

## High-Level Data Flow

```
┌─────────────┐     ┌──────────────┐     ┌─────────────┐     ┌──────────────┐
│  Discovery  │────▶│ Qualification │────▶│  Research   │────▶│ Quality Ctrl │
│  (sources)  │     │  (fit check)  │     │  (crawl)    │     │  (5 stages)  │
└─────────────┘     └──────────────┘     └─────────────┘     └──────┬───────┘
                                                                     │
                                                                     ▼
┌─────────────┐     ┌──────────────┐     ┌─────────────┐     ┌──────────────┐
│  Impact     │◀───│Conversations │◀───│  Outreach   │◀───│   Snapshot   │
│  Tracking   │     │  (replies)   │     │  (drafts)   │     │  (immutable) │
└─────────────┘     └──────────────┘     └─────────────┘     └──────────────┘
                           │                    │
                           ▼                    ▼
                    ┌──────────────┐     ┌─────────────┐
                    │   Gmail      │     │    PDF      │
                    │  Sync/Send   │     │ Generation  │
                    └──────────────┘     └─────────────┘
```

## Core Modules

### `src/config.py` — Configuration Hub
- Loads `.env` + defaults
- Single `CONFIG` object used everywhere
- Validates required settings at startup

### `src/db.py` — Database Layer
- SQLite with WAL mode
- Versioned migrations (schema_version table)
- Foreign keys enforced
- Triggers for immutable tables (audit_snapshots)

### `src/repositories.py` — Data Access (Single Source of Truth)
- All SQL lives here
- No raw SQL in business logic
- Transaction helpers

### `src/net.py` — Safe HTTP
- SSRF protection (blocks private/loopback/link-local)
- Placeholder host rejection (example.com, etc.)
- Redirect validation hop-by-hop
- Response size limits
- Robots.txt respect

### `src/discovery.py` — Business Discovery
- Configurable directory sources (JSON)
- Optional Bing web search
- Offline mode (`AUDIT_DISCOVERY_OFFLINE=true`)
- Deduplication by website URL
- AI scoring opt-in (single batched call)

### `src/qualification.py` — Fit Verification
- Small/independent evidence
- Contact channel detection + verification
- Rejection reasons stored

### `src/research.py` — Website Crawling
- Depth/limit bounded crawl
- Evidence capture (quotes + SHA256 hashes)
- Optional browser rendering (Playwright)
- Robots.txt compliance

### `src/ai.py` — Provider Abstraction
- OpenCode / OpenRouter / Mock
- Governed requests (budget, caps, retries)
- Schema validation (Pydantic)
- Prompt injection scrubbing

### `src/ai_governor.py` — Request Governor
- Atomic daily/request caps
- Circuit breaker (429/5xx)
- Attempt logging (every provider call)

### `src/quality_control.py` — 5-Stage Pipeline
```
A: Researcher  → evidence-grounded issues
B: Strategist  → practical fixes + verification
C: Reviewer    → adversarial disproof attempts
D: Recheck     → fresh live verification
E: Selection   → deterministic top-3 distinct
```
- Batched (4 AI calls typical)
- Hard cap: 7 requests/business including outreach
- Fail-safe: malformed output = stop, no fabricated findings

### `src/snapshots.py` — Immutable Audit Snapshots
- Created at Stage E
- Append-only (triggers block UPDATE/DELETE)
- Contains: selected fixes, evidence, reviews, rechecks
- PDF generation uses latest snapshot by default

### `src/outreach.py` — Drafting & Sending
- Personalized drafts from fix + business context
- Gmail Drafts mirror (stable Message-ID)
- One-click guarded send
- Sent sync (reads actual Gmail-sent content)
- Caps enforcement (daily, cold, reply)

### `src/email_provider.py` — Email Abstraction
- IMAP (read-only inbox/sent sync)
- SMTP (send)
- Drafts mirror (append/fetch/delete)
- Mock/None providers for testing

### `src/conversations.py` — Reply Handling
- Inbox sync + threading
- Rule-first classification (zero AI for obvious)
- Positive reply → PDF attachment → threaded draft → mirror
- DNC/bounce → cancel cold mirrors

### `src/pdf.py` — PDF Generation
- WeasyPrint + pypdfium2 QA
- From immutable snapshot (zero live/AI)
- Standardized 3-page A4 layout
- Per-business accent color
- Versioned output under `private/pdfs/`

### `src/impact.py` — Impact Tracking
- Conservative: only observed replies/bounces
- Manual tags: `source=manual`
- Never claims delivery without evidence

### `src/dossier.py` — Business Dossier
- Complete per-business view
- Export JSON/Markdown
- Private (gitignored)

### `src/automation.py` — Daily Routine
- Cross-process file lock + in-process lock
- Persistent run state (recovery)
- Stage isolation (one failure doesn't block all)
- Honest reporting of offline/unconfigured stages

### `src/backup.py` — DB Backup/Restore
- Consistent SQLite backup API
- Validated restore

### `src/portfolio.py` — Portfolio Metrics
- Verified conservative metrics
- Review-only preview (never publishes)

### `src/dashboard_web.py` — Flask Dashboard
- Loopback auto-login (no token)
- LAN: token + CSRF
- One-click Send/Send All
- Real-time metrics

## Database Schema (Key Tables)

| Table | Purpose |
|-------|---------|
| `businesses` | Core business records |
| `research_runs` | Crawl sessions |
| `pages` | Crawled pages with content |
| `evidence` | Quotes + hashes |
| `candidate_issues` | Stage A output |
| `fix_recommendations` | Stage B-E output |
| `audit_snapshots` | Immutable Stage E record |
| `outreach_drafts` | Drafts awaiting send |
| `messages` | Sent/received emails |
| `conversations` | Threading |
| `replies` | Classified inbound |
| `impact_events` | Observed impact |
| `ai_request_log` | Every AI attempt |
| `audit_jobs` | Durable job queue |

## Key Invariants (Enforced by Code + Tests)

1. **No CSV** — SQLite only (`private/audit.db`)
2. **No fabricated results** — AI failures stop safely
3. **Discovery honest** — Only configured sources, no example.com
4. **Evidence-first** — Every fix grounded in observed evidence
5. **Drafts ≠ Sends** — Human click required
6. **No auto-send** — Daily prep only mirrors to Gmail Drafts
7. **Immutable snapshots** — Append-only, triggers enforce
8. **Rule-first replies** — Deterministic classification
9. **Impact honesty** — Only observed replies/bounces
10. **Gmail mirror honesty** — Stable Message-ID, missing tracked
11. **Delivery honesty** — `accepted` ≠ `delivered`
12. **Prompt injection resistance** — Content sanitized before prompts
13. **No private data in git** — `.env`, `private/`, `logs/`, `pdfs/` gitignored
14. **Preserve originals** — `originals/`, `index.html`, `audit-report.pdf` never overwritten
15. **Network safety** — SSRF protection, redirect validation, size caps

## AI Request Governance

| Cap | Default | Config |
|-----|---------|--------|
| Daily requests | 50 | `AUDIT_AI_DAILY_REQUEST_LIMIT` |
| Per business | 7 | `AUDIT_AI_MAX_REQUESTS_PER_BUSINESS` |
| Output repairs | 1 | `AUDIT_AI_MAX_OUTPUT_REPAIRS` |
| Cost/business | $0 (disabled) | `AUDIT_AI_MAX_COST_PER_BUSINESS` |
| Daily budget | $0 (disabled) | `AUDIT_AI_MAX_DAILY_BUDGET` |

Every provider attempt logged in `ai_request_log` with: stage, model, tokens, cost, latency, error.

## Outreach Caps

| Cap | Default | Config |
|-----|---------|--------|
| Total/day | 5 | `AUDIT_MAX_OUTREACH_PER_DAY` |
| Cold/day | 3 | `AUDIT_MAX_COLD_OUTREACH_PER_DAY` |
| Replies/day | 5 | `AUDIT_MAX_REPLIES_PER_DAY` |

Cold backlog waits for next day. Replies have separate cap.

## Testing Philosophy

- **Fully isolated**: `tests/conftest.py` redirects `private/` to temp dirs
- **Mock providers**: AI and email mocked
- **Offline discovery**: No live network calls
- **Blocked live HTTP**: `requests.get` patched to fail
- **No real email sent**: IMAP/SMTP stubbed
- **CI runs**: Same suite + byte-compilation + flake8 + mypy

## Extending the System

### Add a New Discovery Source
1. Add to `AUDIT_DISCOVERY_SOURCES` JSON in `.env`
2. Or extend `src/discovery.py` with new source type

### Add a New QC Stage
1. Add prompt to `ai_training/prompts/`
2. Add schema to `ai_training/schemas/`
3. Extend `src/quality_control.py` pipeline

### Add a New PDF Section
1. Modify `src/pdf.py` template
2. Update `src/snapshots.py` to include new data

### Add a New Reply Classification
1. Extend `src/conversations.py` rule-first logic
2. Add test in `tests/test_conversations.py`

## Monitoring & Debugging

```bash
# AI usage
python3 -m src.app requests

# Job queue
python3 -m src.app dashboard  # shows in dashboard too

# Business dossier (full history)
# Click business name in dashboard → /business/<id>

# Database inspection
sqlite3 private/audit.db ".schema"
sqlite3 private/audit.db "SELECT * FROM businesses WHERE status='audited';"
```

## Common Issues

| Symptom | Likely Cause |
|---------|--------------|
| "Daily cold outreach limit reached" | Cap of 3/day hit, waits for midnight UTC |
| "No contact channel" | Qualification couldn't find email/form |
| "Stage C rejected fix" | Reviewer found fatal flaw |
| "Recheck not confirmed" | Live page changed, issue no longer exists |
| "PDF QA failed" | WeasyPrint rendering issue |
| "Gmail mirror missing" | Draft deleted in Gmail without sending |

## Security Notes

- `.env` never committed (gitignored)
- Email passwords never logged
- Dashboard: loopback = auto-login, LAN = token + CSRF
- SSRF protection blocks private IPs by default
- No credentials in database
- Gmail app passwords only (not main password)