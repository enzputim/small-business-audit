# Implementation Progress — Request-Efficient Audit Platform

Plan: `IMPLEMENTATION_PLAN.md`
Last updated: 2026-12-22 (Phases 0–7 complete)
Current phase: **Phase 7 — Integration verification, migration, docs, handoff (Done)**
Implementer: Next AI agent (fresh session)

---

## READ THIS FIRST — REQUIRED UPDATE ROUTINE

**If you are the implementing AI: you must keep this file updated frequently.**
Do not wait until the end of the project or the end of a long session.

1. Read `AGENTS.md`, `IMPLEMENTATION_PLAN.md`, and this file before changing
   anything.
2. Update this file **at the start and end of every task**, and immediately
   after any phase, test failure, blocker, scope decision, or migration. If a
   task takes multiple steps, update after each meaningful step.
3. Keep the status tables/checkboxes current. Do not mark something Done until
   its acceptance checks pass and tests were actually run.
4. If you must pause or hand off, write a clear "Resume here" note with exact
   files changed, commands run, test results, risks, and next concrete action.
5. Append to the Work Log (newest at top or bottom, but never delete history).
   Never rewrite previous notes to hide failures.
6. Do not put secrets, tokens, passwords, raw private emails, or credentials in
   this file. Private data belongs under gitignored `private/`.

Status values: `Not started` | `In progress` | `Blocked` | `Done` | `Deferred`

---

## 1. Current state snapshot (verified at planning time — re-verify in Phase 0)

- Plan: complete (`IMPLEMENTATION_PLAN.md`, approved by user).
- Implementation: **not started** (still plan-mode handoff).
- Git: branch/main at `fab0219`; 14 modified tracked files uncommitted:
  `AUDIT_PROCESS.md`, `README.md`, `src/ai.py`, `src/backup.py`,
  `src/config.py`, `src/discovery.py`, `src/outreach.py`, `src/pdf.py`,
  `src/qualification.py`, `src/quality_control.py`, `src/research.py`,
  `tests/conftest.py`, `tests/test_core.py`, `tests/test_workflow.py`.
  Preserve all of them; existing stash preserved; do not clean/reset.
- Baseline tests: 113 passed; `compileall` clean; flake8 error gate clean.
- Latest known DB counts: 40 businesses = 9 audited + 24 rejected + 7 researched;
  73 candidate issues/fixes; 10 approved fixes; 63 rejected; 12 generated audit
  versions; 5 drafts; 0 outbound messages; 212 logged successful AI calls;
  40 discovery score events.
- Backup noted at planning time:
  `private/backups/audit.db.20261221-050816-372138.bak` — predates later live
  activity. **Create a fresh backup in Phase 0 before any migration.**
- Originals/index/audit-report untouched.
- Dashboard: running on `127.0.0.1:5000` (old code, token required; `.env`
  token value is a literal shell expression, not a real secret; loopback
  no-login is planned).
- Live email sends: 0 (never exercised). Tests must stay offline/mock; do not
  perform live AI/IMAP/SMTP calls during implementation/testing.

---

## 2. Locked requirements checklist for implementer

- [x] One human Send click only (Gmail Send/Send All or dashboard Send/Send
      All); no separate Approve then Send; no unattended auto-send.
- [x] Mirror drafts to Gmail Drafts; Sent Mail sync records actual sent
      content; accepted ≠ delivered.
- [x] Max **3** verified fixes per audit; email uses strongest of those 3 as
      hook; no fourth problem; no padding.
- [x] Target 5 AI requests per business (`A/B/C/D + outreach`), hard cap 7 per
      business incl. retries, default daily cap 50; every attempt logged.
- [x] Zero retries on 429/quota; circuit breaker/defer; resume from checkpoint.
- [x] Zero-AI discovery/qualification by default; require usable public email
      before qualification; no wasted QC on bad-fit businesses.
- [x] Audit each site once; no automatic re-audits/recrawls.
- [x] PDF from immutable snapshot with zero AI/recrawl; reply drafts with PDFs
      mirrored for one click; replies stop cold outreach.
- [x] Complete per-business dossier and impact tracking.
- [x] Localhost dashboard no password; token only for non-loopback; CSRF stays.
- [x] Preserve originals, uncommitted work, existing functionality, additive
      migrations only, backup before migration, no secrets committed.

---

## 3. Phase status board

| Phase | Scope | Status | Owner/Notes |
|---|---|---|---|
| Planning | Assessment, decisions, plan, progress file | Done | Handoff prompt issued |
| 0 | Safety, baseline tests/lint, fresh backup | Done | Backup validated; baseline 113 passed |
| 1 | Request governor, attempt logging, circuit breaker, caps | Done | 8 governor tests; full suite later |
| 2 | Durable jobs, batched/resumable QC, deterministic 3-fix selection | Done | 13 job tests; full suite 135 passed |
| 3 | Zero-AI discovery + qualification/email gate | Done | 11 tests; full suite 146 passed |
| 4 | Loopback dashboard, metrics/queue UI, dossiers | Done | 6 dashboard tests; full suite 150 passed |
| 5 | Gmail Drafts mirror, one-click Send/Send All, Sent sync | Done | 14 tests; full suite 164 passed |
| 6 | Immutable snapshots, PDF from snapshot, reply flow, impact | Done | 6 focused tests; full suite 170 passed |
| 7 | Full tests/lint, migration rehearsal/apply, docs, verification | Done | Full suite 170 passed; live DB schema v17; dashboard healthy |

