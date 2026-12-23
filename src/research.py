"""Website research — thorough, evidence-based inspection of a business website.

Maps the customer journey, discovers internal pages via links and sitemaps
(including nested sitemap indexes), respects robots.txt and crawl delays,
records access limitations and cross-page contradictions, and captures real
browser screenshots when Playwright is available.

All inspected pages and their content are persisted so findings can be
reproduced and reviewed.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from .config import CONFIG
from .discovery import normalise_domain
from .net import FetchResult, safe_get
from .qualification import is_usable_contact_email
from .repositories import (
    add_evidence,
    add_page_content,
    add_research_run,
    get_contacts_for_business,
    get_latest_page_content,
    get_pages_for_business,
    record_event,
    update_research_run,
    upsert_contact,
    upsert_page,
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
    screenshot_path: Optional[str] = None


@dataclass
class ResearchResult:
    business_id: str
    run_id: str
    pages_inspected: int
    customer_action: Optional[str]  # buy | book | visit | enquire | contact
    pages: list[PageInspection]
    summary: str
    evidence_items: int = 0
    limitations: list[str] = field(default_factory=list)


class BrowserRenderer:
    """Optional Playwright browser renderer with lazy browser reuse.

    If Playwright or a browser is not installed, available is False and callers
    fall back to HTTP while recording the limitation.
    """

    def __init__(self) -> None:
        self._available = self._probe()
        self._playwright = None
        self._browser = None
        self._error: Optional[str] = None

    def _probe(self) -> bool:
        try:
            import playwright  # noqa: F401
            return True
        except Exception:
            self._error = "Playwright Python module not installed"
            return False

    @property
    def available(self) -> bool:
        return self._available

    @property
    def error(self) -> Optional[str]:
        return self._error

    def _ensure_browser(self):
        if self._browser is not None:
            return self._browser
        from playwright.sync_api import sync_playwright
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=True)
        return self._browser

    def render_with_screenshot(
        self,
        url: str,
        screenshot_path: Optional[str] = None,
        timeout_ms: int = 30000,
    ) -> tuple[Optional[str], Optional[str], Optional[str]]:
        """Render a page. Returns (html, final_url, error)."""
        if not self._available:
            return None, None, self._error or "browser rendering unavailable"
        try:
            browser = self._ensure_browser()
            page = browser.new_page()
            try:
                page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
                html = page.content()
                final_url = page.url or url
                if screenshot_path:
                    try:
                        from pathlib import Path
                        Path(screenshot_path).parent.mkdir(parents=True, exist_ok=True)
                        page.screenshot(path=screenshot_path, full_page=True)
                    except Exception:
                        screenshot_path = None
                return html, final_url, None
            finally:
                try:
                    page.close()
                except Exception:
                    pass
        except Exception as exc:
            self._error = f"browser render failed: {exc}"
            return None, None, self._error

    def render(self, url: str, timeout_ms: int = 30000) -> Optional[str]:
        html, _final_url, _error = self.render_with_screenshot(url, timeout_ms=timeout_ms)
        return html

    def close(self) -> None:
        try:
            if self._browser is not None:
                self._browser.close()
        except Exception:
            pass
        try:
            if self._playwright is not None:
                self._playwright.stop()
        except Exception:
            pass
        self._browser = None
        self._playwright = None


def _normalise(url: str) -> str:
    parsed = urlparse(url)
    return urlunparse((
        parsed.scheme or "https",
        parsed.netloc.lower(),
        parsed.path or "/",
        parsed.params,
        parsed.query,
        "",
    ))


def _root_host(host: str) -> str:
    host = (host or "").lower()
    return host[4:] if host.startswith("www.") else host


def _is_internal(url: str, base_host: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
        return _root_host(host) == _root_host(base_host)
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
    text_blob = " ".join(
        p.visible_text + " " + " ".join(link.get("text", "") for link in p.links)
        for p in pages
    ).lower()
    scores: dict[str, int] = {k: 0 for k in _customer_action_keywords()}
    for action, kws in _customer_action_keywords().items():
        for kw in kws:
            scores[action] += text_blob.count(kw)
    if not any(scores.values()):
        return None
    return max(scores, key=scores.get)


def _extract_visible_text(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    text = soup.get_text("\n", strip=True)
    return re.sub(r"\n{2,}", "\n", text)[:20000]


def _extract_headings(html: str) -> list[str]:
    soup = BeautifulSoup(html or "", "html.parser")
    heads = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4"]):
        t = tag.get_text(" ", strip=True)
        if t:
            heads.append(t)
    return heads[:50]


def _extract_links(html: str, base_url: str) -> list[dict]:
    soup = BeautifulSoup(html or "", "html.parser")
    out = []
    seen = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        text = a.get_text(" ", strip=True)
        absolute = urljoin(base_url, href)
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https"):
            continue
        norm = _normalise(absolute)
        if norm in seen:
            continue
        seen.add(norm)
        out.append({"url": absolute, "text": text[:120]})
    return out[:200]


def _is_non_html_response(result: FetchResult, url: str) -> bool:
    """Return True for binary/non-HTML responses that must not be parsed as pages."""
    content_type = (result.content_type or "").split(";")[0].strip().lower()
    if content_type and (
        content_type.startswith(("image/", "audio/", "video/"))
        or content_type in {
            "application/pdf", "application/x-pdf", "application/zip",
            "application/octet-stream", "application/javascript",
            "text/css", "application/json",
        }
    ):
        return True
    head = (result.text or "").lstrip()[:8].lower()
    if head.startswith("%pdf-"):
        return True
    path = urlparse(url).path.lower()
    return path.endswith((
        ".pdf", ".zip", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg",
        ".mp4", ".mp3",
    ))


def _extract_images(html: str, base_url: str) -> list[dict]:
    soup = BeautifulSoup(html or "", "html.parser")
    out = []
    for img in soup.find_all("img"):
        out.append({
            "src": urljoin(base_url, img.get("src", "")),
            "alt": img.get("alt", "") or "",
        })
    return out[:100]


def _discover_sitemap_urls(
    base_url: str,
    fetcher: Optional[Callable[[str], FetchResult]] = None,
) -> list[str]:
    """Fetch /sitemap.xml, following one level of sitemap index, bounded."""
    fetcher = fetcher or safe_get
    parsed = urlparse(base_url)
    root_host = _root_host(parsed.hostname or "")
    sitemap_url = f"{parsed.scheme or 'https'}://{parsed.netloc}/sitemap.xml"
    seen_sitemaps: set[str] = set()
    urls: list[str] = []
    to_fetch = [sitemap_url]
    sitemaps_fetched = 0
    while to_fetch and sitemaps_fetched < 5 and len(urls) < CONFIG.crawl_limit:
        current = to_fetch.pop(0)
        if current in seen_sitemaps:
            continue
        seen_sitemaps.add(current)
        result = fetcher(current)
        sitemaps_fetched += 1
        if not result.ok or not result.text:
            continue
        try:
            root = ElementTree.fromstring(result.text)
        except ElementTree.ParseError:
            continue
        locs = []
        for elem in root.iter():
            tag = elem.tag.split("}")[-1].lower()
            if tag == "loc" and elem.text:
                locs.append(elem.text.strip())
        is_index = root.tag.split("}")[-1].lower() == "sitemapindex" or any(
            (child.tag.split("}")[-1].lower() == "sitemap") for child in list(root)
        )
        if is_index:
            for loc in locs:
                if not loc.startswith(("http://", "https://")):
                    continue
                host = urlparse(loc).hostname or ""
                if _root_host(host) == root_host and loc not in seen_sitemaps:
                    to_fetch.append(loc)
        else:
            for loc in locs:
                if not loc.startswith(("http://", "https://")):
                    continue
                host = urlparse(loc).hostname or ""
                if _root_host(host) == root_host and loc not in urls:
                    urls.append(loc)
                    if len(urls) >= CONFIG.crawl_limit:
                        break
    return urls


def _priority_score(url: str, text: str, customer_action: Optional[str]) -> int:
    """Score a URL for relevance to the customer decision journey."""
    score = 0
    low = (url + " " + text).lower()
    journey_terms = [
        "contact", "about", "services", "service", "products", "product",
        "pricing", "price", "book", "booking", "enquire", "quote",
        "faq", "delivery", "returns", "visit", "location", "hours",
        "menu", "shop", "cart", "checkout",
    ]
    for term in journey_terms:
        if term in low:
            score += 5
    bad = [
        "tag", "category", "author", "feed", "rss", "xml", "wp-json", "?p=",
        "attachment", "wp-login", "logout", "login", "add-to-cart",
    ]
    for term in bad:
        if term in low:
            score -= 10
    return score


class WebsiteResearcher:
    def __init__(self, business_id: str, run_id: str, browser: Optional[BrowserRenderer] = None,
                 fetcher: Optional[Callable[[str], FetchResult]] = None):
        self.business_id = business_id
        self.run_id = run_id
        self.browser = browser or BrowserRenderer()
        self.fetcher = fetcher
        self.pages: list[PageInspection] = []
        self.pages_inspected = 0
        self.limitations: list[str] = []
        self._visited: set[str] = set()
        self._queue: list[tuple[str, int, str]] = []
        self._robots: dict[str, RobotFileParser] = {}
        self._robots_disallow_all: set[str] = set()
        self._evidence_added = 0
        self._fetch_count = 0
        self._contradictions_found = 0

    def _get(self, url: str) -> FetchResult:
        if self.fetcher is not None:
            return self.fetcher(url)
        return safe_get(url, timeout=CONFIG.request_timeout_seconds,
                        headers={"User-Agent": CONFIG.user_agent})

    def _respect_delay(self) -> None:
        if self._fetch_count > 0 and CONFIG.request_delay_seconds > 0:
            time.sleep(CONFIG.request_delay_seconds)
        self._fetch_count += 1

    def _robots_allowed(self, url: str) -> bool:
        if not CONFIG.respect_robots_txt:
            return True
        parsed = urlparse(url)
        host_key = f"{parsed.scheme}://{parsed.netloc}"
        if host_key in self._robots_disallow_all:
            return False
        if host_key not in self._robots:
            robots_url = host_key + "/robots.txt"
            parser = RobotFileParser()
            try:
                result = self._get(robots_url)
                if result.ok and result.text is not None and result.status_code not in (401, 403):
                    parser.parse(result.text.splitlines())
                elif result.status_code in (401, 403):
                    self._robots_disallow_all.add(host_key)
                    self._robots[host_key] = parser
                    return False
                else:
                    parser.allow_all = True
            except Exception:
                parser.allow_all = True
            self._robots[host_key] = parser
        return self._robots[host_key].can_fetch(CONFIG.user_agent, url)

    def run(self, website: str) -> ResearchResult:
        update_research_run(run_id=self.run_id, status="started")
        start_url = website if website.startswith(("http://", "https://")) else "https://" + website
        try:
            self._queue.append((start_url, 0, "homepage"))
            sitemap_urls = _discover_sitemap_urls(
                start_url,
                fetcher=(self.fetcher or (lambda u: safe_get(
                    u, timeout=CONFIG.request_timeout_seconds,
                    headers={"User-Agent": CONFIG.user_agent},
                ))),
            )
            for su in sitemap_urls:
                if su not in self._visited:
                    self._queue.append((su, 1, "sitemap"))

            base_host = urlparse(start_url).hostname or ""
            customer_action: Optional[str] = None

            while self._queue and len(self.pages) < CONFIG.crawl_limit:
                url, depth, source_text = self._queue.pop(0)
                norm = _normalise(url)
                if norm in self._visited:
                    continue
                if depth > CONFIG.crawl_depth:
                    continue
                if not _is_internal(url, base_host):
                    continue
                self._visited.add(norm)

                if not self._robots_allowed(url):
                    limitation = f"Blocked by robots.txt: {url}"
                    self.limitations.append(limitation)
                    self._store_failed_page(url, None, limitation)
                    continue

                page = self._inspect(url, base_host)
                self.pages.append(page)
                if page.html is not None and page.status_code and page.status_code < 400:
                    self.pages_inspected += 1

                if page.html is not None and depth < CONFIG.crawl_depth and _is_internal(page.final_url, base_host):
                    for link in page.links:
                        lurl = link["url"]
                        lnorm = _normalise(lurl)
                        if lnorm in self._visited or lnorm in {_normalise(u) for u, _, _ in self._queue}:
                            continue
                        if not _is_internal(lurl, base_host):
                            continue
                        score = _priority_score(lurl, link["text"], customer_action)
                        if score < -5:
                            continue
                        self._queue.append((lurl, depth + 1, link["text"]))
                    self._queue.sort(
                        key=lambda item: -_priority_score(item[0], item[2], customer_action)
                    )

            customer_action = _infer_customer_action([p for p in self.pages if p.html])
            page_ids: dict[str, str] = {}
            for page in self.pages:
                page_ids[page.url] = self._store_page(page)

            self._check_contradictions(page_ids)
            self._record_observed_contacts()

            limitations = list(dict.fromkeys(self.limitations))
            summary = (
                f"Inspected {self.pages_inspected} pages; primary customer action: "
                f"{customer_action or 'unclear'}"
            )
            if limitations:
                summary += f"; {len(limitations)} access limitation(s)"
            update_research_run(
                run_id=self.run_id,
                status="completed",
                pages_inspected=self.pages_inspected,
                evidence_items=self._evidence_added,
                candidate_issues=0,
            )
            return ResearchResult(
                business_id=self.business_id,
                run_id=self.run_id,
                pages_inspected=self.pages_inspected,
                customer_action=customer_action,
                pages=self.pages,
                summary=summary,
                evidence_items=self._evidence_added,
                limitations=limitations,
            )
        finally:
            try:
                self.browser.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    def _screenshot_path_for(self, url: str) -> str:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        return str(CONFIG.screenshots_dir / f"page_{digest}.png")

    def _inspect(self, url: str, base_host: str) -> PageInspection:
        html: Optional[str] = None
        method = "http"
        rendered = False
        limitation: Optional[str] = None
        final_url = url
        status_code: Optional[int] = None
        screenshot_path: Optional[str] = None

        if self.browser.available:
            shot_target = self._screenshot_path_for(url)
            self._respect_delay()
            try:
                if hasattr(self.browser, "render_with_screenshot"):
                    browser_html, browser_final, browser_error = self.browser.render_with_screenshot(
                        url, shot_target
                    )
                else:
                    browser_html = self.browser.render(url)
                    browser_final, browser_error = url, None
            except Exception as exc:
                browser_html, browser_final, browser_error = None, None, str(exc)
            if browser_html is not None:
                html = browser_html
                final_url = browser_final or url
                method = "browser"
                rendered = True
                # A successful browser navigation yields HTTP 200-equivalent
                # content even though Playwright does not expose status here;
                # without this, pages_inspected undercounts rendered pages.
                status_code = status_code or 200
                # Only accept a screenshot that actually exists on disk.
                try:
                    from pathlib import Path
                    if Path(shot_target).exists():
                        screenshot_path = shot_target
                except Exception:
                    screenshot_path = None
            else:
                limitation = (
                    f"Browser rendering failed ({browser_error or 'unknown error'}); "
                    "falling back to HTTP (JavaScript-rendered content may be missed)"
                )
        else:
            browser_error = getattr(self.browser, "error", None) or "Playwright browser not available"
            limitation = (
                f"JavaScript browser rendering unavailable ({browser_error}); "
                "HTTP-only inspection"
            )

        if html is None:
            self._respect_delay()
            result = self._get(url)
            if not result.ok:
                limitation = result.error or f"HTTP {result.status_code}"
                if limitation.startswith("unsafe:"):
                    limitation = f"Blocked unsafe URL: {limitation}"
                self.limitations.append(f"{url}: {limitation}")
                return PageInspection(
                    url=url, final_url=result.final_url or url, title=None,
                    status_code=result.status_code, method="http", rendered_in_browser=False,
                    html=None, visible_text="", headings=[], links=[], images=[],
                    access_limitation=limitation, screenshot_path=None,
                )
            status_code = result.status_code
            final_url = result.final_url or url
            if not _is_internal(final_url, base_host):
                limitation = f"Redirected off-site to {final_url}; off-site content not inspected"
                self.limitations.append(f"{url}: {limitation}")
                return PageInspection(
                    url=url, final_url=final_url, title=None, status_code=status_code,
                    method="http", rendered_in_browser=False, html=None,
                    visible_text="", headings=[], links=[], images=[],
                    access_limitation=limitation, screenshot_path=None,
                )
            if _is_non_html_response(result, final_url):
                content_type = (result.content_type or "binary").split(";")[0].strip()
                limitation = f"Non-HTML content ({content_type}); content not parsed"
                self.limitations.append(f"{url}: {limitation}")
                return PageInspection(
                    url=url, final_url=final_url, title=None, status_code=status_code,
                    method="http", rendered_in_browser=False, html=None,
                    visible_text="", headings=[], links=[], images=[],
                    access_limitation=limitation, screenshot_path=None,
                )
            html = result.text
        else:
            if not _is_internal(final_url, base_host):
                limitation = f"Redirected off-site to {final_url}; off-site content not inspected"
                self.limitations.append(f"{url}: {limitation}")
                return PageInspection(
                    url=url, final_url=final_url, title=None, status_code=200,
                    method=method, rendered_in_browser=rendered, html=None,
                    visible_text="", headings=[], links=[], images=[],
                    access_limitation=limitation, screenshot_path=None,
                )
            status_code = 200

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

        if limitation:
            self.limitations.append(f"{url}: {limitation}")

        return PageInspection(
            url=url, final_url=final_url, title=title, status_code=status_code,
            method=method, rendered_in_browser=rendered, html=html,
            visible_text=visible_text, headings=headings, links=links,
            images=images, access_limitation=limitation,
            screenshot_path=screenshot_path,
        )

    def _store_failed_page(self, url: str, status_code: Optional[int], limitation: str) -> str:
        page = PageInspection(
            url=url, final_url=url, title=None, status_code=status_code,
            method="http", rendered_in_browser=False, html=None,
            visible_text="", headings=[], links=[], images=[],
            access_limitation=limitation,
        )
        self.pages.append(page)
        return self._store_page(page)

    def _store_page(self, page: PageInspection) -> str:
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
        add_page_content(
            page_id=page_id,
            visible_text=page.visible_text,
            headings=json.dumps(page.headings),
            links=json.dumps(page.links),
            images=json.dumps(page.images),
            screenshot_path=page.screenshot_path,
        )
        return page_id

    def _check_contradictions(self, page_ids: dict[str, str]) -> None:
        """Detect conflicting phone numbers / emails across different pages."""
        emails_by_value: dict[str, set[str]] = {}
        phones_by_value: dict[str, set[str]] = {}
        page_url_by_norm: dict[str, str] = {}
        for page in self.pages:
            if not page.visible_text or page.url not in page_ids:
                continue
            norm = _normalise(page.url)
            page_url_by_norm[norm] = page.final_url or page.url
            for match in re.finditer(
                r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", page.visible_text
            ):
                email = match.group(0).lower().strip(".")
                if email.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                    continue
                emails_by_value.setdefault(email, set()).add(page.url)
            for match in re.finditer(
                r"(?:\+?\d[\d\s().-]{7,}\d)", page.visible_text
            ):
                raw_phone = match.group(0)
                digits = re.sub(r"\D", "", raw_phone)
                if len(digits) < 8 or len(digits) > 15:
                    continue
                phones_by_value.setdefault(digits, set()).add(page.url)

        def record(kind: str, values: dict[str, set[str]]) -> None:
            if len(values) < 2:
                return
            involved_pages = sorted({p for pages in values.values() for p in pages})
            if len(involved_pages) < 2:
                return
            # Only treat as a cross-page contradiction when different pages
            # present different values (not merely multiple numbers on one page).
            if all(len(pages) == 1 for pages in values.values()) and len(values) > 1:
                pass
            else:
                return
            summary_values = ", ".join(sorted(values.keys())[:5])
            observation = (
                f"Multiple different {kind} values appear across pages: {summary_values}. "
                f"Pages: {', '.join(involved_pages[:5])}"
            )
            first_url = involved_pages[0]
            page_id = page_ids.get(first_url)
            if not page_id:
                return
            add_evidence(
                page_id=page_id,
                business_id=self.business_id,
                section="sitewide contact details",
                observation=observation,
                customer_task="Contact the business using consistent details",
                label="confirmed",
                confidence="medium",
                source_url=first_url,
            )
            self._evidence_added += 1
            self._contradictions_found += 1
            self.limitations.append(observation)

        record("phone number", phones_by_value)
        record("email address", emails_by_value)

    def _record_observed_contacts(self) -> None:
        """Persist public email addresses actually observed in inspected pages.

        Research only records addresses already visible on the site (or in
        mailto links); it never guesses or constructs recipient addresses.
        Existing contacts are left untouched and duplicates are avoided.
        """
        existing = {
            (c.get("value") or "").strip().lower()
            for c in get_contacts_for_business(self.business_id)
            if (c.get("channel") or "").lower() == "email"
        }
        seen: dict[str, str] = {}
        for page in self.pages:
            if not page.html and not page.visible_text:
                continue
            candidates: list[str] = []
            if page.html:
                for match in re.finditer(
                    r"mailto:([^\"'?>\s]+)", page.html, re.IGNORECASE
                ):
                    candidates.append(match.group(1))
            for match in re.finditer(
                r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
                page.visible_text or "",
            ):
                candidates.append(match.group(0))
            for candidate in candidates:
                email = candidate.strip().strip(".").lower()
                if email in seen or email in existing:
                    continue
                if email.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                    continue
                if not is_usable_contact_email(email):
                    continue
                seen[email] = page.url
        for email, source_url in list(seen.items())[:10]:
            upsert_contact(
                business_id=self.business_id,
                channel="email",
                value=email,
                source="website_research",
                source_url=source_url,
                verified=False,
            )

    def get_page_map(self) -> dict[str, PageInspection]:
        return {p.url: p for p in self.pages}


def load_inspected_pages(business_id: str) -> list[PageInspection]:
    """Reconstruct PageInspection objects from persisted pages/content for QC."""
    pages = get_pages_for_business(business_id)
    result: list[PageInspection] = []
    for page in pages:
        content = get_latest_page_content(page["id"])
        if content is None:
            content = {}
        def _load_list(key: str) -> list:
            try:
                val = json.loads(content.get(key) or "[]")
                return val if isinstance(val, list) else []
            except Exception:
                return []
        result.append(
            PageInspection(
                url=page["url"],
                final_url=page.get("final_url") or page["url"],
                title=page.get("title"),
                status_code=page.get("status_code"),
                method=page.get("inspection_method") or "http",
                rendered_in_browser=bool(page.get("rendered_in_browser")),
                html=None,
                visible_text=content.get("visible_text") or "",
                headings=_load_list("headings"),
                links=_load_list("links"),
                images=_load_list("images"),
                access_limitation=page.get("access_limitation"),
                screenshot_path=content.get("screenshot_path"),
            )
        )
    return result


def research_business(
    business_id: str,
    website: str,
    browser: Optional[BrowserRenderer] = None,
    run_id: Optional[str] = None,
    fetcher: Optional[Callable[[str], FetchResult]] = None,
) -> ResearchResult:
    if run_id is None:
        run_id = add_research_run(business_id=business_id, status="started")
    researcher = WebsiteResearcher(business_id, run_id, browser=browser, fetcher=fetcher)
    try:
        return researcher.run(website)
    except Exception as exc:
        update_research_run(run_id=run_id, status="failed", error=str(exc))
        record_event("research.failed", f"Research failed for {business_id}: {exc}",
                     entity_type="business", entity_id=business_id)
        raise
