"""Outreach preparation, approval, and explicit send pipeline.

Personalised, low-pressure outreach emails grounded in verified evidence.
Messages are created as drafts and require explicit human approval; approval
and sending are separate actions. Nothing is sent automatically, a draft is
never counted as sent, and delivery is never claimed on SMTP acceptance.
"""
from __future__ import annotations

import fcntl
import inspect
import os
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parseaddr
from pathlib import Path
from typing import Optional

from .config import CONFIG
from .email_provider import EmailProvider, get_email_provider
from .repositories import (
    add_approval,
    add_outbound_message,
    add_outreach_draft,
    decide_approval_for_entity,
    get_active_outreach_draft,
    get_approval_for_entity,
    get_business,
    get_candidate_issue,
    get_confirmed_evidence,
    get_contacts_for_business,
    get_evidence,
    get_fix_recommendations,
    get_outbound_messages_for_draft,
    get_outreach_draft_by_id,
    get_outreach_draft_for_inbound,
    get_pending_approvals,
    is_do_not_contact,
    record_event,
    update_outbound_status,
    update_outreach_status,
)

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


@dataclass
class OutreachDraft:
    id: str
    business_id: str
    subject: str
    body: str
    status: str
    recipient: Optional[str] = None
    recipient_source: Optional[str] = None
    kind: str = "initial"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_SEND_LOCK = threading.Lock()


@contextmanager
def _send_guard():
    """Serialise sends across threads and processes.

    Prevents concurrent calls from both observing an approved draft with no
    outbound message, or both passing the daily quota check before either
    records acceptance, which could otherwise duplicate-send or bypass limits.
    """
    CONFIG.private_dir.mkdir(parents=True, exist_ok=True)
    lock_path = CONFIG.private_dir / "outreach-send.lock"
    with _SEND_LOCK:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                os.ftruncate(fd, 0)
                os.write(fd, f"pid={os.getpid()}\n".encode("ascii"))
            except OSError:
                pass
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass


def _normalise_email(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    raw = str(value).strip()
    if raw.lower().startswith("mailto:"):
        raw = raw[7:]
    raw = raw.split("?")[0].strip()
    _, addr = parseaddr(raw)
    addr = (addr or raw).strip().lower()
    if EMAIL_RE.match(addr):
        return addr
    return None


def resolve_recipient(
    business_id: str, explicit: Optional[str] = None
) -> tuple[Optional[str], Optional[str]]:
    """Resolve a recipient email from explicit value, business contact, or contacts.

    Returns (email, source) where source is one of explicit | business_contact |
    contact. Returns (None, None) if no valid public email is known.
    """
    if explicit:
        addr = _normalise_email(explicit)
        if not addr:
            raise ValueError(f"Invalid recipient email: {explicit}")
        return addr, "explicit"

    biz = get_business(business_id)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")

    addr = _normalise_email(biz.get("contact_channel"))
    if addr:
        return addr, "business_contact"

    contacts = get_contacts_for_business(business_id)
    # Prefer verified email contacts, then any email contact.
    ordered = sorted(
        [c for c in contacts if (c.get("channel") or "").lower() == "email"],
        key=lambda c: (0 if c.get("verified") else 1, c.get("created_at") or ""),
    )
    for contact in ordered:
        addr = _normalise_email(contact.get("value"))
        if addr:
            return addr, "contact"
    return None, None


def draft_outreach(
    *,
    business_id: str,
    fix_id: str,
    recipient: Optional[str] = None,
    kind: str = "initial",
) -> OutreachDraft:
    """Draft a personalised outreach email for an approved fix (idempotent).

    Existing active draft for the same business/kind is returned rather than
    creating duplicates. Do-not-contact businesses are blocked.
    """
    biz = get_business(business_id)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")
    if is_do_not_contact(business_id, "email") or is_do_not_contact(business_id):
        record_event(
            "outreach.blocked_dnc",
            f"Blocked outreach draft for {biz['name']}: do-not-contact",
            entity_type="business", entity_id=business_id,
        )
        raise ValueError("Business is on the do-not-contact list")

    fixes = [f for f in get_fix_recommendations(business_id) if f["id"] == fix_id]
    if not fixes:
        raise ValueError(f"No fix recommendation {fix_id} for business {business_id}")
    fix = fixes[0]
    if fix["status"] != "approved":
        raise ValueError(f"Fix {fix_id} is not approved (status: {fix['status']})")

    existing = get_active_outreach_draft(business_id, kind=kind)
    if existing:
        return OutreachDraft(
            id=existing["id"],
            business_id=existing["business_id"],
            subject=existing["subject"],
            body=existing["body"],
            status=existing["status"],
            recipient=existing.get("recipient"),
            recipient_source=existing.get("recipient_source"),
            kind=existing.get("kind") or kind,
        )

    resolved, source = resolve_recipient(business_id, explicit=recipient)
    if not resolved:
        record_event(
            "outreach.blocked_no_recipient",
            f"Cannot draft outreach for {biz['name']}: no public email recipient available",
            entity_type="business", entity_id=business_id,
        )
        raise ValueError("No public email recipient could be resolved for this business")

    evidence_hint = ""
    evidence = None
    if fix.get("candidate_issue_id"):
        issue = get_candidate_issue(fix["candidate_issue_id"])
        if issue and issue.get("evidence_id"):
            evidence = get_evidence(issue["evidence_id"])
    if evidence and evidence.get("source_url"):
        evidence_hint = f" on {evidence['source_url']}"
    else:
        for e in get_confirmed_evidence(business_id)[:3]:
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
        recipient=resolved,
        recipient_source=source,
        kind=kind,
        subject=subject,
        body=body,
        status="draft",
    )
    add_approval(entity_type="outreach_draft", entity_id=oid, status="pending")
    record_event(
        "outreach.drafted",
        f"Drafted outreach for {biz['name']} to {resolved} ({source})",
        entity_type="business", entity_id=business_id,
    )
    return OutreachDraft(
        id=oid, business_id=business_id, subject=subject, body=body,
        status="draft", recipient=resolved, recipient_source=source, kind=kind,
    )