---

## 4. Detailed task checklist

### Phase 0 — Safety, baseline, backup

- [x] Verify git state and preserve existing uncommitted files/stash
- [x] Run baseline pytest, compileall, flake8 gate; record exact results
- [x] Create and validate fresh DB backup; record path (private, do not commit)
- [x] Verify original PDFs/index/audit-report untouched
- [x] Record live baseline counts/config (no secrets printed)

Phase 0 completion note: Fresh backup `private/backups/audit.db.20261221-150300-576012.bak`
validated (integrity ok, 26 tables, 40 businesses). Baseline 113 passed,
compileall clean, flake8 error gate clean. Live counts: 40 businesses (9 audited,
24 rejected, 7 researched), 5 drafts, 0 outbound, 212 ai_usage rows, schema v13.
Git state preserved: 14 modified tracked files + 2 untracked plan files; stash
preserved. No code behavior changed.

### Phase 1 — Request governor and truthful accounting

- [x] Additive migration: `ai_request_attempts`, `ai_circuit_state` (+ indexes)
- [x] Test migration from schema-13 fixture with existing rows preserved
- [x] Central governor: atomic reservation, daily/per-business caps, circuit
- [x] Wire all providers + mock; log all attempts incl. failed/nullable business
- [x] Remove nested retry multipliers; max 1 transient retry; never retry 429
- [x] Parse/persist Retry-After/reset; `AIQuotaDeferred`; job defer behavior
- [x] Add config defaults/env docs; update non-secret local numeric settings
- [x] Add `requests` CLI/usage query; tests for caps/429/logging/retry
- [x] Run tests + lint; update this file

Phase 1 completion note: Added `src/ai_errors.py`, `src/ai_governor.py`, schema v14
(`ai_request_attempts`, `ai_circuit_state`), repository accounting helpers, and
`python3 -m src.app requests`. All providers (OpenCode/OpenRouter/Mock and
AIProvider subclasses) go through `execute_governed`; attempts are reserved
atomically with daily (50) and per-business (7) caps and a persisted circuit
breaker. 429 records one attempt and opens the circuit until Retry-After/next
UTC reset; transient 5xx/network retries are capped at one; output repair is
counted and capped at one. `tests/test_governor.py`: 8 passed. Existing suite
had one intentional update (outreach now 1 initial + 1 repair).

### Phase 2 — Durable jobs, batched/resumable QC, audit-once

- [x] Additive migration: `audit_jobs` + repository queue/checkpoint helpers
- [x] Stage A batch (1 call, <=5 grounded candidates)
- [x] Stage B batch (1 call, strict mapping to issue IDs)
- [x] Stage C batch (1 call, strict per-fix verdicts)
- [x] Stage D unique URL fetch once + one batched recheck; defer on transient
- [x] Stage E deterministic selection <=3; no AI; honest unselected reasons
- [x] Snapshots placeholder/schema or defer creation to Phase 6 as planned
      (deferred to Phase 6 per plan: immutable `audit_snapshots` created at Stage E)
- [x] Update automation to pump jobs, reuse research, enqueue 7 researched once
- [x] Audit-once guard; manual force only; `audited_partial` below 3 fixes
- [x] Tests: 4-call QC, resume after stage 429, once-only, <=3, partial, reuse
- [x] Run tests + lint; update this file

Phase 2 completion note: Schema v15 adds `audit_jobs` (status/stage/checkpoint JSON/
attempts/lock/available_at) with partial unique index preventing duplicate active
jobs. `src/jobs.py` enqueues researched businesses idempotently and pumps jobs,
resuming from the saved stage checkpoint after `AIQuotaDeferred` or transient
Stage D fetch failure (`StageDeferred`); completed audits are skipped unless
explicit `force=True` (new audit_version). QC is batched: Stage A one call
(max 5 candidates), Stage B one call mapping fixes to `candidate_issue_id` with
placeholder/empty-field validation and counted single repair, Stage C one call
mapping `reviews` to `fix_id`, Stage D one fresh fetch per unique URL and one
batched `rechecks` call, Stage E deterministic (zero AI) selection of ≤3 distinct
verified fixes. Fewer than 3 verified fixes → `audited_partial` and no outreach
drafting. Added `process-queue` CLI and `qc --force`; daily automation now pumps
the durable queue and reports queue/deferred counts. Tests: `tests/test_jobs.py`
13 passed; full suite 135 passed; compileall and flake8 error gate clean.

### Phase 3 — Zero-AI discovery and qualification gate

- [x] Disable per-candidate AI scoring by default; optional single batch only
- [x] Deterministic qualification: dedupe, reachable/content, chain checks
- [x] Extract/validate public usable email; bounded contact-page checks
- [x] Require usable public email before qualified; store reasons/signals
- [x] Cheap no-AI preflight before audit queue for existing qualified records
- [x] Preserve offline/unconfigured honesty and existing discovery bounds
- [x] Tests: zero AI default, reject no-email/chain before QC, offline tests
- [x] Run tests + lint; update this file

Phase 3 completion note: `discover()` now makes zero AI calls by default;
opt-in `AUDIT_DISCOVERY_AI_SCORING=true` makes exactly one batched call per run
through the governor with a NULL business ID and never drops candidates on
failure. Qualification requires a usable public email (rejects placeholder/
noreply/domain-for-sale/spam/chain), checks at most two same-site contact/about
pages, and stores deterministic fit signals/reasons. `preflight_business()` is a
cheap no-AI gate used before research (`_stage_research`) and job enqueue
(`enqueue_researched_jobs`), rejecting bad-fit/no-email records before any QC
request; audited records are untouched. Discovery/ingest dedupe includes
rejected/audited domains and stored domain identities. `tests/
test_discovery_qualification.py`: 11 passed; full suite 146 passed; compileall
and flake8 error gate clean.

