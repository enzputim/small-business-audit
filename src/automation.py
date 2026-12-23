"""Daily automation scheduler.

Orchestrates the daily routine stages. Cron is the single authoritative
scheduler; the legacy OpenCode native automation integration is disabled so
there is never a duplicate scheduler. Runs are protected by an in-process lock
and a cross-process advisory file lock, and persistent state is recorded in
``automation_runs``. Interrupted runs left in ``started`` are recovered on the
next run.
"""
from __future__ import annotations

import fcntl
import json
import os
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from .config import CONFIG
from .repositories import (
    add_automation_run,
    add_daily_summary,
    complete_automation_run,
    get_active_outreach_draft,
    get_businesses_by_status,
    get_dashboard_counts,
    get_fix_recommendations,
    mark_interrupted_automation_runs,
    record_event,
    update_business_status,
)
from .discovery import discover, ingest_candidates
from .qualification import preflight_business, qualify_all
from .research import BrowserRenderer, research_business
from .conversations import sync_inbox
from .outreach import (
    count_sent_today,
    draft_outreach,
    list_awaiting_approval,
    prepare_morning_drafts,
    submit_for_approval,
    sync_sent_messages,
)

_LOCK = threading.Lock()
_RUNNING = False


def _local_now() -> datetime:
    try:
        tz = ZoneInfo(CONFIG.automation_timezone)
    except Exception:
        tz = timezone.utc
    return datetime.now(tz)