def _sender_signoff() -> str:
    name = CONFIG.email_name or CONFIG.email_address
    if name:
        return f"Best regards,\n{name}"
    return "Best regards,\nSmall-Business Website Review"


def _compose_body(biz: dict, fix: dict, evidence_hint: str) -> str:
    name = biz["name"]
    website = biz["website"]
    problem = (fix.get("problem") or "").strip()
    needs = (fix.get("customer_needs") or "find the information they need").strip()
    location = (fix.get("location") or "").strip() or "the relevant page"
    # Natural, concise, low-pressure, grounded in one observed issue.
    body = (
        "Hi,\n\n"
        f"I was looking at the {name} website ({website}) and noticed {problem}{evidence_hint}.\n\n"
        f"This could make it harder for a visitor to {needs}. I've put together a short, "
        f"practical fix — nothing that requires a rebuild, just a small edit on {location}.\n\n"
        "If it would be useful, I can send over a more detailed, business-specific audit "
        "showing exactly what I saw and what I'd change. No pressure either way.\n\n"
        f"{_sender_signoff()}\n"
    )
    return body


def submit_for_approval(draft_id: str) -> None:
    """Move a draft to the approval queue (awaiting human review)."""
    draft = get_outreach_draft_by_id(draft_id)
    if not draft:
        raise ValueError(f"Unknown draft {draft_id}")
    status = draft["status"]
    if status == "awaiting_approval":
        add_approval(entity_type="outreach_draft", entity_id=draft_id, status="pending")
        return
    if status != "draft":
        raise ValueError(f"Only a draft can be submitted for approval (status: {status})")
    update_outreach_status(draft_id, "awaiting_approval")
    add_approval(entity_type="outreach_draft", entity_id=draft_id, status="pending")
    record_event(
        "outreach.submitted_for_approval", f"Draft {draft_id} submitted for approval",
        entity_type="outreach_draft", entity_id=draft_id,
    )


def _set_approval_decision(
    entity_id: str, status: str, decided_by: str, note: Optional[str]
) -> None:
    updated = decide_approval_for_entity(
        "outreach_draft", entity_id, status, decided_by=decided_by, decision_note=note
    )
    if not updated:
        approval_id = add_approval(
            entity_type="outreach_draft", entity_id=entity_id, status="pending"
        )
        from .repositories import update_approval
        update_approval(
            approval_id, status, decided_by=decided_by, decision_note=note
        )


