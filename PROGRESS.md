# PROGRESS.md — Handover Document

Snapshot collected: **2026-12-20T02:12:26Z** (UTC) from `/home/enzputim/auditing-business`.
This document records the repository state observed during the hardening session.
It is a handover aid, not proof: the next session must independently verify every
claim below.

---

## 1. PROJECT OVERVIEW

### Purpose
A persistent, SQLite-backed small-business website audit and relationship
management system. It discovers small independent businesses from configured
public sources and optional search, researches their websites, derives real
customer-journey issues grounded in observed evidence, develops and verifies
practical fixes through a five-stage AI quality-control pipeline, drafts
personalised outreach for human approval, tracks replies, and generates
business-specific audit PDFs when requested.

### Intended architecture
- **Source of truth:** SQLite database at `private/audit.db` (schema
  `SCHEMA_VERSION = 13`; version stored in `meta.schema_version`).
- **CLI:** `python3 -m src.app <command>` (`src/app.py`).
- **Data layer:** `src/db.py` + `src/repositories.py`.
- **Discovery / qualification / research:** `src/discovery.py`,
  `src/qualification.py`, `src/research.py`, with network safety in `src/net.py`.
- **AI / quality control:** `src/ai.py` (OpenCode/OpenRouter/mock providers,
  schema validation, retries, budget, prompt-injection handling) and
  `src/quality_control.py` (five stages: researcher → strategist → adversarial
  reviewer → independent fresh recheck → final selection of max 3 fixes).
- **Outreach / email / conversations:** `src/outreach.py`,
  `src/email_provider.py` (read-only IMAP sync + SMTP send; mock/none providers),
  and `src/conversations.py`.
- **PDF and portfolio:** `src/pdf.py` (WeasyPrint rendering + pypdfium2 QA +
  pypdfium2/Pillow visual checks), `src/portfolio.py` (verified metrics and
  review-only preview; never auto-publishes).
- **Operations:** `src/automation.py` (locked, idempotent daily routine),
  `src/backup.py` (SQLite backup API + validated restore),
  `src/dashboard_web.py` (Flask control panel), `src/config.py`.
- **Scheduling:** cron is the intended single authoritative scheduler.
- **Private outputs:** database, generated PDFs, emails, screenshots, logs and
  backups live under gitignored `private/`.

### Main workflows and expected behaviour
1. **Discovery** reads operator-configured `AUDIT_DISCOVERY_SOURCES` and/or Bing
   HTML search (depending on settings), rejects placeholder sources, deduplicates
   by registrable domain (multi-part-TLD aware), and persists candidates as
   `new` businesses. Offline mode (`AUDIT_DISCOVERY_OFFLINE=true`) makes no live
   requests and says so.
2. **Qualification** checks small/independent evidence, business size signals,
   website reachability/content, and a public contact channel; rejected records
   remain with reasons.
3. **Research** crawls bounded same-site pages (robots.txt, delay, nested
   sitemaps, depth/limit), persists page content/evidence, optionally records
   browser screenshots, and notes limitations honestly.
4. **Quality control** requires evidence-grounded issues, practical fixes,
   adversarial review, a fresh live recheck, and final selection. Malformed AI
   output or failures stop safely; nothing is invented.
5. **Outreach** creates a personalised draft for an approved fix with resolved
   recipient. Draft is submitted for approval. **Approve** only records the
   decision; **Send Approved** is a separate explicit action. Daily limits,
   DNC, provider configuration, recipient validation and attachment containment
   are enforced. Provider/SMTP acceptance is recorded as `accepted`, never as
   guaranteed delivery.
6. **Inbox sync** reads messages read-only via the configured provider, dedupes
   by provider message ID, matches threads/businesses, classifies replies
   (interest, questions, PDF requests, refusals, bounces, automated/out-of-office,
   unclear), adds DNC on refusal, and creates approval-queue reply drafts. It
   never auto-sends.
7. **PDF generation** requires approved fixes and business-specific evidence,
   revalidates live evidence by default, writes versioned files under
   `private/pdfs/`, runs QA and records status.
8. **Automation** runs the daily stages under an in-process + file lock, persists
   run state, recovers stale `started` runs, isolates failures and reports
   honest offline/unconfigured statuses. Outreach creation never sends email.
9. **Backup/restore** uses SQLite's backup API, integrity checks, atomic
   replacement and restore validation.
10. **Dashboard** provides token-authenticated, CSRF-protected controls; default
    bind is `127.0.0.1:5000`; LAN exposure requires explicit opt-in.

### Important safety constraints
- Never send real email during testing or handover without explicit human
  authorization.
- Never connect to the live inbox or run live discovery/AI calls as a casual
  test (the current `.env` has live provider settings; see Sections 5 and 6).
- Never publish the portfolio or modify the preserved public assets.
- Never overwrite `originals/audits/*.pdf`, `index.html`, or `audit-report.pdf`.
- Never commit `.env`, `private/`, contact data, correspondence, tokens or DBs.
- No fabricated findings, placeholder discovery sources, or copied placeholder
  PDFs.
- Do not treat approval as sending; sending requires the separate approved-send
  action.
- Preserve private snapshots/backups before destructive operations.

---

## 2. GIT AND WORKING TREE

### Current branch and commits (verified locally)
- Current branch: **`hardening/senior-audit`**
- Baseline / current HEAD / `main` all point to:
  `38bc70b51c4a45b7b3b57cccb07ecc83c6d96dcc`
- Commit subject: `Complete AI-powered small-business audit and relationship-management system`
- Commit date: `2026-12-19 21:52:26 -0300`
- **No new commits have been made.** `HEAD == main == baseline`.
- `git diff --stat main..HEAD` is empty.
- `main` was verified to still point to the baseline commit hash. No tracked
  branch differences exist; all hardening changes are uncommitted in the working
  tree.

### Complete `git status --short --untracked-files=all`
At inspection time (before this `PROGRESS.md` was created):

```
 M .github/workflows/daily_audit.yml
 M .github/workflows/test.yml
 M AGENTS.md
 M README.md
 M scripts/start-audit.sh
 M src/ai.py
 M src/app.py
 M src/automation.py
 M src/backup.py
 M src/config.py
 M src/conversations.py
 M src/dashboard_web.py
 M src/db.py
 M src/discovery.py
 M src/email_provider.py
 M src/outreach.py
 M src/pdf.py
 M src/portfolio.py
 M src/qualification.py
 M src/quality_control.py
 M src/repositories.py
 M src/research.py
 M tests/conftest.py
 D tests/test_audit_system.py
?? .flake8
?? pyproject.toml
?? requirements-dev.txt
?? requirements.txt
?? src/net.py
?? tests/__init__.py
?? tests/helpers.py
?? tests/test_core.py
?? tests/test_e2e.py
?? tests/test_workflow.py
```

