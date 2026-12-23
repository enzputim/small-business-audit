"""Phase 5 tests: Gmail Drafts mirror, one-click Send/Send All, Sent sync.

All tests use MockEmailProvider or fake IMAP objects — no real network, no real
SMTP/IMAP, no live AI calls.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from src import repositories as repo
from src.config import CONFIG
from src.dashboard_web import create_app
from src.email_provider import (
    AUDIT_DRAFT_HEADER,
    ImapSmtpProvider,
    MockEmailProvider,
    build_mime_message,
)
from src.conversations import sync_inbox
from src.email_provider import IncomingMessage
from src.outreach import (
    cancel_ineligible_mirrors,
    create_reply_draft,
    draft_outreach,
    mirror_draft_now,
    prepare_morning_drafts,
    send_all_ready,
    send_draft_now,
    sync_sent_messages,
)
from tests.helpers import make_ready_business


def _draft_for(
    name: str,
    domain: str,
    *,
    website: str | None = None,
    contact: str | None = None,
):
    seeded = make_ready_business(
        name=name,
        website=website or f"https://{domain}/",
        contact_channel=contact or f"hello@{domain}",
    )
    draft = draft_outreach(
        business_id=seeded["business_id"], fix_id=seeded["fix_id"]
    )
    return seeded, draft


def _csrf(client) -> str:
    with client.session_transaction() as sess:
        token = sess.get("_csrf_token")
    if not token:
        client.get("/")
        with client.session_transaction() as sess:
            token = sess["_csrf_token"]
    return token


def _share_provider(monkeypatch, provider: MockEmailProvider) -> None:
    monkeypatch.setattr(
        "src.outreach.get_email_provider", lambda: provider
    )


# --------------------------------------------------------------------------- #
# Shared MIME builder / IMAP provider capabilities
# --------------------------------------------------------------------------- #
def test_shared_mime_builder_uses_stable_message_id_and_audit_header(tmp_path):
    attachment = tmp_path / "report.pdf"
    attachment.write_bytes(b"%PDF-1.4 test")
    msg1, mid1 = build_mime_message(
        sender_addr="sender@test.invalid",
        sender_name="Test Sender",
        recipient="owner@example.test",
        subject="Hello",
        body="Plain body",
        message_id="<stable-123@test.invalid>",
        in_reply_to="<orig@test.invalid>",
        references="<orig@test.invalid>",
        attachments=[str(attachment)],
        audit_draft_id="out_abc",
    )
    msg2, mid2 = build_mime_message(
        sender_addr="sender@test.invalid",
        recipient="owner@example.test",
        subject="Hello",
        body="Plain body",
        message_id=mid1,
    )
    assert mid1 == mid2 == "<stable-123@test.invalid>"
    assert msg1["Message-ID"] == mid1
    assert msg1["In-Reply-To"] == "<orig@test.invalid>"
    assert msg1["References"] == "<orig@test.invalid>"
    assert msg1[AUDIT_DRAFT_HEADER] == "out_abc"
    assert msg2["Message-ID"] == mid1
    attachments = list(msg1.iter_attachments())
    assert len(attachments) == 1 and attachments[0].get_filename() == "report.pdf"
    with pytest.raises(ValueError):
        build_mime_message(
            sender_addr="sender@test.invalid", recipient="not-an-email",
            subject="s", body="b",
        )


def test_imap_provider_detects_special_folders_appends_draft_and_syncs_sent(monkeypatch):
    monkeypatch.setenv("AUDIT_EMAIL_PASSWORD", "app-password")
    CONFIG.email_address = "sender@test.invalid"
    CONFIG.email_name = "Test Sender"
    CONFIG.email_imap_host = "imap.test.invalid"
    provider = ImapSmtpProvider()

    sent_raw = (
        b"From: sender@test.invalid\r\n"
        b"To: owner@example.test\r\n"
        b"Subject: Edited sent subject\r\n"
        b"Message-ID: <sent-1@test.invalid>\r\n"
        b"X-Small-Business-Audit-Draft: out_abc\r\n"
        b"Date: Mon, 01 Jan 2026 10:00:00 +0000\r\n\r\n"
        b"Actual sent body from Gmail\r\n"
    )

    class FakeIMAP:
        def __init__(self):
            self.appended = []
            self.selected = []
            self.searched = []

        def list(self):
            return "OK", [
                b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Drafts"',
                b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
                b'(\\HasNoChildren) "/" "INBOX"',
            ]

        def select(self, folder, readonly=False):
            self.selected.append((folder, readonly))
            return "OK", [b"1"]

        def search(self, charset, criteria, *args):
            self.searched.append((charset, criteria, args))
            if criteria == "HEADER":
                return "OK", [b""]
            return "OK", [b"1"]

        def append(self, folder, flags, date_time, message):
            self.appended.append((folder, flags, message))
            return "OK", [b"[APPENDUID 1 42]"]

        def fetch(self, num, spec):
            return "OK", [(b"1 (RFC822)", sent_raw)]

        def logout(self):
            return "BYE", []

    fake = FakeIMAP()
    monkeypatch.setattr(provider, "_imap", lambda: fake)
    mirrored = provider.mirror_draft(
        recipient="owner@example.test",
        subject="Hello",
        body="Plain body",
        message_id="<stable-abc@test.invalid>",
        audit_draft_id="out_abc",
    )
    assert mirrored["status"] == "mirrored"
    assert mirrored["folder"] == "[Gmail]/Drafts"
    assert mirrored["uid"] == "42"
    assert mirrored["message_id"] == "<stable-abc@test.invalid>"
    assert len(fake.appended) == 1
    folder, flags, raw = fake.appended[0]
    assert folder == "[Gmail]/Drafts"
    assert "\\Draft" in flags
    assert b"Message-ID: <stable-abc@test.invalid>" in raw
    assert b"X-Small-Business-Audit-Draft: out_abc" in raw

    sent = provider.sync_sent()
    assert len(sent) == 1
    assert sent[0].provider_message_id == "<sent-1@test.invalid>"
    assert sent[0].subject == "Edited sent subject"
    assert "Actual sent body from Gmail" in sent[0].body
    assert sent[0].audit_draft_id == "out_abc"
    assert ("[Gmail]/Sent Mail", True) in fake.selected


# --------------------------------------------------------------------------- #
# Mirroring: append, dedupe, caps, replies excluded, next-day backlog
# --------------------------------------------------------------------------- #
def test_mirror_caps_cold_at_three_and_remaining_waits_next_day():
    drafts = []
    for i in range(4):
        _seeded, draft = _draft_for(f"Mirror Bakery {i}", f"mirrorbakery{i}.test")
        drafts.append(draft)
    provider = MockEmailProvider()
    result = prepare_morning_drafts(provider=provider, cold_cap=3, reply_cap=5)
    assert result["status"] == "completed"
    assert result["cold_mirrored"] == 3
    assert result["skipped_cold_cap"] == 1
    assert len(provider.mirrored_drafts) == 3
    statuses = [repo.get_outreach_draft_by_id(d.id)["mirror_status"] for d in drafts]
    assert statuses == ["mirrored", "mirrored", "mirrored", "not_mirrored"]
    # Re-running the same day never exceeds cap or duplicates mirrors.
    again = prepare_morning_drafts(provider=provider, cold_cap=3, reply_cap=5)
    assert again["cold_mirrored"] == 0
    assert again["skipped_cold_cap"] == 1
    assert len(provider.mirrored_drafts) == 3
    dedupe = mirror_draft_now(drafts[0].id, provider=provider)
    assert dedupe["status"] == "already_mirrored"
    assert len(provider.mirrored_drafts) == 3

    # Simulate the next day: yesterday's mirrors no longer count against today.
    for draft in drafts[:3]:
        repo.update_outreach_mirror(
            draft.id, mirrored_at="2026-01-01T00:00:00+00:00"
        )
    next_day = prepare_morning_drafts(provider=provider, cold_cap=3, reply_cap=5)
    assert next_day["cold_mirrored"] == 1
    assert next_day["skipped_cold_cap"] == 0
    assert repo.get_outreach_draft_by_id(drafts[3].id)["mirror_status"] == "mirrored"
    assert len(provider.mirrored_drafts) == 4


def test_reply_drafts_mirror_first_and_have_separate_safety_cap():
    initials = []
    for i in range(4):
        _seeded, draft = _draft_for(f"Cap Bakery {i}", f"capbakery{i}.test")
        initials.append(draft)
    replies = []
    for i in range(2):
        seeded = make_ready_business(
            name=f"Reply Bakery {i}",
            website=f"https://replybakery{i}.test/",
            contact_channel=f"hello@replybakery{i}.test",
        )
        inbound_id = repo.add_inbound_message(
            provider_message_id=f"<reply-{i}@replybakery{i}.test>",
            business_id=seeded["business_id"],
            sender=f"hello@replybakery{i}.test",
            recipient="sender@test.invalid",
            subject="Re: website review",
            body="Could you send the PDF?",
            received_at="2026-01-02T10:00:00+00:00",
        )
        reply_id = create_reply_draft(
            business_id=seeded["business_id"],
            inbound_id=inbound_id,
            recipient=f"hello@replybakery{i}.test",
            subject="Re: website review",
            body="Here is the review.",
        )
        replies.append(reply_id)
    provider = MockEmailProvider()
    result = prepare_morning_drafts(provider=provider, cold_cap=3, reply_cap=1)
    assert result["reply_mirrored"] == 1
    assert result["cold_mirrored"] == 3
    assert result["skipped_cold_cap"] == 1
    assert any(r.get("status") == "skipped_cap" and r.get("kind") == "reply"
               for r in result["results"])
    mirrored_kinds = sorted(
        repo.get_outreach_draft_by_id(r)["kind"] for r in replies
        if repo.get_outreach_draft_by_id(r)["mirror_status"] == "mirrored"
    )
    assert mirrored_kinds == ["reply"]
    # Reply did not consume the cold allowance: 3 cold drafts mirrored.
    cold_mirrored = sum(
        1 for d in initials
        if repo.get_outreach_draft_by_id(d.id)["mirror_status"] == "mirrored"
    )
    assert cold_mirrored == 3
    assert len(provider.mirrored_drafts) == 4


# --------------------------------------------------------------------------- #
# One-click dashboard Send, CSRF, idempotency, DNC/reply blocks, cleanup
# --------------------------------------------------------------------------- #
def test_dashboard_one_click_send_removes_mirror_is_idempotent_and_csrf_protected(monkeypatch):
    _seeded, draft = _draft_for("Send Bakery", "sendbakery.test")
    provider = MockEmailProvider()
    _share_provider(monkeypatch, provider)
    mirrored = prepare_morning_drafts(provider=provider, cold_cap=3)
    assert mirrored["cold_mirrored"] == 1
    assert len(provider.mirrored_drafts) == 1
    row = repo.get_outreach_draft_by_id(draft.id)
    assert row["mirror_status"] == "mirrored"
    stable_message_id = row["message_id"]
    assert stable_message_id

    app = create_app()
    app.testing = True
    client = app.test_client()
    assert client.get("/").status_code == 200
    csrf = _csrf(client)
    # CSRF is enforced; no approval/send/mirror change occurs.
    missing = client.post(f"/api/outreach/{draft.id}/send-now")
    assert missing.status_code == 403
    assert repo.get_outreach_draft_by_id(draft.id)["status"] == "ready_to_send"
    assert not repo.get_outbound_messages_for_draft(draft.id)
    assert len(provider.mirrored_drafts) == 1

    sent = client.post(
        f"/api/outreach/{draft.id}/send-now",
        headers={"X-CSRF-Token": csrf},
    )
    assert sent.status_code == 200
    body = sent.get_json()
    assert body["status"] == "accepted" and body["accepted"] is True
    assert body["delivery_confirmed"] is False
    assert body["mirror_removed"] is True
    assert body["mirror_cleanup_needed"] is False
    assert repo.get_outreach_draft_by_id(draft.id)["status"] == "sent"
    assert repo.get_outreach_draft_by_id(draft.id)["mirror_status"] == "deleted"
    outbound = repo.get_outbound_messages_for_draft(draft.id)
    assert len(outbound) == 1 and outbound[0]["status"] == "accepted"
    assert outbound[0]["delivered_at"] is None
    assert outbound[0]["source"] == "smtp"
    assert len(provider.sent_messages) == 1
    sent_msg = provider.sent_messages[0]
    assert sent_msg["message_id"] == stable_message_id
    assert provider.mirrored_drafts == []

    again = client.post(
        f"/api/outreach/{draft.id}/send-now",
        headers={"X-CSRF-Token": csrf},
    )
    assert again.status_code == 200
    assert again.get_json()["status"] == "already_sent"
    assert len(provider.sent_messages) == 1
    assert len(repo.get_outbound_messages_for_draft(draft.id)) == 1


def test_dashboard_one_click_send_blocks_dnc_and_reply(monkeypatch):
    provider = MockEmailProvider()
    _share_provider(monkeypatch, provider)
    _s1, dnc_draft = _draft_for("DNC Send Bakery", "dncsendbakery.test")
    repo.add_do_not_contact(
        business_id=dnc_draft.business_id, channel="email", reason="asked"
    )
    _s2, replied_draft = _draft_for("Replied Bakery", "repliedbakery.test")
    repo.add_inbound_message(
        provider_message_id="<replied@repliedbakery.test>",
        business_id=replied_draft.business_id,
        sender="hello@repliedbakery.test",
        recipient="sender@test.invalid",
        subject="Re: quick note",
        body="Please stop emailing me",
        received_at="2026-01-02T10:00:00+00:00",
    )
    app = create_app()
    app.testing = True
    client = app.test_client()
    csrf = _csrf(client)
    dnc_res = client.post(
        f"/api/outreach/{dnc_draft.id}/send-now",
        headers={"X-CSRF-Token": csrf},
    )
    assert dnc_res.status_code == 400
    assert "do-not-contact" in dnc_res.get_json()["error"].lower()
    assert repo.get_outreach_draft_by_id(dnc_draft.id)["status"] == "rejected"
    assert not repo.get_outbound_messages_for_draft(dnc_draft.id)

    reply_res = client.post(
        f"/api/outreach/{replied_draft.id}/send-now",
        headers={"X-CSRF-Token": csrf},
    )
    assert reply_res.status_code == 400
    assert "replied" in reply_res.get_json()["error"].lower()
    assert repo.get_outreach_draft_by_id(replied_draft.id)["status"] == "ready_to_send"
    assert not repo.get_outbound_messages_for_draft(replied_draft.id)
    assert provider.sent_messages == []


def test_mirror_delete_failure_keeps_cleanup_marker_then_sync_cleans_up(monkeypatch):
    _seeded, draft = _draft_for("Cleanup Bakery", "cleanupbakery.test")
    provider = MockEmailProvider()
    _share_provider(monkeypatch, provider)
    assert prepare_morning_drafts(provider=provider)["cold_mirrored"] == 1
    provider.set_mirror_delete_failure("IMAP delete failed")
    sent = send_draft_now(draft.id, provider=provider)
    assert sent["status"] == "accepted"
    assert sent["mirror_removed"] is False
    assert sent["mirror_cleanup_needed"] is True
    row = repo.get_outreach_draft_by_id(draft.id)
    assert row["mirror_status"] == "delete_failed"
    assert row["mirror_cleanup_needed"] == 1
    assert row["status"] == "sent"
    assert len(provider.mirrored_drafts) == 1

    provider.set_mirror_delete_failure(None)
    synced = sync_sent_messages(provider=provider)
    assert synced["cleanup_removed"] == 1
    assert synced["cleanup_failed"] == 0
    row = repo.get_outreach_draft_by_id(draft.id)
    assert row["mirror_status"] == "deleted"
    assert row["mirror_cleanup_needed"] == 0
    assert provider.mirrored_drafts == []
    # Still exactly one accepted outbound row (no double send).
    assert len(repo.get_outbound_messages_for_draft(draft.id)) == 1


# --------------------------------------------------------------------------- #
# Gmail-edited content, Sent sync, duplicate prevention
# --------------------------------------------------------------------------- #
def test_gmail_edited_draft_content_is_sent_and_persisted(monkeypatch):
    _seeded, draft = _draft_for("Edited Bakery", "editedbakery.test")
    provider = MockEmailProvider()
    _share_provider(monkeypatch, provider)
    prepare_morning_drafts(provider=provider)
    edited = provider.simulate_gmail_draft_edit(
        draft_id=draft.id,
        subject="Edited in Gmail subject",
        body="Edited body written by the owner in Gmail.",
    )
    assert edited is not None
    sent = send_draft_now(draft.id, provider=provider)
    assert sent["status"] == "accepted"
    assert "Gmail-edited" in (sent.get("note") or "")
    assert len(provider.sent_messages) == 1
    msg = provider.sent_messages[0]
    assert msg["subject"] == "Edited in Gmail subject"
    assert msg["body"] == "Edited body written by the owner in Gmail."
    row = repo.get_outreach_draft_by_id(draft.id)
    assert row["subject"] == "Edited in Gmail subject"
    assert row["body"] == "Edited body written by the owner in Gmail."
    outbound = repo.get_outbound_messages_for_draft(draft.id)[0]
    assert outbound["subject"] == "Edited in Gmail subject"
    assert outbound["body"] == "Edited body written by the owner in Gmail."


def test_gmail_sent_sync_records_actual_content_idempotently_and_blocks_duplicate_send(monkeypatch):
    _seeded, draft = _draft_for("Gmail Sent Bakery", "gmailsentbakery.test")
    provider = MockEmailProvider()
    _share_provider(monkeypatch, provider)
    prepare_morning_drafts(provider=provider)
    row = repo.get_outreach_draft_by_id(draft.id)
    assert row["mirror_status"] == "mirrored"
    # Human edits and sends the mirrored draft directly from Gmail.
    provider.simulate_gmail_sent(
        recipient=row["recipient"],
        subject="Actual Gmail sent subject",
        body="Actual Gmail sent body with edits.",
        draft_id=draft.id,
        message_id=row["message_id"],
        sent_at="2026-01-03T09:30:00+00:00",
    )
    app = create_app()
    app.testing = True
    client = app.test_client()
    assert client.get("/").status_code == 200
    csrf = _csrf(client)
    sync_res = client.post(
        "/api/sync-gmail", headers={"X-CSRF-Token": csrf}
    )
    assert sync_res.status_code == 200
    data = sync_res.get_json()
    assert data["sent"]["status"] == "completed"
    assert data["sent"]["synced"] == 1
    assert data["sent"]["delivery_confirmed"] is False

    updated = repo.get_outreach_draft_by_id(draft.id)
    assert updated["status"] == "sent"
    assert updated["delivery_confirmed"] == 0
    assert updated["send_status"] == "accepted"
    assert updated["mirror_status"] == "sent_from_gmail"
    outbound = repo.get_outbound_messages_for_draft(draft.id)
    assert len(outbound) == 1
    o = outbound[0]
    assert o["status"] == "accepted"
    assert o["delivered_at"] is None
    assert o["source"] == "gmail_sent_sync"
    assert o["subject"] == "Actual Gmail sent subject"
    assert o["body"] == "Actual Gmail sent body with edits."
    assert o["accepted_at"] == "2026-01-03T09:30:00+00:00"

    # Repeated sync is idempotent: no duplicate outbound row.
    sync_again = sync_sent_messages(provider=provider)
    assert sync_again["synced"] == 0
    assert sync_again["duplicates"] >= 1
    assert len(repo.get_outbound_messages_for_draft(draft.id)) == 1

    # Dashboard Send cannot duplicate the Gmail-sent message.
    dup = client.post(
        f"/api/outreach/{draft.id}/send-now",
        headers={"X-CSRF-Token": csrf},
    )
    assert dup.status_code == 200
    assert dup.get_json()["status"] == "already_sent"
    assert provider.sent_messages == []
    assert len(repo.get_outbound_messages_for_draft(draft.id)) == 1


def test_deleted_mirror_is_marked_missing_and_not_recreated_or_auto_resent(monkeypatch):
    _seeded, draft = _draft_for("Deleted Mirror Bakery", "deletedmirrorbakery.test")
    provider = MockEmailProvider()
    _share_provider(monkeypatch, provider)
    prepare_morning_drafts(provider=provider)
    assert provider.simulate_gmail_draft_delete(draft_id=draft.id) is True
    synced = sync_sent_messages(provider=provider)
    assert synced["missing"] == 1
    row = repo.get_outreach_draft_by_id(draft.id)
    assert row["status"] == "ready_to_send"
    assert row["mirror_status"] == "missing"
    assert "manual decision" in (row["mirror_error"] or "").lower()
    # Morning preparation does not endlessly recreate the deleted mirror.
    prep = prepare_morning_drafts(provider=provider)
    assert prep["cold_mirrored"] == 0
    assert provider.mirrored_drafts == []
    assert repo.get_outreach_draft_by_id(draft.id)["mirror_status"] == "missing"
    # Explicit one-click send still works with stored content and says so.
    sent = send_draft_now(draft.id, provider=provider)
    assert sent["status"] == "accepted"
    assert "missing" in (sent.get("note") or "").lower()
    assert len(provider.sent_messages) == 1
    assert provider.mirrored_drafts == []


def test_mirror_failure_keeps_ready_draft_with_sanitized_visible_error(monkeypatch):
    _seeded, draft = _draft_for("Mirror Fail Bakery", "mirrorfailbakery.test")
    provider = MockEmailProvider()
    _share_provider(monkeypatch, provider)
    provider.set_mirror_failure(
        f"IMAP APPEND failed password={CONFIG.opencode_password} "
        f"token={CONFIG.openrouter_api_key}"
    )
    result = prepare_morning_drafts(provider=provider)
    assert result["cold_mirrored"] == 0
    assert result["failed"] == 1
    row = repo.get_outreach_draft_by_id(draft.id)
    assert row["status"] == "ready_to_send"
    assert row["mirror_status"] == "mirror_failed"
    assert "IMAP APPEND failed" in row["mirror_error"]
    assert CONFIG.opencode_password not in row["mirror_error"]
    assert CONFIG.openrouter_api_key not in row["mirror_error"]
    assert "[redacted]" in row["mirror_error"]
    app = create_app()
    app.testing = True
    client = app.test_client()
    html = client.get("/").get_data(as_text=True)
    assert "Mirror Fail Bakery" in html
    assert "mirror_failed" in html
    assert "IMAP APPEND failed" in html
    assert CONFIG.opencode_password not in html
    assert CONFIG.openrouter_api_key not in html


# --------------------------------------------------------------------------- #
# Send All: syncs Sent first, respects caps, stops cleanly
# --------------------------------------------------------------------------- #
def test_send_all_syncs_sent_first_respects_cold_cap_and_skips_replies(monkeypatch):
    provider = MockEmailProvider()
    _share_provider(monkeypatch, provider)
    drafts = []
    for i in range(4):
        _seeded, draft = _draft_for(f"SendAll Bakery {i}", f"sendallbakery{i}.test")
        drafts.append(draft)
    # A reply draft created later should still be sendable after cold cap is hit.
    seeded = make_ready_business(
        name="SendAll Reply Bakery",
        website="https://sendallreply.test/",
        contact_channel="hello@sendallreply.test",
    )
    inbound_id = repo.add_inbound_message(
        provider_message_id="<sendall-reply@sendallreply.test>",
        business_id=seeded["business_id"],
        sender="hello@sendallreply.test",
        recipient="sender@test.invalid",
        subject="Re: website review",
        body="Please send the audit PDF",
        received_at="2026-01-02T10:00:00+00:00",
    )
    reply_id = create_reply_draft(
        business_id=seeded["business_id"],
        inbound_id=inbound_id,
        recipient="hello@sendallreply.test",
        subject="Re: website review",
        body="Attached is the review.",
    )
    result = send_all_ready(provider=provider)
    assert result["status"] == "accepted"
    assert result["accepted_count"] == 4  # 3 cold + 1 reply
    assert result["cold_cap"] == 3
    assert result["cold_sent_today"] == 3
    assert result["cold_remaining_today"] == 0
    assert result["reply_sent_today"] == 1
    assert result["stopped_reason"] == "cold_cap"
    assert result["delivery_confirmed"] is False
    sent_ids = [m["audit_draft_id"] for m in provider.sent_messages]
    assert reply_id in sent_ids
    assert sum(1 for d in drafts if d.id in sent_ids) == 3
    # Fourth cold draft remains ready for tomorrow.
    unsent = [d for d in drafts if d.id not in sent_ids]
    assert len(unsent) == 1
    assert repo.get_outreach_draft_by_id(unsent[0].id)["status"] == "ready_to_send"
    # Second Send All does not send past the cold cap.
    second = send_all_ready(provider=provider)
    assert second["accepted_count"] == 0
    assert second["status"] == "cap_reached"
    assert second["cold_sent_today"] == 3
    assert len(provider.sent_messages) == 4


def test_reply_or_dnc_cancels_unsent_cold_mirror_and_blocks_manual_gmail_send(monkeypatch):
    seeded, draft = _draft_for("Cancel Bakery", "cancelbakery.test")
    provider = MockEmailProvider()
    _share_provider(monkeypatch, provider)
    prepare_morning_drafts(provider=provider)
    assert len(provider.mirrored_drafts) == 1
    provider._inbox.append(IncomingMessage(
        provider_message_id="<cancel-reply@cancelbakery.test>",
        provider_thread_id=None,
        sender="hello@cancelbakery.test",
        recipient="sender@test.invalid",
        subject="Re: quick website note",
        body="Not interested, please stop emailing.",
        received_at="2026-01-04T10:00:00+00:00",
        raw_headers="",
    ))
    from src.conversations import Classification

    class RefusalClassifier:
        def classify(self, message, business_id=None):
            return Classification(
                category="no_further_contact", confidence="high",
                reasoning="Explicit refusal", excerpt="please stop emailing",
            )

    result = sync_inbox(
        provider=provider, classifier_factory=lambda: RefusalClassifier()
    )
    assert result["synced"] == 1
    assert result["cancelled_mirrors"] == 1
    row = repo.get_outreach_draft_by_id(draft.id)
    assert row["status"] == "superseded"
    assert row["mirror_status"] == "deleted"
    assert provider.mirrored_drafts == []
    assert repo.is_do_not_contact(seeded["business_id"], "email")

    # DNC also cancels another unsent mirrored cold draft.
    _seeded2, draft2 = _draft_for("Cancel DNC Bakery", "canceldncbakery.test")
    prepare_morning_drafts(provider=provider)
    assert len(provider.mirrored_drafts) == 1
    repo.add_do_not_contact(
        business_id=draft2.business_id, channel="email", reason="asked"
    )
    cancelled = cancel_ineligible_mirrors(provider=provider)
    assert cancelled["cancelled"] == 1
    assert repo.get_outreach_draft_by_id(draft2.id)["status"] == "superseded"
    assert provider.mirrored_drafts == []


def test_sent_sync_reports_provider_error_honestly(monkeypatch):
    class BrokenProvider(MockEmailProvider):
        def sync_sent(self, since=None):
            raise RuntimeError("IMAP Sent sync failed: connection refused")

    provider = BrokenProvider()
    _share_provider(monkeypatch, provider)
    result = sync_sent_messages(provider=provider)
    assert result["status"] == "error"
    assert "connection refused" in result["error"]
    assert result["synced"] == 0
    assert result["delivery_confirmed"] is False