class AutomationScheduler:
    """Runs the daily routine. Overlapping runs are blocked across processes."""

    def __init__(self, on_complete: Optional[Callable[[dict], None]] = None):
        self.on_complete = on_complete
        self.last_result: Optional[dict] = None

    # ------------------------------------------------------------------ #
    # Public entry points
    # ------------------------------------------------------------------ #
    def run_daily(self, trigger: str = "manual") -> dict:
        """Execute the full daily routine. Returns a summary dict."""
        global _RUNNING
        lock_fd: Optional[int] = None
        lock_path = CONFIG.private_dir / "automation.lock"
        CONFIG.private_dir.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            if _RUNNING:
                record_event(
                    "automation.skipped",
                    "Daily run skipped: another run is already in progress in this process",
                )
                return {
                    "status": "skipped",
                    "reason": "another run already in progress",
                    "trigger": trigger,
                }
            try:
                lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                if lock_fd is not None:
                    try:
                        os.close(lock_fd)
                    except OSError:
                        pass
                record_event(
                    "automation.skipped",
                    "Daily run skipped: another process holds the automation lock",
                )
                return {
                    "status": "skipped",
                    "reason": "another process holds the automation lock",
                    "trigger": trigger,
                }
            _RUNNING = True
            try:
                os.ftruncate(lock_fd, 0)
                os.write(lock_fd, f"pid={os.getpid()}\n".encode("ascii"))
            except Exception:
                pass

        start = datetime.now(timezone.utc)
        run_id = f"run-{int(start.timestamp())}-{secrets.token_hex(3)}"
        summary: dict = {
            "run_id": run_id,
            "trigger": trigger,
            "started_at": start.isoformat(),
            "stages": {},
            "errors": [],
        }

        try:
            # Recover any prior crashed run left in 'started' (safe: we hold lock).
            recovered = mark_interrupted_automation_runs()
            if recovered:
                summary["recovered_interrupted_runs"] = recovered
            add_automation_run(id=run_id, name="daily_audit", status="started")

            stage_methods = [
                ("inbox", self._stage_inbox),
                ("conversations", self._stage_conversations),
                ("discovery", self._stage_discovery),
                ("qualification", self._stage_qualification),
                ("research", self._stage_research),
                ("quality_control", self._stage_quality_control),
                ("outreach", self._stage_outreach),
                ("draft_mirror", self._stage_draft_mirror),
                ("reports", self._stage_reports),
            ]
            failed_stages = 0
            for name, method in stage_methods:
                try:
                    result = method()
                    summary["stages"][name] = result
                    if isinstance(result, dict):
                        for err in result.get("errors") or []:
                            summary["errors"].append(f"{name}: {err}")
                except Exception as exc:  # isolate stage failures
                    failed_stages += 1
                    error_text = f"{type(exc).__name__}: {exc}"
                    summary["stages"][name] = {"status": "error", "error": error_text}
                    summary["errors"].append(f"{name}: {error_text}")
                    record_event(
                        "automation.stage_failed",
                        f"Daily run {run_id} stage {name} failed: {error_text}",
                    )

            if failed_stages == len(stage_methods):
                summary["outcome"] = "failure"
            elif summary["errors"]:
                summary["outcome"] = "partial_failure"
            else:
                summary["outcome"] = "success"
            if summary["errors"]:
                summary["error"] = "; ".join(summary["errors"])[:2000]
        except Exception as exc:  # pragma: no cover - fatal setup failure
            record_event("automation.failed", f"Daily run setup failed: {exc}")
            summary["outcome"] = "failure"
            summary["error"] = str(exc)
            summary["errors"].append(str(exc))
        finally:
            end = datetime.now(timezone.utc)
            summary["ended_at"] = end.isoformat()
            summary["duration_seconds"] = round((end - start).total_seconds(), 3)
            try:
                complete_automation_run(
                    id=run_id,
                    outcome=summary.get("outcome", "failure"),
                    summary=json.dumps(summary.get("stages", {}), default=str),
                    error=summary.get("error"),
                )
            except Exception:
                pass
            self.last_result = summary
            record_event(
                "automation.completed",
                f"Daily run {run_id}: {summary.get('outcome')}",
                entity_type="automation_run", entity_id=run_id,
            )
            with _LOCK:
                _RUNNING = False
            if lock_fd is not None:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                except OSError:
                    pass
                try:
                    os.close(lock_fd)
                except OSError:
                    pass
            if self.on_complete:
                try:
                    self.on_complete(summary)
                except Exception:
                    pass
        return summary

    # ------------------------------------------------------------------ #
    # Daily routine stages
    # ------------------------------------------------------------------ #
    def _stage_inbox(self) -> dict:
        # Morning preparation syncs Sent first (so Gmail-sent drafts are marked
        # sent before anything else), then syncs/classifies inbox replies.
        sent_sync = sync_sent_messages()
        result = sync_inbox()
        result["sent_sync"] = sent_sync
        if result.get("note") == "provider not configured":
            result["status"] = "not_configured"
        elif result.get("error") or sent_sync.get("status") == "error":
            result["status"] = "error"
            return result
        else:
            result["status"] = "completed"
        return result

    def _stage_conversations(self) -> dict:
        counts = get_dashboard_counts()
        return {
            "status": "completed",
            "conversations_open": counts.get("conversations_open", 0),
            "pending_approvals": len(list_awaiting_approval()),
        }

    def _stage_discovery(self) -> dict:
        if CONFIG.discovery_offline:
            return {
                "status": "offline",
                "candidates_found": 0,
                "created": 0,
                "note": "Discovery offline mode enabled; no live requests made",
            }
        candidates = discover(limit=CONFIG.max_new_prospects_per_run)
        created = ingest_candidates(candidates)
        return {
            "status": "completed",
            "candidates_found": len(candidates),
            "created": len(created),
            "candidate_ids": created,
        }

    def _stage_qualification(self) -> dict:
        results = qualify_all()
        accepted = sum(1 for r in results if r.accepted)
        errors = [
            f"{r.business_id}: {r.rejected_reason}"
            for r in results
            if not r.accepted and "error" in (r.rejected_reason or "").lower()
        ]
        return {
            "status": "completed",
            "qualified": accepted,
            "rejected": len(results) - accepted,
            "total": len(results),
            "errors": errors,
        }

    def _stage_research(self) -> dict:
        from .research import load_inspected_pages

        businesses = get_businesses_by_status("qualified")
        count = 0
        preflight_rejected = 0
        errors: list[str] = []
        limitations: list[str] = []
        for biz in businesses[: CONFIG.max_new_prospects_per_run]:
            try:
                # Cheap no-AI preflight: never spend research/QC requests on a
                # business that lost its usable email or fit signals.
                preflight = preflight_business(biz["id"])
                if not preflight.accepted:
                    preflight_rejected += 1
                    continue
                if load_inspected_pages(biz["id"]):
                    count += 1
                    update_business_status(biz["id"], "researched")
                    continue
                result = research_business(
                    biz["id"], biz["website"], browser=BrowserRenderer()
                )
                if result.pages_inspected > 0:
                    count += 1
                    update_business_status(biz["id"], "researched")
                    limitations.extend(result.limitations[:3])
                else:
                    errors.append(
                        f"{biz['name']}: no pages could be inspected"
                    )
            except Exception as exc:
                message = f"{biz['name']}: {exc}"
                errors.append(message)
                record_event(
                    "research.failed", message,
                    entity_type="business", entity_id=biz["id"],
                )
        return {
            "status": "completed",
            "websites_researched": count,
            "preflight_rejected": preflight_rejected,
            "errors": errors,
            "limitations_sample": limitations[:5],
        }

    def _stage_quality_control(self) -> dict:
        from .jobs import enqueue_researched_jobs, process_audit_jobs

        enqueue_result = enqueue_researched_jobs(limit=None)
        processed = process_audit_jobs(limit=CONFIG.max_audit_jobs_per_run)
        approved_total = sum(
            int(r.get("fixes_approved", 0)) for r in processed.get("completed", [])
        )
        errors: list[str] = []
        for blocked in processed.get("blocked", []):
            message = f"{blocked.get('business_id')}: {blocked.get('error')}"
            errors.append(message)
        status = "deferred" if processed.get("status") == "deferred" else "completed"
        return {
            "status": status,
            "enqueued": len(enqueue_result.get("enqueued", [])),
            "existing_jobs": len(enqueue_result.get("existing", [])),
            "processed": processed.get("processed", 0),
            "jobs_completed": processed.get("completed_count", 0),
            "jobs_deferred": processed.get("deferred_count", 0),
            "jobs_blocked": processed.get("blocked_count", 0),
            "fixes_approved_total": approved_total,
            "stopped_due_to_deferral": processed.get("stopped_due_to_deferral", False),
            "queue": processed.get("queue", {}),
            "errors": errors,
        }

    def _stage_outreach(self) -> dict:
        """Create one ready draft per approved-fix business; never sends."""
        created = 0
        submitted = 0
        ready = 0
        errors: list[str] = []
        for biz in get_businesses_by_status("audited"):
            fixes = get_fix_recommendations(biz["id"], status="approved")
            if not fixes:
                continue
            try:
                existing = get_active_outreach_draft(biz["id"], kind="initial")
                if existing:
                    if existing["status"] == "draft":
                        # Legacy draft state only; new drafts are ready_to_send.
                        submit_for_approval(existing["id"])
                        submitted += 1
                    else:
                        ready += 1
                    continue
                draft = draft_outreach(
                    business_id=biz["id"], fix_id=fixes[0]["id"]
                )
                created += 1
                if draft.status == "draft":
                    submit_for_approval(draft.id)
                    submitted += 1
                else:
                    ready += 1
            except Exception as exc:
                message = f"{biz['name']}: {exc}"
                errors.append(message)
                record_event(
                    "outreach.draft_failed", message,
                    entity_type="business", entity_id=biz["id"],
                )
        pending = list_awaiting_approval()
        return {
            "status": "completed",
            "drafts_created": created,
            "drafts_submitted": submitted,
            "drafts_ready": ready,
            "outreach_drafts_pending_approval": len(pending),
            "messages_sent_today": count_sent_today(),
            "errors": errors,
        }

    def _stage_draft_mirror(self) -> dict:
        """Mirror reply drafts immediately and up to the remaining cold cap."""
        result = prepare_morning_drafts()
        if result.get("status") == "not_configured":
            return result
        result["status"] = "completed"
        return result

    def _stage_reports(self) -> dict:
        counts = get_dashboard_counts()
        today = _local_now().date().isoformat()
        add_daily_summary(
            run_date=today,
            **{
                k: v for k, v in counts.items() if k in (
                    "businesses_qualified", "businesses_rejected",
                    "websites_researched", "issues_confirmed", "fixes_approved",
                    "outreach_approved", "messages_sent", "replies_received",
                    "pdfs_generated", "do_not_contact",
                )
            },
        )
        return {
            "status": "completed",
            "dashboard": counts,
            "daily_summary_date": today,
            "timezone": CONFIG.automation_timezone,
        }