After this document is written, `PROGRESS.md` is also an untracked file
(`?? PROGRESS.md`).

### Staged / unstaged / untracked
- **Staged changes:** none (`git diff --cached --name-status` produced no output).
- **Unstaged modified (23 files):**
  `.github/workflows/daily_audit.yml`, `.github/workflows/test.yml`, `AGENTS.md`,
  `README.md`, `scripts/start-audit.sh`, `src/ai.py`, `src/app.py`,
  `src/automation.py`, `src/backup.py`, `src/config.py`, `src/conversations.py`,
  `src/dashboard_web.py`, `src/db.py`, `src/discovery.py`,
  `src/email_provider.py`, `src/outreach.py`, `src/pdf.py`, `src/portfolio.py`,
  `src/qualification.py`, `src/quality_control.py`, `src/repositories.py`,
  `src/research.py`, `tests/conftest.py`.
- **Deleted tracked file:**
  `tests/test_audit_system.py` (740 lines).
- **Untracked files:**
  `.flake8`, `pyproject.toml`, `requirements-dev.txt`, `requirements.txt`,
  `src/net.py`, `tests/__init__.py`, `tests/helpers.py`, `tests/test_core.py`,
  `tests/test_e2e.py`, `tests/test_workflow.py` (plus `PROGRESS.md` after
  creation).

### Additional working-tree observations
- `git diff --check` was clean (exit 0) at the last verification.
- `private/` is gitignored. It currently contains `private/audit.db` (364,544
  bytes), `private/backups/`, empty `private/pdfs/` and empty
  `private/screenshots/`.
- `private/audit.db` read-only inspection showed schema metadata
  `meta.schema_version = 13`, 26 tables, **1 business**, **0 outreach_drafts**
  and **0 outbound_messages**.
- `private/backups/` currently includes:
  - `pre-hardening-audit.db.bak`
  - `index.html.pre-hardening.snapshot`
  - `audit.db.20261219-234616.bak`
  - `audit.db.20261219-234617.bak`
- `private/.dashboard_token` and `private/.dashboard_secret` do **not** exist
  yet. A live dashboard startup will generate them under `private/` unless
  `AUDIT_DASHBOARD_TOKEN` is configured.
- Legacy ignored-on-disk files from the superseded implementation still exist
  under `agents/`, `scripts/run_daily.sh`, `scripts/update_log.py` (not tracked
  by git; `.gitignore` ignores `agents/` and all `scripts/` except
  `scripts/start-audit.sh`). Do not invoke them; they retain old CSV/copied-PDF
  behaviour.
- `opencode.json` has `"automations": []`.

---

## 3. IMPLEMENTATION STATUS

### Major modules and responsibilities

| Module | Lines | Responsibility / current status |
|--------|------:|---------------------------------|
| `src/__init__.py` | 1 | Package marker. |
| `src/config.py` | 175 | Loads `.env` and constructs `CONFIG` dataclass (paths, discovery, AI, email, automation, dashboard, outreach/PDF/portfolio limits). Implemented. |
| `src/net.py` | 219 | New SSRF-safe fetch layer: URL scheme/credentials/placeholder/private-host validation, DNS address checks, redirect validation, response size cap, `FetchResult`, `UnsafeURLError`. Implemented and unit-tested. |
| `src/db.py` | 541 | SQLite connection, schema v13, migrations, foreign keys, transactions. Implemented and migration-tested. |
| `src/repositories.py` | 1634 | Data-access functions for businesses, pages/evidence, research runs, fixes, reviews/rechecks, outreach/approvals/outbound, inbox/conversations/DNC, PDF audits, automation/daily summaries, metrics/events. Implemented. |
| `src/discovery.py` | 557 | Configured directory sources, Bing HTML parser, web-search discovery, offline mode, placeholder rejection, domain/identity dedup, candidate ingest. Implemented; live network not end-to-end verified in this pass. |
| `src/qualification.py` | 353 | Strict small/independent qualification, chain/corporate word-boundary signals, homepage fetch/contact checks, rejection reasons/confidence/status. Implemented. |
| `src/research.py` | 742 | Bounded crawler, robots.txt, request delay, nested sitemap traversal, offsite redirect protection, page persistence/evidence, contact contradictions, optional lazy Playwright browser renderer/screenshots with honest fallback. Core crawler implemented; real Playwright unavailable. |
| `src/ai.py` | 744 | Provider abstraction (`OpenCodeProvider`, `OpenRouterProvider`, `MockProvider`), Basic auth for OpenCode, model payload handling, retries/backoff/timeouts, JSON extraction, schema validation, budget checks via `ai_usage`, untrusted-content sanitization/wrapping. Implemented; live providers not verified. |
| `src/quality_control.py` | 1041 | Five-stage pipeline; evidence grounding filters, reviewer, fresh recheck fetch, selection max 3, persistence of candidates/reviews/rechecks/approved fixes, safe failures. Implemented and mock-tested. |
| `src/outreach.py` | 655 | Recipient resolution, personalised drafting, active-draft idempotency, submit/approve/reject, reply drafts, DNC enforcement, guarded `send_approved_draft`, daily limit, attachment path containment, provider result records, ambiguous-submission protection. Implemented and mock-tested. |
| `src/email_provider.py` | 507 | Abstract provider, `ImapSmtpProvider` (read-only IMAP sync, SMTP with TLS/login/starttls, headers/threading/attachments), `MockEmailProvider`, `NoneProvider`, status reporting. Implemented; live not verified. |
| `src/conversations.py` | 765 | Inbox sync/dedup, business/thread matching, automated/bounce/refusal classification, `ReplyClassifier` with manual-review fallback, DNC on refusal, reply-draft routing, PDF request generation and attachment handling. Implemented and mock-tested. |
| `src/pdf.py` | 810 | Approved-fix HTML, traceability (fix/issue/evidence/page/snapshot), revalidation fetch, versioned private filenames, sanitization, WeasyPrint rendering, pypdfium2/Pillow QA and persistent QA status. Implemented and tested locally with installed dependencies. |
| `src/automation.py` | 430 | Daily routine stages, in-process + `fcntl.flock` lock, stale run recovery, error isolation/`partial_failure`, persistent runs/summaries, timezone-aware reports, honest offline/unconfigured stage statuses, cron-only scheduling helpers (`schedule_via_opencode` returns None). Implemented and mock-tested. |
| `src/backup.py` | 209 | Backup API snapshot, integrity check, atomic replace, unique restricted backup files; restore validates backup, snapshots live DB, removes WAL/SHM, restores and migrates. Implemented and tested. |
| `src/portfolio.py` | 123 | Conservative DB-derived metrics, preview HTML under `private/`, diff vs current `index.html`, snapshot helper, never publishes/overwrites public page. Implemented and tested. |
| `src/dashboard_web.py` | 736 | Flask app factory, token login/session, CSRF, security headers, localhost default/LAN warning, dashboard tables/actions, APIs, `/healthz`, `run()`. Implemented; test-client and one local smoke test passed. |
| `src/app.py` | 289 | CLI commands: `init-db`, `run-daily`, `dashboard`, `discover`, `qualify`, `research`, `qc`, `outreach`, `pdf`, `sync-inbox`, `schedule`, `backup`, `restore`, `portfolio`, `snapshot`, `web`. Implemented and smoke-tested. |