### Phase 4 — Dashboard: loopback, monitoring, dossiers

**Status: Done**

- [x] Loopback auto-login session + CSRF; LAN remains token-protected
- [x] Safely handle malformed local `.env` token; no secret printing/exposure
- [x] Request usage panel + queue/blocked panel + circuit state
- [x] Draft table with Send / Send all / skip-reject and Gmail mirror state
- [x] Business dossier page with required sections + impact events
- [x] Preserve existing discovery/run cycle/sync/reject/view/events actions
- [x] Tests: loopback/LAN auth, CSRF, data display, no secrets rendered
- [x] Run tests + lint; update this file

Phase 4 completion note: Loopback auto-login + CSRF enforced; LAN token
validation falls back safely from malformed configured token to generated
`private/.dashboard_token`; startup script no longer shell-sources `.env` and
never prints tokens. Dashboard shows request usage (today/cap, tokens/cost,
stage/status, last 429, circuit blocked-until, sanitized attempts), job queue
with deferred/blocked reasons + next retry, one-click Send/Send All with cap and
remaining slots, and sanitized business dossiers. Legacy approve/send routes
preserved. `tests/test_workflow.py` dashboard tests: 6 passed; full suite 150
passed; compileall + flake8 error gate clean; docs updated (README, AGENTS,
AUDIT_PROCESS).

### Phase 5 — Gmail Drafts mirror, one-click send, Sent sync

- [x] Shared MIME builder + stable persisted Message-ID
- [x] Provider methods: draft folder detection/append/fetch/delete/sent sync
- [x] Mock + unconfigured + ImapSmtp implementations (safe offline default)
- [x] Ready draft lifecycle; legacy awaiting/approved treated as ready
- [x] Morning prep: sync sent -> inbox/replies -> jobs -> drafts -> mirror cap
- [x] Cold cap 3/day; replies excluded from cold cap with separate safety cap
- [x] `send_draft_now` + `send_all_ready` atomic approval+send, idempotent
- [x] Gmail mirror refresh/edit preservation; mirror cleanup after accepted
- [x] Sent sync records actual content as accepted, dedupes by Message-ID
- [x] Cancel/remove unsent cold mirror on replies/DNC/bounce
- [x] Tests: cap/queue next day, Gmail-sent dedupe, one-click, failures, CSRF
- [x] Run tests + lint; update this file

Phase 5 completion note: Schema v16 adds mirror tracking fields on
`outreach_drafts` and `source` on `outbound_messages`. Shared `build_mime_message`
is used by SMTP send and IMAP Drafts mirroring with a persisted stable
Message-ID and `X-Small-Business-Audit-Draft` header. `ImapSmtpProvider`
detects `\Drafts`/`\Sent` via LIST flags with Gmail fallbacks, appends drafts
(dedupe by Message-ID), fetches/deletes mirrored drafts, and reads Sent
read-only (errors surfaced honestly); `MockEmailProvider` mirrors all of this
in memory with edit/delete/send simulations; unconfigured providers stay safe
no-ops. New drafts are `ready_to_send`; legacy `awaiting_approval`/`approved`
remain accepted. `prepare_morning_drafts` prioritises reply drafts (separate
safety cap 5/day) and mirrors at most the remaining cold cap (3/day), leaving
skipped backlog for the next day. `send_draft_now` / `send_all_ready` serialise
approval+send, sync Sent first, refresh Gmail-edited content when feasible,
record `accepted` only, remove mirrors with cleanup-marker retry, and enforce
DNC/bounce/reply/duplicate/cap eligibility. Sent sync records actual Gmail-sent
content as `accepted` with source `gmail_sent_sync`, is idempotent, marks
deleted-without-send mirrors `missing` without endless recreation, and blocks
duplicate dashboard sends. Replies/DNC/bounces cancel unsent cold mirrors.
Automation syncs Sent first and adds a `draft_mirror` stage; dashboard adds
Sync Gmail (Inbox + Sent), mirror status/error and outbound source; CLI adds
`sync-sent` and `prepare-drafts`. `tests/test_gmail_mirror.py`: 14 passed;
full suite 164 passed; compileall and flake8 error gate clean; docs updated.

### Phase 6 — Snapshot PDF, dossier, replies, impact

- [x] Additive migration: `audit_snapshots`, `impact_events` (+ required cols)
- [x] Create immutable snapshot at Stage E completion
- [x] Dossier assembly + dashboard/export (private only)
- [x] PDF default from snapshot, reviewed date, zero fetch/AI; QA preserved
- [x] Rule-first reply classification; bounded AI fallback only if ambiguous
- [x] Reply stops pending cold outreach/mirror
- [x] Positive/PDF request -> snapshot PDF + threaded reply draft mirrored
- [x] Impact events automatic from observed replies + manual labelled tags
- [x] Tests: offline snapshot PDF, reply draft/attachment, cancel cold, DNC,
      dossier contents, Unicode/QA regression
- [x] Run tests + lint; update this file

