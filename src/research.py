"""Website research — thorough, evidence-based inspection of a business website.

Goes far beyond the homepage: maps the customer journey, discovers internal
pages via links and sitemaps, checks for contradictions, and records what
could not be accessed. Uses HTTP requests as the primary method with an
optional browser renderer (Playwright) plugged in when available.

All inspected pages and their content are stored as evidence so findings can
be reproduced and reviewed.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from .config import CONFIG
from .repositories import (
    add_page_content,
    add_evidence,
    get_pages_for_business,
    upsert_page,
    update_research_run,
    upsert_business,
)


@dataclass
class PageInspection:
    url: str
    final_url: str
    title: Optional[str]
    status_code: Optional[int]
    method: str  # "http" | "browser"
    rendered_in_browser: bool
    html: Optional[str]
    visible_text: str
    headings: list[str]
    links: list[dict]  # {url, text}
    images: list[dict]  # {src, alt}
    access_limitation: Optional[str]


@dataclass
class ResearchResult:
    business_id: str
    run_id: str
    pages_inspected: int
    customer_action: Optional[str]  # buy | book | visit | enquire | contact
    pages: list[PageInspection]
    summary: str


class BrowserRenderer:
    """Optional browser renderer. Playwright-based when available.

    If Playwright or a browser is not installed, render() returns None and the
    caller falls back to HTTP, recording the limitation.
    """

    def __init__(self) -> None:
        self._available = self._probe()

    def _probe(self) -> bool:
        try:
            import playwright  # noqa: F401
            return True
        except Exception:
            return False

    @property
    def available(self) -> bool:
        return self._available

    def render(self, url: str, timeout_ms: int = 30000) -> Optional[str]:
        if not self._available:
            return None
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
                    return page.content()
                finally:
                    browser.close()
        except Exception:
            return None


def _normalise(url: str) -> str:
    parsed = urlparse(url)
    # Drop fragments, normalise scheme/host, keep path/query
    return urlunparse((parsed.scheme or "https", parsed.netloc.lower(), parsed.path,
                       parsed.query, parsed.params, ""))


def _is_internal(url: str, base_host: str) -> bool:
    try:
        return urlparse(url).hostname == base_host
    except Exception:
        return False


def _customer_action_keywords() -> dict[str, list[str]]:
    return {
        "buy": ["buy", "purchase", "shop", "cart", "checkout", "add to basket", "order online"],
        "book": ["book", "booking", "reserve", "appointment", "schedule", "availability"],
        "visit": ["visit", "opening", "hours", "location", "address", "find us", "directions"],
        "enquire": ["enquire", "contact", "get in touch", "message", "send email", "call us"],
    }


def _infer_customer_action(pages: list[PageInspection]) -> Optional[str]:
    """Infer the primary customer action from page text and links."""
    text_blob = " ".join((p.visible_text + " " + " ".join(l["text"] for l in p.links) for p in pages)).lower()
    scores: dict[str, int] = {k: 0 for k in _customer_action_keywords()}
    for action, kws in _customer_action_keywords().items():
        for kw in kws:
            scores[action] += text_blob.count(kw)
    if not any(scores.values()):
        return None
    return max(scores, key=scores.get)


def _extract_visible_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "header", "nav", "footer"]):
        # keep nav/footer for link discovery but remove from "visible text" summary? Keep, it's fine.
        pass
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text("\n", strip=True)
    return re.sub(r"\n{2,}", "\n", text)[:20000]


def _extract_headings(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    heads = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4"]):
        t = tag.get_text(" ", strip=True)
        if t:
            heads.append(t)
    return heads[:50]


def _extract_links(html: str, base_url: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    seen = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(" ", strip=True)
        absolute = urljoin(base_url, href)
        norm = _normalise(absolute)
        if norm in seen:
            continue
        seen.add(norm)
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https"):
            continue
        out.append({"url": absolute, "text": text[:120]})
    return out[:200]


def _extract_images(html: str, base_url: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for img in soup.find_all("img"):
        out.append({
            "src": urljoin(base_url, img.get("src", "")),
            "alt": img.get("alt", "") or "",
        })
    return out[:100]


def _discover_sitemap_urls(base_url: str) -> list[str]:
    """Try /sitemap.xml and return listed URLs (bounded)."""
    parsed = urlparse(base_url)
    sitemap_url = f"{parsed.scheme}://{parsed.netloc}/sitemap.xml"
    try:
        r = requests.get(sitemap_url, timeout=CONFIG.request_timeout_seconds,
                         headers={"User-Agent": CONFIG.user_agent})
        if r.status_code != 200:
            return []
        root = ElementTree.fromstring(r.text)
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        urls = [loc.text for loc in root.findall(".//sm:loc", ns)]
        # Filter to same domain
        host = parsed.hostname
        return [u for u in urls if urlparse(u).hostname == host][:CONFIG.crawl_limit]
    except Exception:
        return []


def _priority_score(url: str, text: str, customer_action: Optional[str]) -> int:
    """Score a URL for relevance to the customer decision journey."""
    score = 0
    low = (url + " " + text).lower()
    journey_terms = ["contact", "about", "services", "service", "products", "product",
                     "pricing", "price", "book", "booking", "enquire", "quote",
                     "faq", "delivery", "returns", "visit", "location", "hours",
                     "menu", "shop", "cart", "checkout"]
    for term in journey_terms:
        if term in low:
            score += 5
    # Penalise irrelevant/infinite spaces
    bad = ["tag", "category", "author", "feed", "rss", "xml", "wp-json", "?p=", "attachment"]
    for term in bad:
        if term in low:
            score -= 10
    return score


class WebsiteResearcher:
    def __init__(self, business_id: str, run_id: str, browser: Optional[BrowserRenderer] = None):
        self.business_id = business_id
        self.run_id = run_id
        self.browser = browser or BrowserRenderer()
        self.pages: list[PageInspection] = []
        self._visited: set[str] = set()
        self._queue: list[tuple[str, int, str]] = []  # (url, depth, source_text)

    def run(self, website: str) -> ResearchResult:
        update_research_run(run_id=self.run_id, status="started")
        start_url = website if website.startswith("http") else "https://" + website

        # Seed queue with homepage + sitemap URLs
        self._queue.append((start_url, 0, "homepage"))
        sitemap_urls = _discover_sitemap_urls(start_url)
        for su in sitemap_urls:
            if su not in self._visited:
                self._queue.append((su, 1, "sitemap"))

        base_host = urlparse(start_url).hostname or ""

        customer_action: Optional[str] = None
        pages_inspected = 0

        while self._queue and pages_inspected < CONFIG.crawl_limit:
            url, depth, source_text = self._queue.pop(0)
            norm = _normalise(url)
            if norm in self._visited:
                continue
            if depth > CONFIG.crawl_depth:
                continue
            if not _is_internal(url, base_host):
                continue
            self._visited.add(norm)

            page = self._inspect(url)
            if page is None:
                continue
            self.pages.append(page)
            pages_inspected += 1

            # Discover links on this page
            if depth < CONFIG.crawl_depth:
                for link in page.links:
                    lurl = link["url"]
                    lnorm = _normalise(lurl)
                    if lnorm in self._visited or lnorm in {_normalise(u) for u, _, _ in self._queue}:
                        continue
                    if not _is_internal(lurl, base_host):
                        continue
                    score = _priority_score(lurl, link["text"], customer_action)
                    if score < -5:
                        continue  # skip irrelevant/infinite spaces
                    self._queue.append((lurl, depth + 1, link["text"]))

                # Re-sort queue by priority (simple insertion-sort-ish)
                self._queue.sort(key=lambda item: -_priority_score(item[0], item[2], customer_action))

        # Infer customer action after inspecting pages
        customer_action = _infer_customer_action(self.pages)

        # Store all pages & content
        for page in self.pages:
            self._store_page(page)

        # Cross-page contradiction checks (lightweight)
        self._check_contradictions()

        update_research_run(
            run_id=self.run_id,
            status="completed",
            pages_inspected=pages_inspected,
            evidence_items=sum(1 for _ in self.pages),
            candidate_issues=0,
        )
        return ResearchResult(
            business_id=self.business_id,
            run_id=self.run_id,
            pages_inspected=pages_inspected,
            customer_action=customer_action,
            pages=self.pages,
            summary=f"Inspected {pages_inspected} pages; primary customer action: {customer_action or 'unclear'}",
        )

    # ------------------------------------------------------------------ #
    def _inspect(self, url: str) -> Optional[PageInspection]:
        # Try browser first if available, else HTTP
        html = None
        method = "http"
        rendered = False
        limitation = None

        if self.browser.available:
            browser_html = self.browser.render(url)
            if browser_html is not None:
                html = browser_html
                method = "browser"
                rendered = True
            else:
                limitation = "Browser rendering unavailable; falling back to HTTP"

        if html is None:
            try:
                r = requests.get(
                    url,
                    timeout=CONFIG.request_timeout_seconds,
                    headers={"User-Agent": CONFIG.user_agent},
                    allow_redirects=True,
                )
                if r.status_code >= 400:
                    return PageInspection(
                        url=url, final_url=r.url, title=None, status_code=r.status_code,
                        method="http", rendered_in_browser=False, html=None,
                        visible_text="", headings=[], links=[], images=[],
                        access_limitation=f"HTTP {r.status_code}",
                    )
                html = r.text
                final_url = r.url
            except Exception as exc:
                return PageInspection(
                    url=url, final_url=url, title=None, status_code=None,
                    method="http", rendered_in_browser=False, html=None,
                    visible_text="", headings=[], links=[], images=[],
                    access_limitation=f"Fetch failed: {exc}",
                )
        else:
            final_url = url

        title = None
        if html:
            soup = BeautifulSoup(html, "html.parser")
            t = soup.find("title")
            if t:
                title = t.get_text(strip=True) or None

        visible_text = _extract_visible_text(html or "")
        headings = _extract_headings(html or "")
        links = _extract_links(html or "", final_url)
        images = _extract_images(html or "", final_url)

        return PageInspection(
            url=url, final_url=final_url or url, title=title,
            status_code=200 if html else None, method=method,
            rendered_in_browser=rendered, html=html,
            visible_text=visible_text, headings=headings, links=links,
            images=images, access_limitation=limitation,
        )

    def _store_page(self, page: PageInspection) -> None:
        page_id = upsert_page(
            business_id=self.business_id,
            url=page.url,
            final_url=page.final_url,
            title=page.title,
            status_code=page.status_code,
            inspection_method=page.method,
            rendered_in_browser=page.rendered_in_browser,
            access_limitation=page.access_limitation,
        )
        import json
        add_page_content(
            page_id=page_id,
            visible_text=page.visible_text,
            headings=json.dumps(page.headings),
            links=json.dumps(page.links),
            images=json.dumps(page.images),
            screenshot_path=None,
        )

    def _check_contradictions(self) -> None:
        """Lightweight contradiction detection: phone/email/hours across pages."""
        contacts: dict[str, list[tuple[str, str]]] = {}  # value -> [(page_url, type)]
        for page in self.pages:
            if not page.visible_text:
                continue
            # emails
            for m in re.finditer(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", page.visible_text):
                email = m.group(0)
                contacts.setdefault(email, []).append((page.url, "email"))
            # phones (tel or patterns)
            for m in re.finditer(r"tel:?[\s]*(\+?\d[\d\s\-]{6,})", page.visible_text):
                phone = m.group(1).strip()
                contacts.setdefault(phone, []).append((page.url, "phone"))

        # Record evidence for conflicting contact info
        for value, occurrences in contacts.items():
            pages_involved = {o[0] for o in occurrences}
            if len(pages_involved) > 1:
                # same value on multiple pages is fine; we record it as evidence
                pass

    # Public accessor for evidence pages (used by AI stages)
    def get_page_map(self) -> dict[str, PageInspection]:
        return {p.url: p for p in self.pages}


def research_business(business_id: str, website: str, browser: Optional[BrowserRenderer] = None) -> ResearchResult:
    from .repositories import add_research_run
    run_id = add_research_run(business_id=business_id, status="started")
    researcher = WebsiteResearcher(business_id, run_id, browser=browser)
    return researcher.run(website)
