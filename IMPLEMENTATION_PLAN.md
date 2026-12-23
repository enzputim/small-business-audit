# Implementation Plan — Request-Efficient Audit Platform

Date: 2026-12-21
Status: **Approved for implementation** (do not implement while still in Plan mode)
Companion progress file: `IMPLEMENTATION_PROGRESS.md`

This document is the implementation contract. The implementing AI must read it
together with `AGENTS.md` and keep `IMPLEMENTATION_PROGRESS.md` updated as work
progresses.

---

## 1. Outcome we are building

Turn the existing app into a low-request morning workflow:

1. **Discover and qualify cheaply** — deterministic checks, zero AI requests by
   default, and only good-fit small independents with a usable public email
   enter auditing.
2. **Audit once** — crawl a site once, run five-stage quality control as
   **batched calls** (four AI requests), select **exactly three** verified
   issues/fixes max using deterministic selection, and store an immutable
   audit snapshot.
3. **Never repeat wasted work** — every provider HTTP attempt is counted;
   hard request caps apply; a 429/quota response stops AI work immediately and
   resumes from the saved stage later.
4. **Prepare Gmail drafts, send with one click** — drafts are mirrored to Gmail
   Drafts, capped at a few cold emails per morning. There is no separate
   Approve-then-Send sequence. A human clicks **Send** or **Send All** once,
   either in Gmail or on the local dashboard. Nothing is auto-sent unattended.
5. **Keep a complete dossier per business** — contact info, evidence, three
   verified fixes, draft, actual sent email, PDF, replies, and impact events are
   retrievable by business.
6. **Remove localhost friction** — the dashboard needs no password on
   `127.0.0.1`; token auth remains only if bound beyond loopback, and CSRF
   protection stays on all mutating actions.

---

## 2. Locked decisions

These decisions come from the user and must not be silently changed:

- **One human action to send.** System prepares/mirrors drafts automatically;
  user clicks Send / Send All once. Do not require an approval click followed by
  a separate send click. Do not auto-send without any human action.
- **Gmail Drafts is the easy review surface.** Mirror drafts into Gmail Drafts
  using the existing Gmail credentials. SQLite remains the source of truth for
  evidence, state, and limits. A draft sent from Gmail is detected by syncing
  Sent Mail and recorded as accepted (never "delivered").
- **Maximum 3 fixes per audit.** The outreach email uses the strongest of those
  three as its hook. No fourth "extra problem" finding and no extra AI call for
  a fourth issue. Never pad or fabricate a third fix if fewer survive.
- **Target 5 AI requests per completed business**:
  `A + B + C + D + outreach = 5`; selection, discovery, qualification, PDF, and
  reply template/PDF work use zero AI requests.
- **Hard AI request limits.** Default daily cap **50 requests**; default per
  business cap **7 requests** including retries/repairs. Re-check these numbers
  against observed usage after rollout.
- **Email limits.** Default **3 cold outreach drafts per day**; further eligible
  drafts wait for the next morning. Requested-PDF replies are prepared
  immediately and do not consume the cold-outreach cap, but remain capped by a
  separate safety limit and still require the user's Send click.
- **Exactly 3 for automatic outreach.** If fewer than 3 verified fixes survive,
  save the honest partial result, mark it `audited_partial`, do not invent
  fixes, and do not auto-queue initial outreach. Manual review can decide later.
- **PDF on reply uses the saved snapshot.** Zero recrawl and zero AI calls; QA
  and the approved PDF format remain. Reply drafts with PDF attachments are
  mirrored for one-click sending, not auto-sent.
- **Dashboard loopback = no login.** Keep CSRF on POSTs. Keep token auth if
  `AUDIT_DASHBOARD_HOST` is changed to a non-loopback address.
- **Preserve existing work and data.** Additive migrations only; no rewrite,
  no destructive reset, no overwriting originals/index/audit-report, no commit
  of secrets/private data, no live API/email calls in tests.

---

## 3. Baseline and known failure modes