Phase 6 completion note: Added `tests/test_snapshots_replies.py` (6 focused
tests: immutable snapshot + older preservation, snapshot PDF with network/AI
disabled + rejected-fix absence + Unicode/QA + reuse, rule-first request-PDF
reply with threaded mirrored attachment and no send, unsubscribe cancelling
cold draft/mirror and blocking send, ambiguous AI fallback counted/cap/failure
manual review, dossier fields/impact/export/auth/CSRF). Also fixed bounce-path
immediate cold-mirror cancellation accounting in `src/conversations.py`.
Focused tests: `tests/test_snapshots_replies.py` 6 passed; full suite
`python3 -m pytest tests/ -q` -> 170 passed; `compileall -q src` clean; flake8
error gate clean. Docs (`README.md`, `AGENTS.md`, `AUDIT_PROCESS.md`) updated
for snapshots/PDF/replies/dossier/impact. Live DB still schema v13.

### Phase 7 — Integration verification, migration, docs, handoff

- [x] Full pytest suite + compileall + flake8 gate (+ optional mypy)
- [x] Update README/AGENTS/AUDIT_PROCESS for new behavior accurately
- [x] Migration rehearsal on temp DB copy; verify row counts/drafts intact
- [x] Fresh backup; apply migration to live DB; verify counts/backups
- [x] Restart dashboard; verify healthz, loopback login-free, CSRF, panels
- [x] No live sends/live AI/IMAP writes without explicit user authorization
- [x] Verify no secrets/private data tracked; existing changes preserved
- [x] Final summary + fully updated progress file (do not commit unless asked)

Phase 7 completion note: Final gate clean — `python3 -m pytest tests/ -q`
170 passed; `python3 -m compileall -q src` clean; `flake8 src tests
--select=E9,F63,F7,F82` clean (optional mypy not run). Docs updated for all
new behavior. Migration rehearsal on temp copy passed (schema 13→17, counts
preserved, immutable snapshot triggers present, enqueue idempotent). Fresh
pre-migration backup `private/backups/audit.db.20261222-041130-439033.bak`
validated (integrity ok, schema 13, 40 businesses). Live DB migrated to schema
v17 at `private/audit.db`; counts preserved (40 businesses = 9 audited + 24
rejected + 7 researched before enqueue, 73 candidate issues/fixes, 12 generated
audits, 5 drafts, 0 outbound, 5 inbound, 212 ai_usage rows). Idempotent enqueue
live queued 4 researched jobs (2nd run `enqueued=[]`, `existing=4`) and
preflight-rejected 3 bad-fit/no-usable-email researched records (status now
rejected); total statuses after enqueue: 9 audited, 27 rejected, 4 researched.
Dashboard restarted as `python3 -m src.app web` (PID 193727, log
`private/logs/dashboard.log`); verified `/healthz` ok, loopback `/` 200 with no
token and panels (AI Request Usage, Audit Job Queue, Ready to Send, New
Discoveries), unauthenticated POST `/api/sync-gmail` rejected 403, dossier and
outreach view pages 200, non-loopback Host redirected 302 with no data leak.
No live send/AI/IMAP writes: outbound 0, ai_request_attempts 0, jobs still 4
queued. Originals/index/audit-report unchanged via `git diff`; no private or
secret files tracked; existing uncommitted work and stash preserved; nothing
committed.

---

## 5. Work log (append every update)

Use this template:

```markdown
### [YYYY-MM-DD HH:MM TZ] — Phase X — Short task title
- Status: in_progress | done | blocked
- Files changed: ...
- What changed: ...
- Tests/commands run: `command` -> result
- Request-safety check: (AI/web requests used in tests; must be zero live)
- Blockers/risks: ...
- Next concrete step: ...
```

### [2026-12-21] — Planning handoff — Plan and progress files created
- Status: done
- Files changed: `IMPLEMENTATION_PLAN.md`, `IMPLEMENTATION_PROGRESS.md` (new)
- What changed: documented full implementation plan and required progress
  update routine; no application code changed.
- Tests/commands run: baseline from prior session: 113 passed, compileall clean,
  flake8 gate clean; not re-run after doc creation (docs only).
- Request-safety check: no live AI/email/network calls.
- Blockers/risks: implementation not started; old dashboard running old code;
  fresh backup needed before migration.
- Next concrete step: start Phase 0, verify baseline, create fresh backup.

### [2026-12-21 15:40 UTC] — Phase 1 — Request governor and truthful accounting
- Status: done
- Files changed: `src/ai_errors.py` (new), `src/ai_governor.py` (new),
  `src/db.py`, `src/config.py`, `src/repositories.py`, `src/ai.py`,
  `src/quality_control.py`, `src/outreach.py`, `src/app.py`,
  `tests/conftest.py`, `tests/test_governor.py` (new),
  `tests/test_workflow.py` (one intentional retry-count update), `.env`
  (non-secret numeric keys only).
- What changed: schema v14 request attempts + circuit state; centralized
  governor with atomic reservation, caps, persisted circuit breaker, defer
  exception; provider refactor to single-attempt raw calls; CLI `requests`.
- Tests/commands run: `pytest tests/test_governor.py -q` -> 8 passed;
  `compileall -q src` -> clean.
- Request-safety check: tests use mock/fake providers; zero live AI/email/network.
- Blockers/risks: old QC still has per-issue loops (Phase 2 will batch and
  remove them); per-business cap is lifetime-based.
- Next concrete step: Phase 2 durable jobs + batched/resumable QC.

---

