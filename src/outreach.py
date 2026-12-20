"""Outreach preparation and contact management.

Personalised, low-pressure outreach emails grounded in verified evidence.
Messages are created as drafts and require approval before sending — nothing
is sent automatically and a draft is never counted as sent.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from . import ai as ai_module
from .config import CONFIG
from .repositories import (
    add_outreach_draft,
    add_approval,
    get_business,
    update_outreach_status,
    record_event,
    get_confirmed_evidence,
    get_fix_recommendations,
)


@dataclass
class OutreachDraft:
    id: str
    business_id: str
    subject: str
    body: str
    status: str


def draft_outreach(
    *,
    business_id: str,
    fix_id: str,
    recipient: Optional[str] = None,
) -> OutreachDraft:
    """Draft a personalised outreach email for a business based on an approved fix.

    The draft references one genuinely observed issue, avoids exaggerated claims,
    and offers to share a more detailed audit. Returns the draft (status 'draft').
    """
    biz = get_business(business_id)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")
    fixes = [f for f in get_fix_recommendations(business_id) if f["id"] == fix_id]
    if not fixes:
        raise ValueError(f"No fix recommendation {fix_id} for business {business_id}")
    fix = fixes[0]
    if fix["status"] != "approved":
        raise ValueError(f"Fix {fix_id} is not approved (status {fix['status']})")

    evidence = get_confirmed_evidence(business_id)
    evidence_hint = ""
    for e in evidence[:3]:
        if e.get("source_url"):
            evidence_hint = f" on {e['source_url']}"
            break

    subject = f"Question about {biz['name']}'s website"
    if CONFIG.outreach_subject_prefix:
        subject = f"{CONFIG.outreach_subject_prefix} {subject}"

    body = _compose_body(biz, fix, evidence_hint)

    oid = add_outreach_draft(
        business_id=business_id,
        fix_recommendation_id=fix_id,
        subject=subject,
        body=body,
        status="draft",
    )
    add_approval(entity_type="outreach_draft", entity_id=oid, status="pending")
    record_event("outreach.drafted", f"Drafted outreach for {biz['name']}", entity_type="business", entity_id=business_id)
    return OutreachDraft(id=oid, business_id=business_id, subject=subject, body=body, status="draft")


def _compose_body(biz: dict, fix: dict, evidence_hint: str) -> str:
    name = biz["name"]
    # Natural, concise, low-pressure, one observation
    body = f"""Subject: {biz['name']} website

Hi,

I was looking at the {name} website ({biz['website']}) and noticed {fix['problem'].lower()}{evidence_hint}.

This could make it harder for a visitor to {fix['customer_needs'].lower()}. I've put together a short, practical fix — nothing that requires a rebuild, just a small edit on {fix['location']}.

If it would be useful, I can send over a more detailed, business-specific audit showing exactly what I saw and what I'd change. No pressure either way.

Best regards,
"""
    return body


def submit_for_approval(draft_id: str) -> None:
    """Move a draft to the approval queue (awaiting human review)."""
    from .repositories import update_outreach_status, get_business
    # fetch business id
    from .db import connect
    with connect() as conn:
        row = conn.execute("SELECT business_id FROM outreach_drafts WHERE id=?", (draft_id,)).fetchone()
        if not row:
            raise ValueError(f"Unknown draft {draft_id}")
        business_id = row["business_id"]
    update_outreach_status(draft_id, "awaiting_approval")
    record_event("outreach.submitted_for_approval", f"Draft {draft_id} submitted", entity_type="outreach_draft", entity_id=draft_id)


def approve_draft(draft_id: str, decided_by: str, note: Optional[str] = None) -> None:
    """Appree an outreach draft for sending."""
    from .repositories import update_outreach_status, update_approval
    update_outreach_status(draft_id, "approved", approved_by=decided_by)
    update_approval(draft_id, "approved", decided_by=decided_by, decision_note=note)
    record_event("outreach.approved", f"Draft {draft_id} approved by {decided_by}", entity_type="outreach_draft", entity_id=draft_id)


def reject_draft(draft_id: str, decided_by: str, note: Optional[str] = None) -> None:
    from .repositories import update_outreach_status, update_approval
    update_outreach_status(draft_id, "rejected")
    update_approval(draft_id, "rejected", decided_by=decided_by, decision_note=note)
    record_event("outreach.rejected", f"Draft {draft_id} rejected by {decided_by}", entity_type="outreach_draft", entity_id=draft_id)


def list_awaiting_approval():
    from .repositories import get_pending_approvals
    return get_pending_approvals()


def count_sent_today() -> int:
    """Number of outbound messages actually sent today (never counts drafts)."""
    from .db import connect
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).date().isoformat()
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM outbound_messages "
            "WHERE date(submitted_at)=date(?) AND status IN ('accepted','delivered')",
            (today,),
        ).fetchone()
        return row["c"] if row else 0