### Features implemented
- Evidence-first five-stage AI QC with safe failure and max-three selection.
- Configurable discovery sources, Bing parser, offline mode, placeholder
  rejection and domain/identity dedup.
- Qualification evidence/reasons, deep bounded research with robots/sitemap/
  contradiction/screenshot hooks.
- SQLite migrations/constraints/FKs/transactions; consistent backup and
  validated restore.
- Outreach approval/send separation, DNC, idempotency, daily limits, provider
  abstraction, threading headers, bounce/automated/refusal/PDF-request routing.
- Business-specific versioned PDFs with traceability, revalidation and QA.
- Token/CSRF-protected localhost-default dashboard with LAN warning.
- Cross-process locked, idempotent automation with stale-run recovery and honest
  stage statuses.
- Conservative portfolio metrics/preview, cron-only scheduler, CI/test config
  and isolated test suite.

### Features partially implemented or implemented but not live-verified
- **Live AI providers:** code exists for OpenCode and OpenRouter, but live calls
  have not been verified in this environment. Mock provider is used by tests.
- **Live email:** IMAP/SMTP implementation and mocked/stubbed tests exist, but no
  real inbox sync or SMTP send has been performed.
- **Live discovery:** Bing parser/source logic exists and is mock-tested; no
  `AUDIT_DISCOVERY_SOURCES` entries are configured in `.env`, and live
  end-to-end discovery was not run.
- **Browser rendering/screenshots:** code lazily uses Playwright if available;
  the `playwright` Python module is currently missing, so runtime correctly
  falls back to HTTP-only inspection and records limitations. Screenshot
  capture only tested with a fake browser.
- **OpenCode native automation:** disabled in code; previously removed from the
  local OpenCode service during the hardening session (reported; not re-queried
  during this handover pass).
- **CI:** workflows updated/configured but not executed on GitHub in this pass.

### Features intentionally not implemented
- No automatic email sending without human approval + explicit Send Approved
  action.
- No automatic profile publishing; portfolio is preview-only and
  `AUDIT_PORTFOLIO_PUBLISH` must remain false.
- No placeholder/fake businesses, sources, findings or copied PDFs.
- No full Public Suffix List dependency; domain normalisation uses a built-in
  common multi-part suffix set.
- No single-branch "whole internet" guarantee beyond configured sources/search
  and bounded crawling.

### Known limitations
- Current environment lacks `playwright`, `flake8` and `mypy`.
- Live external services cannot be validated without credentials/balance/network
  access and explicit authorization.
- Legacy ignored files (`agents/`, `scripts/run_daily.sh`, `scripts/update_log.py`)
  remain on disk and are dangerous if manually run; they are not part of `src/`.
- `.env` has live email/discovery settings enabled (see Sections 5 and 6); be
  careful running `run-daily` or `web` against the real `private/` directory.
- The current real database has one business and no sent messages; this is not
  a fully populated production dataset.
- No commit has been created yet; all hardening work is uncommitted.

---

## 4. TESTING

### Exact commands and observed results during hardening session
Commands were executed with `workdir=/home/enzputim/auditing-business`:

1. `python3 -m compileall -q src tests`
   - Result: **exit 0** (no output), marked `COMPILE_OK` in session.
2. `python3 -m pytest tests/ -q`
   - Final recorded run: **`80 passed in 4.98s`**.
   - Earlier baseline before hardening (old suite): **34 passed, 1 warning in 125.59s**
     (old suite had slow/network-dependent behavior).
3. Test collection re-checked during this handover snapshot:
   `python3 -m pytest tests/ --collect-only -q`
   - **`80 tests collected in 0.96s`** (29 in `tests/test_core.py`, 48 in
     `tests/test_workflow.py`, 3 in `tests/test_e2e.py`).
4. Dashboard smoke test earlier in session:
   started `python3 -m src.app web` with temporary `AUDIT_PRIVATE_DIR`, port
   `5099`, host `127.0.0.1`, temporary token; polled
   `http://127.0.0.1:5099/healthz`; result **`DASHBOARD_SMOKE_OK`**; process
   terminated afterwards. This smoke test was **not re-run** during this
   handover pass.
5. Preserved-asset hashes re-checked at snapshot time:
   `sha256sum -c /tmp/opencode/audit-baseline/hashes.txt`
   - **18/18 OK** (16 original PDFs + `index.html` + `audit-report.pdf`).
6. `git diff --check` — clean/exit 0 (last run in hardening verification; not
   re-run after `PROGRESS.md` creation).
7. `python3 -m src.app schedule` and read-only local checks:
   reported cron authoritative / OpenCode native disabled; DB meta schema
   version 13.

### Test files and genuine coverage
- `tests/conftest.py`: autouse isolation fixture redirects `CONFIG.private_dir`,
  DB/PDF/email/backup/log/screenshot paths to temp dirs, forces mock AI/email
  providers and offline discovery, blocks live `src.net.requests.get`.
- `tests/helpers.py`: fixture builders, `FakeHTTP`, `NoBrowser`,
  `FakeScreenshotBrowser`, minimal PNG, `StubClassifier`.