### [2026-12-21 15:03 UTC] — Phase 0 — Safety, baseline, backup
- Status: done
- Files changed: `IMPLEMENTATION_PROGRESS.md`
- What changed: verified git working tree/stash; ran baseline suite/compile/lint;
  created and validated fresh DB backup; recorded live counts.
- Tests/commands run: `python3 -m pytest tests/ -q` -> 113 passed;
  `python3 -m compileall -q src` -> clean; flake8 gate -> clean;
  `python3 -m src.app backup` -> `private/backups/audit.db.20261221-150300-576012.bak`
  (integrity ok).
- Request-safety check: no live AI/email/network calls.
- Blockers/risks: none. Next: Phase 1 request governor.


### [2026-12-21 16:20 UTC] — Phase 2 — Durable jobs, batched/resumable QC, audit-once
- Status: done
- Files changed: `src/db.py` (schema v15), `src/repositories.py` (audit job
  queue/checkpoint helpers, per-cycle per-business cap), `src/ai_errors.py`
  (`StageDeferred`), `src/quality_control.py` (batched A/B/C/D, deterministic E,
  `force` audit-once, `audited_partial`), `src/jobs.py` (new), `src/automation.py`,
  `src/app.py`, `src/config.py`, `tests/test_workflow.py`, `tests/test_e2e.py`,
  `tests/test_jobs.py` (new), `IMPLEMENTATION_PROGRESS.md`.
- What changed: durable audit job queue with resumable stage checkpoints;
  4 AI calls per audit (researcher/strategist/reviewer/recheck) + deterministic
  Stage E selection ≤3; transient Stage D fetch defers job instead of retrying
  or mass-rejecting; audit-once guard with explicit `--force` new version.
- Tests/commands run: `python3 -m pytest tests/test_jobs.py -q` -> 13 passed;
  `python3 -m pytest tests/ -q` -> 135 passed; `python3 -m compileall -q src`
  -> clean; `python3 -m flake8 src tests --select=E9,F63,F7,F82` -> clean.
- Request-safety check: tests use mock/fake providers and FakeHTTP; zero live
  AI/email/network calls.
- Blockers/risks: live DB still schema v13 (migration rehearsed in tests only);
  Phase 6 snapshot creation still pending; Phase 3 discovery/qualification still
  has AI scoring paths until next phase.
- Next concrete step: Phase 3 — disable per-candidate AI scoring by default,
  deterministic qualification/email gate, no-AI preflight.


### [2026-12-21 16:55 UTC] — Phase 3 — Zero-AI discovery and qualification gate
- Status: done
- Files changed: `src/discovery.py`, `src/qualification.py`,
  `src/repositories.py`, `src/automation.py`, `src/jobs.py`,
  `tests/test_discovery_qualification.py` (new), `IMPLEMENTATION_PROGRESS.md`.
- What changed: default zero-AI discovery; opt-in single batched scoring call
  with nullable business ID; usable public email required for qualification with
  bounded contact/about fetches; spam/parked/chain rejection; deterministic fit
  signals; no-AI preflight before research/enqueue; dedupe includes
  rejected/audited domains/identities.
- Tests/commands run: `python3 -m pytest
  tests/test_discovery_qualification.py -q` -> 11 passed; `python3 -m pytest
  tests/ -q` -> 146 passed; `python3 -m compileall -q src` -> clean;
  `python3 -m flake8 src tests --select=E9,F63,F7,F82` -> clean.
- Request-safety check: all tests offline/mock; no live AI/email/network calls.
- Blockers/risks: live DB still schema v13; dashboard still old auth/UI (Phase 4
  next); snapshot/PDF and Gmail phases pending.
- Next concrete step: Phase 4 dashboard loopback auth, requests/queue panels,
  dossier page.

### [2026-12-21 17:05 UTC] — Phase 4 — Dashboard loopback/monitoring/dossiers started
- Status: in_progress
- Files changed: `IMPLEMENTATION_PROGRESS.md` (this entry)
- What changed: started Phase 4 implementation planning/repository query additions;
  no behavior changes yet.
- Tests/commands run: none yet.
- Request-safety check: no live calls.
- Blockers/risks: none.
- Next concrete step: add repository dossier/monitoring queries, loopback auth,
  panels and dossier route; add tests.

### [2026-12-21 17:40 UTC] — Phase 4 — Dashboard loopback/monitoring/dossiers complete
- Status: done
- Files changed: `src/dashboard_web.py`, `src/repositories.py`,
  `src/outreach.py`, `src/app.py`, `scripts/start-audit.sh`,
  `tests/test_workflow.py`, `README.md`, `AGENTS.md`, `AUDIT_PROCESS.md`,
  `IMPLEMENTATION_PROGRESS.md`.
- What changed: loopback auto-login session + CSRF (LAN still token-protected);
  malformed token validation/fallback without printing secrets; safe config
  read in startup script; request usage/queue panels; one-click Send/Send All
  (`send_draft_now`, `send_all_ready`) with caps and idempotency; sanitized
  business dossier route; repository queries for sources/reviews/rechecks/
  ready drafts/inbound/events/snapshots/impact; updated docs.
- Tests/commands run: `python3 -m pytest tests/test_workflow.py -q -k dashboard`
  -> 6 passed; `python3 -m pytest tests/ -q` -> 150 passed;
  `python3 -m compileall -q src` -> clean; flake8 error gate -> clean.
- Request-safety check: all tests use mock email/AI and offline discovery; no
  live sends or network calls.
- Blockers/risks: Gmail Drafts mirror/Sent sync not yet implemented (Phase 5);
  snapshot/impact tables still pending (Phase 6); live DB still schema v13.
