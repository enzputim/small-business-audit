"""Tests for network safety, discovery, qualification, research, and database."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from src import repositories as repo
from src import net, qualification as qual_mod, research as research_mod
from src.config import CONFIG
from src.db import connect, init_db, SCHEMA_VERSION
from src.discovery import (
    CandidateBusiness,
    DiscoverySource,
    _decode_bing_redirect,
    _search_bing,
    default_sources,
    discover,
    ingest_candidates,
    normalise_domain,
    search_web_discovery,
)
from src.net import FetchResult, UnsafeURLError, is_placeholder_url, safe_get, validate_url
from src.qualification import qualify, qualify_all
from src.research import (
    BrowserRenderer,
    load_inspected_pages,
    research_business,
)
from tests.helpers import (
    FakeHTTP, FakeScreenshotBrowser, NoBrowser, make_business, minimal_png,
    seed_page, set_status,
)


# --------------------------------------------------------------------------- #
# Network safety / SSRF
# --------------------------------------------------------------------------- #
def test_validate_url_blocks_unsafe_schemes_and_private_hosts():
    for bad in (
        "ftp://example.org/file",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://user:pass@8.8.8.8/",
        "http://localhost/",
        "http://127.0.0.1/",
        "http://10.0.0.5/",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "",
    ):
        with pytest.raises(UnsafeURLError):
            validate_url(bad)
    assert validate_url("https://8.8.8.8/") == "https://8.8.8.8/"


def test_validate_url_checks_resolved_dns_addresses(monkeypatch):
    monkeypatch.setattr(
        "src.net.socket.getaddrinfo",
        lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))],
    )
    assert validate_url("https://public.test/") == "https://public.test/"
    monkeypatch.setattr(
        "src.net.socket.getaddrinfo",
        lambda *a, **k: [(2, 1, 6, "", ("10.0.0.7", 443))],
    )
    with pytest.raises(UnsafeURLError):
        validate_url("https://internal.test/")


def test_validate_url_and_safe_get_handle_malformed_urls_safely():
    malformed = (
        "https://example.com:bad/",
        "https://example.com:99999/",
        "http://[::1",
        "http://[::1/index",
    )
    for bad in malformed:
        with pytest.raises(UnsafeURLError):
            validate_url(bad)
        with pytest.raises(UnsafeURLError):
            validate_url(bad, allow_private=True)
        result = safe_get(bad)
        assert result.ok is False
        assert (result.error or "").startswith("unsafe:"), result.error
        assert result.status_code is None


def test_placeholder_url_detection():
    assert is_placeholder_url("https://example.com/foo")
    assert is_placeholder_url("https://shop.example.org/")
    assert is_placeholder_url("https://thing.invalid/")
    assert not is_placeholder_url("https://realbakery.co.uk/")


class _FakeResponse:
    def __init__(self, status=200, body=b"", headers=None, chunks=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {"Content-Type": "text/html"}
        self._chunks = chunks
        self.encoding = "utf-8"
        self.closed = False

    def iter_content(self, chunk_size=65536):
        if self._chunks is not None:
            yield from self._chunks
        else:
            yield self._body

    def close(self):
        self.closed = True


def test_safe_get_success_redirect_block_and_size_cap(monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if url == "https://8.8.8.8/start":
            return _FakeResponse(302, headers={"Location": "http://127.0.0.1/admin"})
        return _FakeResponse(200, body=b"<html>Hello world</html>")

    monkeypatch.setattr("src.net.requests.get", fake_get)
    redirected = safe_get("https://8.8.8.8/start")
    assert redirected.ok is False
    assert "unsafe" in (redirected.error or "")
    # Redirect target is validated before any request is made to it.
    assert len(calls) == 1
    assert all("127.0.0.1" not in c for c in calls)

    ok = safe_get("https://8.8.8.8/ok")
    assert ok.ok and ok.status_code == 200 and "Hello" in ok.text

    monkeypatch.setattr(
        "src.net.requests.get",
        lambda url, **k: _FakeResponse(200, chunks=[b"a" * 100] * 10),
    )
    too_large = safe_get("https://8.8.8.8/big", max_bytes=200)
    assert too_large.ok is False
    assert "too large" in (too_large.error or "").lower()


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #
def test_normalise_domain_handles_subdomains_and_multipart_tlds():
    assert normalise_domain("https://www.Shop.co.uk/path") == "shop.co.uk"
    assert normalise_domain("shop.co.uk") == "shop.co.uk"
    assert normalise_domain("https://blog.example.com/x") == "example.com"
    assert normalise_domain("https://other.co.uk/") == "other.co.uk"


def test_default_sources_rejects_placeholder_and_invalid_entries(monkeypatch):
    CONFIG.discovery_sources_json = json.dumps([
        {"name": "fake", "url": "https://example.com/dir"},
        {"name": "bad", "url": "ftp://real.test/dir"},
        {"name": "good", "url": "https://real-directory.test/list", "industry": "florist",
         "location": "Bristol", "country": "GB"},
    ])
    sources = default_sources()
    assert len(sources) == 1
    assert sources[0].url == "https://real-directory.test/list"
    assert sources[0].industry == "florist"
    events = repo.get_recent_events(20)
    types = [e["event_type"] for e in events]
    assert "discovery.source_rejected_placeholder" in types


def test_discover_offline_makes_no_requests(monkeypatch):
    monkeypatch.setattr("src.discovery._fetch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    assert discover() == []
    events = repo.get_recent_events(10)
    assert any(e["event_type"] == "discovery.offline" for e in events)


def test_ingest_candidates_rejects_non_http_schemes_and_discovery_mode_is_honest():
    from src.discovery import discovery_mode

    CONFIG.discovery_offline = False
    CONFIG.automation_enabled = False
    CONFIG.discovery_web_search_enabled = False
    CONFIG.discovery_sources_json = json.dumps([
        {"name": "dir", "url": "https://directory.test/list", "industry": "bakery",
         "location": "London", "country": "GB"},
    ])
    # Directory discovery can still make live requests even when automation
    # and web search are off; mode must not claim offline.
    assert discovery_mode() == "live"
    CONFIG.discovery_offline = True
    assert discovery_mode() == "offline"

    created = ingest_candidates([
        CandidateBusiness("Bad JS", "javascript://alert(1)", "bakery", "London",
                          "GB", "London", "dir", "https://directory.test"),
        CandidateBusiness("Bad FTP", "ftp://real.test/", "bakery", "London",
                          "GB", "London", "dir", "https://directory.test"),
        CandidateBusiness("Bad Port", "https://badport.test:notaport/", "bakery",
                          "London", "GB", "London", "dir", "https://directory.test"),
        CandidateBusiness("Schemeless Bakery", "schemelessbakery.test", "bakery",
                          "London", "GB", "London", "dir", "https://directory.test"),
    ])
    assert len(created) == 1
    assert repo.get_business(created[0])["website"] == "https://schemelessbakery.test"
    websites = [b["website"] for b in repo.get_all_businesses()]
    assert websites == ["https://schemelessbakery.test"]


def test_discover_uses_configured_sources_and_dedups():
    class Src:
        name = "manual"
        url = "https://directory.test/"
        def fetch_candidates(self):
            return [
                CandidateBusiness("Real Bakery", "https://realbakery.test/", "bakery", "London", "GB", "London", "dir", self.url),
                CandidateBusiness("Dup Bakery", "https://www.realbakery.test/about", "bakery", "London", "GB", "London", "dir", self.url),
                CandidateBusiness("Fake", "https://example.com/", "bakery", "London", "GB", "London", "dir", self.url),
            ]

    CONFIG.discovery_offline = False
    found = discover(limit=5, use_web_search=False, sources=[Src()])
    assert [c.website for c in found] == ["https://realbakery.test/"]
    # ingest once, then ingesting same domain with www/scheme variation creates nothing
    created = ingest_candidates(found)
    assert len(created) == 1
    assert ingest_candidates([
        CandidateBusiness("Again", "https://www.realbakery.test/", "bakery", "London", "GB", "London", "other", "https://other.test")
    ]) == []
    assert len(repo.get_all_businesses()) == 1


def test_web_search_discovery_uses_mocked_results_and_dedup():
    CONFIG.discovery_offline = False
    results = [
        {"title": "Real Bakery", "url": "https://realbakery.test/", "snippet": "bakery"},
        {"title": "Facebook", "url": "https://facebook.com/realbakery", "snippet": "social"},
        {"title": "Placeholder", "url": "https://example.org/x", "snippet": ""},
        {"title": "Second", "url": "https://secondbakery.co.uk/", "snippet": "bakery"},
        {"title": "Dup", "url": "https://www.realbakery.test/contact", "snippet": "dup"},
    ]
    found = search_web_discovery(limit=5, search_fn=lambda q: results)
    urls = [c.website for c in found]
    assert urls == ["https://realbakery.test/", "https://secondbakery.co.uk/"]


def test_bing_html_parser_and_redirect_decoder(monkeypatch):
    html = (
        '<ol><li class="b_algo"><h2><a href="https://baker.test/">Baker</a></h2>'
        '<p>Snippet text</p></li>'
        '<li class="b_algo"><h2><a href="https://other.test/">Other</a></h2></li></ol>'
    )
    monkeypatch.setattr(
        "src.discovery.safe_get",
        lambda url, **k: FetchResult(ok=True, status_code=200, url=url, final_url=url, text=html),
    )
    results = _search_bing("bakery London")
    assert len(results) == 2
    assert results[0] == {"title": "Baker", "url": "https://baker.test/", "snippet": "Snippet text"}
    assert _decode_bing_redirect("https://baker.test/") == "https://baker.test/"


# --------------------------------------------------------------------------- #
# Qualification
# --------------------------------------------------------------------------- #
VALID_HOMEPAGE = (
    "<html><head><title>Test Bakery</title></head><body>"
    "<h1>Test Bakery</h1>"
    "<p>We are a family-run bakery serving fresh bread every day in our local shop. "
    "Visit us at 12 High Street, London, or call us on 020 7946 0958. "
    "Email hello@testbakery.example for orders and enquiries.</p>"
    '<a href="mailto:hello@testbakery.example">Email us</a>'
    "</body></html>"
)


def _mock_homepage(monkeypatch, html=VALID_HOMEPAGE, website="https://testbakery.example/", calls=None):
    calls = calls if calls is not None else []
    def fake(website_arg):
        calls.append(website_arg)
        if html is None:
            return False, None, website_arg, None, "unsafe: blocked"
        return True, 200, website, html, None
    monkeypatch.setattr(qual_mod, "_fetch_homepage", fake)
    return calls


def test_qualify_accepts_small_independent_with_public_contact(monkeypatch):
    bid = make_business()
    calls = _mock_homepage(monkeypatch)
    result = qualify(bid, fetch_homepage=True)
    assert result.accepted is True
    biz = repo.get_business(bid)
    assert biz["status"] == "qualified"
    assert biz["contact_channel"] == "hello@testbakery.example"
    assert "family" in biz["size_evidence"].lower()
    assert biz["qualification_reason"]
    # Homepage fetched exactly once (no duplicate request for contact link)
    assert len(calls) == 1


def test_qualify_rejects_chain_with_word_boundaries(monkeypatch):
    _mock_homepage(monkeypatch)
    bid = make_business(name="Mega Bakery Holdings", website="https://megabakery.example/")
    result = qualify(bid)
    assert result.accepted is False
    assert "chain" in (result.rejected_reason or "").lower()
    assert repo.get_business(bid)["status"] == "rejected"
    # Weak suffix alone is not treated as a definite chain.
    bid2 = make_business(name="Coffee Ltd", website="https://coffeeltd.example/")
    result2 = qualify(bid2)
    assert result2.accepted is True
    assert "suffix" in (repo.get_business(bid2)["size_uncertainty"] or "").lower()
    # Word-boundary false positive guard: "Bakersfield" contains none of the signals.
    bid3 = make_business(name="Bakersfield Cafe", website="https://bakersfield.example/")
    assert qualify(bid3).accepted is True


def test_qualify_rejects_unreachable_parked_tiny_and_missing_contact(monkeypatch):
    _mock_homepage(monkeypatch, html=None)
    bid = make_business(website="https://down.example/")
    r = qualify(bid)
    assert r.accepted is False and "not reachable" in r.reason

    _mock_homepage(monkeypatch, html="<html><body>" + "Domain for sale. Buy this domain today." * 5 + "</body></html>")
    bid = make_business(website="https://parked.example/")
    r = qualify(bid)
    assert r.accepted is False and "parked" in r.reason

    _mock_homepage(monkeypatch, html="<html><body>Hi</body></html>")
    bid = make_business(website="https://tiny.example/")
    r = qualify(bid)
    assert r.accepted is False and "insufficient meaningful content" in r.reason

    no_contact_html = (
        "<html><body><h1>Test Bakery</h1><p>Family-run bakery with fresh bread daily "
        "and a shop at 12 High Street, London. Call 020 7946 0958 for today's loaves.</p></body></html>"
    )
    _mock_homepage(monkeypatch, html=no_contact_html)
    bid = make_business(website="https://nocontact.example/")
    r = qualify(bid)
    assert r.accepted is False and "contact channel" in r.reason


def test_qualify_rejects_without_small_independent_evidence(monkeypatch):
    generic = (
        "<html><body><p>We sell cakes and pastries for all occasions. Browse our range "
        "and email hello@genericbakery.example with any questions about your order.</p></body></html>"
    )
    _mock_homepage(monkeypatch, html=generic)
    bid = make_business(website="https://genericbakery.example/")
    r = qualify(bid)
    assert r.accepted is False
    assert "insufficient evidence" in r.reason.lower()


def test_qualify_uses_stored_homepage_without_silent_pass():
    bid = make_business()
    # No stored page yet -> must reject, never silently qualify.
    r = qualify(bid, fetch_homepage=False)
    assert r.accepted is False and "no stored homepage" in r.reason
    seed_page(bid, url="https://testbakery.example/")
    r2 = qualify(bid, fetch_homepage=False)
    assert r2.accepted is True


def test_qualify_checks_contact_page_when_homepage_has_link_only(monkeypatch):
    homepage = (
        "<html><body><h1>Test Bakery</h1><p>Family-run bakery at 12 High Street, London. "
        "Call 020 7946 0958. See our contact page for details.</p>"
        '<a href="/contact">Contact us</a></body></html>'
    )
    contact_html = "<html><body><p>Email us at bakery@testbakery.example</p></body></html>"
    _mock_homepage(monkeypatch, html=homepage)
    monkeypatch.setattr(
        "src.qualification.safe_get",
        lambda url, **k: FetchResult(ok=True, status_code=200, url=url, final_url=url, text=contact_html),
    )
    bid = make_business(website="https://testbakery.example/")
    r = qualify(bid)
    assert r.accepted is True
    assert repo.get_business(bid)["contact_channel"] == "bakery@testbakery.example"


def test_qualify_rejects_site_evidence_of_chain_or_franchise(monkeypatch):
    franchise_html = (
        "<html><body><h1>Test Bakery</h1>"
        "<p>We are a family-run bakery at 12 High Street, London. Call 020 7946 0958 "
        "or email hello@testbakery.example. Franchise opportunities available.</p>"
        "</body></html>"
    )
    _mock_homepage(monkeypatch, html=franchise_html)
    bid = make_business(website="https://franchisebakery.example/")
    r = qualify(bid)
    assert r.accepted is False
    assert "chain/franchise evidence" in (r.rejected_reason or "").lower()

    many_stores_html = (
        "<html><body><h1>Test Bakery</h1>"
        "<p>Family-run bakery with 120 shops across the country. Visit 12 High Street, "
        "London, call 020 7946 0958 or email hello@testbakery.example.</p>"
        "</body></html>"
    )
    _mock_homepage(monkeypatch, html=many_stores_html)
    bid2 = make_business(name="Many Stores Bakery", website="https://manystores.example/")
    r2 = qualify(bid2)
    assert r2.accepted is False and "chain/franchise evidence" in (r2.rejected_reason or "").lower()


def test_qualify_rejects_placeholder_email_and_accepts_stored_public_email(monkeypatch):
    # GoDaddy store templates expose filler@godaddy.com as a signed-in user.
    placeholder_html = (
        "<html><body><h1>Test Bakery</h1><p>Family-run bakery at 12 High Street, "
        "London. Call 020 7946 0958. Signed in as: filler@godaddy.com</p>"
        "</body></html>"
    )
    _mock_homepage(monkeypatch, html=placeholder_html)
    bid = make_business(website="https://placeholdermailbakery.example/")
    r = qualify(bid)
    assert r.accepted is False
    assert "contact channel" in (r.rejected_reason or "")
    assert repo.get_business(bid)["status"] == "rejected"

    # A real public email stored by discovery (e.g. OSM) is a valid fallback
    # when the homepage itself exposes no email/contact link.
    no_contact_html = (
        "<html><body><h1>Stored Email Bakery</h1><p>Family-run bakery at 12 High "
        "Street, London. Call 020 7946 0958 for today's bread.</p></body></html>"
    )
    _mock_homepage(monkeypatch, html=no_contact_html)
    bid2 = make_business(
        name="Stored Email Bakery", website="https://storedemailbakery.example/",
        contact_channel="hello@storedemailbakery.example",
    )
    r2 = qualify(bid2)
    assert r2.accepted is True
    assert repo.get_business(bid2)["contact_channel"] == "hello@storedemailbakery.example"
    assert repo.get_business(bid2)["contact_channel_source"] == "discovery source"


def test_qualify_all_only_processes_new_businesses(monkeypatch):
    _mock_homepage(monkeypatch)
    b1 = make_business(website="https://one.example/")
    b2 = make_business(website="https://two.example/")
    set_status(b2, "rejected", rejected_reason="previous")
    results = qualify_all()
    assert len(results) == 1 and results[0].business_id == b1


# --------------------------------------------------------------------------- #
# Research
# --------------------------------------------------------------------------- #
def test_research_crawls_beyond_homepage_and_persists_content():
    bid = make_business()
    home = (
        '<html><head><title>Home</title></head><body><h1>Test Bakery</h1>'
        '<p>Fresh bread daily. Contact us to order.</p>'
        '<a href="/about">About us</a><a href="/contact">Contact</a></body></html>'
    )
    about = "<html><body><h1>About</h1><p>Family run since 1998.</p></body></html>"
    contact = "<html><body><h1>Contact</h1><p>Call 020 7946 0958.</p></body></html>"
    fetcher = FakeHTTP({
        "https://testbakery.example/": home,
        "https://testbakery.example/about": about,
        "https://testbakery.example/contact": contact,
    })
    result = research_business(
        bid, "https://testbakery.example/", browser=NoBrowser(), fetcher=fetcher
    )
    assert result.pages_inspected == 3
    pages = repo.get_pages_for_business(bid)
    assert len(pages) == 3
    texts = " ".join((repo.get_latest_page_content(p["id"]) or {}).get("visible_text", "") for p in pages)
    assert "Family run since 1998" in texts
    # Reconstructed for QC
    loaded = load_inspected_pages(bid)
    assert len(loaded) == 3
    assert any("Test Bakery" in p.headings for p in loaded)
    # Browser unavailable limitation recorded honestly
    assert any("JavaScript browser rendering unavailable" in lim for lim in result.limitations)


def test_research_respects_robots_txt():
    bid = make_business()
    home = '<html><body><h1>Home</h1><a href="/private/secret">Private</a><a href="/about">About</a></body></html>'
    fetcher = FakeHTTP({
        "https://testbakery.example/": home,
        "https://testbakery.example/robots.txt": "User-agent: *\nDisallow: /private\n",
        "https://testbakery.example/about": "<html><body><h1>About</h1><p>Info</p></body></html>",
    })
    result = research_business(
        bid, "https://testbakery.example/", browser=NoBrowser(), fetcher=fetcher
    )
    assert "https://testbakery.example/private/secret" not in fetcher.calls
    assert any("Blocked by robots.txt" in lim for lim in result.limitations)
    # Failed/blocked page is recorded without counting as inspected
    assert result.pages_inspected == 2
    assert any(p["url"].endswith("/private/secret") for p in repo.get_pages_for_business(bid))


def test_research_follows_nested_sitemap_index():
    bid = make_business()
    sitemap_index = (
        '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<sitemap><loc>https://testbakery.example/sitemap-pages.xml</loc></sitemap>"
        "</sitemapindex>"
    )
    sitemap_pages = (
        '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<url><loc>https://testbakery.example/products</loc></url>"
        "</urlset>"
    )
    fetcher = FakeHTTP({
        "https://testbakery.example/": "<html><body><h1>Home</h1></body></html>",
        "https://testbakery.example/sitemap.xml": sitemap_index,
        "https://testbakery.example/sitemap-pages.xml": sitemap_pages,
        "https://testbakery.example/products": "<html><body><h1>Products</h1><p>Bread</p></body></html>",
        "https://testbakery.example/robots.txt": {"ok": False, "status_code": 404, "error": "HTTP 404"},
    })
    result = research_business(bid, "https://testbakery.example/", browser=NoBrowser(), fetcher=fetcher)
    assert any(p.url.endswith("/products") for p in result.pages)
    assert "https://testbakery.example/sitemap-pages.xml" in fetcher.calls


def test_research_respects_crawl_delay(monkeypatch):
    bid = make_business()
    CONFIG.request_delay_seconds = 0.25
    sleeps = []
    monkeypatch.setattr(research_mod.time, "sleep", lambda s: sleeps.append(s))
    fetcher = FakeHTTP({
        "https://testbakery.example/": '<html><body><h1>Home</h1><a href="/about">About</a></body></html>',
        "https://testbakery.example/about": "<html><body><h1>About</h1></body></html>",
    })
    research_business(bid, "https://testbakery.example/", browser=NoBrowser(), fetcher=fetcher)
    assert len(sleeps) >= 1 and all(s == 0.25 for s in sleeps)


def test_research_offsite_redirect_is_not_inspected():
    bid = make_business()
    website = "https://testbakery.example/"
    fetcher = FakeHTTP({
        website: {"ok": True, "status_code": 200, "final_url": "https://evil.test/landing",
                  "text": "<html><body><h1>Other site</h1></body></html>"},
    })
    result = research_business(bid, website, browser=NoBrowser(), fetcher=fetcher)
    assert result.pages_inspected == 0
    assert any("off-site" in lim.lower() for lim in result.limitations)
    assert result.pages[0].html is None


def test_research_only_counts_successful_pages():
    bid = make_business()
    fetcher = FakeHTTP({
        "https://testbakery.example/": '<html><body><h1>Home</h1><a href="/missing">Missing</a></body></html>',
        "https://testbakery.example/missing": {"ok": False, "status_code": 404, "error": "HTTP 404"},
    })
    result = research_business(bid, "https://testbakery.example/", browser=NoBrowser(), fetcher=fetcher)
    assert result.pages_inspected == 1
    assert len(result.pages) == 2
    assert any("404" in lim for lim in result.limitations)


def test_research_detects_cross_page_contact_contradictions():
    bid = make_business()
    home = (
        "<html><body><h1>Home</h1><p>Email hello@testbakery.example or call 020 7946 0958.</p>"
        '<a href="/contact">Contact</a></body></html>'
    )
    contact = (
        "<html><body><h1>Contact</h1><p>Email other@testbakery.example or call 0161 496 0123.</p>"
        "</body></html>"
    )
    fetcher = FakeHTTP({
        "https://testbakery.example/": home,
        "https://testbakery.example/contact": contact,
    })
    result = research_business(bid, "https://testbakery.example/", browser=NoBrowser(), fetcher=fetcher)
    evidence = repo.get_confirmed_evidence(bid)
    contradiction = [e for e in evidence if "sitewide contact details" in (e.get("section") or "")]
    assert contradiction, "cross-page inconsistent contact details should be recorded as evidence"
    page_ids = {p["id"] for p in repo.get_pages_for_business(bid)}
    assert contradiction[0]["page_id"] in page_ids
    assert any("Multiple different" in lim for lim in result.limitations)


def test_research_skips_binary_pdf_content_and_records_limitation():
    from src.net import FetchResult
    bid = make_business(website="https://menubakery.example/")
    website = "https://menubakery.example/"
    pdf_url = "https://menubakery.example/menu.pdf"
    fetcher = FakeHTTP({
        website: (
            '<html><body><h1>Menu Bakery</h1><p>Fresh bread daily.</p>'
            '<a href="/menu.pdf">View menu</a></body></html>'
        ),
        pdf_url: FetchResult(
            ok=True, status_code=200, url=pdf_url, final_url=pdf_url,
            text="%PDF-1.4\n binary menu bytes",
            content_type="application/pdf",
        ),
    })
    result = research_business(
        bid, website, browser=NoBrowser(), fetcher=fetcher
    )
    # The PDF link is recorded as a limitation, not parsed as an HTML page.
    assert result.pages_inspected == 1
    assert any("Non-HTML content" in lim for lim in result.limitations)
    pdf_pages = [p for p in repo.get_pages_for_business(bid) if p["url"] == pdf_url]
    assert pdf_pages and pdf_pages[0]["access_limitation"]
    content = repo.get_latest_page_content(pdf_pages[0]["id"])
    assert content["visible_text"] == ""
    assert "%PDF" not in (content["visible_text"] or "")


def test_research_records_observed_public_emails_without_placeholders():
    bid = make_business(website="https://emailbakery.example/")
    website = "https://emailbakery.example/"
    home = (
        "<html><body><h1>Email Bakery</h1>"
        "<p>Email hello@emailbakery.example or filler@godaddy.com.</p>"
        '<a href="mailto:orders@emailbakery.example">Order</a></body></html>'
    )
    fetcher = FakeHTTP({website: home})
    research_business(bid, website, browser=NoBrowser(), fetcher=fetcher)
    contacts = repo.get_contacts_for_business(bid)
    values = {(c["channel"], c["value"]) for c in contacts}
    assert ("email", "hello@emailbakery.example") in values
    assert ("email", "orders@emailbakery.example") in values
    assert all(c["value"] != "filler@godaddy.com" for c in contacts)
    assert all(c["source"] == "website_research" for c in contacts)
    # Re-running research does not duplicate observed contacts.
    research_business(bid, website, browser=NoBrowser(), fetcher=fetcher)
    assert len(repo.get_contacts_for_business(bid)) == len(contacts)


def test_research_captures_real_screenshot_when_browser_available():
    bid = make_business()
    browser = FakeScreenshotBrowser("<html><body><h1>Rendered</h1></body></html>", minimal_png())
    fetcher = FakeHTTP({})
    result = research_business(
        bid, "https://testbakery.example/", browser=browser, fetcher=fetcher
    )
    assert browser.calls == ["https://testbakery.example/"]
    assert browser.closed is True
    page = result.pages[0]
    assert page.rendered_in_browser is True
    assert page.method == "browser"
    assert page.screenshot_path and Path(page.screenshot_path).exists()
    assert page.screenshot_path and Path(page.screenshot_path).read_bytes() == minimal_png()
    content = repo.get_latest_page_content(repo.get_pages_for_business(bid)[0]["id"])
    assert content["screenshot_path"] == page.screenshot_path


def test_research_browser_failure_falls_back_to_http_honestly():
    bid = make_business()

    class FailingBrowser:
        available = True
        error = None
        def render_with_screenshot(self, url, screenshot_path=None):
            return None, None, "navigation timeout"
        def close(self):
            pass

    fetcher = FakeHTTP({
        "https://testbakery.example/": "<html><body><h1>HTTP fallback</h1></body></html>"
    })
    result = research_business(
        bid, "https://testbakery.example/", browser=FailingBrowser(), fetcher=fetcher
    )
    assert result.pages_inspected == 1
    assert any("Browser rendering failed" in lim for lim in result.limitations)


def test_browser_renderer_reports_unavailable():
    renderer = BrowserRenderer()
    # In this environment Playwright may or may not be installed; either way
    # calling render never fabricates HTML.
    html, final_url, error = renderer.render_with_screenshot("https://testbakery.example/")
    if renderer.available:
        # If installed, failure due to URL/network is still reported as error or HTML.
        assert html is None or isinstance(html, str)
    else:
        assert html is None and error
    renderer.close()


# --------------------------------------------------------------------------- #
# Database hardening / migrations
# --------------------------------------------------------------------------- #
def test_init_db_idempotent_and_enforces_foreign_keys_and_constraints():
    assert init_db() == SCHEMA_VERSION
    assert init_db() == SCHEMA_VERSION
    with connect() as conn:
        version = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()["value"]
        assert int(version) == SCHEMA_VERSION
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO pages(id, business_id, url, inspected_at) VALUES('p_x','no_such_biz','https://x.test/','2026-01-01')"
            )
        conn.rollback()
    bid = make_business()
    repo.add_identity(bid, "domain", "unique.test")
    with connect() as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO business_identity(id, business_id, identity_type, identity_value) "
                "VALUES('id_x', ?, 'domain', 'unique.test')",
                (bid,),
            )


def test_migration_from_v12_adds_columns_dedups_inbound_and_enforces_version(tmp_path):
    db_file = tmp_path / "old.db"
    old = sqlite3.connect(str(db_file))
    old.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
        INSERT INTO meta VALUES ('schema_version', '12', '2026-01-01');
        CREATE TABLE outreach_drafts (
            id TEXT PRIMARY KEY, business_id TEXT NOT NULL, research_run_id TEXT,
            fix_recommendation_id TEXT, subject TEXT NOT NULL, body TEXT NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            approved_at TEXT, approved_by TEXT, sent_at TEXT, provider_message_id TEXT,
            send_status TEXT, delivery_confirmed INTEGER DEFAULT 0
        );
        CREATE TABLE inbound_messages (
            id TEXT PRIMARY KEY, provider_message_id TEXT NOT NULL, provider_thread_id TEXT,
            business_id TEXT, conversation_id TEXT, sender TEXT NOT NULL,
            recipient TEXT NOT NULL, subject TEXT, body TEXT NOT NULL,
            received_at TEXT NOT NULL, synced_at TEXT NOT NULL, classification TEXT,
            classification_confidence TEXT, classification_reasoning TEXT,
            classification_excerpt TEXT, manual_review INTEGER DEFAULT 0, raw_headers TEXT
        );
        INSERT INTO inbound_messages (id, provider_message_id, sender, recipient, body, received_at, synced_at)
        VALUES ('inb_a', '<dup@test>', 'a@test', 'b@test', 'x', '2026-01-01', '2026-01-01'),
               ('inb_b', '<dup@test>', 'a@test', 'b@test', 'x', '2026-01-01', '2026-01-01');
        CREATE TABLE generated_audits (
            id TEXT PRIMARY KEY, business_id TEXT NOT NULL, research_run_id TEXT,
            version INTEGER NOT NULL DEFAULT 1, file_path TEXT NOT NULL,
            status TEXT NOT NULL, evidence_snapshot_id TEXT, created_at TEXT NOT NULL,
            quality_checked_at TEXT, quality_checker TEXT, notes TEXT
        );
    """)
    old.commit()
    old.close()

    assert init_db(db_file) == SCHEMA_VERSION
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(outreach_drafts)")}
        for needed in ("recipient", "recipient_source", "kind", "in_reply_to",
                       "references_header", "reply_to_inbound_id", "attachment_path"):
            assert needed in cols
        dupes = conn.execute(
            "SELECT COUNT(*) FROM inbound_messages WHERE provider_message_id='<dup@test>'"
        ).fetchone()[0]
        assert dupes == 1
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO inbound_messages (id, provider_message_id, sender, recipient, body, received_at, synced_at) "
                "VALUES ('inb_c', '<dup@test>', 'a@test', 'b@test', 'x', '2026-01-01', '2026-01-01')"
            )
        conn.rollback()
        # Unique (business_id, version) on generated_audits
        conn.execute(
            "INSERT INTO generated_audits (id, business_id, version, file_path, status, created_at) "
            "VALUES ('a1', 'biz_x', 1, '/tmp/x.pdf', 'draft', '2026-01-01')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO generated_audits (id, business_id, version, file_path, status, created_at) "
                "VALUES ('a2', 'biz_x', 1, '/tmp/y.pdf', 'draft', '2026-01-01')"
            )
        conn.rollback()
    finally:
        conn.close()
    # Migration is idempotent on second call.
    assert init_db(db_file) == SCHEMA_VERSION