Measured on the live database before implementation (verify again in Phase 0):

- 40 businesses: 9 audited, 24 rejected, 7 researched and blocked after Stage A
  HTTP 429 errors.
- 73 candidate issues/fixes; 10 approved fixes; 12 generated audit versions;
  5 drafts; 0 outbound messages.
- `ai_usage` contains 212 successful logged calls: 11 researcher, 79 strategist,
  74 reviewer, 27 recheck, 6 selection, 15 outreach (~24 calls/audit).
- Actual requests were much higher than 212:
  - discovery scoring called the provider per candidate with `business_id=""`
    and `_log_usage` skipped writing it (40 discovery score events: 19 scored,
    12 skipped before AI, 9 scoring failures);
  - failed HTTP attempts are never logged;
  - provider retries up to 3 attempts on 429/5xx/timeouts;
  - QC malformed-output retry and Stage B/outreach loops multiply calls.
- The cost caps cannot stop this because the free model records `$0.00`.
- The 5 drafts exist only in SQLite; there is no Gmail Drafts integration.
- `dashboard_web.py` requires a token even on loopback; `.env` contains a
  literal shell expression as the token value instead of a real secret.
- Dashboard process is running on `127.0.0.1:5000`; `/healthz` returns 200.
- Test baseline: 113 passed; `compileall` clean; flake8 error gate clean.
- Git: `main` at `fab0219`; 14 modified tracked files uncommitted; existing
  stash preserved. Do not reset, checkout, or stash away this work.

---

## 4. Target request and state design

### 4.1 Per-business AI request budget

| Stage | Behavior | AI requests |
|---|---|---:|
| Discovery / qualification | Deterministic filtering only (default) | 0 |
| Research crawl | Existing bounded HTTP crawl, run once | 0 |
| A — Researcher | One call: identify up to 5 grounded candidate issues | 1 |
| B — Strategist | One call: fixes for all candidates | 1 |
| C — Adversarial reviewer | One call: verdict for every fix | 1 |
| D — Fresh recheck | Fetch each unique evidence URL once, then one batched recheck call | 1 |
| E — Selection | Deterministic rank/dedupe, select at most 3 approved fixes | 0 |
| Outreach draft | One call, at most one repair attempt, hard cap 2 | 1 typical |
| PDF / dossier | Stored snapshot and template | 0 |
| Reply classification | Rule-first; AI only for genuinely ambiguous replies | 0 typical |

Hard limits:

- `AUDIT_AI_DAILY_REQUEST_LIMIT=50` (all providers, all stages, including failed
  attempts, retries, discovery if ever enabled, and replies).
- `AUDIT_AI_MAX_REQUESTS_PER_BUSINESS=7` (includes outreach and retries; count
  every HTTP attempt against the relevant business).
- No retry on 429 / quota responses. Stop all further AI calls through a
  persisted circuit breaker until the reset time; defer the job/stage.
- At most one bounded retry for a genuinely transient network/5xx failure, and
  at most one counted output-repair request for malformed JSON/schema output.
- Every HTTP attempt is recorded before/after the network call, including
  failures, timeouts, deferred attempts, and calls with no business ID.

### 4.2 New additive data model (names may be refined, semantics must stay)

Add schemas via new `SCHEMA_VERSION` migrations; do not drop or rewrite existing
tables/rows.

1. **`ai_request_attempts`** — one row per provider HTTP attempt/reservation:
   `id`, `business_id` (nullable, no cascade deletion of log), `job_id`,
   `stage`, `provider`, `model`, `attempt_no`, `logical_call_id`, `status`
   (`reserved`, `in_flight`, `succeeded`, `failed`, `deferred`), `http_status`,
   `retry_after`, `tokens_in`, `tokens_out`, `cost_usd`, `duration_ms`,
   sanitized `error_type`/`error_message`, `started_at`, `finished_at`.
   Never store prompts, secrets, or private email bodies here.
