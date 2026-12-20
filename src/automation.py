"""Daily automation scheduler.

Orchestrates the daily routine stages. Integrates with OpenCode's native
automation API (cron trigger) when available, with a persistent cron fallback.
Prevents overlapping runs and persists job state across restarts.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .config import CONFIG
from .repositories import (
    add_automation_run,
    complete_automation_run,
    add_daily_summary,
    get_dashboard_counts,
    record_event,
)
from .discovery import discover, ingest_candidates
from .qualification import qualify_all
from .research import BrowserRenderer, research_business
from .quality_control import QualityControl
from .conversations import sync_inbox
from .pdf import generate_audit_pdf
from .outreach import draft_outreach, list_awaiting_approval, count_sent_today

_LOCK = threading.Lock()
_RUNNING = False


class AutomationScheduler:
    """Runs the daily routine. One instance; overlapping runs are blocked."""

    def __init__(self, on_complete: Optional[Callable[[dict], None]] = None):
        self.on_complete = on_complete
        self.last_result: Optional[dict] = None

    # ------------------------------------------------------------------ #
    # Public entry points
    # ------------------------------------------------------------------ #
    def run_daily(self, trigger: str = "manual") -> dict:
        """Execute the full daily routine. Returns a summary dict."""
        global _RUNNING
        with _LOCK:
            if _RUNNING:
                return {"status": "skipped", "reason": "another run already in progress"}
            _RUNNING = True

        run_id = f"run-{int(datetime.now(timezone.utc).timestamp())}"
        start = datetime.now(timezone.utc)
        add_automation_run(id=run_id, name="daily_audit", status="started")

        summary: dict = {
            "run_id": run_id,
            "trigger": trigger,
            "started_at": start.isoformat(),
            "stages": {},
        }

        try:
            summary["stages"]["inbox"] = self._stage_inbox()
            summary["stages"]["conversations"] = self._stage_conversations()
            summary["stages"]["discovery"] = self._stage_discovery()
            summary["stages"]["qualification"] = self._stage_qualification()
            summary["stages"]["research"] = self._stage_research()
            summary["stages"]["quality_control"] = self._stage_quality_control()
            summary["stages"]["outreach"] = self._stage_outreach()
            summary["stages"]["reports"] = self._stage_reports()
            summary["outcome"] = "success"
        except Exception as exc:  # pragma: no cover - defensive
            record_event("automation.failed", str(exc))
            summary["outcome"] = "failure"
            summary["error"] = str(exc)
        finally:
            end = datetime.now(timezone.utc)
            summary["ended_at"] = end.isoformat()
            summary["duration_seconds"] = (end - start).total_seconds()
            complete_automation_run(
                id=run_id, outcome=summary["outcome"],
                summary=json.dumps(summary["stages"]), error=summary.get("error"),
            )
            self.last_result = summary
            record_event("automation.completed", f"Daily run {run_id}: {summary['outcome']}")
            with _LOCK:
                _RUNNING = False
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
        result = sync_inbox()
        return result

    def _stage_conversations(self) -> dict:
        # Process conversations: identify businesses requesting audits,
        # prepare PDF drafts, respect do-not-contact. Done within sync_inbox;
        # here we surface pending items.
        counts = get_dashboard_counts()
        return {"conversations_open": counts.get("conversations_open", 0)}

    def _stage_discovery(self) -> dict:
        candidates = discover(limit=CONFIG.max_new_prospects_per_run)
        created = ingest_candidates(candidates)
        return {"candidates_found": len(candidates), "created": len(created)}

    def _stage_qualification(self) -> dict:
        results = qualify_all()
        accepted = sum(1 for r in results if r.accepted)
        return {"qualified": accepted, "rejected": len(results) - accepted, "total": len(results)}

    def _stage_research(self) -> dict:
        from .repositories import get_businesses_by_status
        businesses = get_businesses_by_status("qualified")
        count = 0
        for biz in businesses[: CONFIG.max_new_prospects_per_run]:
            try:
                research_business(biz["id"], biz["website"], browser=BrowserRenderer())
                count += 1
            except Exception as exc:  # pragma: no cover
                record_event("research.failed", f"{biz['name']}: {exc}", entity_type="business", entity_id=biz["id"])
        return {"websites_researched": count}

    def _stage_quality_control(self) -> dict:
        from .repositories import get_businesses_by_status, get_fix_recommendations
        businesses = get_businesses_by_status("qualified")
        approved_total = 0
        for biz in businesses:
            qc = QualityControl(biz["id"])
            try:
                result = qc.run_full_pipeline(biz["website"])
                approved_total += result.get("fixes_approved", 0)
                # If approved fixes exist, draft outreach
                fixes = get_fix_recommendations(biz["id"], status="approved")
                for fix in fixes[:1]:
                    from .repositories import get_outreach_draft
                    existing = get_outreach_draft(biz["id"], status="sent")
                    if not existing:
                        draft_outreach(business_id=biz["id"], fix_id=fix["id"])
            except Exception as exc:  # pragma: no cover
                record_event("qc.failed", f"{biz['name']}: {exc}", entity_type="business", entity_id=biz["id"])
        return {"fixes_approved_total": approved_total}

    def _stage_outreach(self) -> dict:
        # Drafts are created in QC stage. Here we just report the queue.
        pending = list_awaiting_approval()
        return {
            "outreach_drafts_pending_approval": len(pending),
            "messages_sent_today": count_sent_today(),
        }

    def _stage_reports(self) -> dict:
        counts = get_dashboard_counts()
        today = datetime.now(timezone.utc).date().isoformat()
        add_daily_summary(run_date=today, **{k: v for k, v in counts.items() if k in (
            "businesses_qualified", "businesses_rejected", "fixes_approved",
            "outreach_approved", "messages_sent", "replies_received", "pdfs_generated")})
        return {"dashboard": counts, "daily_summary_date": today}


# ---------------------------------------------------------------------- #
# OpenCode native automation integration
# ---------------------------------------------------------------------- #
def schedule_via_opencode() -> Optional[str]:
    """Create an OpenCode native automation (cron trigger) that runs daily.

    Returns the automation ID, or None if OpenCode automation isn't available.
    """
    try:
        from opencode import automation  # type: ignore
    except Exception:
        return None

    code = """
import sys, json
sys.path.insert(0, "/home/enzputim/auditing-business")
from src.automation import AutomationScheduler
s = AutomationScheduler()
result = s.run_daily(trigger="automation")
print(json.dumps(result))
"""
    try:
        automation.create(
            name="small-business-audit-daily",
            directory=str(CONFIG.repo_root),
            trigger={"type": "cron", "cron": CONFIG.automation_cron, "tz": CONFIG.automation_timezone},
            action={"type": "code", "code": code},
        )
        record_event("automation.scheduled", "OpenCode daily automation created")
        return "created"
    except Exception as exc:  # pragma: no cover - depends on OpenCode service
        record_event("automation.schedule_failed", str(exc))
        return None


def schedule_via_cron() -> str:
    """Write a cron entry to the user's crontab as a fallback scheduler."""
    cron_line = f"{CONFIG.automation_cron} cd {CONFIG.repo_root} && python -m src.app run-daily >> {CONFIG.log_dir}/cron.log 2>&1"
    # We don't auto-modify crontab without permission; return the line for the operator.
    return cron_line