def test_migration_deduplicates_generated_audit_versions_without_losing_history(tmp_path):
    db_file = tmp_path / "dupes.db"
    old = sqlite3.connect(str(db_file))
    old.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
        INSERT INTO meta VALUES ('schema_version', '12', '2026-01-01');
        CREATE TABLE generated_audits (
            id TEXT PRIMARY KEY, business_id TEXT NOT NULL, research_run_id TEXT,
            version INTEGER NOT NULL DEFAULT 1, file_path TEXT NOT NULL,
            status TEXT NOT NULL, evidence_snapshot_id TEXT, created_at TEXT NOT NULL,
            quality_checked_at TEXT, quality_checker TEXT, notes TEXT
        );
        INSERT INTO generated_audits (id, business_id, version, file_path, status, created_at)
        VALUES
            ('g1', 'biz_a', 1, '/tmp/a1.pdf', 'qa_passed', '2026-01-01'),
            ('g2', 'biz_a', 1, '/tmp/a2.pdf', 'qa_passed', '2026-01-02'),
            ('g3', 'biz_a', 2, '/tmp/a3.pdf', 'qa_passed', '2026-01-03'),
            ('g4', 'biz_b', 1, '/tmp/b1.pdf', 'qa_passed', '2026-01-01'),
            ('g5', 'biz_b', 1, '/tmp/b2.pdf', 'qa_passed', '2026-01-02');
    """)
    old.commit()
    old.close()

    assert init_db(db_file) == SCHEMA_VERSION
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, business_id, version FROM generated_audits ORDER BY business_id, version"
        )]
        assert len(rows) == 5
        assert {r["id"] for r in rows} == {"g1", "g2", "g3", "g4", "g5"}
        pairs = [(r["business_id"], r["version"]) for r in rows]
        assert len(pairs) == len(set(pairs))
        assert sorted(r["version"] for r in rows if r["business_id"] == "biz_a") == [1, 2, 3]
        assert sorted(r["version"] for r in rows if r["business_id"] == "biz_b") == [1, 2]
        # The unique index is now enforced.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO generated_audits (id, business_id, version, file_path, status, created_at) "
                "VALUES ('g6', 'biz_a', 1, '/tmp/a4.pdf', 'draft', '2026-01-04')"
            )
        conn.rollback()
    finally:
        conn.close()
    # Re-running migration is idempotent and preserves the assigned versions.
    assert init_db(db_file) == SCHEMA_VERSION
    conn = sqlite3.connect(str(db_file))
    try:
        assert conn.execute("SELECT COUNT(*) FROM generated_audits").fetchone()[0] == 5
    finally:
        conn.close()


def test_database_state_persists_across_fresh_connections_and_reinit(tmp_path):
    db_file = tmp_path / "persist.db"
    assert init_db(db_file) == SCHEMA_VERSION
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        "INSERT INTO businesses (id, name, website, status, source, created_at, updated_at) "
        "VALUES ('biz_persist', 'Persist Bakery', 'https://persistbakery.test/', "
        "'qualified', 'test', '2026-01-01', '2026-01-01')"
    )
    conn.commit()
    conn.close()
    # Simulated restart: new independent connection + idempotent migration.
    assert init_db(db_file) == SCHEMA_VERSION
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT name, status FROM businesses WHERE id='biz_persist'"
        ).fetchone()
        assert row is not None
        assert dict(row) == {"name": "Persist Bakery", "status": "qualified"}
    finally:
        conn.close()
