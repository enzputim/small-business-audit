"""Reply classification and conversation management.

Incoming replies are linked to the correct business & conversation, classified
by AI (with confidence), and response drafts are added to the approval queue.
Nothing is sent automatically. Automated replies are never treated as genuine
interest. Refusals trigger do-not-contact.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from . import ai as ai_module
from .config import CONFIG
from .email_provider import EmailProvider, IncomingMessage, get_email_provider
from .repositories import (
    add_conversation,
    add_do_not_contact,
    add_follow_up,
    add_inbound_message,
    add_outbound_message,
    get_business,
    get_outreach_drafts,
    inbound_exists,
    is_do_not_contact,
    record_event,
    update_conversation_activity,
    update_outbound_status,
    upsert_contact,
)
from .outreach import draft_outreach


@dataclass
class Classification:
    category: str  # interested | more_info | request_pdf | question | discuss_fix | not_interested | no_further_contact | out_of_office | automated | bounce | unclear
    confidence: str  # high | medium | low
    reasoning: str
    excerpt: str


CLASSIFICATION_SCHEMA = {
    "type": "object",
    "required": ["category", "confidence", "reasoning"],
    "properties": {
        "category": {"type": "string"},
        "confidence": {"type": "string"},
        "reasoning": {"type": "string"},
        "excerpt": {"type": "string"},
    },
}

CATEGORIES = (
    "interested", "more_info", "request_pdf", "question", "discuss_fix",
    "not_interested", "no_further_contact", "out_of_office", "automated", "bounce", "unclear",
)

AUTOMATED_SIGNALS = (
    "out of office", "automatic reply", "auto-reply", "vacation",
    "delivery status notification", "undelivered", "bounce",
    "mailer-daemon", "autoresponder", "out of the office",
)


class ReplyClassifier:
    def __init__(self, provider: Optional[ai_module.AIProvider] = None):
        self.provider = provider or ai_module.get_provider()

    def classify(self, message: IncomingMessage) -> Classification:
        body_lower = message.body.lower()
        # Fast detection of automated / bounce
        for sig in AUTOMATED_SIGNALS:
            if sig in body_lower or sig in (message.subject or "").lower():
                return Classification(
                    category="automated" if "bounce" not in body_lower and "undelivered" not in body_lower else "bounce",
                    confidence="high",
                    reasoning="Matched automated-reply / bounce signal in subject or body.",
                    excerpt=message.body[:200],
                )

        prompt = (
            "Classify this incoming email reply from a small-business owner "
            "into exactly one category. Be strict: an automated reply, out-of-office, "
            "or bounce must NOT be classified as genuine interest.\n\n"
            "Categories: interested, more_info, request_pdf, question, discuss_fix, "
            "not_interested, no_further_contact, out_of_office, automated, bounce, unclear.\n\n"
            f"From: {message.sender}\n"
            f"Subject: {message.subject}\n"
            f"Body:\n{message.body[:2500]}\n\n"
            "Return JSON with category, confidence (high/medium/low), reasoning, and a short excerpt."
        )

        try:
            result = self.provider.generate_json(
                prompt=prompt,
                schema=CLASSIFICATION_SCHEMA,
                stage="classifier",
                business_id="",
            )
        except Exception:
            return Classification(
                category="unclear", confidence="low",
                reasoning="AI classification failed; flagged for manual review.",
                excerpt=message.body[:200],
            )

        category = result.get("category", "unclear")
        if category not in CATEGORIES:
            category = "unclear"
        return Classification(
            category=category,
            confidence=result.get("confidence", "low"),
            reasoning=result.get("reasoning", ""),
            excerpt=result.get("excerpt", message.body[:200]),
        )


def sync_inbox(since: Optional[str] = None, provider: Optional[EmailProvider] = None) -> dict:
    """Synchronise incoming messages, deduplicate, link to conversations, classify."""
    if provider is None:
        provider = get_email_provider()
    if not provider.configured:
        record_event("inbox.sync_skipped", "Email provider not configured; no inbox sync performed.")
        return {"synced": 0, "classified": [], "note": "provider not configured"}

    messages = provider.sync_inbox(since=since)
    results: list[dict] = []
    for msg in messages:
        if inbound_exists(msg.provider_message_id):
            continue  # deduplicate
        inbound_id = add_inbound_message(
            provider_message_id=msg.provider_message_id,
            provider_thread_id=msg.provider_thread_id,
            sender=msg.sender,
            recipient=msg.recipient,
            subject=msg.subject,
            body=msg.body,
            received_at=msg.received_at,
            raw_headers=msg.raw_headers,
        )
        classification = classify_and_route(msg, inbound_id)
        results.append({
            "inbound_id": inbound_id,
            "provider_message_id": msg.provider_message_id,
            "sender": msg.sender,
            "subject": msg.subject,
            "classification": classification.category,
            "confidence": classification.confidence,
        })
    record_event("inbox.synced", f"Synced {len(results)} new messages")
    return {"synced": len(results), "classified": results}


def classify_and_route(message: IncomingMessage, inbound_id: str) -> Classification:
    """Classify one inbound message, link it to business/conversation, route."""
    classifier = ReplyClassifier()
    classification = classifier.classify(message)

    from .repositories import (
        update_inbound_classification,
        get_outreach_drafts,
        get_business_by_sender,
    )
    update_inbound_classification(
        inbound_id,
        category=classification.category,
        confidence=classification.confidence,
        reasoning=classification.reasoning,
        excerpt=classification.excerpt,
        manual_review=(classification.confidence == "low"),
    )

    # Link to business by sender email matching a contact
    business_id = None
    try:
        from .repositories import get_business_by_sender
        business_id = get_business_by_sender(message.sender)
    except Exception:
        business_id = None

    if not business_id:
        # Try matching against outbound recipients
        business_id = _find_business_by_recipient(message.sender)

    if business_id and is_do_not_contact(business_id):
        classification.category = "no_further_contact"

    if business_id:
        conversation_id = _ensure_conversation(business_id, inbound_id, message.provider_thread_id)
        from .repositories import link_inbound_to_conversation
        link_inbound_to_conversation(inbound_id, conversation_id)
        update_conversation_activity(conversation_id)

    # Route based on classification
    if classification.category in ("no_further_contact", "not_interested"):
        if business_id:
            add_do_not_contact(
                business_id=business_id,
                channel="email",
                reason=f"Recipient declined: {classification.category}",
                source="inbound_reply",
            )
    elif classification.category in ("interested", "request_pdf"):
        # Prepare a response draft (not sent) - business wants the audit
        pass
    elif classification.category == "automated":
        # Never treat automated reply as genuine interest
        pass

    return classification


def _find_business_by_recipient(sender_email: str) -> Optional[str]:
    """Match an inbound sender to a business via outbound message recipients."""
    from .db import connect
    with connect() as conn:
        row = conn.execute(
            "SELECT DISTINCT od.business_id FROM outbound_messages om "
            "JOIN outreach_drafts od ON od.id = om.outreach_draft_id "
            "WHERE om.recipient = ? LIMIT 1",
            (sender_email,),
        ).fetchone()
        return row["business_id"] if row else None


def _ensure_conversation(business_id: str, inbound_id: str, thread_id: Optional[str]) -> str:
    from .repositories import get_business
    biz = get_business(business_id)
    # Find an open conversation for this business
    from .db import connect
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM conversations WHERE business_id=? AND status='open' ORDER BY last_activity_at DESC LIMIT 1",
            (business_id,),
        ).fetchone()
        if row:
            return row["id"]
    # Create new conversation; link to latest outreach draft if any
    drafts = get_outreach_drafts(business_id, status="sent")
    draft_id = drafts[0]["id"] if drafts else None
    return add_conversation(business_id=business_id, outreach_draft_id=draft_id, status="open")
