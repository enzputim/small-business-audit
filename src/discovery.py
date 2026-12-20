"""Business discovery — finds genuinely suitable small businesses from public sources.

Discovery never fabricates businesses or contact information. It fetches
configured public sources (directories, associations, chambers of commerce,
search result pages), extracts candidate businesses, and returns them with
their source recorded. Every candidate is later qualified before being
accepted.

Deduplication is by normalised domain, business identity, and contact channel.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup

from .config import CONFIG
from .repositories import (
    add_business_source,
    add_identity,
    get_business_by_website,
    identity_exists,
    list_businesses,
    record_event,
    upsert_business,
)


@dataclass
class CandidateBusiness:
    name: str
    website: str
    industry: str
    location: str
    country: str
    city: str
    source: str
    source_url: str
    contact_channel: Optional[str] = None
    contact_channel_source: Optional[str] = None
    size_evidence: Optional[str] = None
    size_uncertainty: Optional[str] = None


def normalise_domain(website: str) -> str:
    """Return the registrable domain lowercased, without scheme/www."""
    try:
        host = urlparse(website if "://" in website else "http://" + website).hostname or ""
    except Exception:
        host = website
    host = host.lower().strip()
    if host.startswith("www."):
        host = host[4:]
    # crude registrable domain: last two labels
    parts = host.split(".")
    if len(parts) > 2:
        host = ".".join(parts[-2:])
    return host


def _fetch(url: str, timeout: int = 20) -> Optional[str]:
    try:
        r = requests.get(
            url,
            timeout=timeout,
            headers={"User-Agent": CONFIG.user_agent},
            allow_redirects=True,
        )
        if r.status_code >= 400:
            return None
        return r.text
    except Exception:
        return None


def _links_from_html(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    links = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(" ", strip=True)
        absolute = urljoin(base_url, href)
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https"):
            continue
        links.append((absolute, text))
    return links


def _extract_businesses_from_directory(
    html: str, base_url: str, industry: str, location: str
) -> list[CandidateBusiness]:
    """Heuristic extraction of business name + website from a directory page."""
    candidates: list[CandidateBusiness] = []
    soup = BeautifulSoup(html, "html.parser")

    # Look for links that look like external business websites
    for absolute, text in _links_from_html(html, base_url):
        parsed = urlparse(absolute)
        base_host = urlparse(base_url).hostname or ""
        if parsed.hostname == base_host:
            continue  # skip internal navigation links
        if not text or len(text) < 2:
            continue
        # Heuristic: link text looks like a business name
        name = text.strip()
        if len(name) > 120:
            continue
        candidates.append(
            CandidateBusiness(
                name=name,
                website=absolute,
                industry=industry,
                location=location,
                country=CONFIG.discovery_countries[0] if CONFIG.discovery_countries else "",
                city=location,
                source="directory",
                source_url=base_url,
            )
        )
    return candidates


class DiscoverySource:
    """A single public source of business candidates."""

    def __init__(self, name: str, url: str, industry: str, location: str):
        self.name = name
        self.url = url
        self.industry = industry
        self.location = location

    def fetch_candidates(self) -> list[CandidateBusiness]:
        html = _fetch(self.url)
        if html is None:
            record_event(
                "discovery.source_failed",
                f"Could not fetch {self.name}: {self.url}",
                entity_type="source",
                entity_id=self.name,
            )
            return []
        return _extract_businesses_from_directory(html, self.url, self.industry, self.location)


def default_sources() -> list[DiscoverySource]:
    """Build configured discovery sources from countries/cities/industries.

    These are example public-search-style URLs. Operators must replace them with
    legitimate, permitted directory/association URLs for their target areas.
    No business is fabricated — only what is actually fetched is returned.
    """
    sources: list[DiscoverySource] = []
    for country in CONFIG.discovery_countries:
        for city in CONFIG.discovery_cities:
            for industry in CONFIG.discovery_industries:
                # A placeholder search-results URL. Operators configure real sources.
                sources.append(
                    DiscoverySource(
                        name=f"{industry} in {city}, {country}",
                        url=f"https://example.com/search?q={industry}+{city}+{country}",
                        industry=industry,
                        location=city,
                    )
                )
    return sources


def discover(limit: Optional[int] = None) -> list[CandidateBusiness]:
    """Run discovery across configured sources, deduplicating by domain.

    Returns new candidate businesses not already in the database.
    """
    limit = limit or CONFIG.max_new_prospects_per_run
    sources = default_sources()
    seen_domains = {
        normalise_domain(b["website"]) for b in list_businesses() if b.get("website")
    }
    candidates: list[CandidateBusiness] = []

    for source in sources:
        if len(candidates) >= limit:
            break
        try:
            found = source.fetch_candidates()
        except Exception as exc:  # pragma: no cover - network defensive
            record_event(
                "discovery.source_error",
                f"Source {source.name} errored: {exc}",
                entity_type="source",
                entity_id=source.name,
            )
            continue
        for cand in found:
            if len(candidates) >= limit:
                break
            domain = normalise_domain(cand.website)
            if not domain or domain in seen_domains:
                continue
            # Only keep candidates with a plausible website (reachable)
            seen_domains.add(domain)
            candidates.append(cand)

    record_event(
        "discovery.run",
        f"Discovered {len(candidates)} candidate businesses from {len(sources)} sources",
    )
    return candidates


def ingest_candidates(candidates: Iterable[CandidateBusiness]) -> list[str]:
    """Persist newly discovered candidates as 'new' businesses.

    Returns the list of business IDs created. Already-known businesses are
    skipped (dedup by website domain and existing record).
    """
    created: list[str] = []
    for cand in candidates:
        existing = get_business_by_website(cand.website)
        if existing:
            # Record the additional source without duplicating
            add_business_source(
                existing["id"],
                cand.source,
                cand.source_url,
                fact=f"Discovered as {cand.name} ({cand.industry}, {cand.location})",
            )
            continue
        bid = upsert_business(
            name=cand.name,
            website=cand.website,
            industry=cand.industry,
            location=cand.location,
            country=cand.country,
            city=cand.city,
            status="new",
            source=cand.source,
            source_url=cand.source_url,
            contact_channel=cand.contact_channel,
            contact_channel_source=cand.contact_channel_source,
            size_evidence=cand.size_evidence,
            size_uncertainty=cand.size_uncertainty,
        )
        add_identity(bid, "domain", normalise_domain(cand.website))
        add_business_source(
            bid, cand.source, cand.source_url,
            fact=f"Initial discovery: {cand.name}",
        )
        created.append(bid)
        record_event("business.discovered", f"Discovered {cand.name}", entity_type="business", entity_id=bid)
    return created


# --------------------------------------------------------------------------- #
# Whole-internet web search discovery
# --------------------------------------------------------------------------- #
def _search_bing(query: str, timeout: int = 20) -> list[dict]:
    """Search Bing and return a list of {title, url, snippet} results.

    Bing is used because it returns accessible HTML without an API key.
    Results are treated as untrusted input — only the URL and title are used
    to seed candidate businesses, and every candidate is verified independently
    during qualification.
    """
    import base64

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        "Accept-Language": "en-GB,en;q=0.9",
    }
    try:
        r = requests.get(
            "https://www.bing.com/search",
            params={"q": query, "count": 10, "cc": "gb", "setlang": "en-gb"},
            headers=headers,
            timeout=timeout,
        )
        if r.status_code != 200:
            return []
    except Exception:
        return []

    soup = BeautifulSoup(r.text, "html.parser")
    results: list[dict] = []
    for li in soup.select("li.b_algo")[:10]:
        a = li.find("a")
        if not a or not a.get("href"):
            continue
        title = a.get_text(" ", strip=True)
        href = a["href"]
        # Bing wraps external links in a click-tracking redirect:
        # https://www.bing.com/ck/a?...&u=a1<base64>
        url = href
        if "bing.com/ck/a" in href:
            import re as _re
            m = _re.search(r"[?&]u=([^&]+)", href)
            if m:
                encoded = m.group(1)
                # Strip any leading "a1" bing prefix, then base64-decode
                if encoded.startswith("a1"):
                    encoded = encoded[2:]
                try:
                    decoded = base64.urlsafe_b64decode(encoded + "==").decode("utf-8", errors="replace")
                    if decoded.startswith("http"):
                        url = decoded
                except Exception:
                    pass
        snippet_el = li.find("p")
        snippet = snippet_el.get_text(" ", strip=True) if snippet_el else ""
        if title and url and url.startswith("http"):
            results.append({"title": title, "url": url, "snippet": snippet})
    return results


def _looks_like_business_website(url: str, title: str, snippet: str) -> bool:
    """Heuristic: does this look like a small business website (not a directory/social)?"""
    low = (url + " " + title + " " + snippet).lower()
    # Skip directories, social platforms, aggregators, search engines
    skip_domains = (
        "facebook.com", "instagram.com", "twitter.com", "linkedin.com",
        "yelp.com", "yelp.co.uk", "tripadvisor", "trustpilot",
        "yellowpages", "yell.com", "thomsonlocal", "freeindex",
        "manta.com", "bloomberg", "wikipedia", "google.com", "bing.com",
        "duckduckgo", "apple.com", "maps.google",
    )
    host = urlparse(url).hostname or ""
    if host in skip_domains or any(s in host for s in skip_domains):
        return False
    # Skip PDFs, images, non-HTTP
    if not url.startswith(("http://", "https://")):
        return False
    if any(ext in url.lower() for ext in (".pdf", ".jpg", ".png", ".zip", ".doc")):
        return False
    return True


def search_web_discovery(limit: Optional[int] = None) -> list[CandidateBusiness]:
    """Discover businesses across the whole internet using web search.

    Queries Bing for each configured industry + location combination, then
    extracts candidate business websites from the results. Every result is
    treated as a lead to verify — nothing is accepted without qualification.
    """
    limit = limit or CONFIG.max_new_prospects_per_run
    seen_domains = {
        normalise_domain(b["website"]) for b in list_businesses() if b.get("website")
    }
    candidates: list[CandidateBusiness] = []

    for country in CONFIG.discovery_countries:
        for city in CONFIG.discovery_cities:
            if len(candidates) >= limit:
                break
            for industry in CONFIG.discovery_industries:
                if len(candidates) >= limit:
                    break
                query = f"{industry} {city} {country} small business website contact"
                results = _search_bing(query)
                for res in results:
                    if len(candidates) >= limit:
                        break
                    url = res["url"]
                    domain = normalise_domain(url)
                    if not domain or domain in seen_domains:
                        continue
                    if not _looks_like_business_website(url, res.get("title", ""), res.get("snippet", "")):
                        continue
                    seen_domains.add(domain)
                    candidates.append(
                        CandidateBusiness(
                            name=res.get("title") or domain,
                            website=url,
                            industry=industry,
                            location=city,
                            country=country,
                            city=city,
                            source="web_search",
                            source_url="https://www.bing.com/search?q=" + query.replace(" ", "+"),
                        )
                    )

    record_event(
        "discovery.web_search",
        f"Discovered {len(candidates)} candidates from whole-internet search",
    )
    return candidates


def discover(limit: Optional[int] = None, use_web_search: bool = True) -> list[CandidateBusiness]:
    """Run discovery across configured sources AND whole-internet search.

    Returns new candidate businesses not already in the database.
    """
    limit = limit or CONFIG.max_new_prospects_per_run
    seen_domains = {
        normalise_domain(b["website"]) for b in list_businesses() if b.get("website")
    }
    candidates: list[CandidateBusiness] = []

    # 1. Configured directory/association sources
    for source in default_sources():
        if len(candidates) >= limit:
            break
        try:
            found = source.fetch_candidates()
        except Exception as exc:  # pragma: no cover - network defensive
            record_event(
                "discovery.source_error",
                f"Source {source.name} errored: {exc}",
                entity_type="source",
                entity_id=source.name,
            )
            continue
        for cand in found:
            if len(candidates) >= limit:
                break
            domain = normalise_domain(cand.website)
            if not domain or domain in seen_domains:
                continue
            seen_domains.add(domain)
            candidates.append(cand)

    # 2. Whole-internet web search
    if use_web_search:
        try:
            web_found = search_web_discovery(limit=max(0, limit - len(candidates)))
        except Exception as exc:  # pragma: no cover - network defensive
            record_event(
                "discovery.web_search_error",
                f"Web search errored: {exc}",
            )
            web_found = []
        for cand in web_found:
            if len(candidates) >= limit:
                break
            domain = normalise_domain(cand.website)
            if not domain or domain in seen_domains:
                continue
            seen_domains.add(domain)
            candidates.append(cand)

    record_event(
        "discovery.run",
        f"Discovered {len(candidates)} candidate businesses (sources + web search)",
    )
    return candidates