- Next concrete step: Phase 5 Gmail Drafts mirror, one-click Send/Send All,
  Sent sync.

### [2026-12-21 17:55 UTC] — Phase 5 — Gmail Drafts mirror / Sent sync started
- Status: in_progress
- Files changed: `IMPLEMENTATION_PROGRESS.md` (this entry)
- What changed: started Phase 5 design/implementation; no behavior changes yet.
- Tests/commands run: none yet.
- Request-safety check: no live calls; mock/offline only planned.
- Blockers/risks: none.
- Next concrete step: schema v16 mirror/message-id columns + shared MIME builder +
  provider mirror/fetch/delete/sync_sent methods + lifecycle/caps + dashboard and
  automation hooks + tests.

### [2026-12-21 18:45 UTC] — Phase 6 — Snapshot PDFs, dossier, replies, impact started
- Status: in_progress
- Files changed: `IMPLEMENTATION_PROGRESS.md` (this entry)
- What changed: started Phase 6; no behavior changes yet.
- Tests/commands run: none yet.
- Request-safety check: no live calls; mock/offline only planned.
- Next concrete step: inspect existing snapshot/impact schema and Stage E/pdf/
  conversations code, then add additive schema + snapshot creation + PDF from
  snapshot + rule-first reply flow + dossier/export + impact events + tests.

### [2026-12-21 18:40 UTC] — Phase 5 — Gmail Drafts mirror, one-click Send, Sent sync complete
- Status: done
- Files changed: `src/db.py` (schema v16), `src/repositories.py` (mirror/
  message-id/sent-sync/dedupe/eligibility helpers), `src/email_provider.py`
  (shared MIME builder, IMAP Drafts mirror/fetch/delete, read-only Sent sync,
  mock simulations, safe unconfigured behavior), `src/outreach.py` (ready
  lifecycle, morning mirror caps, one-click send/send-all, mirror refresh/
  cleanup, Sent sync, cold mirror cancellation), `src/conversations.py`
  (cancel blocked cold mirrors after inbox sync), `src/automation.py`
  (Sent-first inbox sync + draft_mirror stage), `src/dashboard_web.py`
  (Sync Gmail action, mirror status/error, outbound source, notes),
  `src/app.py` (`sync-sent`, `prepare-drafts`), `tests/test_gmail_mirror.py`
  (new), `tests/test_e2e.py`, `tests/test_workflow.py`, `README.md`,
  `AGENTS.md`, `AUDIT_PROCESS.md`, `IMPLEMENTATION_PROGRESS.md`.
- What changed: implemented Phase 5 end-to-end with mock/fake-IMAP tests only;
  added stable persisted Message-ID, Gmail Drafts mirroring with cold cap 3/day
  and separate reply safety cap 5/day, one-click Send/Send All with Sent-first
  sync and edit preservation, accepted-only honesty, mirror cleanup retry,
  Gmail-sent sync recording actual content idempotently, missing-mirror manual
  state, and cancellation of unsent cold mirrors on reply/DNC/bounce.
- Tests/commands run: `python3 -m pytest tests/test_gmail_mirror.py -q` ->
  14 passed; `python3 -m pytest tests/ -q` -> 164 passed;
  `python3 -m compileall -q src` -> clean;
  `python3 -m flake8 src tests --select=E9,F63,F7,F82` -> clean.
- Request-safety check: all tests use mock/fake providers and offline discovery;
  no live AI, email, IMAP/SMTP, or network calls.
- Blockers/risks: live DB still schema v13 (v14–v16 rehearsed in tests only;
  apply only in Phase 7 after fresh backup/rehearsal); Phase 6 snapshot PDFs,
  dossier/impact and rule-first reply flow pending; live IMAP/SMTP/Gmail
  mirroring not smoke-tested (requires explicit user authorization).
- Next concrete step: Phase 6 — immutable audit snapshots, PDF from snapshot,
  rule-first reply flow with snapshot PDF replies mirrored, impact events.

### [2026-12-22] — Phase 6 — Implementation steps complete; writing focused tests
- Status: in_progress
- Files changed: `src/db.py` (schema v17), `src/repositories.py`,
  `src/snapshots.py` (new), `src/impact.py` (new), `src/dossier.py` (new),
  `src/quality_control.py`, `src/pdf.py`, `src/conversations.py`,
  `src/outreach.py`, `src/dashboard_web.py`, `IMPLEMENTATION_PROGRESS.md`.
- What changed: schema v17 adds `audit_snapshots` (immutable triggers) and
  `impact_events` plus `generated_audits.audit_snapshot_id`; Stage E creates an
  immutable snapshot of selected fixes/evidence/reviews/rechecks/profile/contacts;
  snapshot PDF default path uses snapshot (no live fetch/AI), honest reviewed
  date/snapshot identity and QA uses snapshot fixes; dossier builder + JSON/MD
  export under private/dossiers + dashboard dossier/export/manual impact tag;
  rule-first reply classification + single governed AI fallback for ambiguous
  messages; replies stop unsent cold drafts and immediately cancel matching
  mirrors; request-PDF replies generate/reuse snapshot PDF (0 AI), create
  threaded reply draft with attachment and mirror immediately (no send);
  conservative impact events for observed replies/manual tags.
- Tests/commands run: existing full suite `python3 -m pytest tests/ -q` ->
  164 passed (before new Phase 6 tests); `compileall -q src` clean.