- `tests/test_core.py` (29 tests):
  - SSRF/URL validation: schemes, private/loopback hosts, DNS resolution, URL
    credentials, placeholder URLs, safe redirect blocking, response size cap.
  - Domain normalisation including multi-part TLDs.
  - Discovery configured-source parsing/rejection of placeholders, offline
    no-request mode, configured source discovery/dedup, mocked web search,
    Bing HTML/redirect parsing.
  - Qualification acceptance, chain word-boundary rejection, unreachable/parked/
    tiny/no-contact rejection, missing small-independent evidence, stored
    homepage use without silent pass, contact-page fetch path, `qualify_all`
    scope.
  - Research crawling beyond homepage, content persistence, robots.txt,
    nested sitemap index, crawl delay, offsite redirects, successful-page
    counting, cross-page phone/email contradictions, screenshot capture with
    fake browser, browser failure fallback, unavailable renderer reporting.
  - DB init idempotency/FKs/constraints and migration v12→v13 dedup/version
    enforcement.
- `tests/test_workflow.py` (48 tests):
  - AI schema validation/JSON extraction, mock provider missing-response
    safety, budget caps, OpenCode auth/model payload/retry/non-retry behavior,
    prompt-injection sanitation/wrapping, timeout retryable behavior.
  - QC full pipeline with evidence, uninspected/ungrounded/confirmed filters,
    reviewer rejection, fresh-recheck failure/downgrade, selection
    duplicate/unknown/over-limit rejection, malformed/failing stage safe stop,
    recheck AI failure rejection.
  - Outreach grounding/personalisation/idempotency, unapproved fix/no recipient/
    DNC blocking, approval-vs-send separation, send failure/retry, ambiguous
    submitted non-resend, DNC at approval/send, daily/provider limits,
    attachment confinement, recipient precedence/contact fallback.
  - IMAP/SMTP config and send-disabled state, SMTP headers/threading/attachment
    and accepted-only behavior, refusal/exception handling.
  - Email/conversation bounce/out-of-office/automated signals, positive reply
    approval draft without send, unclear/classifier failure manual review,
    refusal DNC idempotency and future blocking, bounce marking outbound
    bounced, thread matching via `In-Reply-To`, PDF request routing and
    attachment generation, failed QA avoiding PDF attachment, unmatched
    positive manual review, unconfigured sync honesty.
  - PDF approved-fix requirement, business-specific traceability, versioning/
    no-overwrite, revalidation failure/success, QA missing-file/outside-private
    detection.
  - Dashboard auth redirect, token login, security headers, CSRF enforcement,
    POST-only actions, separate approve/send with mock provider, localhost
    default and LAN warning.
  - Automation offline run/persistent state, cross-process lock/stale-run
    recovery, stage failure isolation, outreach idempotency/no-send, cron-only/
    OpenCode-disabled scheduler.
  - Backup/restore roundtrip and invalid-backup rejection; conservative
    portfolio metrics; preview never overwrites `index.html`; events/logs no
    email password/AI key leakage; secret file permissions.
- `tests/test_e2e.py` (3 tests):
  - Full mocked E2E: discovery ingest → qualification → research → five-stage
    QC → automation draft creation → approval → explicit mock send → threaded
    PDF-request inbox reply → reply draft with QA PDF → explicit reply send →
    bookkeeping/metrics/events.
  - Directory HTML extraction/ingest dedup and placeholder/social filtering.
  - CLI smoke commands (`init-db`, `schedule`, `dashboard`, offline `discover`,
    `backup`, `snapshot`, unknown command exit 1).

### Tests not run / unavailable checks
- **No live-network, live-AI, live-IMAP, live-SMTP, live-discovery end-to-end
  tests were run.**
- `flake8` and `mypy` are **not installed locally** (`No module named flake8` /
  `No module named mypy`). No local lint/type check result exists.
- GitHub Actions workflows were not executed here; CI status is unverified.
- Playwright browser tests were not run for real; only fake renderer paths.
- This `PROGRESS.md` addition itself was not followed by a full test re-run (it
  is a documentation-only change).
- Exact mapping of the 44 test cases from the original brief was not
  independently re-audited in this handover pass; only the 80 collected tests
  and their coverage areas above were inspected.

### Why `tests/test_audit_system.py` was replaced
- Baseline file (740 lines, 35 `def test_...` definitions with two duplicate
  names, yielding 34 collected tests) targeted obsolete pre-hardening APIs and
  had slow/network-dependent behavior (baseline runtime ~125.59s). Keeping it
  would have failed against the rewritten modules and risked live network calls.
- It was deleted and replaced with the isolated 80-test suite above.
- **Coverage potentially lost:** old test scenario names included
  `test_counter_evidence_removes_finding`, `test_database_survives_restart`,
  standalone `test_portfolio_diff_review`, `test_portfolio_snapshot`, and
  duplicate-named scheduler/backup variants. Equivalent behavior is partially
  covered by new tests (reviewer rejection/ungrounded filtering, DB migration/
  idempotency, CLI snapshot smoke and assertions inside portfolio metrics/E2E
  tests), but not every old test exists 1:1. Treat this as an area for
  independent coverage review.

---

## 5. INTEGRATIONS

### OpenCode (AI provider)
- Current `.env` non-secret setting: `AUDIT_AI_PROVIDER=opencode`.
- `AUDIT_OPENCODE_PASSWORD` is **not present** in `.env`
  (`CONFIG.opencode_password` empty); `~/.config/opencode/service.json` exists
  on disk (existence verified; contents **not** read or reproduced).
- `opencode.json` has empty `automations` array.
- During the earlier hardening session, reported probes indicated OpenCode
  availability failed (balance/502) and the OpenCode native automation entry
  was deleted via local API (subsequent list was empty). Those external/local
  service calls were **not re-run in this handover pass**.
- Code path supports Basic auth from env or local service config; unit tests
  exercise OpenCode auth/model payload/retry logic with fakes. No live AI call
  verified.

### OpenRouter (AI fallback)
- Key presence verified: `AUDIT_OPENROUTER_API_KEY` is set in `.env`
  (value deliberately not printed); `AUDIT_OPENROUTER_BASE_URL` key is present.
- Earlier probe reported HTTP 403 budget exhaustion; **not re-tested now**.
- Shared provider layer tests cover schema/JSON/retry/budget; no live fallback
  completion verified in this pass.

