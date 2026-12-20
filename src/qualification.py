"""Business qualification — decides whether a discovered business is a suitable prospect.

Criteria follow BUSINESS_FINDER.md:
- Plausibly small and independent (strict chain/corporation signals only)
- Meaningful website with a real customer journey
- Legitimate public business contact channel observed on the site
- Concrete evidence that it is small/independent; weak evidence is rejected

Rejected businesses are kept in the database with a reason so they are not
repeatedly rediscovered.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .config import CONFIG
from .net import safe_get
from .repositories import (
    add_business_source,
    get_business,
    get_latest_page_content,
    get_pages_for_business,
    record_event,
    update_business_status,
)

# Strong chain/corporate signals only. Matched with word boundaries against
# the business name and hostname — never substring-matched inside words and
# never applied to generic industry words such as "coffee" or "salon".
STRONG_CHAIN_SIGNALS = (
    "plc", "holdings", "franchise", "worldwide", "international",
    "group limited", "corporation",
)
WEAK_CHAIN_INDICATORS = ("ltd", "limited", "inc", "llc")  # uncertainty only

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(
    r"(?:\+?\d[\d\s().-]{7,}\d)|(?:tel:\s*\+?[\d\s().-]{7,}\d)", re.IGNORECASE
)
POSTCODE_RE = re.compile(
    r"\b(?:[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}|\d{5}(?:-\d{4})?)\b",
    re.IGNORECASE,
)
ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Za-z][A-Za-z0-9.'-]*(?:\s+[A-Za-z0-9.'-]+){0,4}\s+"
    r"(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Drive|Dr|Way|Close|Court|Ct|Boulevard|Blvd|High St)\b",
    re.IGNORECASE,
)
LOCAL_INDEPENDENCE_RE = re.compile(
    r"\b(?:family[\s-]?(?:run|owned|business)|independent(?:ly)?(?:\s+owned|\s+business)?|"
    r"small business|our small team|owner[\s-]?(?:run|operated)?|founder|"
    r"established\s+(?:in\s+)?(?:19|20)\d{2}|since\s+(?:19|20)\d{2}|"
    r"locally owned|local (?:shop|bakery|business|family))\b",
    re.IGNORECASE,
)
PARKED_PAGE_RE = re.compile(
    r"\b(?:domain (?:is )?for sale|buy this domain|website coming soon|"
    r"under construction|parked domain|account suspended)\b",
    re.IGNORECASE,
)


@dataclass
class QualificationResult:
    business_id: str
    accepted: bool
    confidence: str  # high | medium | low
    reason: str
    rejected_reason: Optional[str] = None


def _signal_pattern(signal: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(signal) + r"(?![a-z0-9])", re.IGNORECASE)


_COMPILED_CHAIN_SIGNALS = [_signal_pattern(s) for s in STRONG_CHAIN_SIGNALS]


def _looks_like_chain(name: str, website: str, industry: str = "") -> bool:
    """Strict chain detection using word boundaries on name + hostname only."""
    host = ""
    try:
        host = urlparse(website if "://" in website else "http://" + website).hostname or ""
    except Exception:
        host = ""
    text = f"{name or ''} {host}".replace("-", " ").replace("_", " ")
    return any(pattern.search(text) for pattern in _COMPILED_CHAIN_SIGNALS)


def _has_weak_chain_indicator(name: str) -> bool:
    text = (name or "").replace("-", " ").replace("_", " ")
    return any(_signal_pattern(s).search(text) for s in WEAK_CHAIN_INDICATORS)


def _website_reachable(website: str, timeout: int = 15) -> tuple[bool, Optional[int], Optional[str]]:
    """Compatibility wrapper returning (reachable, status_code, final_url)."""
    result = safe_get(website, timeout=timeout)
    return result.ok, result.status_code, result.final_url if result.ok else None


def _fetch_homepage(website: str) -> tuple[bool, Optional[int], Optional[str], Optional[str], Optional[str]]:
    """Fetch a homepage once. Returns (reachable, status, final_url, html, error)."""
    result = safe_get(
        website,
        timeout=CONFIG.request_timeout_seconds,
        headers={"User-Agent": CONFIG.user_agent},
    )
    if not result.ok:
        return False, result.status_code, result.final_url, None, result.error
    return True, result.status_code, result.final_url, result.text, None


def _stored_homepage(business_id: str) -> tuple[Optional[str], Optional[str]]:
    """Reconstruct minimal HTML from the most recent stored page content."""
    pages = get_pages_for_business(business_id)
    for page in pages:
        content = get_latest_page_content(page["id"])
        if not content:
            continue
        text = content.get("visible_text") or ""
        links = []
        try:
            links = json.loads(content.get("links") or "[]")
        except Exception:
            links = []
        anchors = " ".join(
            f'<a href="{link.get("url", "")}">{link.get("text", "")}</a>'
            for link in links if isinstance(link, dict)
        )
        return f"<html><body>{text}<div>{anchors}</div></body></html>", page.get("final_url") or page.get("url")
    return None, None


def _find_public_contact(html: str, base_url: str) -> Optional[str]:
    """Find a public business contact channel (email preferred, else contact page URL)."""
    soup = BeautifulSoup(html or "", "html.parser")
    emails: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith("mailto:"):
            email = href[7:].split("?")[0].strip()
            if EMAIL_RE.match(email) and not email.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                emails.append(email)
    if emails:
        # Prefer a non-noreply address when present.
        for email in emails:
            if not email.lower().startswith(("noreply@", "no-reply@")):
                return email
        return emails[0]
    # Also look for a plain-text email in visible content.
    text = soup.get_text(" ", strip=True)
    for match in re.finditer(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
        candidate = match.group(0)
        if EMAIL_RE.match(candidate) and not candidate.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            return candidate
    # Fall back to a contact page link.
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        text_lower = a.get_text(" ", strip=True).lower()
        href_lower = href.lower()
        if "contact" in href_lower or "contact" in text_lower or "get in touch" in text_lower:
            absolute = urljoin(base_url, href)
            if urlparse(absolute).scheme in ("http", "https"):
                return absolute
    return None


def _visible_text(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()


def _analyse_small_independent_evidence(html: str) -> tuple[list[str], list[str]]:
    """Return (evidence_signals, uncertainty_notes)."""
    raw = html or ""
    text = _visible_text(raw)
    signals: list[str] = []
    uncertainties: list[str] = []
    phones = [m.group(0).strip() for m in PHONE_RE.finditer(raw)]
    if phones or re.search(r'href=["\']tel:', raw, re.IGNORECASE):
        signals.append("public local phone number listed on website")
    has_address = bool(ADDRESS_RE.search(text) or POSTCODE_RE.search(text) and re.search(r"\b\d{1,5}\b", text))
    if has_address:
        signals.append("public physical address/postcode listed on website")
    if LOCAL_INDEPENDENCE_RE.search(text):
        signals.append("owner/family/independent/local wording on website")
    if not signals:
        uncertainties.append("No local address, phone, owner or independent-business marker found")
    return signals, uncertainties


def qualify(business_id: str, fetch_homepage: bool = True) -> QualificationResult:
    """Qualify a single business record. Returns the qualification result."""
    biz = get_business(business_id)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")

    name = biz["name"]
    website = biz["website"]
    industry = biz.get("industry") or ""
    location = biz.get("location") or ""

    # 1. Reject clear chains/corporations (strict word-boundary check).
    if _looks_like_chain(name, website, industry):
        return _reject(biz, "business appears to be a chain or corporation, not small & independent", "low")

    # 2. Obtain homepage content (live fetch or previously stored content).
    html: Optional[str] = None
    final_url: Optional[str] = None
    status_code: Optional[int] = None
    if fetch_homepage:
        reachable, status_code, final_url, html, error = _fetch_homepage(website)
        if not reachable:
            reason = f"website not reachable (status {status_code})"
            if error:
                reason += f": {error}"
            return _reject(biz, reason, "low")
        if not html:
            return _reject(biz, "website returned empty content", "low")
    else:
        html, final_url = _stored_homepage(business_id)
        if not html:
            return _reject(biz, "no stored homepage content available (fetch_homepage=False)", "low")
        status_code = 200

    # 3. Meaningful, non-parked page content.
    text = _visible_text(html)
    if PARKED_PAGE_RE.search(text):
        return _reject(biz, "website appears to be parked/under construction, not a live business site", "low")
    if len(text) < 60:
        return _reject(biz, "website has insufficient meaningful content to assess customer journey", "low")

    # 4. Legitimate public contact channel.
    contact_channel = _find_public_contact(html, final_url or website)
    contact_source = final_url or website
    # If only a contact page was found, try to verify an email on that page.
    if contact_channel and contact_channel.startswith(("http://", "https://")):
        contact_source = contact_channel
        if fetch_homepage:
            contact_result = safe_get(
                contact_channel,
                timeout=CONFIG.request_timeout_seconds,
                headers={"User-Agent": CONFIG.user_agent},
            )
            if contact_result.ok and contact_result.text:
                page_email = _find_public_contact(contact_result.text, contact_result.final_url)
                if page_email and "@" in page_email and not page_email.startswith(("http://", "https://")):
                    contact_channel = page_email
    if not contact_channel:
        return _reject(biz, "no legitimate public business contact channel found on website", "low")

    # 5. Concrete small/independent evidence (weak evidence rejected).
    signals, uncertainties = _analyse_small_independent_evidence(html)
    if not signals:
        return _reject(
            biz,
            "insufficient evidence that business is small & independent "
            "(no local address, phone, owner or independent marker found)",
            "low",
        )

    confidence = "medium"
    if "@" in contact_channel and ("phone" in " ".join(signals) or "address" in " ".join(signals)):
        confidence = "high"
    elif len(signals) >= 2:
        confidence = "high"

    size_evidence = "; ".join(signals)
    size_uncertainty = "; ".join(uncertainties) if uncertainties else None
    if _has_weak_chain_indicator(name):
        size_uncertainty = (size_uncertainty + "; " if size_uncertainty else "") + (
            "Company suffix present; independent ownership not independently verified"
        )
        confidence = "medium" if confidence == "high" else confidence

    reasons = [f"public contact channel: {contact_channel}", f"small/independent evidence: {size_evidence}"]
    if final_url and final_url != website:
        reasons.append(f"final URL after redirects: {final_url}")

    update_business_status(
        biz["id"],
        "qualified",
        qualification_confidence=confidence,
        qualification_reason="; ".join(reasons),
        rejected_reason=None,
        contact_channel=contact_channel,
        contact_channel_verified=True,
        contact_channel_source=contact_source,
        size_evidence=size_evidence,
        size_uncertainty=size_uncertainty,
    )
    add_business_source(
        biz["id"], "website", contact_source,
        fact=f"Public contact channel observed: {contact_channel}",
    )
    record_event(
        "business.qualified",
        f"Qualified {name}: {confidence} confidence ({'; '.join(reasons)})",
        entity_type="business",
        entity_id=biz["id"],
    )
    return QualificationResult(
        business_id=biz["id"],
        accepted=True,
        confidence=confidence,
        reason="; ".join(reasons),
    )


def _reject(biz: dict, reason: str, confidence: str) -> QualificationResult:
    update_business_status(
        biz["id"],
        "rejected",
        qualification_confidence=confidence,
        qualification_reason=reason,
        rejected_reason=reason,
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