# ---------------------------------------------------------------------- #
# Scheduling helpers (cron is the single authoritative scheduler)
# ---------------------------------------------------------------------- #
def schedule_via_opencode() -> Optional[str]:
    """Legacy OpenCode native automation is disabled.

    Cron is the single authoritative scheduler; creating a second native
    automation would duplicate runs. Returns None and records an honest event.
    """
    record_event(
        "automation.opencode_disabled",
        "OpenCode native automation is disabled; cron is the authoritative scheduler",
    )
    return None


def schedule_via_cron() -> str:
    """Return the recommended crontab entry (including timezone and log path).

    This does not modify the user's crontab; it returns the exact line(s) for
    the operator to install or verify.
    """
    import shlex

    log_path = CONFIG.log_dir / "cron.log"
    line = (
        f"{CONFIG.automation_cron} cd {shlex.quote(str(CONFIG.repo_root))} && "
        f"python3 -m src.app run-daily >> {shlex.quote(str(log_path))} 2>&1"
    )
    return (
        f"CRON_TZ={CONFIG.automation_timezone}\n"
        f"{line}"
    )


def scheduler_status() -> dict:
    """Honest description of the active scheduling configuration."""
    return {
        "authoritative_scheduler": "cron",
        "configured_scheduler": CONFIG.automation_scheduler,
        "cron_expression": CONFIG.automation_cron,
        "timezone": CONFIG.automation_timezone,
        "cron_line": schedule_via_cron(),
        "opencode_native_automation": "disabled (cron is authoritative)",
        "automation_enabled": CONFIG.automation_enabled,
    }