### Discovery configuration and live verification
- `.env` does **not** currently contain `AUDIT_DISCOVERY_SOURCES`
  (`CONFIG.discovery_sources_json == ""`).
- Current settings: `AUDIT_DISCOVERY_WEB_SEARCH` defaults enabled
  (`CONFIG.discovery_web_search_enabled == True`), `discovery_offline == False`.
- No live discovery run was performed in this handover pass (and none was
  verified end-to-end earlier beyond a reported Bing HTTP reachability probe).
- Unit tests use mocked HTTP/search results and offline mode only. Live
  discovery should be treated as unverified and potentially network-active.

### Email configuration and live verification
- Current `.env` settings (non-secret values inspected):
  - `AUDIT_EMAIL_PROVIDER=imap_smtp`
  - `AUDIT_EMAIL_SEND_ENABLED=true`
  - `AUDIT_EMAIL_SMTP_HOST=smtp.gmail.com`
  - `AUDIT_EMAIL_IMAP_HOST=imap.gmail.com`
  - Email address/name and password keys exist in `.env` (actual values not
    exposed in this document).
- **No live inbox sync or SMTP send was performed during hardening/handover.**
  Database currently shows 0 `outreach_drafts` and 0 `outbound_messages`.
- Email logic was tested via `MockEmailProvider` and fake SMTP classes,
  including headers/threading/attachments and accepted-only semantics.
- Risk: because `.env` enables `imap_smtp` with send enabled, running the real
  daily routine or clicking explicit send against the real config could reach
  Gmail. Do not run live paths casually.

### Playwright status
- `playwright` Python module: **MISSING** (`importlib.util.find_spec` returned
  None).
- `requirements.txt` lists `playwright>=1.44`, but browsers/module are not
  installed in this environment.
- Research uses a lazy renderer and safely reports fallback/limitations;
  screenshot tests use `FakeScreenshotBrowser`.
- Available and verified local modules: `weasyprint`, `pypdfium2`, `PIL`,
  `flask`, `requests`, `bs4`, `pytest`.

### Dashboard status
- Default config: `AUDIT_DASHBOARD_HOST=127.0.0.1`, port `5000`.
- `AUDIT_DASHBOARD_TOKEN` is not configured in `.env`; first real startup
  generates `private/.dashboard_token` (currently absent). `private/.dashboard_secret`
  also currently absent.
- Token login, CSRF, security headers, localhost/LAN warning and separate
  approve/send actions are covered by Flask test-client tests.
- Earlier temporary smoke test started a real local Flask server on
  `127.0.0.1:5099` with temp private dir and verified `/healthz`; **no persistent
  dashboard server is currently running** (process check found none). The real
  dashboard was not left running.

### Cron configuration (verified current crontab)
Cron daemon is running (`/usr/sbin/cron -f`, PID observed `237` at snapshot).
Exact crontab lines:

```cron
# Small-business audit — auto-start on boot
@reboot cd /home/enzputim/auditing-business && /home/enzputim/auditing-business/scripts/start-audit.sh >> private/logs/startup.log 2>&1

# Daily run at 09:00 Europe/London
CRON_TZ=Europe/London
0 9 * * * cd /home/enzputim/auditing-business && python3 -m src.app run-daily >> private/logs/cron.log 2>&1
```

- Config values: `AUDIT_AUTOMATION_SCHEDULER=cron`,
  `AUDIT_AUTOMATION_CRON=0 9 * * *`, `AUDIT_AUTOMATION_TZ=Europe/London`.
- `scripts/start-audit.sh` loads `.env`, runs `python3 -m src.app init-db`,
  runs `python3 -m src.app run-daily`, starts `python3 -m src.app web` in the
  background logging to `private/logs/dashboard.log`, waits for
  `http://127.0.0.1:${PORT}/healthz`, prints token/LAN instructions, optionally
  opens browser if `DISPLAY` and `xdg-open` exist, and traps termination.
- Beware: executing the cron `run-daily` command against the current real
  `.env` may perform live discovery search, live AI calls (if configured), and
  read-only IMAP sync attempts. It does not auto-send outreach, but it is an
  external-service action; confirm authorization before running it.

### CI status
- `.github/workflows/test.yml`: configured to run on push/PR/workflow_dispatch
  with mock/offline env, install system WeasyPrint/Pillow deps, install
  `requirements-dev.txt`, compile Python, run pytest; separate quality job
  installs flake8/mypy and runs error-only flake8 gate plus advisory mypy.
- `.github/workflows/daily_audit.yml`: configured daily offline test run at
  09:00 UTC with mock/offline env and same deps.
- **Neither workflow has been executed/verified on GitHub in this session.**
  Local flake8/mypy are unavailable; only compileall/pytest local results exist.

---

## 6. SECURITY AND DATA SAFETY

### Email sending safeguards
- `draft_outreach` / reply draft creation does not send; drafts start `draft`/
  `awaiting_approval`.
- `approve_draft` only records approval; it rejects non-awaiting/unapproved
  states and DNC; it does not create outbound messages or call provider.
- `send_approved_draft` separately requires `status='approved'` plus approved
  approval record, configured provider, send capability, DNC check, daily limit,
  valid recipient and attachment path inside `CONFIG.private_dir` and existing.
- Outbound records track `submitted`/`accepted`/`failed`/`delivered`/
  `bounced`; SMTP acceptance is `accepted` with no `delivery_confirmed` claim.
- Ambiguous already-`submitted` messages are returned as `already_submitted`
  and never auto-resent.
- Automation outreach stage only creates/submits drafts; tests assert no
  `outbound_messages` and `messages_sent_today == 0`.
- Risk noted: real `.env` has `AUDIT_EMAIL_SEND_ENABLED=true`; explicit Send
  Approved could reach real SMTP if Gmail credentials work.

### Do-not-contact (DNC) safeguards
- DNC table enforces unique business/channel with idempotent writes.
- DNC blocks draft creation, approval (current draft rejected) and sending.
- Refusal/no-further-contact classification adds DNC; repeat refusal remains
  one row; positive replies after DNC do not create reply drafts.
- Covered by multiple workflow tests.

### Dashboard authentication and CSRF
- Every route except `/login` and `/healthz` requires an authenticated session
  (or matching token via `X-Dashboard-Token`, query or form token; GET query
  token is stripped with redirect after establishing session).
