"""Business discovery — finds genuinely suitable small businesses from public sources.

Discovery never fabricates businesses or contact information. It fetches
operator-configured public directory/association sources and, when enabled,
public web search results. Placeholder sources (example.com etc.) are rejected.
In offline/test mode discovery performs no live requests and says so explicitly.

Deduplication is by normalised registrable domain (including multi-part TLDs
such as ``.co.uk``), business identity, and existing database records.
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from typing import Callable, Iterable, Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .config import CONFIG
from .net import is_placeholder_url, safe_get
from .repositories import (
    add_business_source,
    add_identity,
    get_business_by_domain,
    get_business_by_website,
    list_businesses,
    record_event,
    upsert_business,
)

# Common multi-part public suffixes. Not a full PSL replacement, but prevents
# collapsing foo.co.uk / bar.com.au to just "co.uk" / "com.au".
_MULTI_PART_SUFFIXES = {
    "co.uk", "org.uk", "me.uk", "ac.uk", "gov.uk", "ltd.uk", "plc.uk", "net.uk",
    "sch.uk", "com.au", "net.au", "org.au", "edu.au", "gov.au", "co.nz", "net.nz",
    "org.nz", "co.za", "org.za", "com.br", "com.mx", "co.jp", "ne.jp", "or.jp",
    "com.sg", "co.in", "com.tr", "com.cn", "com.hk", "com.tw",
}

_SKIP_HOST_SUBSTRINGS = (
    "facebook.com", "instagram.com", "twitter.com", "x.com", "linkedin.com",
    "youtube.com", "tiktok.com", "pinterest.com",
    "yelp.com", "yelp.co.uk", "tripadvisor.", "trustpilot.",
    "yellowpages.", "yell.com", "thomsonlocal.", "freeindex.",
    "manta.com", "bloomberg.com", "wikipedia.org", "google.com", "bing.com",
    "duckduckgo.com", "apple.com", "maps.google.",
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
    """Return the registrable domain lowercased, without scheme/www/port.

    Handles multi-part public suffixes such as ``.co.uk`` correctly.
    """
    if not website:
        return ""
    try:
        raw = website.strip()
        host = urlparse(raw if "://" in raw else "http://" + raw).hostname or ""
    except Exception:
        host = website
    host = host.lower().strip().strip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host:
        return host
    # IP addresses are returned unchanged.
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host):
        return host
    parts = host.split(".")
    if len(parts) >= 3:
        last_two = ".".join(parts[-2:])
        if last_two in _MULTI_PART_SUFFIXES or (
            len(parts[-1]) == 2 and parts[-2] in {
                "co", "com", "org", "net", "ac", "gov", "edu", "ltd", "plc", "sch",
            }
        ):
            return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def discovery_mode() -> str:
    """Describe whether discovery will make live requests or is offline/test."""
    if CONFIG.discovery_offline:
        return "offline"
    return "live"


def _fetch(url: str, timeout: Optional[int] = None) -> Optional[str]:
    timeout = timeout or CONFIG.request_timeout_seconds
    result = safe_get(url, timeout=timeout, headers={"User-Agent": CONFIG.user_agent})
    if not result.ok:
        return None
    return result.text


def _links_from_html(html: str, base_url: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    links: list[tuple[str, str]] = []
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
    html: str,
    base_url: str,
    industry: str,
    location: str,
    *,
    source_name: str = "directory",
) -> list[CandidateBusiness]:
    """Extract business name + external website links from a directory page."""
    candidates: list[CandidateBusiness] = []
    base_host = (urlparse(base_url).hostname or "").lower()
    seen: set[str] = set()
    for absolute, text in _links_from_html(html, base_url):
        parsed = urlparse(absolute)
        host = (parsed.hostname or "").lower()
        if not host or host == base_host:
            continue
        if is_placeholder_url(absolute):
            continue
        if any(s in host for s in _SKIP_HOST_SUBSTRINGS):
            continue
        domain = normalise_domain(absolute)
        if not domain or domain in seen:
            continue
        name = (text or "").strip()
        if len(name) < 2 or len(name) > 120:
            name = domain
        seen.add(domain)
        candidates.append(
            CandidateBusiness(
                name=name,
                website=absolute,
                industry=industry,
                location=location,
                country=CONFIG.discovery_countries[0] if CONFIG.discovery_countries else "",
                city=location,
                source=source_name,
                source_url=base_url,
            )
        )
    return candidates


class DiscoverySource:
    """A single operator-configured public source of business candidates."""

    def __init__(self, name: str, url: str, industry: str, location: str,
                 country: Optional[str] = None, source_type: str = "directory"):
        self.name = name
        self.url = url
        self.industry = industry
        self.location = location
        self.country = country if country is not None else (
            CONFIG.discovery_countries[0] if CONFIG.discovery_countries else ""
        )
        self.source_type = source_type

    def fetch_candidates(self) -> list[CandidateBusiness]:
        if CONFIG.discovery_offline:
            record_event(
                "discovery.offline",
                f"Discovery source skipped in offline mode: {self.name}",
                entity_type="source",
                entity_id=self.name,
            )
            return []
        html = _fetch(self.url)
        if html is None:
            record_event(
                "discovery.source_failed",
                f"Could not fetch {self.name}: {self.url}",
                entity_type="source",
                entity_id=self.name,
            )
            return []
        candidates = _extract_businesses_from_directory(
            html, self.url, self.industry, self.location, source_name=self.source_type
        )
        for candidate in candidates:
            if self.country:
                candidate.country = self.country
        return candidates


def default_sources() -> list[DiscoverySource]:
    """Return operator-configured discovery sources.

    Configure ``AUDIT_DISCOVERY_SOURCES`` as a JSON list of objects:
    ``[{"name": "...", "url": "https://...", "industry": "bakery",
        "location": "London", "country": "GB"}]``
    (plain URL strings are also accepted using the first configured
    industry/city). No example/placeholder sources are ever generated.
    """
    raw = (CONFIG.discovery_sources_json or "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        record_event(
            "discovery.config_error",
            f"AUDIT_DISCOVERY_SOURCES is not valid JSON: {exc}",
        )
        return []
    if not isinstance(parsed, list):
        record_event("discovery.config_error", "AUDIT_DISCOVERY_SOURCES must be a JSON list")
        return []
    default_industry = CONFIG.discovery_industries[0] if CONFIG.discovery_industries else ""
    default_city = CONFIG.discovery_cities[0] if CONFIG.discovery_cities else ""
    sources: list[DiscoverySource] = []
    for index, item in enumerate(parsed):
        if isinstance(item, str):
            obj = {"url": item}
        elif isinstance(item, dict):
            obj = item
        else:
            record_event("discovery.config_error", f"Ignored invalid source entry at index {index}")
            continue
        url = str(obj.get("url") or "").strip()
        parsed_url = urlparse(url)
        if parsed_url.scheme not in ("http", "https") or not parsed_url.hostname:
            record_event(
                "discovery.source_rejected",
                f"Rejected discovery source with invalid/non-http URL: {url or '(empty)'}",
            )
            continue
        if is_placeholder_url(url):
            record_event(
                "discovery.source_rejected_placeholder",
                f"Rejected placeholder discovery source: {url}",
                entity_type="source",
                entity_id=str(obj.get("name") or url),
            )
            continue
        name = str(obj.get("name") or parsed_url.hostname)
        industry = str(obj.get("industry") or default_industry)
        location = str(obj.get("location") or default_city)
        country = obj.get("country")
        # Only immediate host unless explicitly configured? Keep configurable.
        sources.append(
            DiscoverySource(
                name=name,
                url=url,
                industry=industry,
                location=location,
                country=str(country) if country is not None else None,
                source_type=str(obj.get("type") or "directory"),
            )
        )
    return sources


def _is_placeholder_url(url: str) -> bool:
    return is_placeholder_url(url)


def discover(
    limit: Optional[int] = None,
    *,
    use_web_search: Optional[bool] = None,
    sources: Optional[list[DiscoverySource]] = None,
    search_fn: Optional[Callable[[str], list[dict]]] = None,
    web_search_limit_fn: Optional[Callable[..., list["CandidateBusiness"]]] = None,
) -> list[CandidateBusiness]:
    """Run discovery across configured sources and optional web search.

    Returns new candidate businesses not already known in the database.
    """
    limit = CONFIG.max_new_prospects_per_run if limit is None else max(0, limit)
    if CONFIG.discovery_offline:
        record_event(
            "discovery.offline",
            "Discovery skipped: offline/test mode is enabled (no live requests made).",
        )
        return []

    if use_web_search is None:
        use_web_search = CONFIG.discovery_web_search_enabled
    source_list = sources if sources is not None else default_sources()
    seen_domains = {
        normalise_domain(b["website"]) for b in list_businesses() if b.get("website")
    }
    candidates: list[CandidateBusiness] = []

    for source in source_list:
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
            if not cand.website or urlparse(cand.website).scheme not in ("http", "https"):
                continue
            if is_placeholder_url(cand.website):
                continue
            domain = normalise_domain(cand.website)
            if not domain or domain in seen_domains:
                continue
            seen_domains.add(domain)
            candidates.append(cand)

    if use_web_search and len(candidates) < limit:
        try:
            web_found = search_web_discovery(
                limit=max(0, limit - len(candidates)),
                search_fn=search_fn or _search_bing,
            )
        except Exception as exc:  # pragma: no cover - network defensive
            record_event(
                "discovery.web_search_error",
                f"Web search errored: {exc}",
            )
            web_found = []
        for cand in web_found:
            if len(candidates) >= limit:
                break
            if not cand.website or is_placeholder_url(cand.website):
                continue
            domain = normalise_domain(cand.website)
            if not domain or domain in seen_domains:
                continue
            seen_domains.add(domain)
            candidates.append(cand)

    record_event(
        "discovery.run",
        f"Discovered {len(candidates)} candidate businesses "
        f"from {len(source_list)} configured sources"
        + (" + web search" if use_web_search else ""),
    )
    return candidates


def ingest_candidates(candidates: Iterable[CandidateBusiness]) -> list[str]:
    """Persist newly discovered candidates as 'new' businesses.

    Deduplicates by normalised domain identity as well as exact website.
    """
    created: list[str] = []
    for cand in candidates:
        website = (cand.website or "").strip()
        if not website:
            continue
        if "://" not in website:
            website = "https://" + website
        try:
            parsed_website = urlparse(website)
            scheme = parsed_website.scheme.lower()
            hostname = parsed_website.hostname
            parsed_website.port  # validates malformed/non-numeric ports
        except (ValueError, UnicodeError):
            continue
        if scheme not in ("http", "https") or not hostname:
            record_event(
                "business.rejected_invalid_website",
                f"Rejected candidate with unsafe/invalid website scheme: {website}",
            )
            continue
        domain = normalise_domain(website)
        if not domain:
            continue
        existing = get_business_by_domain(domain) or get_business_by_website(website)
        if existing:
            add_business_source(
                existing["id"],
                cand.source,
                cand.source_url,
                fact=f"Discovered as {cand.name} ({cand.industry}, {cand.location})",
            )
            add_identity(existing["id"], "domain", domain)
            continue
        bid = upsert_business(
            name=cand.name,
            website=website,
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
        add_identity(bid, "domain", domain)
        add_business_source(
            bid, cand.source, cand.source_url,
            fact=f"Initial discovery: {cand.name}",
        )
        created.append(bid)
        record_event(
            "business.discovered",
            f"Discovered {cand.name}",
            entity_type="business",
            entity_id=bid,
        )
    return created


# --------------------------------------------------------------------------- #
# Web-search discovery (public search results treated as untrusted leads)
# --------------------------------------------------------------------------- #
def _decode_bing_redirect(href: str) -> str:
    if "bing.com/ck/a" not in href:
        return href
    match = re.search(r"[?&]u=([^&]+)", href)
    if not match:
        return href
    encoded = match.group(1)
    if encoded.startswith("a1"):
        encoded = encoded[2:]
    try:
        decoded = base64.urlsafe_b64decode(encoded + "==").decode("utf-8", errors="replace")
        if decoded.startswith(("http://", "https://")):
            return decoded
    except Exception:
        pass
    return href


def _search_bing(query: str, timeout: Optional[int] = None) -> list[dict]:
    """Search Bing HTML for public results ({title, url, snippet}).

    If Bing returns a non-200 page or cannot be fetched, returns [] and records
    an event — it never invents results.
    """
    timeout = timeout or CONFIG.request_timeout_seconds
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        "Accept-Language": "en-GB,en;q=0.9",
    }
    result = safe_get(
        "https://www.bing.com/search?q=" + query.replace(" ", "+"),
        timeout=timeout,
        headers=headers,
    )
    if not result.ok:
        record_event(
            "discovery.search_failed",
            f"Bing search failed ({result.status_code or result.error}) for query: {query}",
        )
        return []
    soup = BeautifulSoup(result.text or "", "html.parser")
    results: list[dict] = []
    for li in soup.select("li.b_algo")[:10]:
        a = li.find("a", href=True)
        if not a:
            continue
        title = a.get_text(" ", strip=True)
        url = _decode_bing_redirect(a["href"])
        snippet_el = li.find("p")
        snippet = snippet_el.get_text(" ", strip=True) if snippet_el else ""
        if title and url and url.startswith(("http://", "https://")):
            results.append({"title": title, "url": url, "snippet": snippet})
    return results


def _looks_like_business_website(url: str, title: str, snippet: str) -> bool:
    """Heuristic: does this look like a small business website (not a directory/social)?"""
    if not url.startswith(("http://", "https://")):
        return False
    if is_placeholder_url(url):
        return False
    if any(ext in url.lower() for ext in (".pdf", ".jpg", ".png", ".zip", ".doc", ".svg")):
        return False
    host = (urlparse(url).hostname or "").lower()
    if any(s in host for s in _SKIP_HOST_SUBSTRINGS):
        return False
    return True


def search_web_discovery(
    limit: Optional[int] = None,
    *,
    search_fn: Optional[Callable[[str], list[dict]]] = None,
) -> list[CandidateBusiness]:
    """Discover businesses across the web via configured search results."""
    limit = CONFIG.max_new_prospects_per_run if limit is None else max(0, limit)
    if CONFIG.discovery_offline:
        record_event(
            "discovery.offline",
            "Web search skipped: offline/test mode is enabled (no live requests made).",
        )
        return []
    search_fn = search_fn or _search_bing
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
                results = search_fn(query) or []
                for res in results:
                    if len(candidates) >= limit:
                        break
                    url = str(res.get("url") or "").strip()
                    if not url:
                        continue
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
        f"Discovered {len(candidates)} candidates from web search",
    )
    return candidates