2. **`ai_circuit_state`** — provider/model or provider key, `open_until`,
   `reason`, `http_status`, `updated_at`. Used to reject/defer calls before they
   hit the provider.
3. **`audit_jobs`** — durable resumable jobs:
   `id`, `business_id`, `job_type` (`audit`, `outreach_draft`, `reply_pdf`,
   `mirror_draft`), `status` (`queued`, `running`, `blocked`, `completed`,
   `failed`, `cancelled`), `stage`, `attempts`, `max_attempts`,
   `next_attempt_at`, `research_run_id`, `payload_json`, `last_error`,
   timestamps. Unique active job per `(business_id, job_type)`; stage checkpoints
   let a 429 at Stage C resume without redoing A/B.
4. **`audit_snapshots`** — immutable per-audit snapshot:
   `id`, `business_id`, `research_run_id`, `created_at`, `reviewed_at`,
   `schema_version`, `payload_json`, `content_sha256`. Contains business
   profile/contact reference, evidence URLs/quotes/content hashes, the three
   approved fixes with review/recheck data. New manual audits create a new
   snapshot; never overwrite an old one.
5. **`impact_events`** — conservative impact evidence:
   `id`, `business_id`, `event_type` (`replied`, `requested_pdf`, `interested`,
   `said_this_helped`, `implemented`, `declined`, `bounced`, etc.),
   `inbound_message_id`, `outbound_message_id`, `source`, `note`,
   `occurred_at`. Automatic events only from observed messages; manual tags
   are labelled manual. Do not infer "implemented" from an email without clear
   evidence.
6. Additive columns required for Gmail draft identity/tracking, e.g. on
   `outreach_drafts`: `message_id`, `mirror_provider`, `mirror_uid`,
   `mirror_folder`, `mirror_status`, `mirror_error`, `mirrored_at`,
   `source`/`created_by` where useful. Add indexes for request counts, active
   jobs, draft message IDs, and snapshot lookup.

### 4.3 Request governor

Create a single centralized request wrapper (`src/ai_governor.py` or equivalent
integrated tightly with `src/ai.py`) used by **all** providers, including mock
for accounting tests:

- Atomically reserve capacity in SQLite (`BEGIN IMMEDIATE` or equivalent)
  before making an HTTP call, checking daily cap, per-business cap, and circuit
  breaker. Reserved/in-flight/failed rows all count, so concurrent calls cannot
  race past limits and crashed calls still count honestly.
- Write the outcome in `finally`/on every error path. Compute/record tokens and
  cost when available. Never swallow failures silently.
- On 429 / quota:
  - record the single failed attempt with status/retry-after;
  - open the circuit until `Retry-After` or the next reset (default next UTC
    day if no reset is supplied);
  - raise a distinct `AIQuotaDeferred`/deferred error that jobs catch without
    marking the business failed;
  - do not sleep/retry/probe repeatedly.
- Remove nested retry loops:
  - provider transport retry only via the governor (max 1 transient retry);
  - `QualityControl._generate_json` must not add an uncounted second retry
    layer; if output repair is needed, make it one counted logical request with
    an explicit cap;
  - outreach composition attempts count individually and stop at the hard cap.
- Keep cost-budget checks and the existing safeguard against non-free
  OpenRouter models when cost caps are zero. Request limits are now the primary
  control for free models.
- Add a request usage query/CLI (`python3 -m src.app requests` or similar) and
  use the same data in the dashboard. Include counts by day/stage/status,
  last 429, circuit state, and per-business usage.

### 4.4 Durable queue and resumable audit

- Add queue module/helpers (e.g. `src/jobs.py` + repository functions).
- `run-daily` and a manual `process-queue` command pump eligible jobs under the
  existing automation lock. No new daemon or second scheduler; cron remains the
  authoritative scheduler. Process backlog first; stop cleanly when the AI
  quota/circuit is exhausted and report deferred, not failed.
- Queue existing `researched` businesses on migration/idempotent enqueue; they
  reuse saved research and must not be crawled again.