- Token comparison uses `hmac.compare_digest`; session cookie is HTTP-only,
  SameSite=Lax, `SESSION_COOKIE_SECURE=False` for localhost HTTP.
- State-changing methods (`POST`, `PUT`, `PATCH`, `DELETE`, except `/login`)
  require `X-CSRF-Token` or form `csrf_token` matching session token; API
  failures return 403 JSON, page failures abort 403.
- Security headers added: nosniff, frame deny, no-referrer, CSP, no-store for
  non-health routes.
- Default host is loopback; non-loopback shows UI warning and logs startup
  warning. LAN mode is opt-in but plain HTTP (risk on untrusted networks).
- Token/secret files generated under private with restricted mode tested;
  currently absent in real private dir. API POST routes are authenticated and
  CSRF-protected; tests cover auth/CSRF/headers/action separation.

### Network and SSRF protections
- `src/net.py` validates URL schemes, rejects credentials in URL and
  placeholder hosts, checks DNS resolved addresses against private/loopback/
  link-local/reserved ranges unless `CONFIG.allow_private_network` is explicitly
  enabled, validates redirects hop-by-hop, caps response size (5 MB class cap per
  implementation/tests), and records safe failures.
- Discovery URL validation/source rejection; research bounds crawl depth/pages
  and avoids offsite redirects; PDF revalidation uses same safe fetch layer.
- Tests cover unsafe schemes, private host blocking, DNS resolution checks,
  redirect blocking, and placeholder detection. Live network behavior not
  tested end-to-end.

### Secret handling
- `.env`, `private/`, `data/`, `emails/`, `logs/`, `pdfs/` are gitignored.
- Credentials read from environment/`.env`; no credentials stored in source.
- Tests verify events/logs do not contain email password or AI keys, and
  generated dashboard token file has restrictive permissions.
- Avoid printing `.env` values or service config; this handover only inspected
  key names and boolean presence/non-secret hosts.

### Backup and restore
- `backup()` uses SQLite backup API to temp file, runs integrity validation,
  sets restricted permissions and atomically renames into `private/backups/`.
- `restore()` validates backup schema/integrity, snapshots current live DB,
  removes WAL/SHM, replaces live DB atomically and runs migrations.
- Tested roundtrip (create backups, restore older DB, invalid backup rejection
  without replacing live DB). Current backups include pre-hardening snapshot;
  do not test restore against the real DB without preserving/confirming a copy.

### Known risks / cautions
1. Current `.env` is live-configured (`imap_smtp`, send enabled, discovery web
   search enabled, discovery offline false, OpenCode provider selected) while
   live integrations are unverified. Avoid accidental `run-daily`, `sync-inbox`,
   `web` send actions or `discover` without authorization.
2. Real mailbox credentials and OpenRouter API key are present in `.env`; never
   print, commit, or paste them into documents/logs.
3. Legacy ignored scripts under `agents/` and `scripts/run_daily.sh` /
   `scripts/update_log.py` can copy `audit-report.pdf` or manipulate CSV; never
   run them.
4. `.env` dashboard token absent; first real dashboard startup creates private
   secret/token files; ensure file permissions/backups are not exposed.
5. `flake8`/`mypy` unavailable locally; CI not run. Type/lint errors could remain.
6. Test coverage has no live integration proof; mock paths passing does not
   prove external credentials, DNS, SMTP/IMAP, or AI service health.
7. The old test file deletion may have lost a few 1:1 scenarios (see Section 4).
8. Working tree uncommitted; accidental checkout/reset would discard hardening
   work. Preserve or commit only with user direction.

---

## 7. PRESERVED ASSETS

### Original 16 audit PDFs under `originals/audits/`
1. `Andrew Walker Ceramics — Website Review.pdf`
2. `Billy's Bikes — Website Review.pdf`
3. `Biscuit Clothing — Website Review.pdf`
4. `Black Fox Bindery — Website Review.pdf`
5. `Bob's Canvas Shop — Website Review (1).pdf`
6. `Insight Music School — Website Review (1).pdf`
7. `Jacksonville Pottery Studio — Website Review (1).pdf`
8. `Just In Cakes Co. — Website Review.pdf`
9. `Les Fleurs (Bristol) — Website Review.pdf`
10. `Mom's Pet Grooming — Website Review (1).pdf`
11. `Nibbles Ice Cream — Website Review (1).pdf`
12. `Safe Roads Driver Training — Website Review (1).pdf`
13. `St. Joseph Brazilian Jiu Jitsu & MMA — Website Review (1).pdf`
14. `Sunshine Locals — Website Review (1).pdf`
15. `The Clean Finatics Ltd. — Website Review (1).pdf`
16. `The Secret Kingdoms — Website Review (1).pdf`

Also preserved under `originals/`: `AUDIT_INDEX.md`, `README.md`.

### Public portfolio assets
- `index.html` — public portfolio report, preserved.
- `audit-report.pdf` — portfolio PDF, preserved.

### Methodology documents
- `AUDIT_PROCESS.md`
- `BUSINESS_FINDER.md`
- `FIX_STANDARDS.md`
- `.opencode/skills/.../SKILL.md` methodology skills (untouched in git status).

### Verification evidence
At snapshot time 2026-12-20T02:12:26Z:

```text
sha256sum -c /tmp/opencode/audit-baseline/hashes.txt
```

returned **OK for all 18 entries**:
- `index.html`
- `audit-report.pdf`
- all 16 `originals/audits/*.pdf`

`git diff --name-status HEAD -- originals index.html audit-report.pdf
AUDIT_PROCESS.md BUSINESS_FINDER.md FIX_STANDARDS.md` was empty (no tracked
changes). `find originals/audits -maxdepth 1 -type f -name '*.pdf' | wc -l`
returned `16`. Baseline hash file and snapshots remain at
`/tmp/opencode/audit-baseline/` (hashes + pre-work copies) and
`private/backups/pre-hardening-audit.db.bak`,
`private/backups/index.html.pre-hardening.snapshot`.

---

## 8. REMAINING WORK

### Prioritised unresolved issues
1. **Working tree is uncommitted and unverified by fresh session.**
   Review every change, ensure no accidental secrets/private files tracked, run
   full tests/compile and decide commit/patch strategy with user approval.
2. **Live external integration verification is absent.**
   AI (OpenCode/OpenRouter), live discovery, IMAP/SMTP, and Playwright browser
   rendering are not live-verified. Fail-safe/mock behavior works; production
   readiness is not established.
