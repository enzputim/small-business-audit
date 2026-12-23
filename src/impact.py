"""Conservative impact events from observed replies and manual tags.

Impact events only record what was actually observed (a reply category, a
bounce, or a human-entered manual tag). They never claim delivery or financial
outcomes without explicit evidence.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Optional

from .repositories import (
    add_impact_event,
    get_business,
    impact_event_exists,
    record_event,
)

_CATEGORY_EVENTS = {
    "interested": "reply_interested",
    "more_info": "reply_more_info",
    "request_pdf": "reply_request_pdf",
    "question": "reply_question",
    "discuss_fix": "reply_discuss_fix",
    "not_interested": "reply_not_interested",
    "no_further_contact": "reply_no_further_contact",
    "out_of_office": "reply_out_of_office",
    "automated": "reply_automated",
    "unclear": "reply_unclear_manual_review",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _truncate(value: object, max_len: int = 500) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > max_len:
        return text[: max_len - 1] + "…"
    return text


def record_impact_event(
    *,
    business_id: str,
    event_type: str,
    source: str = "system",
    note: Optional[str] = None,
    inbound_message_id: Optional[str] = None,
    outbound_message_id: Optional[str] = None,
    occurred_at: Optional[str] = None,
    metadata: Optional[dict] = None,
    dedupe: bool = True,
) -> Optional[str]:
    if not business_id or not get_business(business_id):
        return None
    if dedupe and source == "system" and impact_event_exists(
        business_id,
        event_type,
        inbound_message_id=inbound_message_id,
        outbound_message_id=outbound_message_id,
    ):
        return None
    meta_text = None
    if metadata:
        try:
            meta_text = json.dumps(metadata, sort_keys=True, default=str)
        except Exception:
            meta_text = None
    event_id = add_impact_event(
        business_id=business_id,
        event_type=event_type,
        source=source,
        note=_truncate(note, 500) if note else None,
        inbound_message_id=inbound_message_id,
        outbound_message_id=outbound_message_id,
        occurred_at=occurred_at or _now_iso(),
        metadata=meta_text,
    )
    return event_id


def record_reply_impact(
    business_id: str,
    message,
    inbound_id: str,
    classification,
) -> Optional[str]:
    """Record a conservative impact event for an observed inbound reply."""
    category = getattr(classification, "category", None) or "unclear"
    event_type = _CATEGORY_EVENTS.get(category)
    if not event_type:
        return None
    confidence = getattr(classification, "confidence", None) or "low"
    reasoning = _truncate(getattr(classification, "reasoning", ""), 400)
    note = f"Observed {category} reply ({confidence} confidence)"
    if reasoning:
        note = f"{note}: {reasoning}"
    return record_impact_event(
        business_id=business_id,
        event_type=event_type,
        source="system",
        note=note,
        inbound_message_id=inbound_id,
        occurred_at=getattr(message, "received_at", None),
        metadata={
            "category": category,
            "confidence": confidence,
            "manual_review": confidence == "low",
        },
    )


def record_bounce_impact(
    business_id: str,
    message,
    inbound_id: str,
    outbound_message_id: Optional[str] = None,
) -> Optional[str]:
    subject = _truncate(getattr(message, "subject", "") or "", 160)
    return record_impact_event(
        business_id=business_id,
        event_type="email_bounced",
        source="system",
        note=f"Bounce observed for outbound message: {subject}".strip(),
        inbound_message_id=inbound_id,
        outbound_message_id=outbound_message_id,
        occurred_at=getattr(message, "received_at", None),
        metadata={"subject": subject, "delivery_confirmed": False},
    )


def add_manual_impact_tag(
    business_id: str,
    note: str,
    *,
    event_type: str = "manual_tag",
    occurred_at: Optional[str] = None,
) -> str:
    """Add a human-entered impact tag explicitly labelled source=manual."""
    if not business_id or not get_business(business_id):
        raise ValueError(f"Unknown business {business_id}")
    clean_note = _truncate(note, 500)
    if not clean_note:
        raise ValueError("Manual impact tag requires a note")
    clean_type = (event_type or "manual_tag").strip().lower()
    clean_type = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in clean_type)
    if not clean_type:
        clean_type = "manual_tag"
    event_id = record_impact_event(
        business_id=business_id,
        event_type=clean_type,
        source="manual",
        note=clean_note,
        occurred_at=occurred_at or _now_iso(),
        metadata={"label": "manual"},
        dedupe=False,
    )
    if event_id:
        record_event(
            "impact.manual_tag_added",
            f"Manual impact tag added for {business_id}: {clean_type}",
            entity_type="business", entity_id=business_id,
        )
    return event_id or ""