- Stage checkpoint rules:
  - A complete when candidate issues for the run are saved; reuse on resume.
  - B complete when fixes for the checked issues are saved; reuse on resume.
  - C verdicts saved per fix; unparseable/missing verdicts reject the affected
    fix honestly, never confirm by omission.
  - D: group fixes by unique evidence URL; fetch each unique URL at most once
    with the existing safe network layer/robots/delay/SSRF rules. Transient
    fetch failure (429/5xx/network) defers the job without calling AI or
    rejecting good evidence. Permanent missing page failure rejects only the
    fixes tied to that URL with an explicit reason. Successful fetches feed one
    batched AI recheck call.
  - E deterministic: no AI call. Rank confirmed fixes by grounded evidence,
    confidence, implementability, and non-duplication; select at most 3. Mark
    verified-but-unselected fixes with an honest reason (e.g. not selected due
    to 3-fix cap) and select fewer than 3 if fewer qualify.
- Audit-once guard: never automatically re-audit a business with a completed
  audit snapshot or active/completed audit job. Manual re-audit (if retained)
  requires an explicit force flag and creates a new versioned snapshot. No
  scheduled recrawls of audited sites.
- After Stage E: create immutable snapshot; mark `audited` if 3 fixes or
  `audited_partial` if fewer; queue outreach only for `audited` businesses.
  Existing statuses/rows remain readable.

---

## 5. Phase-by-phase implementation

Implement phases in order. Update `IMPLEMENTATION_PROGRESS.md` after every task
and run relevant tests before moving on. Do not start with broad UI polish before
the request governor exists.

### Phase 0 — Safety, baseline, backup

Tasks:
- Inspect `git status --short --untracked-files=all` and preserve all existing
  uncommitted changes/stash. Do not clean, reset, or overwrite unrelated edits.
- Run baseline `python3 -m pytest tests/ -q`, `python3 -m compileall -q src`,
  and `flake8 src/ --select=E9,F63,F7,F82 --show-source`.
- Create a **fresh** validated DB backup with `python3 -m src.app backup` before
  any migration/test on the live DB. Record path in the progress file (do not
  commit private files).
- Verify originals/index/audit-report are untouched.
- Record live baseline counts/usage and config values (never print secrets).

Acceptance: fresh backup exists and validates; baseline tests/lint results and
working-tree state recorded; no code behavior changed yet.

### Phase 1 — Request governor and truthful accounting

Tasks:
- Add schema migration(s) for request attempts/circuit state (and supporting
  indexes); test migration from a schema-13 fixture with existing rows.
- Implement the centralized governor and wire OpenCode, OpenRouter, and Mock
  providers through it. Log all attempts including discovery-scoring calls with
  nullable business IDs and failed/retried calls.
- Refactor transport retries to max one transient retry, never on 429; persist
  circuit breaker/reset; add defer exception and resume metadata.
- Remove duplicate uncounted retry multipliers in QC/outreach/provider layers.
- Add config settings/defaults and document them: daily request cap (50),
  per-business cap (7), retry/repair caps, circuit reset behavior. Update
  non-secret local `.env` numeric overrides only where required; never print or
  commit `.env`.
- Add usage CLI and requests-by-stage/status helpers for later dashboard use.
- Tests:
  - every attempt logged, including failed HTTP, retry, and no-business call;
  - cap blocks calls before HTTP; failed calls count;
  - 429 logs once, opens circuit, no retry storm, job deferred;
  - transient 5xx/network allows at most one bounded retry;
  - malformed-output repair counted and capped;
  - existing suite still passes.

Acceptance: no provider request can bypass accounting; simulated 429 produces
exactly one attempt and a deferred state; attempts visible by CLI/query.

### Phase 2 — Durable jobs, batched QC, resume, audit-once

Tasks:
- Add `audit_jobs` (plus additive supporting columns/tables). Add repository
  functions and atomic enqueue/claim/checkpoint/complete/block flow.