- Request-safety check: no live AI/email/network calls; mock/offline tests only.
- Blockers/risks: Phase 6 focused tests still being written; rejected-fix
  absence and dossier/export tests pending; live DB still schema v13.
- Next concrete step: add `tests/test_snapshots_replies.py`, run focused/full
  suite + lint, then finish Phase 6 and start Phase 7.

### [2026-12-22] — Phase 6 — Snapshot PDFs, replies, dossier, impact complete
- Status: done
- Files changed: `tests/test_snapshots_replies.py` (new),
  `src/conversations.py`, `README.md`, `AGENTS.md`, `AUDIT_PROCESS.md`,
  `IMPLEMENTATION_PROGRESS.md`.
- What changed: added focused Phase 6 tests and fixed bounce-path immediate
  cold-mirror cancellation accounting; documented snapshot PDFs, rule-first
  replies, immediate reply cancellation, impact events, dossiers/exports, and
  updated config docs (`AUDIT_PDF_REVALIDATE` default false,
  `AUDIT_PDF_FROM_SNAPSHOT`, request caps, loopback no-auth, AI scoring opt-in).
- Tests/commands run: `python3 -m pytest tests/test_snapshots_replies.py -q`
  -> 6 passed; `python3 -m pytest tests/ -q` -> 170 passed;
  `python3 -m compileall -q src` -> clean;
  `python3 -m flake8 src tests --select=E9,F63,F7,F82` -> clean.
- Request-safety check: all tests mock/offline; zero live AI/email/network calls.
- Blockers/risks: live DB still schema v13; migration rehearsal/apply and live
  dashboard verification await Phase 7.
- Next concrete step: Phase 7 — migrate a temporary copy of live DB v13->v17,
  verify counts/idempotent enqueue, fresh backup, apply live, verify dashboard.

### [2026-12-22 04:12 UTC] — Phase 7 — Migration rehearsal passed; fresh backup created
- Status: in_progress
- Files changed: `IMPLEMENTATION_PROGRESS.md`; temp rehearsal copy only (under
  `/tmp/opencode/migration-rehearsal/`, not repo).
- What changed: rehearsed schema v13→v17 migration on a consistent temp copy of
  live DB; verified tables/triggers/row counts; tested idempotent researched-job
  enqueue (first call queued 4, preflight-rejected 3 bad-fit/no-usable-email
  researched records; second call `enqueued=[]`, `existing=4`, no duplicates).
  Created fresh validated pre-migration backup
  `private/backups/audit.db.20261222-041130-439033.bak`.
- Tests/commands run: live read-only counts: schema v13, 40 businesses
  (9 audited, 24 rejected, 7 researched), candidate_issues 73, fix_recommendations
  73, generated_audits 12, outreach_drafts 5 (awaiting_approval), outbound 0,
  inbound 5, ai_usage 212, events 242. Rehearsal copy migrated to schema 17 with
  all counts preserved; new tables `audit_jobs`, `ai_request_attempts`,
  `ai_circuit_state`, `audit_snapshots`, `impact_events` and immutable snapshot
  triggers present. `python3 -m src.app backup` -> fresh backup created.
- Request-safety check: no live AI/email/network calls; no live sends.
- Blockers/risks: live DB still v13 pending immediate apply; 3 legacy researched
  records will be honestly preflight-rejected on enqueue; legacy drafts remain
  `awaiting_approval` (supported as ready by queries) with null mirror fields
  until first send/mirror.
- Next concrete step: apply migration to live DB, verify counts, enqueue researched
  jobs idempotently, restart dashboard and verify endpoints (no Send/AI/IMAP writes).

### [2026-12-22 04:25 UTC] — Phase 7 — Live migration applied; enqueue + dashboard verified
- Status: done
- Files changed: live `private/audit.db` (schema 13→17), `private/logs/dashboard.log`;
  repo files unchanged except `IMPLEMENTATION_PROGRESS.md`.
- What changed: validated fresh backup (integrity ok, schema 13, 40 businesses);
  applied `python3 -m src.app init-db` -> schema v17 with all pre-migration row
  counts preserved (40 businesses = 9 audited + 24 rejected + 7 researched, 73
  candidate issues/fixes, 12 generated audits, 5 drafts, 0 outbound, 5 inbound,
  212 ai_usage). Ran live researched-job enqueue twice: first queued 4 jobs and
  preflight-rejected 3 researched records lacking usable public email/fit
  signals; second `enqueued=[]`, `existing=4`, queue 4 queued, no duplicates.
  Post-enqueue statuses: 9 audited, 27 rejected, 4 researched. Restarted
  dashboard with new code (PID 193727). Verified `/healthz` ok, loopback `/` 200
  no token with AI Request Usage / Audit Job Queue / Ready to Send / New
  Discoveries panels, unauthenticated POST `/api/sync-gmail` -> 403, dossier
  `/business/<audited-id>` 200 with Export JSON/Impact Events, draft view
  `/outreach/<id>` 200, non-loopback Host request -> 302 login redirect with no
  data leak. `requests` and `dashboard` CLI read-only output verified.
- Tests/commands run: `python3 -m src.app init-db`; live read-only sqlite
  count/integrity checks; `enqueue_researched_jobs()` x2; `curl` health/page/
  CSRF checks; `python3 -m src.app requests`; `python3 -m src.app dashboard`;
  `python3 -m src.app schedule`.
- Request-safety check: no live AI calls (`ai_request_attempts` 0), no IMAP/SMTP
  or Gmail writes, no Send; outbound_messages still 0; jobs still 4 queued.