3. **Lint/type/CI verification missing.**
   Install/run flake8/mypy or execute CI; check full workflow YAML correctness.
   Current local compile/pytest results are good but do not substitute for CI.
4. **Coverage mapping against original 44-case brief.**
   Independently map requirements to tests and fill any gaps, especially old
   deleted test scenarios (`counter_evidence_removes_finding`,
   `database_survives_restart`, standalone portfolio diff/snapshot).
5. **Test isolation and accidental live-call risk.**
   Verify conftest blocks all live paths and that any new test cannot trigger
   real SMTP/IMAP/AI/discovery. Recheck `.env` flags before live runs.
6. **Legacy ignored files cleanup/documentation decision.**
   `agents/`, `scripts/run_daily.sh`, `scripts/update_log.py` remain on disk
   (ignored); decide whether to remove/archive/keep with explicit warning.
7. **Dashboard real startup/token flow.**
   Real `private/` has no token/secret yet; verify first startup creates
   restricted token, login/CSRF works, LAN warning and shutdown handling are
   acceptable; ensure no persistent stray server process.
8. **Live AI/email/discovery controlled test plan.**
   Use isolated temp private config and mock/test recipients first; only then
   consider production credentials and Gmail send enable with explicit approval.

### Areas requiring independent inspection
- Full diff of all 22 modified source/workflow/doc files and new `src/net.py`.
- Current `.env` key configuration and secret handling (do not print values).
- `src/air.py`/quality control/provider behavior, especially timeouts, budget,
  schema validation, prompt-injection sanitisation, and stage failure paths.
- Migration v13 correctness against both fresh DB and the existing
  `private/audit.db`; FK/index constraints; backup/restore consistency.
- Automation lock/recovery/idempotency and real cron interaction; whether
  `run-daily` could perform unintended live IMAP/discovery/AI calls with current
  `.env`.
- Discovery/qualification/research edge cases and live network safety.
- Outreach recipient/DNC/approval/send/attachment safeguards and provider
  acceptance semantics.
- Conversation threading/classification/bounce/DNC/PDF routing edge cases.
- PDF QA and revalidation behavior; preservation of originals/portfolio.
- Dashboard auth/CSRF/session/security headers/token file permissions.
- Whether all claims in this document match actual current files.

### Exact recommended next steps
1. Read this file, then independently run:
   ```bash
   git status --short --untracked-files=all
   git branch --show-current
   git rev-parse HEAD main
   python3 -m compileall -q src tests
   python3 -m pytest tests/ -q
   ```
2. Inspect `git diff` and untracked files; run `git diff --check`; confirm no
   secrets/private files are staged or added.
3. Verify preserved hashes against baseline snapshots (or recompute against a
   trusted baseline); confirm originals/index/audit-report unchanged.
4. Inspect `.env` only for key presence/non-secret settings; do not print
   passwords/keys; keep live send/sync/discovery disabled or use temp overrides
   until explicit authorization.
5. Run isolated dashboard smoke test with temp `AUDIT_PRIVATE_DIR` and token;
   ensure process is terminated.
6. Install/run `flake8`/`mypy` if available; inspect workflow commands and ensure
   CI expectations match installed tools.
7. Map the original 44-case brief to tests and add tests only if requested;
   check old deleted-test coverage gaps.
8. Perform controlled single-case integration verification for AI/discovery/
   email/browser using mocks/temp dirs first, then documented credentials only
   with user approval. Never send real email or publish portfolio without
   explicit instruction.
9. Only after verification, decide whether to commit changes on
   `hardening/senior-audit`; do not touch `main` baseline.

---

## 9. PREVIOUS ENGINEERING REPORT

The prior engineering report concluded **“Operational in controlled testing”**
and made the following claims. They are split by verification status.

### Independently verified in this repository/handover pass
- Branch `hardening/senior-audit`; HEAD/main/baseline all
  `38bc70b51c4a45b7b3b57cccb07ecc83c6d96dcc`; no commits made; all changes
  uncommitted (verified with git commands).
- 80 tests collected currently (verified with `pytest --collect-only`); final
  recorded test run was `80 passed in 4.98s` and `compileall` passed earlier in
  the same session (commands/results recorded; not re-run after this document
  creation).
- All 16 original PDFs, `index.html`, `audit-report.pdf` match baseline hashes
  (18/18 verified via `sha256sum -c` during snapshot).
- Cron crontab has exact `@reboot` start script and `CRON_TZ=Europe/London` +
  `0 9 * * * ... python3 -m src.app run-daily`; cron process present.
- Current `.env` contains `AUDIT_AI_PROVIDER=opencode`,
  `AUDIT_EMAIL_PROVIDER=imap_smtp`, `AUDIT_EMAIL_SEND_ENABLED=true`,
  SMTP/IMAP Gmail hosts, `AUDIT_AUTOMATION_SCHEDULER=cron`; no
  `AUDIT_DISCOVERY_SOURCES`, no dashboard token, no OpenCode password in
  `.env`; OpenRouter key present; local OpenCode service file exists.
- Local dependencies: weasyprint/pypdfium2/PIL/flask/requests/bs4/pytest
  available; playwright/flake8/mypy missing.
- Existing private DB meta schema version 13, 1 business, 0 outreach drafts,
  0 outbound messages; no persistent dashboard process found.
- Core code/modules and test files exist as described; docs list accurate
  workflows/configuration.

### Reported in prior session but NOT independently re-verified in this pass
- Earlier external probes: OpenCode unavailable (502/balance), OpenRouter 403
  budget, Bing HTTP 200 reachability. Do not treat as current proof.
- Earlier deletion of OpenCode native automation via local API returning 204 and
  subsequent empty list; not re-queried now. `opencode.json` and code/tests
  support disabled state.
- Earlier dashboard local-server smoke test (`DASHBOARD_SMOKE_OK`); not re-run
  in this handover pass (no persistent server running now).
- Claim that all 44 brief test cases were covered: not independently mapped in
  this pass; 80 tests exist across core/workflow/E2E categories.
- Claim that no real emails were sent/synced: database has 0 outbound messages
  and 0 drafts, and no live send/sync was executed in this handover pass; prior
  assertion is consistent but external mailbox state was not inspected.
- Prior claim of clean CI/lint quality is configured only; workflows not run
  and local flake8/mypy unavailable.

---

