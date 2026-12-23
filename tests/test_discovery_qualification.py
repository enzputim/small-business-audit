"""Phase 3 tests: zero-AI discovery/qualification gate and preflight."""
from __future__ import annotations

import json
import re

import pytest

from src import repositories as repo
from src.ai import AIError, MockProvider
from src.automation import AutomationScheduler
from src.config import CONFIG
from src.db import connect
from src.discovery import (
    CandidateBusiness,
    discover,
    ingest_candidates,
    normalise_domain,
)
from src.jobs import enqueue_researched_jobs
from src.net import FetchResult
from src.qualification import (
    deterministic_fit_signals,
    is_usable_contact_email,
    preflight_business,
    qualify,
)
from tests.helpers import make_business, seed_page, set_status

HOMEPAGE = (
    "<html><body><h1>Test Bakery</h1>"
    "<p>We are a family-run bakery at 12 High Street, London. "
    "Call 020 7946 0958 or email hello@testbakery.example for orders.</p>"
    '<a href="mailto:hello@testbakery.example">Email us</a>'
    "</body></html>"
)


class _Src:
    name = "manual"
    url = "https://directory.test/"

    def __init__(self, candidates):
        self._candidates = candidates

    def fetch_candidates(self):
        return list(self._candidates)


def _candidate(name: str, website: str) -> CandidateBusiness:
    return CandidateBusiness(
        name=name, website=website, industry="bakery", location="London",
        country="GB", city="London", source="dir", source_url="https://directory.test/",
    )


def _attempt_rows():
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM ai_request_attempts ORDER BY rowid"
        ).fetchall()]


def _mock_homepage(monkeypatch, html: str, website: str):
    def fake(website_arg):
        return True, 200, website, html, None
    monkeypatch.setattr("src.qualification._fetch_homepage", fake)


def test_discovery_with_empty_place_and_industry_filters_uses_broad_search(monkeypatch):
    monkeypatch.setattr(CONFIG, "discovery_offline", False)
    monkeypatch.setattr(CONFIG, "discovery_osm_enabled", False)
    monkeypatch.setattr(CONFIG, "discovery_ai_scoring", False)
    monkeypatch.setattr(CONFIG, "discovery_countries", [])
    monkeypatch.setattr(CONFIG, "discovery_cities", [])
    monkeypatch.setattr(CONFIG, "discovery_industries", [])
    queries = []

    def fake_search(query):
        queries.append(query)
        return [{
            "title": "Anywhere Bakery",
            "url": "https://anywherebakery.test/",
            "snippet": "family run bakery website",
        }]

    found = discover(limit=5, use_web_search=True, sources=[], search_fn=fake_search)
    assert [c.website for c in found] == ["https://anywherebakery.test/"]
    assert queries and "small business website contact" in queries[0]
    assert "London" not in queries[0] and "bakery" not in queries[0].lower()


def test_default_discovery_and_qualification_make_zero_ai_calls(monkeypatch):
    monkeypatch.setattr(CONFIG, "discovery_offline", False)
    monkeypatch.setattr(CONFIG, "discovery_ai_scoring", False)

    def no_ai(*args, **kwargs):
        raise AssertionError("AI provider must not be called by default discovery")

    monkeypatch.setattr("src.discovery.get_provider", no_ai)
    found = discover(
        limit=5, use_web_search=False,
        sources=[_Src([_candidate("Real Bakery", "https://realbakery.test/")])],
    )
    assert [c.website for c in found] == ["https://realbakery.test/"]
    created = ingest_candidates(found)
    assert len(created) == 1
    bid = created[0]

    _mock_homepage(monkeypatch, HOMEPAGE, "https://realbakery.test/")
    result = qualify(bid, fetch_homepage=True)
    assert result.accepted is True
    assert repo.get_business(bid)["contact_channel"] == "hello@testbakery.example"
    assert _attempt_rows() == []
    events = [e["event_type"] for e in repo.get_recent_events(50)]
    assert "discovery.ai_score" not in events
    assert "discovery.ai_score_batch" not in events


