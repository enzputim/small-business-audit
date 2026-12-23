"""End-to-end workflow with mock AI/email/HTTP providers, plus CLI smoke tests."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src import app as app_module
from src import repositories as repo
from src.automation import AutomationScheduler
from src.config import CONFIG
from src.conversations import ReplyClassifier, sync_inbox
from src.discovery import (
    CandidateBusiness, DiscoverySource, _extract_businesses_from_directory,
    discover, ingest_candidates,
)
from src.email_provider import MockEmailProvider
from src.net import FetchResult
from src.outreach import approve_draft, send_approved_draft
from src.qualification import qualify
from src.quality_control import QualityControl
from src.research import research_business
from tests.helpers import FakeHTTP, NoBrowser, minimal_png


E2E_WEBSITE = "https://e2ebakery.co.uk/"
E2E_HOME = (
    "<html><head><title>E2E Bakery</title></head><body>"
    "<h1>E2E Bakery</h1>"
    "<p>We are a family-run bakery at 12 High Street, London. "
    "Call 020 7946 0958 or email hello@e2ebakery.co.uk. "
    "Our contact page shows the telephone number as plain text and it is not a clickable telephone link.</p>"
    '<a href="/contact">Contact us</a></body></html>'
)
E2E_CONTACT = (
    "<html><head><title>Contact E2E Bakery</title></head><body><h1>Contact</h1>"
    "<p>Email hello@e2ebakery.co.uk or call 020 7946 0958. "
    "The telephone number is plain text with no clickable telephone link.</p></body></html>"
)


def test_full_end_to_end_workflow_with_mocks(monkeypatch):
    # 1. Discovery through a configured (fake) directory source.
    class FakeDirectory(DiscoverySource):
        def __init__(self):
            super().__init__(
                name="e2e-directory", url="https://directory.e2e.test/bakeries",
                industry="bakery", location="London", country="GB",
            )
        def fetch_candidates(self):
            return [CandidateBusiness(
                name="E2E Bakery", website=E2E_WEBSITE, industry="bakery",
                location="London", country="GB", city="London",
                source=self.name, source_url=self.url,
            )]
    CONFIG.discovery_offline = False
    candidates = discover(limit=5, use_web_search=False, sources=[FakeDirectory()])
    assert len(candidates) == 1
    created = ingest_candidates(candidates)
    assert len(created) == 1
    bid = created[0]
    assert repo.get_business(bid)["status"] == "new"

    # 2. Qualification using an injected homepage fetch (single fetch, no live net).
    calls = []
    def fake_homepage(website):
        calls.append(website)
        return True, 200, website, E2E_HOME, None
    monkeypatch.setattr("src.qualification._fetch_homepage", fake_homepage)
    q = qualify(bid, fetch_homepage=True)
    assert q.accepted is True
    assert len(calls) == 1
    biz = repo.get_business(bid)
    assert biz["status"] == "qualified"
    assert biz["contact_channel"] == "hello@e2ebakery.co.uk"

    # 3. Research across the site with a mocked HTTP layer.
    fetcher = FakeHTTP({
        E2E_WEBSITE: E2E_HOME,
        E2E_WEBSITE + "contact": E2E_CONTACT,
        E2E_WEBSITE + "robots.txt": {"ok": False, "status_code": 404, "error": "HTTP 404"},
    })
    research = research_business(bid, E2E_WEBSITE, browser=NoBrowser(), fetcher=fetcher)
    assert research.pages_inspected == 2
    repo.update_business_status(bid, "researched")

    # 4. Five-stage QC with deterministic mock AI responses and fresh recheck.
    issues = [
        {
            "title": "Telephone number is not a clickable link",
            "url": E2E_WEBSITE,
            "section": "contact block",
            "observation": "The contact page shows the telephone number 020 7946 0958 as plain text and it is not a clickable telephone link.",
            "customer_task": "Call the bakery from a mobile phone",
            "why_it_might_matter": "Mobile visitors cannot tap to dial",
            "label": "confirmed", "confidence": "high",
        },
        {
            "title": "Email is not a mailto link",
            "url": E2E_WEBSITE,
            "section": "contact block",
            "observation": "The contact page shows the email hello@e2ebakery.co.uk as plain text.",
            "customer_task": "Email the bakery",
            "why_it_might_matter": "Visitors must copy the address manually",
            "label": "confirmed", "confidence": "high",
        },
        {
            "title": "Address has no directions link",
            "url": E2E_WEBSITE,
            "section": "homepage",
            "observation": "The homepage shows the address 12 High Street, London as plain text.",
            "customer_task": "Find the bakery",
            "why_it_might_matter": "Visitors cannot open directions easily",
            "label": "confirmed", "confidence": "high",
        },
    ]
    fix_templates = [
        {
            "problem": "Telephone number is not a clickable link",
            "customer_needs": "call the bakery from a phone",
            "current_difficulty": "Mobile visitors cannot tap the number to dial",
            "proposed_change": "Wrap the telephone number in a tel: link in the contact block",
            "location": "Contact block on the homepage",
            "finished_result": "A tappable telephone link on mobile",
            "implementable_with_existing_tools": True,
            "specialist_help_required": False,
            "paid_software_required": False,
            "owner_verification": "Tap the telephone link on a mobile phone",
        },
        {
            "problem": "Email address is not a mailto link",
            "customer_needs": "email the bakery",
            "current_difficulty": "Visitors must copy the email address manually",
            "proposed_change": "Wrap the email address in a mailto: link in the contact block",
            "location": "Contact block on the homepage",
            "finished_result": "A clickable email link that opens the visitor's mail app",
            "implementable_with_existing_tools": True,
            "specialist_help_required": False,
            "paid_software_required": False,
            "owner_verification": "Click the email link and check a mail draft opens",
        },
        {
            "problem": "Address has no directions link",
            "customer_needs": "find the bakery",
            "current_difficulty": "Visitors cannot open directions from the address",
            "proposed_change": "Link the published address to a map directions page",
            "location": "Homepage address block",
            "finished_result": "A clickable address that opens map directions",
            "implementable_with_existing_tools": True,
            "specialist_help_required": False,
            "paid_software_required": False,
            "owner_verification": "Click the address and confirm map directions open",
        },
    ]

    def strategist(**kwargs):
        ids = re.findall(r"issue_id: (cand_[A-Za-z0-9_]+)", kwargs["prompt"])
        out = []
        for index, cid in enumerate(ids):
            item = dict(fix_templates[index % len(fix_templates)])
            item["candidate_issue_id"] = cid
            out.append(item)
        return {"fixes": out}

    def reviewer_callable(**kwargs):
        ids = re.findall(r"fix_id: (fix_[A-Za-z0-9_]+)", kwargs["prompt"])
        return {"reviews": [{
            "fix_id": fid, "verdict": "accept",
            "reasoning": "Evidence directly observed on live page",
            "counter_evidence": "", "questions_asked": [],
            "recommendation_valid": True, "proportionate": True,
            "evidence_strong_enough": True,
        } for fid in ids]}

    def recheck_callable(**kwargs):
        ids = re.findall(r"fix_id: (fix_[A-Za-z0-9_]+)", kwargs["prompt"])
        return {"rechecks": [{
            "fix_id": fid, "issue_still_exists": True, "conclusion": "confirmed",
            "counter_evidence_found": "", "notes": "Still plain text",
        } for fid in ids]}

    from src.ai import MockProvider
    ai_provider = MockProvider({
        f"researcher:{bid}": {"issues": issues},
        f"strategist:{bid}": strategist,
        f"reviewer:{bid}": reviewer_callable,
        f"recheck:{bid}": recheck_callable,
        f"classifier:{bid}": {
            "category": "request_pdf", "confidence": "high",
            "reasoning": "Owner explicitly asks for the audit PDF",
            "excerpt": "Could you send the audit PDF?",
        },
    })
    qc = QualityControl(bid, provider=ai_provider, fetcher=fetcher)
    qc_result = qc.run_full_pipeline(E2E_WEBSITE, reuse_research=True)
    assert qc_result["status"] == "completed"
    assert qc_result["fixes_approved"] == 3
    fixes = repo.get_fix_recommendations(bid, status="approved")
    assert len(fixes) == 3
    fix_id = fixes[0]["id"]

    # 5. Daily automation (offline discovery) creates and queues exactly one
    #    outreach draft for the audited business — never sends.
    CONFIG.discovery_offline = True
    automation = AutomationScheduler().run_daily(trigger="e2e")
    assert automation["outcome"] == "success", automation
    drafts = repo.get_outreach_drafts(bid)
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft["status"] == "ready_to_send"
    assert draft["recipient"] == "hello@e2ebakery.co.uk"
    assert draft["fix_recommendation_id"] == fix_id
    assert not repo.get_outbound_messages_for_draft(draft["id"])

    # 6. Explicit human approval (does not send), then explicit send via mock provider.
    approve_draft(draft["id"], "e2e-reviewer")
    row = repo.get_outreach_draft_by_id(draft["id"])
    assert row["status"] == "approved" and row["sent_at"] is None
    email_provider = MockEmailProvider()
    send_result = send_approved_draft(draft["id"], provider=email_provider)
    assert send_result["status"] == "accepted"
    assert send_result["delivery_confirmed"] is False
    assert len(email_provider.sent_messages) == 1
    initial_msg = email_provider.sent_messages[0]

    # 7. Inbound PDF request threaded via In-Reply-To is synced, linked,
    #    classified, and a reply draft with the QA-passed PDF is queued.
    provider_mid = send_result["provider_message_id"]
    reply = __import__("src.email_provider", fromlist=["IncomingMessage"]).IncomingMessage(
        provider_message_id="<reply-e2e@e2ebakery.co.uk>",
        provider_thread_id=provider_mid,
        sender="hello@e2ebakery.co.uk",
        recipient="sender@test.invalid",
        subject="Re: Question about E2E Bakery's website",
        body="Could you send the audit PDF? Thanks.",
        received_at="2026-01-05T10:00:00+00:00",
        raw_headers="",
        message_id="<reply-e2e@e2ebakery.co.uk>",
        in_reply_to=provider_mid,
    )
    email_provider.inject_inbound(reply)
    inbox_result = sync_inbox(
        provider=email_provider,
        classifier_factory=lambda: ReplyClassifier(provider=ai_provider),
    )
    assert inbox_result["synced"] == 1
    assert inbox_result["classified"][0]["classification"] == "request_pdf"
    drafts_after = repo.get_outreach_drafts(bid)
    reply_drafts = [d for d in drafts_after if d["kind"] == "reply"]
    assert len(reply_drafts) == 1
    reply_draft = reply_drafts[0]
    assert reply_draft["status"] == "ready_to_send"
    assert reply_draft["recipient"] == "hello@e2ebakery.co.uk"
    assert reply_draft["in_reply_to"] == "<reply-e2e@e2ebakery.co.uk>"
    assert reply_draft["attachment_path"]
    attachment = Path(reply_draft["attachment_path"])
    assert attachment.exists() and attachment.suffix == ".pdf"
    assert attachment.resolve().is_relative_to(CONFIG.pdfs_dir.resolve())
    audits = repo.get_generated_audits_for_business(bid)
    assert len(audits) == 1 and audits[0]["status"] == "qa_passed"
    # Reply draft is never auto-sent.
    assert not repo.get_outbound_messages_for_draft(reply_draft["id"])

    # 8. Approve and send the reply with PDF attachment explicitly.
    approve_draft(reply_draft["id"], "e2e-reviewer")
    reply_send = send_approved_draft(reply_draft["id"], provider=email_provider)
    assert reply_send["status"] == "accepted"
    assert reply_send["delivery_confirmed"] is False
    assert len(email_provider.sent_messages) == 2
    sent_reply = email_provider.sent_messages[1]
    assert sent_reply["in_reply_to"] == "<reply-e2e@e2ebakery.co.uk>"
    assert sent_reply["attachments"] == [str(attachment)]

    # 9. Database/portfolio/bookkeeping reflects only verified facts.
    outbound = repo.get_outbound_messages_for_draft(draft["id"])
    assert outbound[0]["status"] == "accepted"
    assert repo.get_dashboard_counts()["messages_delivered"] == 0
    metrics = repo.get_portfolio_metrics()
    assert metrics["audits_completed"] == 1
    assert metrics["businesses_contacted"] == 1
    assert metrics["messages_delivered"] == 0
    assert metrics["replies_received"] == 1
    assert metrics["audits_requested"] == 1
    assert metrics["businesses_interested"] == 1
    events = [e["event_type"] for e in repo.get_recent_events(200)]
    for expected in ("outreach.approved", "outreach.accepted", "inbox.synced",
                     "inbound.pdf_attached", "pdf.generated"):
        assert expected in events, expected


def test_directory_html_extraction_and_ingest_dedup():
    html = (
        '<html><body><ul>'
        '<li class="listing"><a href="https://firstbakery.co.uk/">First Bakery</a>'
        '<p>Family-run bakery in London</p></li>'
        '<li class="listing"><a href="https://www.firstbakery.co.uk/about">Dup</a></li>'
        '<li class="listing"><a href="https://facebook.com/firstbakery">Facebook</a></li>'
        '<li class="listing"><a href="https://example.com/fake">Fake</a></li>'
        '<li class="listing"><a href="/internal-page">Internal link</a></li>'
        '</ul></body></html>'
    )
    found = _extract_businesses_from_directory(
        html, "https://directory.test/list", "bakery", "London", source_name="dir"
    )
    urls = [c.website for c in found]
    assert "https://firstbakery.co.uk/" in urls
    assert all("facebook.com" not in u for u in urls)
    assert all("example.com" not in u for u in urls)
    assert all("directory.test" not in u for u in urls)
    # Duplicate domain variants collapse at ingest.
    created = ingest_candidates([
        CandidateBusiness("First Bakery", "https://firstbakery.co.uk/", "bakery", "London", "GB", "London", "dir", "https://directory.test"),
        CandidateBusiness("First Bakery Again", "https://www.firstbakery.co.uk/", "bakery", "London", "GB", "London", "other", "https://other.test"),
    ])
    assert len(created) == 1
    assert len(repo.get_all_businesses()) == 1


def test_cli_smoke_commands(capsys):
    assert app_module.main(["init-db"]) == 0
    assert "schema" in capsys.readouterr().out.lower()
    assert app_module.main(["schedule"]) == 0
    out = capsys.readouterr().out
    assert "cron" in out.lower() and "CRON_TZ" in out
    assert app_module.main(["dashboard"]) == 0
    assert "small-business audit" in capsys.readouterr().out.lower()
    # Offline discovery makes no network calls and says so.
    assert app_module.main(["discover"]) == 0
    assert "offline" in capsys.readouterr().out.lower()
    assert app_module.main(["backup"]) == 0
    assert "Backup created" in capsys.readouterr().out
    assert app_module.main(["snapshot"]) == 0
    assert "snapshot" in capsys.readouterr().out.lower()
    assert app_module.main(["unknown-command"]) == 1
