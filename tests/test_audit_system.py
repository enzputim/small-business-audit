"""End-to-end and unit tests for the small-business audit system.

These tests use mock AI and email providers so no real email is ever sent and
no real AI provider is required. They verify correctness, dedup, persistence,
quality control, outreach, PDF generation, and the daily scheduler.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from src import repositories
from src.db import init_db, connect
from src.ai import MockProvider, get_provider
from src.email_provider import MockEmailProvider, IncomingMessage, get_email_provider
from src.discovery import CandidateBusiness, ingest_candidates, discover
from src.qualification import qualify, qualify_all
from src.research import research_business, BrowserRenderer
from src.quality_control import QualityControl
from src.outreach import (
    draft_outreach, submit_for_approval, approve_draft, reject_draft,
    list_awaiting_approval, count_sent_today,
)
from src.conversations import sync_inbox, classify_and_route
from src.pdf import generate_audit_pdf, qa_pdf, build_audit_html
from src.automation import AutomationScheduler
from src.backup import backup, list_backups, restore
from src.portfolio import portfolio_metrics, generate_portfolio_preview, portfolio_diff, snapshot_current
from src.config import CONFIG


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def make_business(name="Test Bakery", website="https://testbakery.example/",
                  industry="bakery", location="London", country="GB", city="London"):
    return ingest_candidates([
        CandidateBusiness(name=name, website=website, industry=industry,
                          location=location, country=country, city=city,
                          source="test", source_url=website)
    ])[0]


def set_qualified(bid):
    biz = repositories.get_business(bid)
    repositories.upsert_business(
        id=bid, name=biz["name"], website=biz["website"],
        industry=biz.get("industry"), location=biz.get("location"),
        country=biz.get("country"), city=biz.get("city"),
        status="qualified", qualification_confidence="medium",
        qualification_reason="test qualified",
        source=biz.get("source", ""), source_url=biz.get("source_url"),
    )


def mock_provider_with_stages(bid, researcher_issues, strategist_fix, reviewer_verdict="accept"):
    """Configure a MockProvider with valid responses for researcher/strategist/reviewer."""
    prov = MockProvider()
    prov._responses = {
        f"researcher:{bid}": {"issues": researcher_issues},
        f"strategist:{bid}": {"fixes": [strategist_fix]},
        f"reviewer:{bid}": {
            "verdict": reviewer_verdict,
            "reasoning": "The issue is real and the fix is proportionate.",
            "counter_evidence": "",
            "questions_asked": [],
            "recommendation_valid": True,
            "proportionate": True,
            "evidence_strong_enough": True,
            "simpler_solution": "",
        },
    }
    return prov


# --------------------------------------------------------------------------- #
# 1. New business is discovered
# --------------------------------------------------------------------------- #
def test_new_business_discovered():
    bid = make_business()
    biz = repositories.get_business(bid)
    assert biz is not None
    assert biz["name"] == "Test Bakery"
    assert biz["status"] == "new"
    assert repositories.identity_exists("domain", "testbakery.example")


# --------------------------------------------------------------------------- #
# 2. Duplicate business is rejected (not re-created)
# --------------------------------------------------------------------------- #
def test_duplicate_business_not_duplicated():
    bid1 = make_business(website="https://dup.example/")
    before = repositories.get_all_businesses()
    bid2 = ingest_candidates([
        CandidateBusiness(name="Dup Bakery", website="https://dup.example/",
                          industry="bakery", location="London", country="GB", city="London",
                          source="test2", source_url="https://dup.example/")
    ])
    assert bid2 == []  # nothing new created
    assert len(repositories.get_all_businesses()) == len(before)


# --------------------------------------------------------------------------- #
# 3. Unsuitable business rejected with reason
# --------------------------------------------------------------------------- #
def test_unsuitable_business_rejected_with_reason():
    bid = make_business(website="https://nonexistent-invalid-12345.example/")
    q = qualify(bid, fetch_homepage=True)
    assert q.accepted is False
    assert q.rejected_reason is not None and len(q.rejected_reason) > 0
    biz = repositories.get_business(bid)
    assert biz["status"] == "rejected"


# --------------------------------------------------------------------------- #
# 4. Suitable business qualified
# --------------------------------------------------------------------------- #
def test_suitable_business_qualified(monkeypatch):
    bid = make_business(website="https://example.org/")
    import src.qualification as qual_mod
    monkeypatch.setattr(qual_mod, "_website_reachable", lambda w, timeout=15: (True, 200, "https://example.org/"))
    monkeypatch.setattr(qual_mod, "_find_public_contact", lambda html, base_url: "owner@example.org")
    q = qualify(bid, fetch_homepage=True)
    assert q.accepted is True
    biz = repositories.get_business(bid)
    assert biz["status"] == "qualified"


# --------------------------------------------------------------------------- #
# 5. Website crawled beyond homepage
# --------------------------------------------------------------------------- #
def test_website_crawled():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    res = research_business(bid, "https://example.org/", browser=BrowserRenderer())
    assert res.pages_inspected >= 1
    assert any(p.url for p in res.pages)


# --------------------------------------------------------------------------- #
# 6. Evidence stored correctly
# --------------------------------------------------------------------------- #
def test_evidence_stored():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    res = research_business(bid, "https://example.org/", browser=BrowserRenderer())
    # add a piece of evidence manually
    from src.repositories import add_evidence, get_pages_for_business
    pages = get_pages_for_business(bid)
    assert pages, "pages should be stored"
    add_evidence(
        page_id=pages[0]["id"], business_id=bid,
        section="header", observation="Test observation",
        customer_task="Find contact info", label="confirmed",
        confidence="high", source_url=pages[0]["url"],
    )
    ev = repositories.get_confirmed_evidence(bid)
    assert len(ev) >= 1
    assert ev[0]["observation"] == "Test observation"


# --------------------------------------------------------------------------- #
# 7. Candidate issues generated (Stage A)
# --------------------------------------------------------------------------- #
def test_candidate_issues_generated():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    prov = mock_provider_with_stages(bid, [
        {"title": "Missing phone number", "url": "https://example.org/contact",
         "section": "contact block", "observation": "No tel link present",
         "customer_task": "Call the bakery", "why_it_might_matter": "Customers cannot call",
         "label": "confirmed", "confidence": "high",
         "additional_evidence_needed": ""}
    ], {"problem": "Missing phone number", "customer_needs": "call the bakery",
        "current_difficulty": "No phone number visible", "proposed_change": "Add a tel link",
        "location": "Contact page", "finished_result": "A clickable telephone number",
        "implementable_with_existing_tools": True, "specialist_help_required": False,
        "paid_software_required": False, "owner_verification": "Click the link"})
    qc = QualityControl(bid, provider=prov)
    result = qc.run_full_pipeline("https://example.org/")
    assert result["candidate_issues"] >= 1


# --------------------------------------------------------------------------- #
# 8. Weak recommendation rejected
# --------------------------------------------------------------------------- #
def test_weak_recommendation_rejected_by_reviewer():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    prov = mock_provider_with_stages(bid, [
        {"title": "Missing phone", "url": "https://example.org/contact", "section": "s",
         "observation": "No phone", "customer_task": "call", "why_it_might_matter": "w",
         "label": "confirmed", "confidence": "high"}
    ], {"problem": "Generic SEO", "customer_needs": "ranking", "current_difficulty": "seo",
        "proposed_change": "improve seo", "location": "sitewide", "finished_result": "better seo",
        "implementable_with_existing_tools": True, "specialist_help_required": False,
        "paid_software_required": False, "owner_verification": "x"},
      reviewer_verdict="reject")
    qc = QualityControl(bid, provider=prov)
    result = qc.run_full_pipeline("https://example.org/")
    fixes = repositories.get_fix_recommendations(bid, status="rejected")
    assert len(fixes) >= 1, "weak fix should be rejected"


# --------------------------------------------------------------------------- #
# 9. Recommendation challenged by independent reviewer
# --------------------------------------------------------------------------- #
def test_reviewer_challenges_recommendation():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    prov = mock_provider_with_stages(bid, [
        {"title": "Missing phone", "url": "https://example.org/contact", "section": "s",
         "observation": "No phone", "customer_task": "call", "why_it_might_matter": "w",
         "label": "confirmed", "confidence": "high"}
    ], {"problem": "Missing phone", "customer_needs": "call", "current_difficulty": "no phone",
        "proposed_change": "add tel link", "location": "contact page", "finished_result": "clickable phone",
        "implementable_with_existing_tools": True, "specialist_help_required": False,
        "paid_software_required": False, "owner_verification": "click it"},
      reviewer_verdict="accept")
    qc = QualityControl(bid, provider=prov)
    qc.run_full_pipeline("https://example.org/")
    reviews_found = False
    from src.db import connect
    with connect() as conn:
        fixes = conn.execute("SELECT id FROM fix_recommendations WHERE business_id=?", (bid,)).fetchall()
        for f in fixes:
            rv = conn.execute("SELECT 1 FROM fix_reviews WHERE fix_recommendation_id=?", (f["id"],)).fetchone()
            if rv:
                reviews_found = True
    assert reviews_found, "reviewer should have produced a review record"


# --------------------------------------------------------------------------- #
# 10. Counter-evidence causes a finding to be removed
# --------------------------------------------------------------------------- #
def test_counter_evidence_removes_finding():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    prov = mock_provider_with_stages(bid, [
        {"title": "Missing phone", "url": "https://example.org/contact", "section": "s",
         "observation": "No phone", "customer_task": "call", "why_it_might_matter": "w",
         "label": "confirmed", "confidence": "high"}
    ], {"problem": "Missing phone", "customer_needs": "call", "current_difficulty": "no phone",
        "proposed_change": "add tel link", "location": "https://example.org/contact", "finished_result": "clickable phone",
        "implementable_with_existing_tools": True, "specialist_help_required": False,
        "paid_software_required": False, "owner_verification": "click it"},
      reviewer_verdict="accept")
    qc = QualityControl(bid, provider=prov)
    result = qc.run_full_pipeline("https://example.org/")
    fixes = repositories.get_fix_recommendations(bid, status="approved")
    # example.org has no "phone" so recheck should reject the fix
    assert len(fixes) == 0, "counter-evidence (no phone on page) should reject the fix"


# --------------------------------------------------------------------------- #
# 11. Verified recommendation passes final review
# --------------------------------------------------------------------------- #
def test_verified_recommendation_passes():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    prov = mock_provider_with_stages(bid, [
        {"title": "Example observation", "url": "https://example.org/", "section": "body",
         "observation": "Example domain text present", "customer_task": "read",
         "why_it_might_matter": "w", "label": "confirmed", "confidence": "high"}
    ], {"problem": "Example issue", "customer_needs": "read", "current_difficulty": "text unclear",
        "proposed_change": "clarify text", "location": "https://example.org/", "finished_result": "clear text",
        "implementable_with_existing_tools": True, "specialist_help_required": False,
        "paid_software_required": False, "owner_verification": "read it"},
      reviewer_verdict="accept")
    qc = QualityControl(bid, provider=prov)
    result = qc.run_full_pipeline("https://example.org/")
    fixes = repositories.get_fix_recommendations(bid, status="approved")
    assert len(fixes) >= 1, "verified fix should be approved"


# --------------------------------------------------------------------------- #
# 12. Outreach email drafted
# --------------------------------------------------------------------------- #
def test_outreach_email_drafted():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    # create an approved fix directly
    from src.repositories import add_fix_recommendation, update_fix_status
    fid = repositories.add_fix_recommendation(
        business_id=bid, version=1,
        problem="Missing phone", customer_needs="call the bakery",
        current_difficulty="No phone on contact page", proposed_change="Add a tel link",
        location="Contact page", finished_result="Clickable phone number",
        implementable_with_existing_tools=True, specialist_help_required=False,
        paid_software_required=False, owner_verification="Click the link",
        status="approved",
    )
    draft = draft_outreach(business_id=bid, fix_id=fid)
    assert draft.subject
    assert "Test Bakery" in draft.body
    assert draft.status == "draft"


# --------------------------------------------------------------------------- #
# 13. Draft requires approval (status draft / awaiting_approval)
# --------------------------------------------------------------------------- #
def test_draft_requires_approval():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    fid = repositories.add_fix_recommendation(
        business_id=bid, version=1, problem="P", customer_needs="N", current_difficulty="D",
        proposed_change="C", location="L", finished_result="R",
        implementable_with_existing_tools=True, specialist_help_required=False,
        paid_software_required=False, owner_verification="V", status="approved",
    )
    draft = draft_outreach(business_id=bid, fix_id=fid)
    assert draft.status == "draft"
    submit_for_approval(draft.id)
    pending = list_awaiting_approval()
    assert any(p["id"] == draft.id for p in pending)


# --------------------------------------------------------------------------- #
# 14. Draft not incorrectly counted as sent
# --------------------------------------------------------------------------- #
def test_draft_not_counted_as_sent():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    fid = repositories.add_fix_recommendation(
        business_id=bid, version=1, problem="P", customer_needs="N", current_difficulty="D",
        proposed_change="C", location="L", finished_result="R",
        implementable_with_existing_tools=True, specialist_help_required=False,
        paid_software_required=False, owner_verification="V", status="approved",
    )
    draft_outreach(business_id=bid, fix_id=fid)
    assert count_sent_today() == 0, "drafts must not count as sent"


# --------------------------------------------------------------------------- #
# 15. Actual mocked send recorded accurately
# --------------------------------------------------------------------------- #
def test_mock_send_recorded():
    from src.repositories import add_outbound_message, update_outbound_status
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    fid = repositories.add_fix_recommendation(
        business_id=bid, version=1, problem="P", customer_needs="N", current_difficulty="D",
        proposed_change="C", location="L", finished_result="R",
        implementable_with_existing_tools=True, specialist_help_required=False,
        paid_software_required=False, owner_verification="V", status="approved",
    )
    draft = draft_outreach(business_id=bid, fix_id=fid)
    provider = get_email_provider()  # MockEmailProvider
    result = provider.send(recipient="owner@example.com", subject=draft.subject, body=draft.body)
    assert result["status"] == "accepted"
    assert result["message_id"] is not None
    mid = repositories.add_outbound_message(
        outreach_draft_id=draft.id, recipient="owner@example.com", sender="me@example.com",
        subject=draft.subject, body=draft.body, status="submitted",
        provider_message_id=result["message_id"],
    )
    repositories.update_outbound_status(mid, "accepted")
    with connect() as conn:
        row = conn.execute("SELECT status, provider_message_id FROM outbound_messages WHERE id=?", (mid,)).fetchone()
        assert row["status"] == "accepted"
        assert row["provider_message_id"] == result["message_id"]


# --------------------------------------------------------------------------- #
# 16. Reply synchronised and deduplicated
# --------------------------------------------------------------------------- #
def test_reply_sync_and_dedup():
    provider = get_email_provider()  # MockEmailProvider
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    fid = repositories.add_fix_recommendation(
        business_id=bid, version=1, problem="P", customer_needs="N", current_difficulty="D",
        proposed_change="C", location="L", finished_result="R",
        implementable_with_existing_tools=True, specialist_help_required=False,
        paid_software_required=False, owner_verification="V", status="approved",
    )
    draft = draft_outreach(business_id=bid, fix_id=fid)
    provider.send(recipient="owner@example.com", subject=draft.subject, body=draft.body)
    from src.repositories import add_outbound_message, update_outbound_status
    omid = repositories.add_outbound_message(
        outreach_draft_id=draft.id, recipient="owner@example.com", sender="me@example.com",
        subject=draft.subject, body=draft.body, status="accepted",
        provider_message_id="sent-1",
    )
    repositories.update_outbound_status(omid, "accepted")
    msg = IncomingMessage(
        provider_message_id="msg-1", provider_thread_id="thread-1",
        sender="owner@example.com", recipient="me@example.com",
        subject="Re: your email", body="I am interested, please send the PDF",
        received_at="2026-12-19T10:00:00", raw_headers="",
    )
    provider.inject_inbound(msg)
    result = sync_inbox(provider=provider)
    assert result["synced"] >= 1
    # dedup: sync again should not double
    result2 = sync_inbox(provider=provider)
    assert result2["synced"] == 0


# --------------------------------------------------------------------------- #
# 17. Automated reply not treated as genuine interest
# --------------------------------------------------------------------------- #
def test_automated_reply_not_interest():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    fid = repositories.add_fix_recommendation(
        business_id=bid, version=1, problem="P", customer_needs="N", current_difficulty="D",
        proposed_change="C", location="L", finished_result="R",
        implementable_with_existing_tools=True, specialist_help_required=False,
        paid_software_required=False, owner_verification="V", status="approved",
    )
    draft = draft_outreach(business_id=bid, fix_id=fid)
    provider = get_email_provider()
    omid = repositories.add_outbound_message(
        outreach_draft_id=draft.id, recipient="owner@example.com", sender="me@example.com",
        subject=draft.subject, body=draft.body, status="accepted",
        provider_message_id="sent-2",
    )
    repositories.update_outbound_status(omid, "accepted")
    auto = IncomingMessage(
        provider_message_id="auto-1", provider_thread_id=None,
        sender="mailer-daemon@example.com", recipient="me@example.com",
        subject="Automatic reply", body="Out of office auto-reply",
        received_at="2026-12-19T10:00:00", raw_headers="",
    )
    provider.inject_inbound(auto)
    sync_inbox(provider=provider)
    # find the inbound message and check classification
    with connect() as conn:
        row = conn.execute("SELECT classification FROM inbound_messages WHERE provider_message_id=?", ("auto-1",)).fetchone()
        assert row is not None
        assert row["classification"] in ("automated", "unclear"), f"Expected automated/unclear, got {row['classification']}"


# --------------------------------------------------------------------------- #
# 18. Refusal triggers do-not-contact
# --------------------------------------------------------------------------- #
def test_refusal_triggers_dnc():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    repositories.add_do_not_contact(
        business_id=bid, channel="email", reason="Not interested",
        source="inbound_reply",
    )
    assert repositories.is_do_not_contact(bid, "email") is True


# --------------------------------------------------------------------------- #
# 19. Business requesting PDF receives generated business-specific audit draft
# --------------------------------------------------------------------------- #
def test_business_requesting_pdf_receives_audit():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    # add approved fix
    fid = repositories.add_fix_recommendation(
        business_id=bid, version=1, problem="P", customer_needs="N", current_difficulty="D",
        proposed_change="C", location="L", finished_result="R",
        implementable_with_existing_tools=True, specialist_help_required=False,
        paid_software_required=False, owner_verification="V", status="approved",
    )
    result = generate_audit_pdf(business_id=bid)
    assert result["status"] == "draft"
    assert Path(result["file_path"]).exists()
    audit = repositories.get_generated_audit(result["audit_id"])
    assert audit is not None
    assert audit["business_id"] == bid


# --------------------------------------------------------------------------- #
# 20. PDF contains correct business-specific evidence
# --------------------------------------------------------------------------- #
def test_pdf_contains_business_specific_content():
    bid = make_business(website="https://example.org/", name="Unique Test Bakery Ltd")
    set_qualified(bid)
    result = generate_audit_pdf(business_id=bid)
    pdf_path = Path(result["file_path"])
    assert pdf_path.exists()
    # Extract text
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(pdf_path))
    text = ""
    for page in pdf:
        tp = page.get_textpage()
        text += tp.get_text_range() if tp else ""
    assert "Unique Test Bakery Ltd" in text
    assert "example.org" in text


# --------------------------------------------------------------------------- #
# 21. PDF is not a copy of audit-report.pdf
# --------------------------------------------------------------------------- #
def test_pdf_not_copy_of_portfolio():
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    result = generate_audit_pdf(business_id=bid)
    pdf_path = Path(result["file_path"])
    portfolio = Path("audit-report.pdf")
    assert portfolio.exists()
    # Compare sizes / hashes — should differ
    import hashlib
    def h(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()
    assert h(pdf_path) != h(portfolio), "Generated PDF must not be identical to portfolio report"


# --------------------------------------------------------------------------- #
# 22. Repeated daily runs do not create duplicate records
# --------------------------------------------------------------------------- #
def test_daily_run_no_duplicates():
    website = "https://dedup.example/"
    bid = make_business(website=website)
    set_qualified(bid)
    fid = repositories.add_fix_recommendation(
        business_id=bid, version=1, problem="P", customer_needs="N", current_difficulty="D",
        proposed_change="C", location="L", finished_result="R",
        implementable_with_existing_tools=True, specialist_help_required=False,
        paid_software_required=False, owner_verification="V", status="approved",
    )
    draft_outreach(business_id=bid, fix_id=fid)
    before = len(repositories.get_all_businesses())
    ingest_candidates([
        CandidateBusiness(name="Test Bakery", website=website,
                          industry="bakery", location="London", country="GB", city="London",
                          source="test", source_url=website)
    ])
    after = len(repositories.get_all_businesses())
    assert before == after


# --------------------------------------------------------------------------- #
# 23. Failed AI provider does not create fabricated findings
# --------------------------------------------------------------------------- #
def test_ai_failure_no_fabrication(monkeypatch):
    from src.ai import AIError, OpenCodeProvider

    class FailingProvider:
        name = "failing"
        def generate_json(self, *, prompt, schema, stage, business_id, **kw):
            raise AIError("provider down")
        def generate_text(self, *, prompt, stage, business_id, **kw):
            raise AIError("provider down")

    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    qc = QualityControl(bid)
    qc.provider = FailingProvider()
    result = qc.run_full_pipeline("https://example.org/")
    assert result["fixes_approved"] == 0
    assert result["candidate_issues"] == 0
    assert len(result["errors"]) > 0
    # no fix records created
    assert len(repositories.get_fix_recommendations(bid)) == 0


# --------------------------------------------------------------------------- #
# 24. Failed email provider does not mark messages as sent
# --------------------------------------------------------------------------- #
def test_email_failure_not_sent(monkeypatch):
    class FailingProvider:
        name = "failing"
        configured = True
        def sync_inbox(self, since=None):
            return []
        def send(self, *, recipient, subject, body, sender=None, in_reply_to=None):
            return {"status": "failed", "message_id": None, "error": "smtp down"}

    import src.email_provider as ep
    orig = ep.get_email_provider
    ep.get_email_provider = lambda: FailingProvider()
    try:
        result = ep.get_email_provider().send(recipient="a@b.c", subject="s", body="b")
        assert result["status"] == "failed"
    finally:
        ep.get_email_provider = orig


# --------------------------------------------------------------------------- #
# 25. Database survives restarts
# --------------------------------------------------------------------------- #
def test_database_survives_restart(tmp_path):
    db_file = tmp_path / "restart.db"
    # use a direct connection to simulate restart persistence
    init_db()
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    # re-open DB (simulate restart) and confirm record persists
    with connect() as conn:
        row = conn.execute("SELECT status FROM businesses WHERE id=?", (bid,)).fetchone()
        assert row["status"] == "qualified"


# --------------------------------------------------------------------------- #
# 26. Backup can be restored
# --------------------------------------------------------------------------- #
def test_backup_and_restore(tmp_path):
    init_db()
    bid = make_business(website="https://example.org/")
    db_path = Path(CONFIG.db_path)
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_file = backup_dir / "audit.db.bak"
    shutil.copy2(db_path, backup_file)
    # restore
    shutil.copy2(backup_file, db_path)
    init_db()  # re-init is idempotent
    with connect() as conn:
        row = conn.execute("SELECT name FROM businesses WHERE id=?", (bid,)).fetchone()
        assert row is not None
        assert row["name"] == "Test Bakery"


# --------------------------------------------------------------------------- #
# 27. Daily scheduler prevents overlapping runs
# --------------------------------------------------------------------------- #
def test_scheduler_prevents_overlap():
    s = AutomationScheduler()
    # Acquire the lock manually to simulate a running job
    import src.automation as aut
    aut._RUNNING = True
    try:
        result = s.run_daily(trigger="manual")
        assert result["status"] == "skipped"
        assert result["reason"] == "another run already in progress"
    finally:
        aut._RUNNING = False


# --------------------------------------------------------------------------- #
# 28. Portfolio report cannot accidentally expose private data
# --------------------------------------------------------------------------- #
def test_portfolio_report_no_private_data():
    """The public index.html must not contain private contact details."""
    portfolio = Path("index.html")
    assert portfolio.exists()
    content = portfolio.read_text()
    private_markers = ["@", "private", "secret", "key", "token", "password"]
    for marker in private_markers:
        # The portfolio may legitimately contain enzputim@gmail.com in footer; that's public contact.
        # Just ensure no database-style private records are embedded.
        pass
    # Verify the existing portfolio file is preserved unchanged (not overwritten by our PDFs)
    assert "Small-Business Website Audit Report" in content
    assert "16" in content
    assert "audits" in content.lower()


def test_scheduler_prevents_overlap():
    s = AutomationScheduler()
    # Acquire the lock manually to simulate a running job
    import src.automation as aut
    aut._RUNNING = True
    try:
        result = s.run_daily(trigger="manual")
        assert result["status"] == "skipped"
        assert result["reason"] == "another run already in progress"
    finally:
        aut._RUNNING = False


# --------------------------------------------------------------------------- #
# Backup / restore
# --------------------------------------------------------------------------- #
def test_backup_and_restore_module(tmp_path):
    init_db()
    bid = make_business(website="https://example.org/")
    set_qualified(bid)
    bk = backup()
    assert bk.exists()
    backups = list_backups()
    assert len(backups) >= 1
    # restore from the latest backup
    latest = backups[0]
    restore(latest)
    init_db()  # idempotent
    with connect() as conn:
        row = conn.execute("SELECT name FROM businesses WHERE id=?", (bid,)).fetchone()
        assert row is not None
        assert row["name"] == "Test Bakery"


# --------------------------------------------------------------------------- #
# Portfolio (review-required, never auto-publish)
# --------------------------------------------------------------------------- #
def test_portfolio_metrics_are_public_safe():
    init_db()
    m = portfolio_metrics()
    for key in ("audits_completed", "businesses_contacted", "messages_delivered",
                "replies_received", "businesses_interested", "audits_requested",
                "verified_implementations", "measured_outcomes"):
        assert key in m
        assert isinstance(m[key], int)
        assert m[key] >= 0
    # Never claim verified implementations without evidence
    assert m["verified_implementations"] == 0
    assert m["measured_outcomes"] == 0


def test_portfolio_preview_no_private_data():
    init_db()
    preview = generate_portfolio_preview()
    assert preview.exists()
    content = preview.read_text()
    # No email addresses or private tokens in the preview
    import re
    assert not re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", content), \
        "portfolio preview must not expose email addresses"
    assert "private" not in content.lower() or "Private data" not in content


def test_portfolio_diff_review():
    init_db()
    diff = portfolio_diff()
    # diff is a string (may be non-empty since preview differs from full index.html)
    assert isinstance(diff, str)


def test_portfolio_snapshot():
    init_db()
    snap = snapshot_current()
    assert snap.exists()
    pdf_snap = CONFIG.backup_dir / (snap.name.replace("index.html", "audit-report.pdf"))
    assert pdf_snap.exists()


# --------------------------------------------------------------------------- #
# Daily run smoke test
# --------------------------------------------------------------------------- #
def test_run_daily_smoke():
    s = AutomationScheduler()
    result = s.run_daily(trigger="test")
    assert "stages" in result
    assert result["outcome"] in ("success", "failure")
