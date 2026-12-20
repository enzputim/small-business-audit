"""Shared test helpers for building realistic fixture data."""
from __future__ import annotations

import json
from typing import Optional

from src import repositories as repo
from src.discovery import CandidateBusiness, ingest_candidates
from src.net import FetchResult


def make_business(
    name: str = "Test Bakery",
    website: str = "https://testbakery.example/",
    industry: str = "bakery",
    location: str = "London",
    country: str = "GB",
    city: str = "London",
    contact_channel: Optional[str] = None,
) -> str:
    return ingest_candidates([
        CandidateBusiness(
            name=name, website=website, industry=industry, location=location,
            country=country, city=city, source="test", source_url=website,
            contact_channel=contact_channel,
        )
    ])[0]


def set_status(bid: str, status: str, **fields):
    repo.update_business_status(bid, status, **fields)


def seed_page(
    bid: str,
    url: str = "https://testbakery.example/",
    visible_text: str = "Welcome to Test Bakery. Fresh bread baked daily. Contact us at hello@testbakery.example or call 020 7946 0958.",
    headings: Optional[list[str]] = None,
    links: Optional[list[dict]] = None,
    title: str = "Test Bakery",
    status_code: int = 200,
) -> str:
    pid = repo.upsert_page(
        business_id=bid, url=url, final_url=url, title=title,
        status_code=status_code, inspection_method="http",
        rendered_in_browser=False,
    )
    repo.add_page_content(
        page_id=pid,
        visible_text=visible_text,
        headings=json.dumps(headings or ["Test Bakery", "Contact"]),
        links=json.dumps(links or []),
        images="[]",
        screenshot_path=None,
    )
    return pid


def seed_evidence_and_fix(
    bid: str,
    pid: str,
    url: str = "https://testbakery.example/",
    observation: Optional[str] = None,
    problem: str = "The contact page lacks a clickable phone number",
    proposed_change: str = "Add a clickable tel: link for the bakery phone number in the contact block",
    status: str = "approved",
) -> dict:
    observation = observation or (
        "The contact block shows an email address but no clickable telephone link."
    )
    eid = repo.add_evidence(
        page_id=pid, business_id=bid, section="contact block",
        observation=observation, customer_task="Call the bakery",
        label="confirmed", confidence="high", source_url=url,
    )
    cid = repo.add_candidate_issue(
        business_id=bid, evidence_id=eid, title=problem,
        description=observation, url=url, section="contact block",
        customer_need="Call the bakery", why_it_matters="Phone enquiries are harder",
        label="confirmed",
    )
    repo.link_candidate_issue_evidence(cid, eid)
    fid = repo.add_fix_recommendation(
        business_id=bid, candidate_issue_id=cid, version=1,
        problem=problem, customer_needs="call the bakery by phone",
        current_difficulty="Visitors cannot tap to call on mobile",
        proposed_change=proposed_change, location="Contact block on the homepage",
        finished_result="A tappable phone number in the contact block",
        implementable_with_existing_tools=True, specialist_help_required=False,
        paid_software_required=False, owner_verification="Click the phone link on mobile",
        status=status,
    )
    return {"evidence_id": eid, "candidate_issue_id": cid, "fix_id": fid, "page_id": pid, "url": url}


def make_ready_business(
    name: str = "Test Bakery",
    website: str = "https://testbakery.example/",
    contact_channel: str = "hello@testbakery.example",
    status: str = "audited",
) -> dict:
    bid = make_business(name=name, website=website, contact_channel=contact_channel)
    set_status(bid, status)
    pid = seed_page(bid, url=website)
    seeded = seed_evidence_and_fix(bid, pid, url=website)
    seeded["business_id"] = bid
    seeded["website"] = website
    seeded["contact_channel"] = contact_channel
    return seeded


class FakeHTTP:
    """URL -> FetchResult/str mapping fetcher used instead of real HTTP."""

    def __init__(self, mapping: dict[str, FetchResult | str | dict]):
        self.mapping = mapping
        self.calls: list[str] = []

    def __call__(self, url: str) -> FetchResult:
        self.calls.append(url)
        if url not in self.mapping:
            return FetchResult(ok=False, status_code=404, url=url, final_url=url, error="HTTP 404")
        value = self.mapping[url]
        if isinstance(value, FetchResult):
            return value
        if isinstance(value, str):
            return FetchResult(ok=True, status_code=200, url=url, final_url=url, text=value)
        return FetchResult(
            ok=bool(value.get("ok", True)),
            status_code=value.get("status_code", 200),
            url=url,
            final_url=value.get("final_url", url),
            text=value.get("text", ""),
            error=value.get("error"),
        )


class NoBrowser:
    available = False
    error = "Playwright not installed (test)"
    def close(self):
        pass


class FakeScreenshotBrowser:
    """Browser renderer that writes a real PNG and returns rendered HTML."""
    available = True
    error = None

    def __init__(self, html: str, png_bytes: bytes):
        self.html = html
        self.png_bytes = png_bytes
        self.calls: list[str] = []
        self.closed = False

    def render_with_screenshot(self, url: str, screenshot_path=None):
        from pathlib import Path
        self.calls.append(url)
        if screenshot_path:
            p = Path(screenshot_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(self.png_bytes)
        return self.html, url, None

    def close(self):
        self.closed = True


def minimal_png() -> bytes:
    # 1x1 transparent PNG
    import base64
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )


class StubClassifier:
    def __init__(self, category: str, confidence: str = "high", reasoning: str = "test classification"):
        self.category = category
        self.confidence = confidence
        self.reasoning = reasoning

    def classify(self, message, business_id: str = ""):
        from src.conversations import Classification
        return Classification(
            category=self.category, confidence=self.confidence,
            reasoning=self.reasoning, excerpt=(message.body or "")[:200],
        )