- Refactor `QualityControl` into resumable stage methods with batching:
  - Stage A one call, max 5 candidates, all validated/grounded as before.
  - Stage B one call, all candidate issues, strict mapping back to issue IDs.
  - Stage C one call, all fixes, strict per-fix verdict persistence.
  - Stage D unique URL fetches once + one batched AI recheck, deferred on
    transient fetch or AI quota.
  - Stage E deterministic selection of at most 3 distinct verified fixes.
- Adjust per-stage output token budgets so batched JSON fits (not request
  count); keep prompt-injection wrapping and schema validation.
- Update automation to enqueue/process jobs instead of blind per-business loops;
  reuse existing research pages; stop honestly on deferral/quota; report queue
  state. Enqueue the 7 existing `researched` businesses idempotently without
  crawling them again.
- Audit-once guard: skip completed snapshots/jobs; only explicit manual force
  may create a new audit version.
- Mark `audited_partial` when fewer than 3 verified fixes survive; no outreach
  queued. Store all honest surviving fixes.
- Remove the per-issue AI calls in QC; keep five-stage conceptual QC and all
  evidence/anti-fabrication checks. Update tests to reflect intentional batching.
- Tests:
  - mock workflow audit consumes at most 4 QC AI requests (plus 5th for
    outreach later), with one call per stage;
  - 429 at each stage preserves prior checkpoints and resumes without repeating
    earlier stages;
  - unique URL fetched once in Stage D; transient fetch failure defers, not
    mass-rejects;
  - exactly 3 selected when ≥3 qualify; fewer stored honestly; no padded fix;
  - pre-existing researched business reuses stored pages;
  - audited business is not re-audited; snapshot versioning on explicit force.

Acceptance: mocked end-to-end business consumes 4 QC AI requests, yields at
most 3 verified fixes, stores checkpointed state, and survives a simulated
quota outage without request storms or repeated crawls.

### Phase 3 — Zero-AI discovery and qualification gate

Tasks:
- Remove per-candidate AI scoring from the default discovery path. Default
  `AUDIT_DISCOVERY_AI_SCORING=false`. Preserve optional AI scoring only as an
  opt-in **single batched call per discovery run**, counted/logged with nullable
  business ID; it must never be required for discovery.
- Deterministic qualification/preflight:
  - dedupe against existing domains/identities, including rejected/audited;
  - homepage fetch once through safe network layer; reject unreachable,
    parked/coming-soon, empty, or spam-like pages;
  - keep strict chain/franchise/too-large rejection using observed site
    signals; preserve existing legitimate small-business checks and avoid
    brittle false positives;
  - extract and validate a usable public email; placeholder/filler/noreply
    addresses are invalid. Allow at most a small bounded number (e.g. two) of
    contact/about page fetches to find a real email; require public email before
    status `qualified`;
  - store rejection/acceptance reasons and evidence; make deterministic fit
    signals explicit and testable.
- Before queuing an audit for existing `qualified`/new records, perform a cheap
  no-AI preflight (contact email and fit still present) so bad-fit businesses
  never consume QC requests. Existing audited records are preserved untouched.
- Ensure discovery/qualification never calls the provider by default and
  remains honest in offline/unconfigured modes. Keep discovery source bounds
  and max new prospects/run.

Acceptance: tests prove default discovery + qualification make zero AI calls;
a candidate without usable email or with chain signals is rejected before any
research/QC; existing offline/mock discovery tests pass.

### Phase 4 — Dashboard: loopback access, requests/queue visibility, dossiers

Tasks:
- Loopback auto-login: when configured host and request origin are loopback,
  create authenticated session + CSRF token without `/login`. Non-loopback host
  still requires the configured token. Keep POST CSRF protection, security
  headers, `/healthz`, and default `127.0.0.1:5000` binding.
- Handle the malformed local `.env` token safely: loopback works without it;
  for LAN mode document/ensure a real generated token is used without printing
  or committing it. Update startup print/README instructions.