def test_opt_in_ai_scoring_is_one_batched_call_with_nullable_business_id(monkeypatch):
    monkeypatch.setattr(CONFIG, "discovery_offline", False)
    monkeypatch.setattr(CONFIG, "discovery_ai_scoring", True)

    def respond(prompt, **kwargs):
        indexes = [int(m) for m in re.findall(r"index: (\d+)", prompt)]
        scores = [20, 90, 50]
        return {"prospects": [
            {
                "index": idx, "score": scores[idx % len(scores)],
                "likely_small_independent": True, "has_public_contact": True,
                "looks_helpable": True, "likely_to_respond": True,
                "reason": "fixture",
            } for idx in indexes
        ]}

    provider = MockProvider({"discovery_scoring:": respond})
    monkeypatch.setattr("src.discovery.get_provider", lambda: provider)
    found = discover(
        limit=5, use_web_search=False,
        sources=[_Src([
            _candidate("Low", "https://low.test/"),
            _candidate("High", "https://high.test/"),
            _candidate("Mid", "https://mid.test/"),
        ])],
    )
    assert [c.name for c in found] == ["High", "Mid", "Low"]
    rows = _attempt_rows()
    assert len(rows) == 1
    assert rows[0]["stage"] == "discovery_scoring"
    assert rows[0]["business_id"] is None  # nullable business ID for discovery
    assert rows[0]["status"] == "succeeded"
    events = [e["event_type"] for e in repo.get_recent_events(20)]
    assert "discovery.ai_score_batch" in events


def test_opt_in_scoring_failure_never_drops_candidates(monkeypatch):
    monkeypatch.setattr(CONFIG, "discovery_offline", False)
    monkeypatch.setattr(CONFIG, "discovery_ai_scoring", True)
    monkeypatch.setattr("src.discovery.get_provider", lambda: MockProvider({}))
    found = discover(
        limit=5, use_web_search=False,
        sources=[_Src([
            _candidate("First", "https://first.test/"),
            _candidate("Second", "https://second.test/"),
        ])],
    )
    assert [c.name for c in found] == ["First", "Second"]
    rows = _attempt_rows()
    assert len(rows) == 1 and rows[0]["status"] == "failed"


def test_offline_discovery_makes_zero_ai_calls_even_if_scoring_enabled(monkeypatch):
    monkeypatch.setattr(CONFIG, "discovery_offline", True)
    monkeypatch.setattr(CONFIG, "discovery_ai_scoring", True)

    def no_ai(*args, **kwargs):
        raise AssertionError("offline discovery must not call AI")

    monkeypatch.setattr("src.discovery.get_provider", no_ai)
    assert discover() == []
    assert _attempt_rows() == []


def test_qualification_rejects_no_usable_email_and_bounds_contact_fetches(monkeypatch):
    homepage = (
        "<html><body><h1>Test Bakery</h1><p>Family-run bakery at 12 High Street, "
        "London. Call 020 7946 0958.</p>"
        '<a href="/contact">Contact us</a>'
        '<a href="/about">About us</a>'
        '<a href="/get-in-touch">Get in touch</a>'
        "</body></html>"
    )
    _mock_homepage(monkeypatch, homepage, "https://nomailbakery.example/")
    fetched: list[str] = []

    def fake_get(url, **kwargs):
        fetched.append(url)
        return FetchResult(
            ok=True, status_code=200, url=url, final_url=url,
            text="<html><body><p>Call 020 7946 0958. No email here.</p></body></html>",
        )

    monkeypatch.setattr("src.qualification.safe_get", fake_get)
    bid = make_business(
        name="No Mail Bakery", website="https://nomailbakery.example/",
    )
    result = qualify(bid, fetch_homepage=True)
    assert result.accepted is False
    assert "contact channel" in (result.rejected_reason or "").lower()
    assert "usable public email" in (result.rejected_reason or "")
    assert len(fetched) == 2  # bounded: at most two contact/about fetches
    assert repo.get_business(bid)["status"] == "rejected"


def test_qualification_rejects_placeholder_and_noreply_emails(monkeypatch):
    assert not is_usable_contact_email("noreply@realbakery.co.uk")
    assert not is_usable_contact_email("no-reply@realbakery.co.uk")
    assert not is_usable_contact_email("filler@godaddy.com")
    assert not is_usable_contact_email("you@example.com")
    assert is_usable_contact_email("hello@realbakery.co.uk")

    html = (
        "<html><body><h1>Test Bakery</h1><p>Family-run bakery at 12 High Street, "
        "London. Call 020 7946 0958.</p>"
        '<a href="mailto:noreply@testbakery.example">Email</a>'
        "</body></html>"
    )
    _mock_homepage(monkeypatch, html, "https://noreplybakery.example/")
    bid = make_business(name="Noreply Bakery", website="https://noreplybakery.example/")
    result = qualify(bid)
    assert result.accepted is False
    assert repo.get_business(bid)["status"] == "rejected"


def test_qualification_rejects_spam_like_pages(monkeypatch):
    spam = (
        "<html><body><h1>Family Bakery</h1><p>Family-run bakery at 12 High Street, "
        "London. Call 020 7946 0958 or email hello@spambakery.example. "
        "Buy viagra cheap and online casino bonus today.</p></body></html>"
    )
    _mock_homepage(monkeypatch, spam, "https://spambakery.example/")
    bid = make_business(name="Spam Bakery", website="https://spambakery.example/")
    result = qualify(bid)
    assert result.accepted is False
    assert "spam-like" in (result.rejected_reason or "").lower()
    assert repo.get_business(bid)["status"] == "rejected"