def approve_draft(draft_id: str, decided_by: str, note: Optional[str] = None) -> None:
    """Approve an outreach draft. Approval never sends the email."""
    draft = get_outreach_draft_by_id(draft_id)
    if not draft:
        raise ValueError(f"Unknown draft {draft_id}")
    if draft["status"] == "approved":
        # Idempotent approval; ensure approval record is approved.
        _set_approval_decision(draft_id, "approved", decided_by, note)
        return
    if draft["status"] != "awaiting_approval":
        raise ValueError(
            f"Draft must be awaiting_approval to approve (status: {draft['status']})"
        )
    business_id = draft["business_id"]
    if is_do_not_contact(business_id, "email") or is_do_not_contact(business_id):
        update_outreach_status(draft_id, "rejected")
        _set_approval_decision(
            draft_id, "rejected", decided_by="system:do_not_contact",
            note="Blocked by do-not-contact",
        )
        record_event(
            "outreach.blocked_dnc",
            f"Draft {draft_id} blocked by do-not-contact at approval",
            entity_type="outreach_draft", entity_id=draft_id,
        )
        raise ValueError("Blocked: business is on the do-not-contact list")

    recipient = draft.get("recipient")
    if not recipient:
        resolved, source = resolve_recipient(business_id)
        if resolved:
            update_outreach_status(draft_id, "awaiting_approval", recipient=resolved)
    recipient = get_outreach_draft_by_id(draft_id).get("recipient")
    if not recipient or not _normalise_email(recipient):
        raise ValueError("Draft has no valid recipient email")

    update_outreach_status(
        draft_id, "approved", approved_by=decided_by, approved_at=_now(),
    )
    _set_approval_decision(draft_id, "approved", decided_by, note)
    record_event(
        "outreach.approved",
        f"Draft {draft_id} approved by {decided_by} (not sent — send requires separate action)",
        entity_type="outreach_draft", entity_id=draft_id,
    )


def reject_draft(draft_id: str, decided_by: str, note: Optional[str] = None) -> None:
    draft = get_outreach_draft_by_id(draft_id)
    if not draft:
        raise ValueError(f"Unknown draft {draft_id}")
    if draft["status"] == "rejected":
        _set_approval_decision(draft_id, "rejected", decided_by, note)
        return
    if draft["status"] == "sent":
        raise ValueError("Cannot reject an already sent draft")
    update_outreach_status(draft_id, "rejected")
    _set_approval_decision(draft_id, "rejected", decided_by, note)
    record_event(
        "outreach.rejected", f"Draft {draft_id} rejected by {decided_by}",
        entity_type="outreach_draft", entity_id=draft_id,
    )


def create_reply_draft(
    *,
    business_id: str,
    inbound_id: str,
    recipient: str,
    subject: str,
    body: str,
    in_reply_to: Optional[str] = None,
    references_header: Optional[str] = None,
    attachment_path: Optional[str] = None,
    fix_recommendation_id: Optional[str] = None,
) -> str:
    """Create and queue a reply draft for an inbound message (idempotent, no send)."""
    existing = get_outreach_draft_for_inbound(inbound_id)
    if existing:
        return existing["id"]
    if is_do_not_contact(business_id, "email") or is_do_not_contact(business_id):
        raise ValueError("Business is on the do-not-contact list")
    addr = _normalise_email(recipient)
    if not addr:
        raise ValueError(f"Invalid reply recipient: {recipient}")
    draft_id = add_outreach_draft(
        business_id=business_id,
        fix_recommendation_id=fix_recommendation_id,
        recipient=addr,
        recipient_source="inbound_sender",
        kind="reply",
        in_reply_to=in_reply_to,
        references_header=references_header,
        reply_to_inbound_id=inbound_id,
        attachment_path=attachment_path,
        subject=subject,
        body=body,
        status="draft",
    )
    submit_for_approval(draft_id)
    record_event(
        "outreach.reply_drafted",
        f"Prepared reply draft {draft_id} for inbound message {inbound_id}",
        entity_type="outreach_draft", entity_id=draft_id,
    )
    return draft_id


def list_awaiting_approval():
    return get_pending_approvals()


def count_sent_today() -> int:
    """Number of outbound messages accepted/delivered today (never counts drafts)."""
    from .db import connect

    today = datetime.now(timezone.utc).date().isoformat()
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM outbound_messages "
            "WHERE date(COALESCE(accepted_at, submitted_at)) = ? "
            "AND status IN ('accepted','delivered')",
            (today,),
        ).fetchone()
        return int(row["c"]) if row else 0


def _provider_accepts_parameter(provider: EmailProvider, name: str) -> bool:
    try:
        sig = inspect.signature(provider.send)
    except (TypeError, ValueError):
        return False
    if name in sig.parameters:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


