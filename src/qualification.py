"""Business qualification — decides whether a discovered business is a suitable prospect.

Criteria follow BUSINESS_FINDER.md:
- Plausibly small and independent (not a chain/corporation)
- Meaningful website with a real customer journey
- Legitimate public business contact channel
- Not already effective / no purely cosmetic issues

Rejected businesses are kept in the database with reasons so they are not
repeatedly rediscovered.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlparse

import requests

from .config import CONFIG
from .repositories import (
    add_business_source,
    get_business,
    record_event,
    upsert_business,
)

CHAIN_INDICATORS = (
    "ltd", "plc", "inc", "corp", "corporation", "group", "holdings",
    "coffee", "salon", "clinic",  # generic, used only as weak signals combined with other evidence
)
# Strong corporate/chain signals that suggest NOT small & independent
STRONG_CHAIN_SIGNALS = (
    "plc", "holdings", "group limited", "international", "worldwide",
    "franchise", "chain",
)


@dataclass
class QualificationResult:
    business_id: str
    accepted: bool
    confidence: str  # high | medium | low
    reason: str
    rejected_reason: Optional[str] = None


def _looks_like_chain(name: str, website: str, industry: str) -> bool:
    text = f"{name} {website} {industry}".lower()
    return any(s in text for s in STRONG_CHAIN_SIGNALS)


def _website_reachable(website: str, timeout: int = 15) -> tuple[bool, Optional[int], Optional[str]]:
    """Returns (reachable, status_code, final_url)."""
    try:
        r = requests.get(
            website,
            timeout=timeout,
            headers={"User-Agent": CONFIG.user_agent},
            allow_redirects=True,
        )
        return r.status_code < 400, r.status_code, r.url
    except Exception:
        return False, None, None


def _find_public_contact(html: str, base_url: str) -> Optional[str]:
    """Heuristically find a public business contact channel (mailto: or contact page)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith("mailto:"):
            email = href[7:].split("?")[0]
            if email and "@" in email:
                return email
    # Look for a contact page link
    for a in soup.find_all("a", href=True):
        href = a["href"].lower()
        text = a.get_text(" ", strip=True).lower()
        if "contact" in href or "contact" in text:
            return urljoin(base_url, a["href"])
    return None


def qualify(business_id: str, fetch_homepage: bool = True) -> QualificationResult:
    """Qualify a single business record. Returns the qualification result."""
    biz = get_business(business_id)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")

    name = biz["name"]
    website = biz["website"]
    industry = biz.get("industry") or ""
    location = biz.get("location") or ""

    reasons: list[str] = []

    # 1. Reject chains / corporations
    if _looks_like_chain(name, website, industry):
        return _reject(biz, "business appears to be a chain or corporation, not small & independent", "low")

    # 2. Website must be reachable
    reachable, status_code, final_url = (False, None, None)
    if fetch_homepage:
        reachable, status_code, final_url = _website_reachable(website)
    if not reachable:
        return _reject(biz, f"website not reachable (status {status_code})", "low")

    # 3. Fetch homepage to look for contact channel and small/independent evidence
    html = None
    if reachable and final_url:
        try:
            r = requests.get(
                final_url,
                timeout=CONFIG.request_timeout_seconds,
                headers={"User-Agent": CONFIG.user_agent},
            )
            html = r.text
        except Exception:
            html = None

    contact_channel = None
    contact_source = None
    if html:
        contact_channel = _find_public_contact(html, final_url)
        contact_source = final_url

    # 4. Must have a legitimate public contact channel
    if not contact_channel:
        return _reject(biz, "no legitimate public business contact channel found", "low")

    # 5. Small / independent evidence (weak, stated with uncertainty)
    size_evidence = None
    size_uncertainty = "Single location not independently verifiable from public sources"
    # Indicators: a physical address, named owner, local phone, independent branding
    has_address = bool(re.search(r"\b\d+\s+[A-Za-z]", html or ""))
    has_phone = bool(re.search(r"tel:", html or ""))
    if has_address or has_phone:
        size_evidence = "public address or phone listed on website"
        size_uncertainty = None

    confidence = "medium"
    if size_evidence and contact_channel:
        confidence = "medium"
    else:
        confidence = "low"

    # Accept
    with __import__("src.repositories", fromlist=["transaction"]).transaction() as conn:
        from .repositories import upsert_business as _ub
        _ub(
            id=biz["id"],
            name=name,
            website=website,
            industry=industry,
            location=location,
            status="qualified",
            qualification_confidence=confidence,
            qualification_reason="; ".join(reasons) if reasons else "Meets basic qualification criteria",
            source=biz.get("source", ""),
            source_url=biz.get("source_url"),
            contact_channel=contact_channel,
            contact_channel_verified=bool(contact_channel),
            contact_channel_source=contact_source,
            platform=None,
            platform_verified=False,
            size_evidence=size_evidence,
            size_uncertainty=size_uncertainty,
        )
    if contact_channel:
        add_business_source(biz["id"], "website", final_url or website, fact="Public contact channel found on homepage")

    record_event(
        "business.qualified" if not reasons else "business.qualified_weak",
        f"Qualified {name}: {confidence} confidence",
        entity_type="business",
        entity_id=biz["id"],
    )
    return QualificationResult(
        business_id=biz["id"],
        accepted=True,
        confidence=confidence,
        reason="qualified",
    )


def _reject(biz: dict, reason: str, confidence: str) -> QualificationResult:
    from .repositories import upsert_business as _ub
    _ub(
        id=biz["id"],
        name=biz["name"],
        website=biz["website"],
        industry=biz.get("industry"),
        location=biz.get("location"),
        status="rejected",
        qualification_confidence=confidence,
        qualification_reason=reason,
        rejected_reason=reason,
        source=biz.get("source", ""),
        source_url=biz.get("source_url"),
    )
    record_event(
        "business.rejected",
        f"Rejected {biz['name']}: {reason}",
        entity_type="business",
        entity_id=biz["id"],
    )
    return QualificationResult(
        business_id=biz["id"],
        accepted=False,
        confidence=confidence,
        reason=reason,
        rejected_reason=reason,
    )


def qualify_all(limit: Optional[int] = None) -> list[QualificationResult]:
    """Qualify all 'new' businesses."""
    from .repositories import list_businesses

    results: list[QualificationResult] = []
    businesses = [b for b in list_businesses() if b.get("status") == "new"]
    if limit:
        businesses = businesses[:limit]
    for b in businesses:
        results.append(qualify(b["id"]))
    return results
