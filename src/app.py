"""Small-business audit application — command-line entry point.

Usage:
  python3 -m src.app init-db              # initialise SQLite DB + schema
  python3 -m src.app run-daily            # execute the full daily routine
  python3 -m src.app dashboard            # show current state / metrics
  python3 -m src.app discover             # discover candidate businesses
  python3 -m src.app qualify              # qualify new businesses
  python3 -m src.app research <business_id>        # crawl a business website
  python3 -m src.app qc <business_id>              # run multi-stage quality control
  python3 -m src.app outreach <business_id> <fix_id>  # draft and queue outreach for approval
  python3 -m src.app pdf <business_id>             # generate + QA a business-specific audit PDF
  python3 -m src.app sync-inbox           # synchronise and classify incoming replies
  python3 -m src.app sync-sent            # read-only Gmail Sent sync (records actual sent content)
  python3 -m src.app prepare-drafts       # mirror reply drafts + up to cold cap into Gmail Drafts
  python3 -m src.app schedule             # show authoritative scheduling config (cron)
  python3 -m src.app backup               # create a consistent timestamped DB backup
  python3 -m src.app restore <path>       # validate and restore DB from a backup
  python3 -m src.app portfolio            # generate verified portfolio preview (never publishes)
  python3 -m src.app snapshot             # snapshot current published portfolio
  python3 -m src.app web                  # start local dashboard UI (http://127.0.0.1:5000)
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from .config import CONFIG
from .db import init_db
from .discovery import discover, ingest_candidates
from .qualification import qualify_all
from .research import BrowserRenderer, research_business
from .quality_control import QualityControl
from .outreach import (
    count_sent_today,
    draft_outreach,
    list_awaiting_approval,
    prepare_morning_drafts,
    submit_for_approval,
    sync_sent_messages,
)
from .conversations import sync_inbox
from .pdf import generate_audit_pdf, qa_pdf
from .automation import AutomationScheduler, scheduler_status
from .backup import backup, list_backups, restore
from .portfolio import (
    generate_portfolio_preview,
    portfolio_diff,
    portfolio_metrics,
    snapshot_current,
)
from .dashboard_web import dashboard_token, run as run_web
from .repositories import (
    get_business,
    get_dashboard_counts,
    get_fix_recommendations,
    get_outreach_draft_by_id,
    list_businesses,
)


def cmd_init_db() -> None:
    version = init_db()
    print(f"Database initialised (schema v{version}) at {CONFIG.db_path}")


def cmd_run_daily() -> None:
    scheduler = AutomationScheduler()
    result = scheduler.run_daily(trigger="manual")
    print(json_safe(result))


def cmd_discover() -> None:
    if CONFIG.discovery_offline:
        print("Discovery offline mode enabled (AUDIT_DISCOVERY_OFFLINE=true); no live requests made.")
        discover()
        return
    candidates = discover()
    created = ingest_candidates(candidates)
    print(f"Discovered {len(candidates)} candidates; created {len(created)} new business records")


def cmd_qualify() -> None:
    results = qualify_all()
    accepted = sum(1 for r in results if r.accepted)
    print(f"Qualified {accepted}/{len(results)} businesses")


def cmd_research(business_id: str) -> None:
    biz = get_business(business_id)
    if not biz:
        print(f"Unknown business {business_id}")
        return
    research = research_business(business_id, biz["website"], browser=BrowserRenderer())
    print(f"Inspected {research.pages_inspected} pages. {research.summary}")


def cmd_qc(business_id: str, force: bool = False) -> None:
    biz = get_business(business_id)
    if not biz:
        print(f"Unknown business {business_id}")
        return
    qc = QualityControl(business_id)
    result = qc.run_full_pipeline(biz["website"], reuse_research=True, force=force)
    print(f"QC for {biz['name']}: {result['pages_inspected']} pages, "
          f"{result['candidate_issues']} candidate issues, "
          f"{result['fixes_drafted']} fixes drafted, "
          f"{result['fixes_approved']} approved ({result['status']})")
    if result.get("reason"):
        print("Note:", result["reason"])
    if result.get("errors"):
        print("Errors:", result["errors"])
    if result.get("stage_warnings"):
        print("Warnings:", result["stage_warnings"])


def cmd_process_queue() -> None:
    from .jobs import enqueue_researched_jobs, process_audit_jobs

    enqueued = enqueue_researched_jobs(limit=None)
    processed = process_audit_jobs(limit=CONFIG.max_audit_jobs_per_run)
    print(f"Enqueued {len(enqueued['enqueued'])} audit job(s); "
          f"{len(enqueued['existing'])} already active.")
    print(f"Processed {processed['processed']} job(s): "
          f"{processed['completed_count']} completed, "
          f"{processed['deferred_count']} deferred, "
          f"{processed['blocked_count']} blocked.")
    print(f"Queue: {processed['queue']}")
    if processed.get("stopped_due_to_deferral"):
        print("Stopped early because work was deferred (quota/rate-limit/transient fetch).")
    for err in processed.get("errors", []):
        print("Error:", err)


def cmd_outreach(business_id: str, fix_id: str) -> None:
    biz = get_business(business_id)
    if not biz:
        print(f"Unknown business {business_id}")
        return
    fixes = get_fix_recommendations(business_id)
    if not any(f["id"] == fix_id for f in fixes):
        print(f"Fix {fix_id} not found for business {business_id}")
        return
    draft = draft_outreach(business_id=business_id, fix_id=fix_id)
    if draft.status == "draft":
        submit_for_approval(draft.id)
    current = get_outreach_draft_by_id(draft.id) or {}
    print(f"Outreach draft for {biz['name']} (status: {current.get('status', draft.status)}; not sent):")
    print(f"  To: {draft.recipient or '(no recipient resolved)'}")
    print(f"  Subject: {draft.subject}")
    print(draft.body[:400])
    print("Ready in the dashboard; one-click Send records your decision and delivers once.")


def cmd_pdf(business_id: str) -> None:
    biz = get_business(business_id)
    if not biz:
        print(f"Unknown business {business_id}")
        return
    try:
        result = generate_audit_pdf(business_id=business_id)
    except Exception as exc:
        print(f"PDF generation failed: {exc}")
        return
    qa = result.get("qa") or qa_pdf(result["audit_id"])
    print(f"Generated audit PDF: {result['filename']} (status: {result.get('status')})")
    print(f"QA: {'PASS' if qa.get('ok') else 'FAIL'}")
    for c in qa.get("checks", []):
        print(f"  {c['name']}: {'OK' if c.get('ok') else 'FAIL'} {c.get('value', '')}")


def cmd_sync_inbox() -> None:
    result = sync_inbox()
    if result.get("note"):
        print(f"Inbox sync: {result['note']} (synced {result.get('synced', 0)})")
    if result.get("error"):
        print(f"Inbox sync error: {result['error']}")
    print(f"Synced {result.get('synced', 0)} new messages "
          f"({result.get('skipped_duplicates', 0)} duplicates skipped)")
    for c in result.get("classified", []):
        print(f"  {c['sender']}: {c['classification']} ({c['confidence']})")


def cmd_sync_sent() -> None:
    result = sync_sent_messages()
    if result.get("status") == "not_configured":
        print("Sent sync: provider not configured (no Sent sync performed)")
        return
    if result.get("error"):
        print(f"Sent sync error: {result['error']}")
        return
    print(
        f"Sent sync: {result.get('synced', 0)} newly matched, "
        f"{result.get('duplicates', 0)} duplicate(s), "
        f"{result.get('unmatched', 0)} unmatched, "
        f"{result.get('missing', 0)} missing mirror(s) "
        "(accepted; delivery not confirmed)"
    )
    for err in result.get("errors") or []:
        print("  Error:", err)


def cmd_prepare_drafts() -> None:
    result = prepare_morning_drafts()
    if result.get("status") == "not_configured":
        print("Draft mirror: provider not configured; drafts remain ready in the dashboard")
        return
    print(
        f"Draft mirror: {result.get('reply_mirrored', 0)} reply, "
        f"{result.get('cold_mirrored', 0)} cold mirrored; "
        f"cold remaining {result.get('cold_remaining_after')}; "
        f"skipped over cold cap {result.get('skipped_cold_cap', 0)}"
    )
    for err in result.get("errors") or []:
        print("  Error:", err)


def cmd_dashboard() -> None:
    counts = get_dashboard_counts()
    print("=== Small-Business Audit Dashboard ===")
    for key, value in counts.items():
        print(f"  {key}: {value}")
    print(f"\nPending outreach approvals: {len(list_awaiting_approval())}")
    print(f"Messages provider-accepted today (not delivery): {count_sent_today()}")


def cmd_requests() -> None:
    from .ai_governor import next_reset_iso, today_start_iso
    from .repositories import (
        get_ai_circuit_state,
        get_ai_request_counts_today,
        get_ai_requests_by_stage_status,
        get_recent_ai_attempts,
    )

    today = today_start_iso()
    counts = get_ai_request_counts_today(today)
    print("=== AI Request Usage (today, UTC) ===")
    print(
        f"Counted requests: {counts['requests_counted']} / "
        f"daily cap {CONFIG.ai_daily_request_limit} "
        f"(per-business cap {CONFIG.ai_max_requests_per_business})"
    )
    print(f"By status: {counts['by_status']}")
    print(
        f"Tokens in/out: {counts['tokens_in']}/{counts['tokens_out']} · "
        f"cost USD {counts['cost_usd']:.4f}"
    )
    print("\nBy stage/status (today):")
    for row in get_ai_requests_by_stage_status(today):
        print(f"  {row['stage']:20s} {row['status']:10s} {row['c']}")
    last_429 = counts.get("last_429")
    if last_429:
        print(
            f"\nLast 429: {last_429.get('started_at')} stage={last_429.get('stage')} "
            f"provider={last_429.get('provider')} retry_after={last_429.get('retry_after')}"
        )
    else:
        print("\nLast 429: none")
    circuits = get_ai_circuit_state()
    print(f"\nCircuit state (next reset {next_reset_iso()}):")
    if not circuits:
        print("  (no circuit records)")
    for c in circuits:
        state = "OPEN" if c.get("is_open") else "closed"
        print(
            f"  {c.get('provider')}/{c.get('model') or '*'}: {state} "
            f"until={c.get('open_until')} reason={str(c.get('reason') or '')[:80]}"
        )
    print("\nRecent sanitized attempts:")
    for a in get_recent_ai_attempts(15):
        print(
            f"  {a.get('started_at')} {a.get('stage')} {a.get('status')} "
            f"http={a.get('http_status')} business={a.get('business_id') or '-'}"
        )


def cmd_schedule() -> None:
    status = scheduler_status()
    print("Authoritative scheduler: cron (OpenCode native automation disabled)")
    if CONFIG.automation_scheduler != "cron":
        print(
            f"Note: AUDIT_AUTOMATION_SCHEDULER={CONFIG.automation_scheduler!r} is ignored; "
            "cron is the single authoritative scheduler."
        )
    print(f"Automation enabled: {status['automation_enabled']}")
    print(f"Timezone: {status['timezone']}")
    print("Recommended crontab entry:")
    print(status["cron_line"])


def cmd_backup() -> None:
    path = backup()
    print(f"Backup created: {path}")


def cmd_restore(backup_path: str) -> None:
    restore(Path(backup_path))
    print(f"Restored from: {backup_path}")


def cmd_portfolio() -> None:
    m = portfolio_metrics()
    print("Verified portfolio metrics:")
    for k, v in m.items():
        print(f"  {k}: {v}")
    preview = generate_portfolio_preview()
    print(f"Preview written to: {preview} (never auto-published)")
    diff = portfolio_diff()
    if diff:
        print("\n--- Diff vs current index.html (review before publishing) ---")
        print(diff[:4000])
    else:
        print("\nPreview is consistent with current index.html.")


def cmd_snapshot() -> None:
    path = snapshot_current()
    print(f"Portfolio snapshot saved: {path}")


def cmd_web() -> None:
    """Start the local web dashboard (control panel)."""
    host = CONFIG.dashboard_host
    port = CONFIG.dashboard_port
    print(f"Starting dashboard at http://{host}:{port}")
    print("Press Ctrl+C to stop.")
    run_web()


def json_safe(obj) -> str:
    import json
    return json.dumps(obj, indent=2, default=str)


def main(argv: Optional[list] = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        print(__doc__)
        return 1
    command = argv[0]
    args = argv[1:]
    try:
        if command == "init-db":
            cmd_init_db()
        elif command == "run-daily":
            cmd_run_daily()
        elif command == "discover":
            cmd_discover()
        elif command == "qualify":
            cmd_qualify()
        elif command == "research":
            if not args:
                print("Usage: research <business_id>"); return 1
            cmd_research(args[0])
        elif command == "qc":
            if not args:
                print("Usage: qc <business_id> [--force]"); return 1
            cmd_qc(args[0], force=("--force" in args[1:]))
        elif command == "process-queue":
            cmd_process_queue()
        elif command == "outreach":
            if len(args) < 2:
                print("Usage: outreach <business_id> <fix_id>"); return 1
            cmd_outreach(args[0], args[1])
        elif command == "pdf":
            if not args:
                print("Usage: pdf <business_id>"); return 1
            cmd_pdf(args[0])
        elif command == "sync-inbox":
            cmd_sync_inbox()
        elif command == "sync-sent":
            cmd_sync_sent()
        elif command == "prepare-drafts":
            cmd_prepare_drafts()
        elif command == "dashboard":
            cmd_dashboard()
        elif command == "requests":
            cmd_requests()
        elif command == "schedule":
            cmd_schedule()
        elif command == "backup":
            cmd_backup()
        elif command == "restore":
            if not args:
                print("Usage: restore <backup_path>"); return 1
            cmd_restore(args[0])
        elif command == "portfolio":
            cmd_portfolio()
        elif command == "snapshot":
            cmd_snapshot()
        elif command == "web":
            cmd_web()
        else:
            print(f"Unknown command: {command}")
            return 1
    except Exception as exc:  # pragma: no cover - top-level safety
        print(f"ERROR: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
