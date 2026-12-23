"""Phase 6 tests: immutable snapshots, snapshot PDFs, replies, impact, dossier.

All tests use MockProvider/MockEmailProvider or stub classifiers and the
autouse conftest blocks live HTTP; no live AI, SMTP/IMAP, or network calls.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src import repositories as repo
from src.config import CONFIG
from src.conversations import ReplyClassifier, classify_and_route, sync_inbox
from src.dashboard_web import create_app
from src.db import connect
from src.dossier import build_dossier, export_dossier
from src.email_provider import IncomingMessage, MockEmailProvider
from src.impact import add_manual_impact_tag
from src.outreach import draft_outreach, mirror_draft_now, send_draft_now
from src.pdf import find_or_generate_snapshot_pdf, generate_audit_pdf
from src.quality_control import QualityControl
from src.snapshots import (
    create_audit_snapshot,
    parse_snapshot_content,
    verify_snapshot,
)
from tests.helpers import (
    make_business,
    make_ready_business,
    seed_evidence_and_fix,
    seed_page,
)


def _inbound_message(
    *,
    sender: str,
    subject: str,
    body: str,
    domain: str,
    message_id: str,
    in_reply_to: str | None = None,
    references: str | None = None,
    thread: str | None = "thread-1",
) -> IncomingMessage:
    raw_headers = (
        f"Message-ID: {message_id}\r\n"
        + (f"In-Reply-To: {in_reply_to}\r\n" if in_reply_to else "")
        + f"From: {sender}\r\nTo: sender@test.invalid\r\n"
    )
    return IncomingMessage(
        provider_message_id=message_id,
        provider_thread_id=thread,
        sender=sender,
        recipient="sender@test.invalid",
        subject=subject,
        body=body,
        received_at="2026-01-10T10:00:00+00:00",
        raw_headers=raw_headers,
        message_id=message_id,
        in_reply_to=in_reply_to,
        references=references,
    )


def _inbound_row(inbound_id: str) -> dict:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM inbound_messages WHERE id=?", (inbound_id,)
        ).fetchone()
        return dict(row) if row else {}


def test_stage_e_creates_immutable_snapshot_with_full_trace_and_preserves_older():
    website = "https://snapshotbakery.test/"
    bid = make_business(
        name="Snapshot Bakery",
        website=website,
        contact_channel="hello@snapshotbakery.test",
    )
    repo.update_business_status(bid, "researched")
    repo.upsert_contact(
        business_id=bid,
        channel="email",
        value="hello@snapshotbakery.test",
        source="website",
        source_url=website,
        verified=True,
    )
    pid = seed_page(bid, url=website)
    seeded = seed_evidence_and_fix(
        bid, pid, url=website,
        observation="The contact block shows an email but no tappable phone link.",
        problem="The contact page lacks a clickable phone number",
        proposed_change="Add a clickable tel: link for the bakery phone number",
        status="under_review",
    )
    repo.add_fix_review(
        fix_recommendation_id=seeded["fix_id"],
        reviewer_model="mock-reviewer",
        agrees=True,
        reasoning="Evidence is directly observed and the fix is proportionate.",
        recommendation_valid=True,
        proportionate=True,
        evidence_strong_enough=True,
    )
    repo.add_fix_recheck(
        fix_recommendation_id=seeded["fix_id"],
        page_url=website,
        issue_still_exists=True,
        conclusion="confirmed",
        fresh_session=True,
    )

    selected = QualityControl(bid).stage_e_selection([seeded["fix_id"]])
    assert selected == [seeded["fix_id"]]
    assert repo.get_fix_recommendation(seeded["fix_id"])["status"] == "approved"

    snap = repo.get_latest_audit_snapshot(bid)
    assert snap is not None
    assert snap["content_sha256"].startswith("sha256:")
    assert verify_snapshot(snap)
    content = parse_snapshot_content(snap)
    assert content["profile"]["name"] == "Snapshot Bakery"
    assert content["profile"]["contact_channel"] == "hello@snapshotbakery.test"
    assert content["selected_fix_ids"] == [seeded["fix_id"]]
    assert content["contacts"] and content["contacts"][0]["source"] == "website"
    fix_entry = content["fixes"][0]
    assert fix_entry["fix_id"] == seeded["fix_id"]
    assert fix_entry["evidence"]["source_url"] == website
    assert fix_entry["evidence"]["quote"]
    assert fix_entry["evidence"]["snapshot_hash"]
    assert fix_entry["reviews"] and fix_entry["reviews"][0]["agrees"] == 1
    assert fix_entry["rechecks"] and fix_entry["rechecks"][0]["conclusion"] == "confirmed"

    # Immutable at the database level: update/delete are rejected.
    with pytest.raises(Exception):
        with connect() as conn:
            conn.execute(
                "UPDATE audit_snapshots SET content=? WHERE id=?",
                ("{}", snap["id"]),
            )
    with pytest.raises(Exception):
        with connect() as conn:
            conn.execute("DELETE FROM audit_snapshots WHERE id=?", (snap["id"],))
    assert repo.get_audit_snapshot(snap["id"])["content"] == snap["content"]

    # A later snapshot is appended; older snapshots are preserved untouched.
    second = seed_evidence_and_fix(
        bid, pid, url=website,
        observation="The opening hours are stated only in an image.",
        problem="Opening hours are not available as text",
        proposed_change="Add the opening hours as text beside the image",
        status="approved",
    )
    snap2 = create_audit_snapshot(bid)
    assert snap2 is not None and snap2["id"] != snap["id"]
    snapshots = repo.get_audit_snapshots_for_business(bid)
    assert len(snapshots) == 2
    assert repo.get_audit_snapshot(snap["id"])["content"] == snap["content"]
    assert set(parse_snapshot_content(snap2)["selected_fix_ids"]) == {
        seeded["fix_id"], second["fix_id"]
    }


def test_pdf_from_snapshot_zero_ai_zero_network_qa_passes_rejected_absent_unicode(monkeypatch):
    import src.pdf as pdf_module

    website = "https://cafesnapshot.test/"
    bid = make_business(
        name="Café Snapshot – Bakery",
        website=website,
        contact_channel="hello@cafesnapshot.test",
    )
    repo.update_business_status(bid, "audited")
    pid = seed_page(bid, url=website, visible_text="Café Snapshot – Bakery contact page")
    approved = seed_evidence_and_fix(
        bid, pid, url=website,
        observation="The delivery note shows “Order → Pay – Friday” without explanation.",
        problem="The delivery note shows “Order → Pay – Friday” without explanation",
        proposed_change="Rewrite the delivery sentence “Order → Pay – Friday” in plain English on the delivery page",
        status="approved",
    )
    rejected = seed_evidence_and_fix(
        bid, pid, url=website,
        observation="Rejected observation about purple elephants.",
        problem="Rejected hidden finding about purple elephants",
        proposed_change="Delete every mention of purple elephants from the site",
        status="rejected",
    )
    snap = create_audit_snapshot(bid)
    assert snap is not None
    assert parse_snapshot_content(snap)["selected_fix_ids"] == [approved["fix_id"]]

    def _must_not_call(*args, **kwargs):
        raise AssertionError("unexpected live revalidation or AI call")

    monkeypatch.setattr(pdf_module, "revalidate_business_evidence", _must_not_call)
    monkeypatch.setattr("src.ai.get_provider", _must_not_call)

    # Default path uses the snapshot and makes no network/AI calls.
    result = generate_audit_pdf(business_id=bid)
    assert result["status"] == "qa_passed", result["qa"]
    assert result["from_snapshot"] is True
    assert result["snapshot_id"] == snap["id"]
    assert result["snapshot_reviewed_at"]
    assert result["revalidation"] is None

    from pypdf import PdfReader
    text = "\n".join(
        page.extract_text() or "" for page in PdfReader(result["file_path"]).pages
    )
    assert "Café Snapshot – Bakery" in text
    assert "→" in text and "–" in text
    assert "Order → Pay – Friday" in text
    assert "Add a clickable tel:" not in text  # unrelated template text absent
    assert "Rejected hidden finding about purple elephants" not in text
    assert "Delete every mention of purple elephants" not in text
    assert approved["fix_id"] in text
    assert rejected["fix_id"] not in text
    assert snap["id"] in text
    assert "Audit snapshot" in text
    assert "Cafe Snapshot Bakery" in Path(result["file_path"]).name

    # A later QA-passed snapshot PDF is reused, not regenerated.
    reused = find_or_generate_snapshot_pdf(bid)
    assert reused["reused"] is True
    assert reused["audit_id"] == result["audit_id"]
    assert len(repo.get_generated_audits_for_business(bid)) == 1


def test_rule_first_request_pdf_reply_creates_threaded_mirrored_draft_with_no_send():
    website = "https://pdfreplybakery.test/"
    contact = "hello@pdfreplybakery.test"
    seeded = make_ready_business(
        name="PDF Reply Bakery", website=website, contact_channel=contact
    )
    bid = seeded["business_id"]
    snap = create_audit_snapshot(bid)
    assert snap is not None

    provider = MockEmailProvider()
    msg = _inbound_message(
        sender=contact,
        subject="Re: quick note about your website",
        body="Could you send the audit PDF please?",
        domain="pdfreplybakery.test",
        message_id="<pdf-req@pdfreplybakery.test>",
        in_reply_to="<orig-outreach@test.invalid>",
        references="<orig-outreach@test.invalid>",
        thread="thread-pdf-1",
    )
    provider.inject_inbound(msg)

    result = sync_inbox(provider=provider)
    assert result["synced"] == 1
    classified = result["classified"][0]
    assert classified["classification"] == "request_pdf"
    assert classified["confidence"] == "high"

    # Zero AI requests: rule-first classification, template reply, snapshot PDF.
    assert repo.get_recent_ai_attempts(20) == []

    drafts = [d for d in repo.get_outreach_drafts(bid) if d["kind"] == "reply"]
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft["status"] == "ready_to_send"
    assert draft["recipient"] == contact
    assert draft["in_reply_to"] == "<pdf-req@pdfreplybakery.test>"
    assert draft["references_header"]
    assert "<pdf-req@pdfreplybakery.test>" in draft["references_header"]
    assert draft["attachment_path"] and Path(draft["attachment_path"]).exists()
    assert draft["mirror_status"] == "mirrored"

    # Mirrored into mock Gmail Drafts with attachment and threading; not sent.
    assert len(provider.mirrored_drafts) == 1
    mirror = provider.mirrored_drafts[0]
    assert mirror["recipient"] == contact
    assert mirror["in_reply_to"] == "<pdf-req@pdfreplybakery.test>"
    assert mirror["attachments"] == [draft["attachment_path"]]
    assert provider.sent_messages == []

    audits = repo.get_generated_audits_for_business(bid)
    assert audits and audits[0]["status"] == "qa_passed"
    assert audits[0]["audit_snapshot_id"] == snap["id"]
    impacts = repo.get_impact_events_for_business(bid)
    assert any(
        i["event_type"] == "reply_request_pdf" and i["source"] == "system"
        for i in impacts
    )
    assert any(i["note"] and "delivery" not in i["note"].lower() for i in impacts)
    convs = repo.get_conversations_for_business(bid)
    assert convs and convs[0]["status"] == "open"


def test_rule_first_unsubscribe_cancels_unsent_cold_draft_and_mirror_and_blocks_send():
    website = "https://unsubbakery.test/"
    contact = "hello@unsubbakery.test"
    seeded = make_ready_business(
        name="Unsubscribe Bakery", website=website, contact_channel=contact
    )
    bid = seeded["business_id"]
    draft = draft_outreach(business_id=bid, fix_id=seeded["fix_id"])
    provider = MockEmailProvider()
    mirrored = mirror_draft_now(draft.id, provider=provider)
    assert mirrored["mirrored"] is True
    assert len(provider.mirrored_drafts) == 1
    assert repo.get_outreach_draft_by_id(draft.id)["mirror_status"] == "mirrored"

    msg = _inbound_message(
        sender=contact,
        subject="Re: quick note about your website",
        body="Please unsubscribe me and stop emailing us.",
        domain="unsubbakery.test",
        message_id="<unsub@unsubbakery.test>",
    )
    provider.inject_inbound(msg)
    result = sync_inbox(provider=provider)
    assert result["synced"] == 1
    assert result["classified"][0]["classification"] == "no_further_contact"
    assert result["classified"][0]["confidence"] == "high"

    row = repo.get_outreach_draft_by_id(draft.id)
    assert row["status"] == "superseded"
    assert row["send_status"] == "cancelled"
    assert row["mirror_status"] == "deleted"
    assert provider.mirrored_drafts == []
    assert repo.is_do_not_contact(bid, "email")
    assert all(d["kind"] != "reply" for d in repo.get_outreach_drafts(bid))
    assert provider.sent_messages == []

    # A manual Send attempt cannot send the superseded/DNC draft.
    with pytest.raises(ValueError):
        send_draft_now(draft.id, provider=provider)
    assert provider.sent_messages == []
    assert not repo.get_outbound_messages_for_draft(draft.id)
    impacts = repo.get_impact_events_for_business(bid)
    assert any(i["event_type"] == "reply_no_further_contact" for i in impacts)


def test_ambiguous_reply_uses_one_counted_ai_call_and_cap_and_failure_goes_to_manual_review(monkeypatch):
    website = "https://ambiguousbakery.test/"
    contact = "hello@ambiguousbakery.test"
    seeded = make_ready_business(
        name="Ambiguous Bakery", website=website, contact_channel=contact
    )
    bid = seeded["business_id"]
    msg = _inbound_message(
        sender=contact,
        subject="Re: quick note about your website",
        body="I wanted to ask something about the wording on the homepage, can we go over it?",
        domain="ambiguousbakery.test",
        message_id="<amb-1@ambiguousbakery.test>",
    )
    from src.ai import MockProvider

    provider = MockProvider({
        f"classifier:{bid}": {
            "category": "question",
            "confidence": "medium",
            "reasoning": "Asking a question about homepage wording.",
            "excerpt": "I wanted to ask something about the wording",
        }
    })
    cls = ReplyClassifier(provider=provider).classify(msg, business_id=bid)
    assert cls.category == "question" and cls.confidence == "medium"
    attempts = repo.get_recent_ai_attempts(10)
    assert len(attempts) == 1
    assert attempts[0]["stage"] == "classifier"
    assert attempts[0]["business_id"] == bid
    assert attempts[0]["status"] == "succeeded"

    # Once the daily cap is reached, another ambiguous reply is not sent to AI.
    monkeypatch.setattr(CONFIG, "ai_daily_request_limit", 1)
    msg2 = _inbound_message(
        sender=contact,
        subject="Re: quick note about your website",
        body="I wanted to ask something else about the homepage text too.",
        domain="ambiguousbakery.test",
        message_id="<amb-2@ambiguousbakery.test>",
    )
    capped = ReplyClassifier(provider=provider).classify(msg2, business_id=bid)
    assert capped.category == "unclear" and capped.confidence == "low"
    assert "manual review" in capped.reasoning.lower()
    attempts_after = repo.get_recent_ai_attempts(10)
    assert len(attempts_after) == 2
    assert sorted(a["status"] for a in attempts_after) == ["deferred", "succeeded"]
    assert any(a["error_type"] == "daily_cap" for a in attempts_after)

    # Failure of the single AI call also becomes manual review, never guessed.
    monkeypatch.setattr(CONFIG, "ai_daily_request_limit", 50)
    inbound_id = repo.add_inbound_message(
        provider_message_id=msg.provider_message_id,
        sender=msg.sender,
        recipient=msg.recipient,
        subject=msg.subject,
        body=msg.body,
        received_at=msg.received_at,
        raw_headers=msg.raw_headers,
    )
    failing = MockProvider()
    cls2 = classify_and_route(
        msg, inbound_id, classifier=ReplyClassifier(provider=failing)
    )
    assert cls2.category == "unclear" and cls2.confidence == "low"
    assert "manual review" in cls2.reasoning.lower()
    row = _inbound_row(inbound_id)
    assert row["manual_review"] == 1
    assert row["classification"] == "unclear"
    assert all(d["kind"] != "reply" for d in repo.get_outreach_drafts(bid))
    assert not repo.is_do_not_contact(bid, "email")
    impacts = repo.get_impact_events_for_business(bid)
    assert any(i["event_type"] == "reply_unclear_manual_review" for i in impacts)
    failed_attempts = [
        a for a in repo.get_recent_ai_attempts(10) if a["stage"] == "classifier"
    ]
    assert any(a["status"] == "failed" for a in failed_attempts)


def test_dossier_and_exports_include_all_required_fields_impact_and_no_live_calls():
    website = "https://dossiersnapshot.test/"
    contact = "hello@dossiersnapshot.test"
    seeded = make_ready_business(
        name="Dossier Snapshot Bakery",
        website=website,
        contact_channel=contact,
    )
    bid = seeded["business_id"]
    repo.upsert_contact(
        business_id=bid, channel="email", value=contact,
        source="website", source_url=website, verified=True,
    )
    repo.add_fix_review(
        fix_recommendation_id=seeded["fix_id"],
        reviewer_model="mock-reviewer",
        agrees=True,
        reasoning="Observed issue is real and fix is proportionate.",
        recommendation_valid=True,
        proportionate=True,
        evidence_strong_enough=True,
    )
    repo.add_fix_recheck(
        fix_recommendation_id=seeded["fix_id"],
        page_url=website,
        issue_still_exists=True,
        conclusion="confirmed",
        fresh_session=True,
    )
    snap = create_audit_snapshot(bid)
    assert snap is not None
    pdf_result = generate_audit_pdf(business_id=bid, revalidate_first=False)
    assert pdf_result["status"] == "qa_passed"

    provider = MockEmailProvider()
    draft = draft_outreach(business_id=bid, fix_id=seeded["fix_id"])
    sent = send_draft_now(draft.id, provider=provider)
    assert sent["accepted"] is True and sent["delivery_confirmed"] is False

    reply = _inbound_message(
        sender=contact,
        subject="Re: quick note about your website",
        body="Yes, I'm interested — tell me more.",
        domain="dossiersnapshot.test",
        message_id="<interest@dossiersnapshot.test>",
    )
    provider.inject_inbound(reply)
    sync_result = sync_inbox(provider=provider)
    assert sync_result["synced"] == 1
    assert sync_result["classified"][0]["classification"] == "interested"
    assert provider.sent_messages and len(provider.sent_messages) == 1
    add_manual_impact_tag(
        bid, "Owner said the suggestion was useful", event_type="said_this_helped"
    )

    attempts_before = repo.get_recent_ai_attempts(50)
    dossier = build_dossier(bid)
    assert not any(a["status"] != "succeeded" for a in repo.get_recent_ai_attempts(50))
    assert repo.get_recent_ai_attempts(50) == attempts_before

    assert dossier["profile"]["name"] == "Dossier Snapshot Bakery"
    assert dossier["profile"]["website"] == website
    assert dossier["profile"]["location"] == "London"
    assert dossier["profile"]["industry"] == "bakery"
    assert dossier["profile"]["status"] == "audited"
    assert dossier["contacts"] and dossier["contacts"][0]["source"] == "website"
    assert dossier["contact_channel"] == contact
    assert dossier["review_date"]
    assert dossier["snapshot"] and dossier["snapshot"]["id"] == snap["id"]
    assert dossier["snapshot"]["content_sha256"] == snap["content_sha256"]
    assert dossier["evidence"]
    assert dossier["fixes"] and dossier["fixes"][0]["reviews"]
    assert dossier["fixes"][0]["rechecks"]
    assert dossier["pdfs"] and dossier["pdfs"][0]["status"] == "qa_passed"
    assert dossier["drafts"] and dossier["sent_messages"]
    outbound = dossier["sent_messages"][0]
    assert outbound["status"] == "accepted"
    assert outbound["delivered_at"] is None
    assert outbound["source"] == "smtp"
    assert dossier["replies"]
    inbound = dossier["replies"][0]
    assert inbound["body"] == "Yes, I'm interested — tell me more."
    assert "Message-ID: <interest@dossiersnapshot.test>" in inbound["raw_headers"]
    assert inbound["classification"] == "interested"
    assert inbound["classification_confidence"] == "high"
    impact_types = {(i["event_type"], i["source"]) for i in dossier["impact_events"]}
    assert ("reply_interested", "system") in impact_types
    assert ("said_this_helped", "manual") in impact_types
    # Dossier never claims delivery without evidence.
    assert all(
        not i.get("metadata") or "delivered" not in str(i.get("metadata")).lower()
        for i in dossier["impact_events"]
    )

    json_path = export_dossier(bid, "json")
    md_path = export_dossier(bid, "markdown")
    dossiers_dir = (CONFIG.private_dir / "dossiers").resolve()
    assert json_path.resolve().is_relative_to(dossiers_dir)
    assert md_path.resolve().is_relative_to(dossiers_dir)
    assert json_path.exists() and md_path.exists()
    saved = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved["profile"]["name"] == "Dossier Snapshot Bakery"
    assert saved["impact_events"]
    md = md_path.read_text(encoding="utf-8")
    assert "# Business Dossier — Dossier Snapshot Bakery" in md
    assert "## Immutable Audit Snapshot" in md
    assert "## Contacts and Sources" in md
    assert "## Replies" in md
    assert "## Impact Events" in md
    assert "Yes, I'm interested — tell me more." in md
    assert "Message-ID: <interest@dossiersnapshot.test>" in md
    assert "said_this_helped" in md and "source=manual" in md
    # Building/exporting the dossier made no AI or network requests.
    after_export = repo.get_recent_ai_attempts(50)
    failed_after = [a for a in after_export if a["status"] in ("failed", "deferred")]
    assert not failed_after
    assert [a["id"] for a in after_export] == [a["id"] for a in attempts_before]

    # Dashboard dossier + exports + manual tag are protected by auth/CSRF.
    app = create_app()
    app.testing = True
    client = app.test_client()
    page = client.get(f"/business/{bid}")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "Dossier Snapshot Bakery" in html
    assert "said_this_helped" in html
    assert "Export JSON" in html and "Export Markdown" in html
    export_resp = client.get(f"/business/{bid}/export?format=json")
    assert export_resp.status_code == 200
    exported = json.loads(export_resp.get_data(as_text=True))
    assert exported["profile"]["name"] == "Dossier Snapshot Bakery"

    missing_csrf = client.post(
        f"/api/business/{bid}/impact-tag",
        json={"event_type": "manual_tag", "note": "no csrf"},
    )
    assert missing_csrf.status_code == 403
    with client.session_transaction() as sess:
        csrf = sess.get("_csrf_token")
    assert csrf
    tagged = client.post(
        f"/api/business/{bid}/impact-tag",
        json={"event_type": "manual_tag", "note": "Owner confirmed by phone"},
        headers={"X-CSRF-Token": csrf},
    )
    assert tagged.status_code == 200
    assert tagged.get_json()["source"] == "manual"
    assert any(
        i["event_type"] == "manual_tag" and i["source"] == "manual"
        for i in repo.get_impact_events_for_business(bid)
    )