def _validated_attachment_path(path_value: Optional[str]) -> Optional[Path]:
    if not path_value:
        return None
    path = Path(path_value).resolve()
    private_root = CONFIG.private_dir.resolve()
    try:
        path.relative_to(private_root)
    except ValueError as exc:
        raise ValueError("Attachment path is outside the private directory") from exc
    if not path.exists() or not path.is_file():
        raise ValueError(f"Attachment file missing: {path.name}")
    return path


def send_approved_draft(
    draft_id: str,
    *,
    provider: Optional[EmailProvider] = None,
    sender: Optional[str] = None,
) -> dict:
    """Explicitly send a draft that is BOTH approved and has an approved approval.

    Idempotent: never resends an already submitted/accepted message. SMTP or
    provider acceptance is recorded as ``accepted`` (not ``delivered``).
    Concurrent attempts are serialised so a draft is never sent twice and the
    daily outreach limit cannot be bypassed by racing sends.
    """
    with _send_guard():
        return _send_approved_draft_locked(
            draft_id, provider=provider, sender=sender
        )


def _send_approved_draft_locked(
    draft_id: str,
    *,
    provider: Optional[EmailProvider] = None,
    sender: Optional[str] = None,
) -> dict:
    draft = get_outreach_draft_by_id(draft_id)
    if not draft:
        raise ValueError(f"Unknown draft {draft_id}")

    existing_outbound = get_outbound_messages_for_draft(draft_id)
    prior_success = [
        m for m in existing_outbound if m.get("status") in ("accepted", "delivered")
    ]
    if draft["status"] == "sent" or prior_success:
        msg = prior_success[0] if prior_success else existing_outbound[0]
        return {
            "status": "already_sent",
            "accepted": True,
            "delivery_confirmed": False,
            "draft_id": draft_id,
            "message_id": msg["id"],
            "provider_message_id": msg.get("provider_message_id"),
        }
    prior_submitted = [m for m in existing_outbound if m.get("status") == "submitted"]
    if prior_submitted:
        return {
            "status": "already_submitted",
            "accepted": False,
            "delivery_confirmed": False,
            "draft_id": draft_id,
            "message_id": prior_submitted[0]["id"],
            "note": "A prior submission exists with unknown outcome; not resending automatically.",
        }

    if draft["status"] != "approved":
        raise ValueError(
            f"Draft must be approved before sending (status: {draft['status']})"
        )
    approval = get_approval_for_entity("outreach_draft", draft_id, status="approved")
    if not approval:
        raise ValueError("Draft has no approved approval record")

    business_id = draft["business_id"]
    if is_do_not_contact(business_id, "email") or is_do_not_contact(business_id):
        record_event(
            "outreach.send_blocked_dnc",
            f"Blocked send of draft {draft_id}: do-not-contact",
            entity_type="outreach_draft", entity_id=draft_id,
        )
        raise ValueError("Blocked: business is on the do-not-contact list")

    recipient = draft.get("recipient")
    if not recipient:
        resolved, _source = resolve_recipient(business_id)
        recipient = resolved
        if recipient:
            update_outreach_status(draft_id, "approved", recipient=recipient)
    recipient = _normalise_email(recipient)
    if not recipient:
        raise ValueError("Draft has no valid recipient email")

    email_provider = provider or get_email_provider()
    if not getattr(email_provider, "configured", False):
        record_event(
            "outreach.send_blocked_unconfigured",
            f"Send blocked for draft {draft_id}: email provider not configured",
            entity_type="outreach_draft", entity_id=draft_id,
        )
        return {
            "status": "not_configured",
            "accepted": False,
            "delivery_confirmed": False,
            "draft_id": draft_id,
            "error": "Email provider not configured",
        }
    if getattr(email_provider, "send_enabled", True) is False:
        record_event(
            "outreach.send_blocked_disabled",
            f"Send blocked for draft {draft_id}: email sending disabled by configuration",
            entity_type="outreach_draft", entity_id=draft_id,
        )
        return {
            "status": "send_disabled",
            "accepted": False,
            "delivery_confirmed": False,
            "draft_id": draft_id,
            "error": "Email sending is disabled by configuration",
        }

    max_per_day = int(CONFIG.max_outreach_per_day)
    if max_per_day > 0 and count_sent_today() >= max_per_day:
        record_event(
            "outreach.send_blocked_limit",
            f"Daily outreach limit reached ({max_per_day}); draft {draft_id} not sent",
            entity_type="outreach_draft", entity_id=draft_id,
        )
        return {
            "status": "rate_limited",
            "accepted": False,
            "delivery_confirmed": False,
            "draft_id": draft_id,
            "error": f"Daily outreach limit reached ({max_per_day})",
        }

    try:
        attachment_path = _validated_attachment_path(draft.get("attachment_path"))
    except ValueError as exc:
        record_event(
            "outreach.send_blocked_attachment",
            f"Draft {draft_id} not sent: {exc}",
            entity_type="outreach_draft", entity_id=draft_id,
        )
        return {
            "status": "failed",
            "accepted": False,
            "delivery_confirmed": False,
            "draft_id": draft_id,
            "error": str(exc),
        }

    sender_addr = (
        sender
        or CONFIG.email_address
        or getattr(email_provider, "default_sender", "")
        or ""
    )
    outbound_id = add_outbound_message(
        outreach_draft_id=draft_id,
        recipient=recipient,
        sender=sender_addr or "unknown",
        subject=draft["subject"],
        body=draft["body"],
        status="submitted",
    )

    send_kwargs = {
        "recipient": recipient,
        "subject": draft["subject"],
        "body": draft["body"],
        "sender": sender_addr or None,
    }
    if draft.get("in_reply_to"):
        send_kwargs["in_reply_to"] = draft["in_reply_to"]
    if draft.get("references_header") and _provider_accepts_parameter(
        email_provider, "references"
    ):
        send_kwargs["references"] = draft["references_header"]
    if attachment_path is not None:
        if not _provider_accepts_parameter(email_provider, "attachments"):
            error = "Email provider does not support attachments"
            update_outbound_status(outbound_id, "failed", error=error)
            update_outreach_status(draft_id, "approved", send_status="failed")
            record_event(
                "outreach.send_failed",
                f"Send failed for draft {draft_id}: {error}",
                entity_type="outreach_draft", entity_id=draft_id,
            )
            return {
                "status": "failed",
                "accepted": False,
                "delivery_confirmed": False,
                "draft_id": draft_id,
                "message_id": outbound_id,
                "error": error,
            }
        send_kwargs["attachments"] = [str(attachment_path)]

    try:
        provider_result = email_provider.send(**send_kwargs)
        if not isinstance(provider_result, dict):
            provider_result = {"status": "failed", "error": "Invalid provider response"}
    except Exception as exc:  # defensive: provider must not crash the pipeline
        provider_result = {"status": "failed", "error": str(exc)}

    provider_status = str(provider_result.get("status") or "failed").lower()
    provider_message_id = (
        provider_result.get("provider_message_id")
        or provider_result.get("message_id")
        or None
    )
    error_detail = str(provider_result.get("error") or provider_result.get("detail") or "")

    if provider_status in ("accepted", "submitted", "delivered"):
        # Acceptance by provider/SMTP is recorded honestly as accepted only.
        update_outbound_status(
            outbound_id,
            "accepted",
            accepted_at=_now(),
            provider_message_id=provider_message_id,
        )
        update_outreach_status(
            draft_id,
            "sent",
            sent_at=_now(),
            provider_message_id=provider_message_id,
            send_status="accepted",
            delivery_confirmed=False,
        )
        record_event(
            "outreach.accepted",
            f"Provider accepted message for draft {draft_id} (delivery not confirmed)",
            entity_type="outreach_draft", entity_id=draft_id,
        )
        return {
            "status": "accepted",
            "accepted": True,
            "delivery_confirmed": False,
            "draft_id": draft_id,
            "message_id": outbound_id,
            "provider_message_id": provider_message_id,
            "provider_status": provider_status,
        }

    error_detail = error_detail or f"Provider returned status '{provider_status}'"
    update_outbound_status(outbound_id, "failed", error=error_detail)
    # Draft remains approved (not sent, no sent_at) so a human can retry later.
    update_outreach_status(
        draft_id, "approved", send_status="failed", delivery_confirmed=False
    )
    record_event(
        "outreach.send_failed",
        f"Send failed for draft {draft_id}: {error_detail}",
        entity_type="outreach_draft", entity_id=draft_id,
    )
    return {
        "status": provider_status if provider_status in ("not_configured", "send_disabled") else "failed",
        "accepted": False,
        "delivery_confirmed": False,
        "draft_id": draft_id,
        "message_id": outbound_id,
        "provider_status": provider_status,
        "error": error_detail,
    }
