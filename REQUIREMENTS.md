# Small-Business Website Audit — Requirements

This document lists the verifiable requirements for the audit automation system.
Use it as the acceptance criteria when re-running the reliability audit.

## Environment & Dependencies
- Python 3.13+
- Installed packages: requests, beautifulsoup4, Flask, weasyprint, pypdfium2, Pillow, pytest, playwright
- Crontab entries:
  - `@reboot` start-audit.sh
  - `0 9 * * *` run-daily (CRON_TZ=Europe/London)
  - `0 3 * * *` playwright install
- `.env` must contain: AUDIT_DISCOVERY_OFFLINE=false, AUDIT_DISCOVERY_WEB_SEARCH=true,
  AUDIT_AI_PROVIDER=opencode, OpenRouter key, Gmail SMTP/IMAP credentials, dashboard token.

## Database Integrity
- `init-db` must be idempotent and produce schema v13.
- Foreign keys must be enforced (`PRAGMA foreign_keys=ON`).
- Required tables: businesses, outreach_drafts, inbound_messages, generated_audits,
  fix_recommendations, evidence, pages, automation_runs, do_not_contact.
- Duplicate domain (www vs non-www) must be rejected by deduplication logic.

## Discovery
- `discover` must return >0 candidates when online.
- Placeholder URLs (example.com, invalid, localhost, etc.) must be rejected.
- Non-HTTP schemes (ftp, javascript, data) must be rejected.
- www vs non-www deduplication: same domain ingested twice → exactly 1 business row.
- Malformed URLs must not crash `safe_get`; return error FetchResult.

## Qualification
- Valid business with public contact → accepted with clear reason.
- Rejections must return clear `rejected_reason` for: chain names (Mega Holdings),
  parked domains, unreachable sites, no contact channel, insufficient content.
- Word-boundary guard: "Bakersfield Cafe" must NOT be falsely rejected as a chain.
- Qualify without stored homepage must reject ("no stored homepage"); never silently qualify.

## Research
- pages_inspected counts only successful 200 pages; 404s recorded but not counted.
- robots.txt Disallow paths must be blocked; allowed paths inspected.
- Off-site redirects must not be inspected and must be recorded as a limitation.
- BrowserRenderer.available must be True (Playwright installed).
- Cross-page contact contradiction (email/phone differing across pages) must be detected.

## AI Quality-Control Pipeline
- 5 stages: researcher → strategist → reviewer → recheck → selection.
- Schema-invalid researcher output must fail safely; no fabricated evidence/fixes saved.
- Missing strategist response must fail with "Stage B" error; status != completed.
- Reviewer reject + counter-evidence → fix status = rejected, fixes_approved = 0.
- Fresh fetch returning 404 on recheck → downgrade/reject, conclusion = downgraded.
- Selection: duplicate fix_id, unknown fix_id, and > max_recommendations_per_business
  must each raise AIError; no statuses change.
- Prompt-injection resistance: untrusted content must be stripped and wrapped
  in an `<untrusted_*>` tag with a data-only warning.
- Budget enforcement: AUDIT_AI_MAX_COST_PER_BUSINESS must stop the AI stage
  without fabricating results.

## Outreach & Sending (no real sends)
- Draft outreach must have status awaiting_approval (not sent).
- draft_outreach must block: unapproved fix, missing recipient, do-not-contact business.
- submit_for_approval → awaiting_approval; approve_draft → approved; sent_at remains NULL.
- send_approved_draft with mock provider → status "accepted", delivery_confirmed = False,
  no delivery claimed.
- Concurrent sends of same draft → exactly 1 provider send; statuses ["accepted","already_sent"].
- Daily outreach limit (AUDIT_MAX_OUTREACH_PER_DAY) must rate-limit subsequent sends.
- Attachment safety: /etc/passwd or missing file → send fails, not accepted.
- DNC added after draft must block both approval and sending.

## Email Provider & Inbox
- Live IMAP/SMTP login (read-only, no send) must succeed with .env credentials.
- sync_inbox must deduplicate by provider_message_id.
- Conversation threading via In-Reply-To / References must work across differing sender domains.
- Automated replies (OOO, bounce, auto-submitted) must be classified as such, not interest.
- Refusal ("please stop emailing me") must trigger do-not-contact and block future drafts
  (signal-based, not AI-dependent).
- Low-confidence classification must flag manual_review = 1.

## PDF Generation
- Generated PDF must not be a copy of audit-report.pdf; business-specific content.
- qa_pdf must pass: no overflow, page breaks OK, fonts embedded.
- AUDIT_PDF_REVALIDATE=true must revalidate website evidence before generation.
- (business_id, version) must be unique in generated_audits.
- PDF must contain business-specific evidence (exact URL, phone, observation), not placeholders.
- originals/audits/*.pdf must remain untouched.

## Dashboard
- Web UI binds 127.0.0.1:5000.
- /healthz returns 200 without auth.
- / returns 302 to /login without valid session.
- Login with dashboard token sets session cookie; homepage returns 200.
- CSRF token required on state-changing POSTs (approve, reject, send).
- Buttons: "Run Daily Cycle Now", "Sync Inbox", "Discover Businesses" call correct API endpoints.
- Approve does NOT send; Send Approved is a separate action.

## Daily Automation
- run-daily JSON output must include every stage: inbox, conversations, discovery,
  qualification, research, quality_control, outreach, reports — each with a status.
- Stages must be isolated: one stage's exception must not stop others (outcome =
  partial_failure or success).
- Run state persisted: automation_runs has start/end timestamps, outcome, summary JSON.
- Overlapping runs blocked: second concurrent run-daily returns "skipped".
- Interrupted "started" runs recovered on next run.
- Offline discovery (AUDIT_DISCOVERY_OFFLINE=true) returns status "offline", no live requests.
- Playwright auto-update cron must exist in crontab.

## Preservation & Privacy
- .env, private/, data/, emails/, logs/, pdfs/ must be in .gitignore.
- No credentials printed in logs or stdout.
- index.html and audit-report.pdf unmodified.
- 16 original PDFs in originals/audits/ unmodified (git diff empty).