- Update dashboard UI:
  - stats for requests today/cap, tokens/cost, queue states, audited/partial
    audits, drafts ready/queued, accepted sends (explicitly not delivered),
    replies, PDFs;
  - request-usage panel showing stage/status breakdown, last 429, circuit
    reset/blocked-until, recent sanitized attempts;
  - job queue/blocked panel with reasons and next retry;
  - one-click draft table: ready drafts, recipient/business, subject/body
    preview, Gmail mirror state, **Send** and **Send all** buttons (no prior
    Approve step), plus skip/reject for user control; show cap and remaining
    daily slots;
  - business dossier page showing profile/contact source, snapshot date,
    evidence links/quotes, three fixes + review/recheck, drafts, actual sent
    email, PDFs, inbound replies, and impact events;
  - only expose whitelisted sanitized fields; never render tokens/passwords or
    raw provider error dumps.
- Add/extend repository queries and routes; keep existing UI functionality
  (discover, run cycle, sync inbox, reject/view, events) intact.
- Tests: loopback no-login; LAN still token-protected; CSRF required on POST;
  dashboard displays request/queue/dossier data; no secrets rendered; existing
  dashboard tests updated for intentional auth change.

Acceptance: opening `http://127.0.0.1:5000` locally requires no token, Send
action is one click/one POST with CSRF, and the page clearly shows request usage
and blocked/deferred work.

### Phase 5 — Gmail Drafts mirror, one-click Send/Send all, Sent sync

Tasks:
- Extract a shared MIME builder used by SMTP and IMAP draft mirroring so subject,
  body, attachments, threading headers, and stable `Message-ID` are identical.
  Persist the stable message ID on the draft; never regenerate it between mirror
  and send.
- Extend `EmailProvider` with optional safe methods (implement for
  `ImapSmtpProvider`, `MockEmailProvider`, and safe `not_configured` behavior for
  others):
  - detect special-use folders via IMAP LIST flags (`\\Drafts`, `\\Sent`) with
    Gmail name fallbacks (`[Gmail]/Drafts`, `[Gmail]/Sent Mail`);
  - append a draft to Drafts with `\\Draft` flag (IMAP APPEND), return status/UID
    or clear error; optionally fetch latest mirrored draft content for sync;
  - delete a mirrored draft by UID/Message-ID safely;
  - sync Sent Mail read-only, parse sent messages, dedupe by Message-ID/custom
    audit header, and return actual sent subject/body/recipient/date.
- Draft lifecycle:
  - generation creates ready drafts (new canonical state e.g. `ready_to_send`;
    accept legacy `awaiting_approval`/`approved` as ready without bulk rewriting
    historical rows);
  - morning preparation: process backlog, sync Sent first, sync inbox/replies,
    generate audit/outreach work within AI cap, mirror reply drafts (with PDF)
    immediately, then mirror at most the remaining daily **cold** allowance
    (default 3) of eligible initial drafts. Mark mirror status/error; never
    mirror more than cap; skipped backlog waits next day; replies are excluded
    from the cold cap but still subject to a separate safety cap;
  - eligibility checks: recipient valid, DNC/block/bounce/replied/conversation
    active checks, no duplicate to same business, no existing successful send,
    daily caps.
- One-click dashboard send:
  - `send_draft_now` atomically records the human send decision/approval plus
    delivers in one guarded action (idempotent, serialized lock); accepts ready
    or legacy-ready states;
  - if a Gmail mirror exists, refresh from the latest Gmail draft content when
    feasible so edits made in Gmail are not lost; otherwise send the stored
    content with a clear UI note;
  - on SMTP accepted, record `accepted` (never delivered), update draft, and
    remove the Gmail mirror; if mirror deletion fails, keep a cleanup marker and
    rely on Sent sync/Message-ID dedupe. On failure, keep mirror/ready state and
    report sanitized error; never re-send a prior unknown submission;
  - `send_all_ready` syncs Sent first, sends only eligible drafts up to remaining
    cap, and stops/reports on cap/error without double-sending or continuing
    past the cold cap. One click on Send all includes the human approval
    action.