def test_qualification_rejects_chain_before_fetching(monkeypatch):
    calls = []

    def fake(website):
        calls.append(website)
        return True, 200, website, HOMEPAGE, None

    monkeypatch.setattr("src.qualification._fetch_homepage", fake)
    bid = make_business(
        name="Mega Bakery Holdings", website="https://mega.example/",
    )
    result = qualify(bid)
    assert result.accepted is False
    assert "chain" in (result.rejected_reason or "").lower()
    assert calls == []


def test_preflight_rejects_no_email_or_chain_before_research_and_queue(monkeypatch):
    import src.automation as automation_module

    def boom(*args, **kwargs):
        raise AssertionError("bad-fit business must not be researched")

    monkeypatch.setattr(automation_module, "research_business", boom)
    # Qualified but stored page has no email and no contact_channel.
    no_email = make_business(
        name="No Email Bakery", website="https://preflightnoemail.example/",
    )
    seed_page(
        no_email, url="https://preflightnoemail.example/",
        visible_text="Family-run bakery at 12 High Street, London. Call 020 7946 0958. "
                     "Fresh bread daily.",
    )
    set_status(no_email, "qualified")
    # Qualified with email but chain name.
    chain = make_business(
        name="Mega Bakery Holdings", website="https://preflightchain.example/",
        contact_channel="hello@preflightchain.example",
    )
    seed_page(chain, url="https://preflightchain.example/", visible_text=HOMEPAGE)
    set_status(chain, "qualified")
    # Researched record with no usable email must not be enqueued.
    researched_no_email = make_business(
        name="Researched No Email", website="https://preflightresearched.example/",
    )
    seed_page(
        researched_no_email, url="https://preflightresearched.example/",
        visible_text="Family-run bakery at 12 High Street, London. Call 020 7946 0958.",
    )
    set_status(researched_no_email, "researched")

    stage_result = AutomationScheduler()._stage_research()
    assert stage_result["websites_researched"] == 0
    assert stage_result["preflight_rejected"] == 2
    assert repo.get_business(no_email)["status"] == "rejected"
    assert repo.get_business(chain)["status"] == "rejected"

    enqueued = enqueue_researched_jobs()
    assert enqueued["enqueued"] == []
    assert researched_no_email in enqueued["preflight_rejected"]
    assert repo.get_business(researched_no_email)["status"] == "rejected"
    assert repo.get_active_audit_job(researched_no_email) is None
    assert _attempt_rows() == []
    events = [e["event_type"] for e in repo.get_recent_events(80)]
    assert "business.preflight_rejected" in events


def test_preflight_preserves_audited_and_accepts_qualified_with_email():
    audited = make_business(
        name="Audited Bakery", website="https://auditedpreflight.example/",
    )
    set_status(audited, "audited")
    result = preflight_business(audited)
    assert result.accepted is True
    assert repo.get_business(audited)["status"] == "audited"

    qualified = make_business(
        name="Good Bakery", website="https://goodpreflight.example/",
        contact_channel="hello@goodpreflight.example",
    )
    seed_page(qualified, url="https://goodpreflight.example/", visible_text=HOMEPAGE)
    set_status(
        qualified, "qualified",
        size_evidence="public local phone number listed on website",
    )
    result2 = preflight_business(qualified)
    assert result2.accepted is True
    assert repo.get_business(qualified)["status"] == "qualified"
    signals = deterministic_fit_signals(repo.get_business(qualified))
    assert signals["usable_email"] == "hello@goodpreflight.example"
    assert signals["small_independent_signals"]


def test_discovery_and_ingest_dedupe_against_rejected_and_audited_domains(monkeypatch):
    monkeypatch.setattr(CONFIG, "discovery_offline", False)
    rejected = make_business(
        name="Rejected Bakery", website="https://rejectedbakery.test/",
    )
    set_status(rejected, "rejected", rejected_reason="previous")
    audited = make_business(
        name="Audited Bakery", website="https://auditedbakery.test/",
    )
    set_status(audited, "audited")

    found = discover(
        limit=5, use_web_search=False,
        sources=[_Src([
            _candidate("Rejected Again", "https://www.rejectedbakery.test/about"),
            _candidate("Audited Again", "https://auditedbakery.test/"),
            _candidate("Fresh Bakery", "https://freshbakery.test/"),
        ])],
    )
    assert [c.website for c in found] == ["https://freshbakery.test/"]
    assert ingest_candidates([
        _candidate("Rejected Dup", "https://rejectedbakery.test/"),
    ]) == []
    assert normalise_domain(found[0].website) == "freshbakery.test"