## 10. INSTRUCTIONS FOR THE NEXT SESSION

1. **Do not assume this document is accurate.** Treat every claim as a lead.
   Independently inspect the repository, inspect `git diff` and untracked files,
   read the relevant source/tests, and re-run verification commands yourself.
2. **Do not blindly trust the previous AI.** Confirm branch, commits, working
   tree, preserved hashes, test results, config key presence, cron lines, DB
   state and integration status from actual files/output.
3. **Respect safety boundaries:** do not commit, push, publish portfolio, send
   real emails, connect to a live inbox, call live AI/discovery services, or
   perform external actions unless the user explicitly authorizes it. Do not
   print or commit secrets/private credentials. Do not modify preserved assets.
4. **Use isolated temp config/private dirs and mock providers** for tests and
   smoke checks. Note current `.env` has live email/discovery settings and
   `AUDIT_EMAIL_SEND_ENABLED=true`; guard against accidental live side effects.
5. **Check for missing dependencies** (`playwright`, `flake8`, `mypy`) and report
   honestly what was and was not executable.
6. **When reporting status**, distinguish verified facts, commands actually run,
   and unverified/reported claims; choose a verdict based on evidence rather
   than assuming the previous “Operational in controlled testing” verdict still
   applies.
7. **Make no further changes** beyond the user's explicit request for this
   handover and any new work explicitly assigned by the next user.

---

## 11. INDEPENDENT HARDENING AUDIT — 2026-12-19

A fresh independent audit was performed against the working tree. Prior claims
in this document were treated as leads only, not proof. No commits, pushes,
real emails, live inbox connections, live AI/discovery calls, or portfolio
publishing were performed.

### Confirmed defects found and fixed
1. **`src/net.py` malformed URL crash (SSRF guard bypass of error contract):**
   URLs with non-numeric/out-of-range ports or malformed IPv6 brackets raised
   plain `ValueError` from `urlparse`/`.port` instead of `UnsafeURLError`, so
   `safe_get` propagated an exception instead of returning
   `FetchResult(ok=False, error="unsafe: ...")`. URL parsing/port validation is
   now wrapped as `UnsafeURLError`; DNS resolution errors are also normalised.
2. **`src/email_provider.py` IMAP sync read oldest 200 messages:** search result
   sequence numbers were sliced `[:200]`, ignoring newer mail once an inbox
   exceeds 200 messages. Changed to `[-200:]` (newest 200).
3. **`src/quality_control.py` Stage B swallowed total provider failure:** if
   every strategist AI call failed, the pipeline continued with zero fixes and
   marked the business `audited` / run `completed` success with only warnings.
   Stage B now raises `AIError` when candidate issues exist but no fix was
   created (testing/budget errors already stopped; incomplete/empty fixes are
   recorded in `stage_failures`). Also Stage D now wraps the stored evidence
   `observation` text (not a raw Python dict repr) and avoids a missing-issue
   attribute crash.
4. **`src/outreach.py` concurrent send race:** `send_approved_draft` checked
   draft status/outbound messages and the daily limit before inserting/sending
   without serialization, allowing concurrent threads/processes to duplicate-send
   the same draft or bypass `max_outreach_per_day`. Sends are now serialised by
   an in-process lock plus cross-process `fcntl.flock` on
   `private/outreach-send.lock` around the whole check-send-record transaction.
5. **`src/ai.py` prompt delimiter breakout:** untrusted website text could
   contain `</untrusted_evidence>` / `<untrusted_*>` tags and break out of or
   forge the wrapper boundaries. `sanitize_untrusted_text` now neutralises any
   `<...untrusted...>` delimiter-like tag before wrapping.
6. **`src/db.py` v13 migration failed on duplicate `generated_audits`:** the
   migration created a unique `(business_id, version)` index without first
   resolving pre-existing duplicates. The migration now renumbers duplicate audit
   rows to fresh versions above each business's maximum (preserving audit
   history instead of deleting it) before creating the unique index; idempotent
   on re-run.
7. **`src/discovery.py` ingest accepted unsafe website schemes; `discovery_mode` lied:**
   `ingest_candidates` now rejects non-http(s) schemes, malformed ports/URLs,
   and missing hostnames (schemeless hostnames normalise to `https://`), logging
   an event. `discovery_mode()` previously reported `offline` when automation
   was disabled even if configured directory sources would still make live
   requests; it now reports `offline` only when `discovery_offline` is set.
   Note: direct `ingest_candidates` still accepts `.example` placeholder hosts
   because the isolated test fixture helpers depend on them; `discover()` and
   configured sources still reject placeholders.
8. **`src/portfolio.py` snapshot lied when sources absent:** `snapshot_current`
   returned a non-existent path if `index.html`/`audit-report.pdf` were missing.
   It now raises `FileNotFoundError` when neither exists, copies whichever exist
   without overwriting, and returns the path of an existing snapshot.

### Regression/lost-coverage tests added (80 → 92 passing)
Added focused tests in `tests/test_core.py` and `tests/test_workflow.py` for
malformed URL/port handling, IMAP newest-200 selection, Stage B total-failure
safety, Stage D evidence observation wrapping, concurrent same-draft send and
concurrent daily-limit enforcement, untrusted wrapper tag breakout, migration
dedup of duplicate generated-audit versions, database persistence across fresh
connections/re-init, non-http ingest rejection + `discovery_mode`, generated
PDF not being a copy of `audit-report.pdf`, portfolio preview privacy, and
portfolio snapshot present/missing behavior.

### Verification run
- `python3 -m pytest tests/ -q` → **92 passed in 6.21s**.
- `python3 -m compileall -q src` → exit 0.
- `git diff --quiet -- originals/audits index.html audit-report.pdf` → exit 0
  (preserved originals/public portfolio unchanged).
- `flake8`/`mypy` are not installed in this environment; no lint/type-check
  pass was executed. Workflows configure them in CI only.

### Remaining risks / not live-verified
Live AI/OpenCode/OpenRouter, live discovery/Bing, live SMTP send and live IMAP
sync remain unverified by design; `.env` has `AUDIT_EMAIL_PROVIDER=imap_smtp`
and `AUDIT_EMAIL_SEND_ENABLED=true`, so any manual production run can perform
live requests/sends if invoked. Dashboard server smoke was not re-run here.
Playwright remains unavailable; browser rendering paths rely on honest fallback.
All changes remain uncommitted in the working tree for explicit user review.