- Gmail Sent sync:
  - when the user clicks Send in Gmail, next sync (and before each send-all)
    finds the sent message by Message-ID, updates the draft to sent, records an
    `outbound_messages` row with actual sent subject/body/recipient, status
    `accepted`, `delivery_confirmed=0`, and source `gmail_sent_sync`;
  - idempotent: repeated syncs never duplicate messages; if draft was deleted
    without sending, mark mirror missing and surface for manual decision, not
    endless recreate loops;
  - add a Sync Gmail / Sync Sent action (or fold into existing Sync Inbox) and
    report counts/errors honestly.
- Update existing 5 drafts via the new flow when the live morning job runs; do
  not send them during development. In tests use MockEmailProvider/offline only.
- Tests:
  - mock mirror append/dedupe/cap; 3 cold max, remaining queued next day;
  - dashboard one-click send accepted, removes mirror, idempotent, CSRF
    enforced, DNC/reply blocks send;
  - simulated Gmail-sent message sync records actual sent content/status and
    prevents duplicate dashboard send;
  - Gmail-edited draft content is preserved through send path/sync;
  - mirror failure keeps ready draft with visible error; no real IMAP/SMTP
    network in tests.

Acceptance: with mock email, 3 cold drafts appear mirrored/ready, one click
marks them accepted exactly once, Gmail-sent simulation is recorded without a
second send, and caps/block rules hold.

### Phase 6 — Dossier, snapshot PDFs, replies, impact

Tasks:
- Create immutable `audit_snapshots` at successful Stage E completion with the
  exact 3 verified fixes, evidence URLs/quotes/content hashes, review/recheck
  results, and profile/contact references. Preserve older snapshots.
- Add `src/dossier.py` (or equivalent) to assemble one complete per-business
  dossier from DB + stored files:
  name/website/location/industry/status, contacts + source, review date,
  evidence, fixes, drafts, sent messages, PDFs, replies with raw headers/body,
  classifications, and impact events. Provide dashboard page and export
  (JSON/Markdown under private only). Never expose it without dashboard auth
  mode/loopback protection.
- PDF generation:
  - default path builds from latest immutable snapshot and stored approved
    fixes, with no live recrawl (`revalidate_first=False` default for
    reply/snapshot path); preserve explicit optional live-revalidate mode only
    if requested;
  - include reviewed date/snapshot identity honestly; keep existing approved
    formatting, footer/AUDIT_PROCESS text, UTF-8 handling, QA, versioned output
    under `private/pdfs/`; originals/index/audit-report untouched.
- Reply handling:
  - make classification rule-first deterministic for obvious cases
    (request PDF, unsubscribe/refusal, out-of-office/auto-reply/bounce,
    clear interest/decline); use at most one counted AI call only for genuinely
    ambiguous messages, within daily cap; failures go to manual review, never
    guessed.
  - when an inbound reply arrives, stop future cold outreach to that business
    and cancel/remove any unsent initial cold draft/mirror so it cannot be sent
    later.
  - for positive/request-PDF replies: generate/find QA-passed PDF from snapshot
    (0 AI), create threaded reply draft using existing deterministic templates
    (0 AI) with attachment, mirror into Gmail Drafts immediately for one-click
    Send (no auto-send). Questions/ambiguous/negative route to manual review
    or DNC honestly.
  - record conservative impact events from observed replies; allow manual tags
    labelled manual; do not claim delivery unless explicit evidence exists.
- Tests:
  - PDF generated from snapshot succeeds with network disabled/failing and
    makes no fetch/AI call; QA still passes; approved fixes present/rejected
    absent; Unicode regression stays;
  - reply request PDF creates threaded draft with attachment in mock Drafts and
    no send;
  - reply cancels unsent cold draft/mirror; DNC/bounce/unsubscribe block;
  - ambiguous classification fallback counted/manual review;
  - dossier includes all required fields and impact events; no live calls.

