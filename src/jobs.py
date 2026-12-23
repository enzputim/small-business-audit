"""Durable audit job queue and resumable QC pump.

Each audit runs as a persisted ``audit_jobs`` row. The five-stage QC pipeline
is split into checkpointed stage methods: after every successful stage the job
checkpoint is saved atomically, so a quota/rate-limit deferral or crash resumes
from the next stage without repeating earlier AI requests or re-crawling.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional
from uuid import uuid4

from .ai_errors import AIError, AIQuotaDeferred, StageDeferred
from .ai_governor import next_reset_iso
from .config import CONFIG
from .qualification import preflight_business
from .quality_control import QualityControl
from .repositories import (
    add_research_run,
    block_audit_job,
    claim_next_audit_job,
    complete_audit_job,
    defer_audit_job,
    enqueue_audit_job,
    get_active_audit_job,
    get_audit_job_counts,
    get_business,
    get_businesses_by_status,
    get_latest_audit_job,
    record_event,
    recover_stale_audit_jobs,
    update_audit_job_checkpoint,
    update_business_status,
    update_research_run,
)
from .research import load_inspected_pages


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _defer_iso(seconds: int = 300) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=max(1, int(seconds)))).isoformat()


def _load_checkpoint(raw: Optional[str]) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def enqueue_researched_jobs(limit: Optional[int] = None) -> dict:
    """Idempotently enqueue audit jobs for businesses awaiting QC.

    Existing ``researched`` businesses are enqueued once without crawling them
    again; completed/audited businesses are skipped by the audit-once guard.
    """
    businesses = get_businesses_by_status("researched")
    if limit is not None:
        businesses = businesses[: max(0, int(limit))]
    enqueued: list[str] = []
    existing: list[str] = []
    skipped: list[str] = []
    preflight_rejected: list[str] = []
    for biz in businesses:
        active = get_active_audit_job(biz["id"], job_type="audit")
        if active:
            existing.append(active["id"])
            continue
        # Cheap no-AI preflight before enqueueing: a researched record with no
        # usable public email or with chain/spam signals must never consume QC.
        preflight = preflight_business(biz["id"])
        if not preflight.accepted:
            preflight_rejected.append(biz["id"])
            continue
        outcome = enqueue_audit_job(biz["id"], force=False)
        if outcome.get("enqueued"):
            enqueued.append(outcome["job_id"])
        elif outcome.get("reason") == "active_job_exists":
            existing.append(outcome["job_id"])
        else:
            skipped.append(biz["id"])
    return {
        "enqueued": enqueued,
        "existing": existing,
        "skipped": skipped,
        "preflight_rejected": preflight_rejected,
        "queue": get_audit_job_counts(),
    }


def run_audit_job(
    job: dict,
    *,
    provider_factory: Optional[Callable[[str], object]] = None,
    fetcher_factory: Optional[Callable[[str], object]] = None,
) -> dict:
    """Execute/resume one claimed audit job from its checkpoint."""
    job_id = job["id"]
    business_id = job["business_id"]
    stage = job.get("stage") or "a"
    checkpoint = _load_checkpoint(job.get("checkpoint"))
    biz = get_business(business_id)
    if not biz:
        block_audit_job(
            job_id, stage=stage, checkpoint=json.dumps(checkpoint),
            reason="unknown_business", error=f"Business {business_id} not found",
        )
        return {
            "status": "blocked", "reason": "unknown_business",
            "business_id": business_id, "job_id": job_id, "stage": stage,
            "error": "unknown business",
        }

    pages = load_inspected_pages(business_id)
    if not pages:
        block_audit_job(
            job_id, stage=stage, checkpoint=json.dumps(checkpoint),
            reason="no_stored_pages",
            error="No stored research pages; run research before QC (no re-crawl in QC)",
        )
        record_event(
            "qc.blocked_no_pages",
            f"Audit job {job_id} blocked for {business_id}: no stored research pages",
            entity_type="business", entity_id=business_id,
        )
        return {
            "status": "blocked", "reason": "no_stored_pages",
            "business_id": business_id, "job_id": job_id, "stage": stage,
            "error": "no stored research pages",
        }

    if not checkpoint.get("run_id"):
        checkpoint["run_id"] = add_research_run(business_id=business_id, status="started")
        checkpoint["pages_inspected"] = len([p for p in pages if p.visible_text])
        update_audit_job_checkpoint(
            job_id, stage=stage, checkpoint=json.dumps(checkpoint)
        )
    run_id = checkpoint["run_id"]

    provider = provider_factory(business_id) if provider_factory else None
    fetcher = fetcher_factory(business_id) if fetcher_factory else None
    qc = QualityControl(business_id, provider=provider, fetcher=fetcher, job_id=job_id)
    if checkpoint.get("fetcher") is None and fetcher is not None:
        qc.fetcher = fetcher

    def _save(stage_name: str) -> None:
        update_audit_job_checkpoint(
            job_id, stage=stage_name, checkpoint=json.dumps(checkpoint)
        )

    try:
        while stage in ("a", "b", "c", "d", "e"):
            if stage == "a":
                issue_ids = qc.stage_a_researcher(run_id, pages)
                checkpoint["issue_ids"] = issue_ids
                checkpoint["candidate_issues"] = len(issue_ids)
                stage = "b"
                _save(stage)
            elif stage == "b":
                fix_ids = qc.stage_b_strategist(
                    run_id, list(checkpoint.get("issue_ids") or []), pages
                )
                checkpoint["fix_ids"] = fix_ids
                checkpoint["fixes_drafted"] = len(fix_ids)
                stage = "c"
                _save(stage)
            elif stage == "c":
                qc.stage_c_reviewer(list(checkpoint.get("fix_ids") or []))
                stage = "d"
                _save(stage)
            elif stage == "d":
                qc.stage_d_recheck(list(checkpoint.get("fix_ids") or []), pages)
                stage = "e"
                _save(stage)
            elif stage == "e":
                approved = qc.stage_e_selection(list(checkpoint.get("fix_ids") or []))
                checkpoint["fixes_approved"] = len(approved)
                checkpoint["approved_fix_ids"] = approved
                partial = len(approved) < int(CONFIG.min_verified_fixes)
                final_status = "audited_partial" if partial else "audited"
                checkpoint["business_status"] = final_status
                checkpoint["partial"] = partial
                result = {
                    "business_id": business_id,
                    "job_id": job_id,
                    "run_id": run_id,
                    "audit_version": job.get("audit_version", 1),
                    "status": "completed",
                    "outcome": "success",
                    "pages_inspected": len([p for p in pages if p.visible_text]),
                    "candidate_issues": int(checkpoint.get("candidate_issues", 0)),
                    "fixes_drafted": int(checkpoint.get("fixes_drafted", 0)),
                    "fixes_approved": len(approved),
                    "approved_fix_ids": approved,
                    "business_status": final_status,
                    "partial": partial,
                    "errors": [],
                }
                if qc.stage_failures:
                    result["stage_warnings"] = list(qc.stage_failures)
                update_research_run(
                    run_id=run_id,
                    status="completed",
                    pages_inspected=result["pages_inspected"],
                    candidate_issues=result["candidate_issues"],
                    ai_models_used=json.dumps([qc.provider.name]),
                )
                update_business_status(business_id, final_status)
                record_event(
                    "qc.completed",
                    f"QC completed for {business_id}: {len(approved)} approved fix(es) "
                    f"({final_status})",
                    entity_type="business", entity_id=business_id,
                )
                if partial:
                    record_event(
                        "qc.audited_partial",
                        f"{business_id} marked audited_partial: {len(approved)} verified fix(es) "
                        f"(minimum {CONFIG.min_verified_fixes}); outreach will not be queued",
                        entity_type="business", entity_id=business_id,
                    )
                complete_audit_job(
                    job_id, stage="done", checkpoint=json.dumps(checkpoint),
                    result=json.dumps(result),
                )
                return result
    except AIQuotaDeferred as exc:
        available_at = exc.retry_after or next_reset_iso()
        defer_audit_job(
            job_id, stage=stage, checkpoint=json.dumps(checkpoint),
            reason=f"quota:{exc.reason}", available_at=available_at, error=str(exc),
        )
        record_event(
            "qc.deferred",
            f"Audit job {job_id} deferred at stage {stage}: {exc}",
            entity_type="business", entity_id=business_id,
        )
        return {
            "status": "deferred", "reason": f"quota:{exc.reason}",
            "business_id": business_id, "job_id": job_id, "stage": stage,
            "available_at": available_at, "error": str(exc),
        }
    except StageDeferred as exc:
        available_at = exc.retry_after or _defer_iso(300)
        defer_audit_job(
            job_id, stage=stage, checkpoint=json.dumps(checkpoint),
            reason=exc.reason, available_at=available_at, error=str(exc),
        )
        record_event(
            "qc.deferred",
            f"Audit job {job_id} deferred at stage {stage}: {exc}",
            entity_type="business", entity_id=business_id,
        )
        return {
            "status": "deferred", "reason": exc.reason,
            "business_id": business_id, "job_id": job_id, "stage": stage,
            "available_at": available_at, "error": str(exc),
        }
    except AIError as exc:
        message = f"Stage {stage.upper()}: {exc}"
        update_research_run(run_id=run_id, status="failed", error=message)
        block_audit_job(
            job_id, stage=stage, checkpoint=json.dumps(checkpoint),
            reason="stage_failed", error=message,
        )
        record_event(
            "qc.failed", f"QC failed for {business_id}: {message}",
            entity_type="business", entity_id=business_id,
        )
        return {
            "status": "blocked", "reason": "stage_failed",
            "business_id": business_id, "job_id": job_id, "stage": stage,
            "error": message,
        }
    except Exception as exc:  # defensive: never leave a job stuck running
        message = f"{type(exc).__name__}: {exc}"
        block_audit_job(
            job_id, stage=stage, checkpoint=json.dumps(checkpoint),
            reason="unexpected_error", error=message,
        )
        record_event(
            "qc.failed", f"QC failed for {business_id}: {message}",
            entity_type="business", entity_id=business_id,
        )
        return {
            "status": "blocked", "reason": "unexpected_error",
            "business_id": business_id, "job_id": job_id, "stage": stage,
            "error": message,
        }

    block_audit_job(
        job_id, stage=stage, checkpoint=json.dumps(checkpoint),
        reason="unknown_stage", error=f"Unknown stage {stage!r}",
    )
    return {
        "status": "blocked", "reason": "unknown_stage",
        "business_id": business_id, "job_id": job_id, "stage": stage,
        "error": f"unknown stage {stage}",
    }


def process_audit_jobs(
    *,
    limit: Optional[int] = None,
    worker_id: Optional[str] = None,
    provider_factory: Optional[Callable[[str], object]] = None,
    fetcher_factory: Optional[Callable[[str], object]] = None,
    stop_on_deferral: bool = True,
    stale_after_seconds: int = 1800,
) -> dict:
    """Claim and process runnable audit jobs, stopping on deferral/quota."""
    if limit is None:
        limit = int(getattr(CONFIG, "max_audit_jobs_per_run", 10))
    worker = worker_id or f"worker-{os.getpid()}-{uuid4().hex[:6]}"
    stale_before = (
        datetime.now(timezone.utc) - timedelta(seconds=max(0, int(stale_after_seconds)))
    ).isoformat()
    recovered = recover_stale_audit_jobs(stale_before_iso=stale_before)

    completed: list[dict] = []
    deferred: list[dict] = []
    blocked: list[dict] = []
    errors: list[str] = []
    processed = 0
    stopped_due_to_deferral = False

    while processed < max(0, int(limit)):
        job = claim_next_audit_job(worker)
        if not job:
            break
        processed += 1
        outcome = run_audit_job(
            job,
            provider_factory=provider_factory,
            fetcher_factory=fetcher_factory,
        )
        status = outcome.get("status")
        if status == "completed":
            completed.append(outcome)
        elif status == "deferred":
            deferred.append(outcome)
            if stop_on_deferral:
                stopped_due_to_deferral = True
                break
        else:
            blocked.append(outcome)
            if outcome.get("error"):
                errors.append(f"{outcome.get('business_id')}: {outcome['error']}")

    queue = get_audit_job_counts()
    if stopped_due_to_deferral:
        status = "deferred"
    elif errors:
        status = "partial_failure"
    else:
        status = "completed"
    return {
        "status": status,
        "processed": processed,
        "completed": completed,
        "completed_count": len(completed),
        "deferred": deferred,
        "deferred_count": len(deferred),
        "blocked": blocked,
        "blocked_count": len(blocked),
        "errors": errors,
        "stopped_due_to_deferral": stopped_due_to_deferral,
        "recovered_stale_jobs": recovered,
        "queue": queue,
    }


def latest_job_for_business(business_id: str, job_type: str = "audit") -> Optional[dict]:
    return get_latest_audit_job(business_id, job_type=job_type)
