"""Immutable audit snapshots created at successful Stage E completion.

A snapshot captures the exact verified fixes (up to three), their evidence
URLs/quotes/content hashes, adversarial review and recheck results, and the
business profile/contact references at the moment the audit was finalised.
Older snapshots are preserved; nothing rewrites an existing snapshot row.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Optional

from .config import CONFIG
from .repositories import (
    add_audit_snapshot,
    get_audit_snapshot,
    get_business,
    get_candidate_issue,
    get_contacts_for_business,
    get_evidence,
    get_fix_rechecks,
    get_fix_recommendation,
    get_fix_recommendations,
    get_fix_reviews,
    get_latest_audit_snapshot,
    get_latest_page_content,
    get_latest_research_run,
    get_pages_for_business,
    record_event,
)

SNAPSHOT_SCHEMA_VERSION = 1


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _content_hash(trace: dict[str, Any]) -> str:
    content = trace.get("page_content") or {}
    raw_hash = content.get("raw_html_hash")
    if raw_hash:
        return str(raw_hash)
    payload = {
        "url": (trace.get("page") or {}).get("url") or "",
        "visible_text": content.get("visible_text") or "",
        "headings": content.get("headings") or "",
        "links": content.get("links") or "",
        "observation": (trace.get("evidence") or {}).get("observation") or "",
    }
    return _sha256_text(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str))


def collect_fix_trace(
    business_id: str, fix: dict, pages_by_id: Optional[dict[str, dict]] = None
) -> dict[str, Any]:
    """Collect traceable evidence linked to a fix from stored records only."""
    if pages_by_id is None:
        pages_by_id = {p["id"]: p for p in get_pages_for_business(business_id)}
    issue = None
    evidence = None
    if fix.get("candidate_issue_id"):
        issue = get_candidate_issue(fix["candidate_issue_id"])
    if issue and issue.get("evidence_id"):
        evidence = get_evidence(issue["evidence_id"])
    if not evidence and issue and issue.get("url"):
        for candidate in get_evidence_for_url_list(business_id, issue["url"]):
            evidence = candidate
            break
    page = None
    page_content = None
    page_id = evidence.get("page_id") if evidence else None
    if page_id:
        page = pages_by_id.get(page_id)
        if page is None:
            for p in get_pages_for_business(business_id):
                if p["id"] == page_id:
                    page = p
                    break
        page_content = get_latest_page_content(page_id)
    source_url = (
        (evidence or {}).get("source_url")
        or (issue or {}).get("url")
        or (page or {}).get("url")
        or ""
    )
    quote = (
        (evidence or {}).get("observation")
        or (issue or {}).get("description")
        or fix.get("problem")
        or ""
    )
    trace: dict[str, Any] = {
        "issue": issue,
        "evidence": evidence,
        "page": page,
        "page_content": page_content,
        "source_url": source_url,
        "quote": quote,
        "snapshot_hash": "",
    }
    trace["snapshot_hash"] = _content_hash(trace)
    return trace


def get_evidence_for_url_list(business_id: str, url: str) -> list[dict]:
    from .db import connect

    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM evidence WHERE business_id=? AND source_url=? "
            "ORDER BY created_at DESC LIMIT 5",
            (business_id, url),
        ).fetchall()
        return [dict(r) for r in rows]


def build_snapshot_content(
    business_id: str,
    *,
    approved_fix_ids: Optional[list[str]] = None,
    reviewed_at: Optional[str] = None,
) -> dict[str, Any]:
    """Build the canonical snapshot payload from stored audit records."""
    biz = get_business(business_id)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")
    pages_by_id = {p["id"]: p for p in get_pages_for_business(business_id)}

    if approved_fix_ids is None:
        max_fixes = max(
            1,
            min(
                int(CONFIG.max_recommendations_per_business),
                int(CONFIG.max_fixes_per_business),
            ),
        )
        fixes = get_fix_recommendations(business_id, status="approved")
        fixes = sorted(
            fixes, key=lambda f: (f.get("created_at") or "", f.get("id") or "")
        )[:max_fixes]
    else:
        fixes = []
        seen: set[str] = set()
        for fid in approved_fix_ids:
            if not fid or fid in seen:
                continue
            seen.add(fid)
            fix = get_fix_recommendation(fid)
            if fix and fix.get("business_id") == business_id:
                fixes.append(fix)

    fix_entries: list[dict[str, Any]] = []
    for fix in fixes:
        trace = collect_fix_trace(business_id, fix, pages_by_id)
        entry = {
            "fix_id": fix["id"],
            "candidate_issue_id": fix.get("candidate_issue_id"),
            "version": fix.get("version") or 1,
            "problem": fix.get("problem") or "",
            "customer_needs": fix.get("customer_needs") or "",
            "current_difficulty": fix.get("current_difficulty") or "",
            "proposed_change": fix.get("proposed_change") or "",
            "location": fix.get("location") or "",
            "finished_result": fix.get("finished_result") or "",
            "implementable_with_existing_tools": bool(
                fix.get("implementable_with_existing_tools")
            ),
            "specialist_help_required": bool(fix.get("specialist_help_required")),
            "paid_software_required": bool(fix.get("paid_software_required")),
            "owner_verification": fix.get("owner_verification") or "",
            "alternative": fix.get("alternative") or "",
            "status": fix.get("status") or "approved",
            "created_at": fix.get("created_at"),
            "updated_at": fix.get("updated_at"),
            "evidence": trace,
            "reviews": get_fix_reviews(fix["id"]),
            "rechecks": get_fix_rechecks(fix["id"]),
        }
        fix_entries.append(entry)

    contacts = []
    for c in get_contacts_for_business(business_id):
        contacts.append({
            "id": c.get("id"),
            "name": c.get("name"),
            "role": c.get("role"),
            "channel": c.get("channel"),
            "value": c.get("value"),
            "source": c.get("source"),
            "source_url": c.get("source_url"),
            "verified": bool(c.get("verified")),
        })

    profile = {
        "id": biz.get("id"),
        "name": biz.get("name"),
        "website": biz.get("website"),
        "industry": biz.get("industry"),
        "location": biz.get("location"),
        "city": biz.get("city"),
        "country": biz.get("country"),
        "platform": biz.get("platform"),
        "platform_verified": bool(biz.get("platform_verified")),
        "source": biz.get("source"),
        "source_url": biz.get("source_url"),
        "contact_channel": biz.get("contact_channel"),
        "contact_channel_verified": bool(biz.get("contact_channel_verified")),
        "contact_channel_source": biz.get("contact_channel_source"),
        "qualification_confidence": biz.get("qualification_confidence"),
        "qualification_reason": biz.get("qualification_reason"),
        "size_evidence": biz.get("size_evidence"),
        "business_status": biz.get("status"),
    }

    latest_run = get_latest_research_run(business_id)
    research_run_id = latest_run["id"] if latest_run else None
    now = _now_iso()
    selected_count = len(fix_entries)
    min_required = int(CONFIG.min_verified_fixes)
    audit_status = "audited" if selected_count >= min_required else "audited_partial"
    return {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "business_id": business_id,
        "research_run_id": research_run_id,
        "reviewed_at": reviewed_at or now,
        "created_at": now,
        "audit_status": audit_status,
        "min_verified_fixes": min_required,
        "max_fixes": int(CONFIG.max_fixes_per_business),
        "selected_fix_ids": [f["fix_id"] for f in fix_entries],
        "profile": profile,
        "contacts": contacts,
        "fixes": fix_entries,
    }


def create_audit_snapshot(
    business_id: str,
    *,
    research_run_id: Optional[str] = None,
    approved_fix_ids: Optional[list[str]] = None,
    reviewed_at: Optional[str] = None,
) -> Optional[dict]:
    """Create and persist an immutable snapshot at Stage E completion.

    Returns the stored snapshot row (with parsed ``content_data``) or None if
    there were no verified fixes to snapshot. Re-running with identical content
    is idempotent and returns the existing snapshot instead of duplicating it.
    """
    content_data = build_snapshot_content(
        business_id,
        approved_fix_ids=approved_fix_ids,
        reviewed_at=reviewed_at,
    )
    if not content_data.get("fixes"):
        return None
    if research_run_id:
        content_data["research_run_id"] = research_run_id
    content_text = json.dumps(
        content_data, sort_keys=True, ensure_ascii=False, default=str
    )
    content_sha = _sha256_text(content_text)
    latest = get_latest_audit_snapshot(business_id)
    if latest and latest.get("content_sha256") == content_sha:
        result = dict(latest)
        result["content_data"] = parse_snapshot_content(latest)
        return result
    run_id = research_run_id or content_data.get("research_run_id")
    snapshot_id = add_audit_snapshot(
        business_id=business_id,
        research_run_id=run_id,
        schema_version=SNAPSHOT_SCHEMA_VERSION,
        content_sha256=content_sha,
        content=content_text,
        reviewed_at=content_data["reviewed_at"],
        created_at=content_data["created_at"],
    )
    record_event(
        "audit.snapshot_created",
        f"Created immutable audit snapshot {snapshot_id} with "
        f"{len(content_data['fixes'])} verified fix(es)",
        entity_type="business", entity_id=business_id,
    )
    row = get_audit_snapshot(snapshot_id)
    if row:
        row["content_data"] = content_data
    return row


def parse_snapshot_content(snapshot: Optional[dict]) -> dict[str, Any]:
    if not snapshot:
        return {}
    raw = snapshot.get("content")
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def verify_snapshot(snapshot: Optional[dict]) -> bool:
    """Verify a snapshot's stored content still matches its content hash."""
    if not snapshot or not snapshot.get("content"):
        return False
    content = snapshot["content"]
    if not isinstance(content, str):
        content = json.dumps(content, sort_keys=True, ensure_ascii=False, default=str)
    expected = _sha256_text(content)
    stored = str(snapshot.get("content_sha256") or "")
    return stored == expected