Acceptance: a stored audit can produce the PDF and dossier with zero AI and
zero live website requests; reply PDF draft is ready in Gmail for one click;
any reply stops cold outreach to that business.

### Phase 7 — Integration verification, migration, docs, handoff

Tasks:
- Run full suite (`pytest tests/ -q`), `compileall`, flake8 error gate, optional
  mypy; add focused tests for all new behavior; ensure existing workflow tests
  are updated only for intentional changes and all relevant old guarantees
  remain (prompt-injection, SSRF, robots, DNC, provider-accepted honesty,
  backups/restores, PDF QA, no secret leakage).
- Update `README.md`, `AGENTS.md`, `AUDIT_PROCESS.md` as needed for changed
  workflow (loopback no-login, one-click send, request governor, Gmail mirror,
  snapshots, 3-fix rule) without contradicting preserved decisions.
- Migration rehearsal on a temporary copy of the live DB first; verify row
  counts and existing 5 drafts/9 audits/7 researched remain intact and enqueue
  idempotently; then create another fresh backup before applying to live DB.
  Never touch `originals/`, `index.html`, `audit-report.pdf`.
- Restart the local dashboard only after code/tests are ready; verify
  `/healthz`, loopback access without token, CSRF rejection, requests panel,
  queue status, draft/dossier pages. Do not click live Send or make live AI/IMAP
  writes during verification unless the user explicitly authorizes a live
  smoke after handoff.
- Verify no secrets/private data are staged/tracked, preserve existing
  uncommitted work, and leave a clear final summary plus updated progress file.
  Do not commit unless asked.

Acceptance: full suite passes; compile/lint pass; migration verified on copy and
live with backup; dashboard healthy; no accidental sends/live calls; progress
file fully up to date with residual risks/next steps.

---

## 6. Configuration additions (suggested names)

- `AUDIT_AI_DAILY_REQUEST_LIMIT=50`
- `AUDIT_AI_MAX_REQUESTS_PER_BUSINESS=7`
- `AUDIT_AI_MAX_RETRIES` capped to 1 transient retry (update non-secret local
  override from 3 to 1 as appropriate)
- `AUDIT_AI_MAX_OUTPUT_REPAIRS=1`
- `AUDIT_AI_CIRCUIT_RESET_TZ=UTC` (or honor provider Retry-After/reset)
- `AUDIT_MIN_VERIFIED_FIXES=3`
- `AUDIT_MAX_FIXES=3` (align with existing `AUDIT_MAX_RECOMMENDATIONS`)
- `AUDIT_DISCOVERY_AI_SCORING=false`
- `AUDIT_MAX_COLD_OUTREACH_PER_DAY=3`
- `AUDIT_MAX_REPLIES_PER_DAY=5` (safety cap; replies excluded from cold cap)
- `AUDIT_DASHBOARD_LOOPBACK_NO_AUTH=true`
- `AUDIT_PDF_FROM_SNAPSHOT=true` (and default reply revalidate off)

Existing cost caps and non-free model safeguard stay. Never print secrets;
only update non-secret local `.env` values carefully if required and never
commit `.env`.

---

## 7. Non-negotiable invariants and test gates

- Preserve five-stage QC concepts, evidence grounding, adversarial review,
  fresh recheck, no fabrication; exactly 3 max final fixes.
- Preserve prompt-injection wrapping/sanitization, URL/SSRF safety, robots,
  crawl bounds, exact evidence matching, schema validation.
- Preserve human send action and explicit no-auto-send rule; provider/SMTP
  acceptance is `accepted`, never delivery.
- Preserve DNC, bounce/refusal handling, unsubscribe, reply stops cold outreach.
- Preserve additive migrations, backup/restore validation, originals/api
  preservation, private data isolation, no secret exposure.
- Tests must use mock AI, mock email, offline discovery, blocked live network;
  no live AI, SMTP, IMAP, OSM, search, or dashboard-send side effects.
- Update progress file at the end of **every** task, not only at the end of a
  phase. Record test commands/results, files, remaining risk, and next step.