- Blockers/risks: live integrations not smoke-tested (require explicit user
  authorization); 5 legacy drafts awaiting human review/Send; 4 queued audits
  will run on next daily cycle/process-queue under caps.
- Next concrete step: final full suite/lint gate, verify no secrets/private
  data tracked, update docs/handoff summary.

### [2026-12-22 04:40 UTC] — Phase 7 — Final gate clean; handoff ready
- Status: done
- Files changed: `README.md`, `AGENTS.md`, `AUDIT_PROCESS.md` (Phase 6/7 behavior
  docs), `IMPLEMENTATION_PROGRESS.md`.
- What changed: final verification of tests/compile/lint; confirmed preserved
  originals/index/audit-report have no diff; confirmed no `.env`/`private/`/secret
  files tracked; existing uncommitted work and stash preserved; nothing committed.
- Tests/commands run: `python3 -m pytest tests/ -q` -> 170 passed;
  `python3 -m compileall -q src` -> clean;
  `python3 -m flake8 src tests --select=E9,F63,F7,F82` -> clean;
  `git diff --name-only -- originals index.html audit-report.pdf` -> empty.
- Request-safety check: tests use mock/offline providers only; no live
  AI/email/network calls; dashboard smoke checks issued GETs + one rejected
  CSRF POST only.
- Blockers/risks: optional mypy not run; live SMTP/IMAP/Gmail/AI integrations
  require user authorization and working credentials/balance; legacy drafts
  remain awaiting human Send.
- Next concrete step: none in plan; user review/first live actions pending.

### [2026-12-22] — Config cleanup: no place/industry filter, no dollar caps for free model, token fixed
- Status: done
- Files changed: `.env` (gitignored; cost caps -> 0, removed
  `AUDIT_COUNTRIES`/`AUDIT_CITIES`/`AUDIT_INDUSTRIES`, `AUDIT_PDF_REVALIDATE`
  -> false, replaced malformed `AUDIT_DASHBOARD_TOKEN` with the valid generated
  token; no secrets printed), `README.md`, `AGENTS.md`, `AUDIT_PROCESS.md`,
  `tests/test_discovery_qualification.py`, `IMPLEMENTATION_PROGRESS.md`.
- What changed: discovery is no longer restricted by configured places/industries
  (empty lists = broad web-search query; qualification/preflight still gates
  small/independent fit and usable public email). Disabled dollar cost caps
  (`AUDIT_AI_MAX_COST_PER_BUSINESS=0`, `AUDIT_AI_MAX_DAILY_BUDGET=0`) for the
  free OpenRouter model while keeping hard request caps (50/day, 7/business) and
  non-free-model safeguard. Fixed malformed shell-expression dashboard token so
  LAN/proxied login works and restarted dashboard (PID 197265); loopback direct
  `http://127.0.0.1:5000` remains no-login. Added broad-search regression test.
- Tests/commands run: `python3 -m pytest tests/test_discovery_qualification.py -q`
  -> 12 passed; `python3 -m pytest tests/ -q` -> 171 passed;
  `python3 -m compileall -q src` clean; flake8 error gate clean; live dashboard
  `/healthz` ok, loopback `/` 200, non-loopback `/` 302 login, token login 302
  then dashboard 200. No live sends or live AI/IMAP calls.
- Blockers/risks: live AI/email/draft-mirror integrations still require explicit
  authorization; OSM discovery requires a city and is skipped when no locations
  are configured (broad Bing web search still runs).
- Next concrete step: optional user-authorized live smoke + user review of queued
  jobs/drafts.
---

## 6. Resume-here handoff notes

- **State:** Phases 0–7 complete. Full suite 170 passed; compileall and flake8
  error gate clean. Live DB is schema v17 after validated backup
  `private/backups/audit.db.20261222-041130-439033.bak`. Dashboard running on
  `127.0.0.1:5000` with new code (loopback no-login, CSRF enforced).
- **Live state after migration/enqueue:** 40 businesses (9 audited, 27 rejected,
  4 researched), 4 queued audit jobs (no AI attempted yet), 5 legacy drafts in
  `awaiting_approval` (treated as ready), 0 outbound messages, 0
  `ai_request_attempts`, 12 generated audits, 212 historical `ai_usage` rows.
  Enqueue preflight rejected 3 legacy researched records with no usable public
  email / insufficient fit signals (honest status `rejected`).
- **Do not forget:** never print/commit secrets or private data; no live
  sends/live AI/IMAP writes unless the user explicitly authorizes; preserve
  originals (`originals/audits/*.pdf`, `index.html`, `audit-report.pdf`);
  changes remain uncommitted and the existing stash is untouched.
- **Residual risks / needed user actions:**
  1. Live AI/IMAP/SMTP/Gmail Draft mirroring has not been smoke-tested in this
     environment. Once credentials/balance are ready, the user can run
     `python3 -m src.app run-daily` (or wait for 09:00 cron) to process the 4
     queued audits under caps; before then no live AI work starts.
  2. The 5 legacy drafts await human review/Send; first mirror or send will
     generate and persist a stable Message-ID and mirror status. Use dashboard
     **Send**/**Send All Ready** (one click) or Gmail Drafts after explicit
     authorization; nothing auto-sends.
  3. The dashboard remains Flask's development server (unchanged behavior);
     use `./scripts/start-audit.sh` at boot or cron-only daily runs.
  4. Optional mypy was not run; flake8 error-gate and compileall are clean.
