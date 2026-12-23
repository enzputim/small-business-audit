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
from urllib.parse import unquote, urljoin, urlparse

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
_PLACEHOLDER_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "test.com"}
_PLACEHOLDER_EMAIL_LOCAL_PARTS = {
    "filler", "placeholder", "noreply", "no-reply", "no_reply", "donotreply",
    "do-not-reply", "do_not_reply", "youremail", "your-email", "yourname",
    "test", "demo", "email", "user", "username",
}
_PLACEHOLDER_LOCAL_RE = re.compile(
    r"^(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|filler|placeholder|test|demo|"
    r"youremail|your[-_.]?email|yourname)(?:[+._-].*)?$",
    re.IGNORECASE,
)
_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")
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
    r"coming soon|under construction|parked domain|account suspended|"
    r"default web ?site page|index of /)\b",
    re.IGNORECASE,
)
SPAM_PAGE_RE = re.compile(
    r"\b(?:buy viagra|replica watches|payday loans?|online casino|slot online|"
    r"judi online|link alternatif|hacked by|porn|escort services|"
    r"cheap loans?|crypto investment opportunity|seo services? cheap|"
    r"buy cheap (?:pills|meds|medication)|work from home scam)\b",
    re.IGNORECASE,
)
CONTACT_LINK_LIMIT = 2
SITE_CHAIN_PATTERNS = (
    re.compile(r"\bfranchis(?:e|es|ed|ing)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:over|more than)\s+\d+\s+(?:bakeries|shops|stores|locations|branches|cafes|restaurants)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b\d{2,3}\+?\s+(?:bakeries|shops|stores|locations|branches|cafes|restaurants)\b",
        re.IGNORECASE,
    ),
)


def _site_chain_signals(text: str) -> list[str]:
    """Return explicit franchise/chain-scale phrases visible on the site."""
    signals: list[str] = []
    for pattern in SITE_CHAIN_PATTERNS:
        match = pattern.search(text or "")
        if match and match.group(0) not in signals:
            signals.append(match.group(0))
    return signals


@dataclass
class QualificationResult:
    business_id: str
    accepted: bool
    confidence: str  # high | medium | low
    reason: str
    rejected_reason: Optional[str] = None


def is_usable_contact_email(value: Optional[str]) -> bool:
    """Return False for syntax-invalid or obvious template/placeholder emails.

    A GoDaddy store template, for example, ships with ``filler@godaddy.com``
    visible on every page; contacting it would reach nobody at the business.
    """
    email = (value or "").strip()
    if not EMAIL_RE.match(email):
        return False
    if email.lower().endswith(_IMAGE_EXTENSIONS):
        return False
    local, _, domain = email.lower().rpartition("@")
    if domain in _PLACEHOLDER_EMAIL_DOMAINS:
        return False
    if local in _PLACEHOLDER_EMAIL_LOCAL_PARTS:
        return False
    if _PLACEHOLDER_LOCAL_RE.match(local):
        return False
    if local == "filler" and domain == "godaddy.com":
        return False
    return True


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
            if is_usable_contact_email(email) and not email.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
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
        if is_usable_contact_email(candidate) and not candidate.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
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


def _find_public_email(html: str) -> Optional[str]:
    """Return the first usable public business email found in page HTML."""
    soup = BeautifulSoup(html or "", "html.parser")
    emails: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith("mailto:"):
            email = unquote(href[7:].split("?")[0]).strip()
            if is_usable_contact_email(email):
                emails.append(email)
    if emails:
        return emails[0]
    text = soup.get_text(" ", strip=True)
    for match in re.finditer(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
        candidate = match.group(0).strip().rstrip(".,;:!)")
        if is_usable_contact_email(candidate):
            return candidate
    return None


def _contact_page_links(html: str, base_url: str) -> list[str]:
    """Return a small bounded list of same-site contact/about page URLs."""
    soup = BeautifulSoup(html or "", "html.parser")
    try:
        base_host = (urlparse(base_url).hostname or "").lower()
    except Exception:
        base_host = ""
    if base_host.startswith("www."):
        base_host = base_host[4:]
    seen: set[str] = set()
    links: list[str] = []
    markers = (
        "contact", "about", "get in touch", "reach us", "find us",
        "visit us", "where we are", "our team", "enquir",
    )
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.lower().startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        text_lower = a.get_text(" ", strip=True).lower()
        href_lower = href.lower()
        if not any(m in href_lower or m in text_lower for m in markers):
            continue
        absolute = urljoin(base_url, href).split("#", 1)[0]
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https"):
            continue
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if base_host and host != base_host:
            continue
        if absolute.rstrip("/") == (base_url or "").rstrip("/"):
            continue
        if absolute in seen:
            continue
        seen.add(absolute)
        links.append(absolute)
        if len(links) >= CONTACT_LINK_LIMIT:
            break
    return links


def deterministic_fit_signals(
    biz: dict,
    *,
    html: Optional[str] = None,
    email: Optional[str] = None,
) -> dict:
    """Return explicit, testable deterministic fit signals for one business.

    This is purely deterministic (no AI, no network). It is used during
    qualification and by the cheap preflight before an audit is queued.
    """
    name = str(biz.get("name") or "")
    website = str(biz.get("website") or "")
    industry = str(biz.get("industry") or "")
    text = _visible_text(html) if html else ""
    site_chain = _site_chain_signals(text) if text else []
    parked = bool(PARKED_PAGE_RE.search(text)) if text else False
    spam = bool(SPAM_PAGE_RE.search(text)) if text else False
    name_chain = _looks_like_chain(name, website, industry)
    small_signals: list[str] = []
    if text:
        small_signals, _uncertainties = _analyse_small_independent_evidence(html or "")
    elif biz.get("size_evidence"):
        small_signals = [
            part.strip() for part in str(biz["size_evidence"]).split(";") if part.strip()
        ]
    candidate_email = email if email is not None else biz.get("contact_channel")
    usable_email = candidate_email.strip() if is_usable_contact_email(candidate_email) else None
    if not usable_email and html:
        usable_email = _find_public_email(html)
    return {
        "name_chain": name_chain,
        "site_chain_signals": site_chain,
        "parked": parked,
        "spam": spam,
        "small_independent_signals": small_signals,
        "usable_email": usable_email,
    }


def preflight_business(business_id: str) -> QualificationResult:
    """Cheap no-AI preflight for already-qualified/researched businesses.

    Verifies a usable public email and deterministic fit signals are still
    present before research or QC consumes any AI requests. Audited and other
    terminal records are never modified. On failure the business is marked
    rejected with an explicit reason so it is not retried.
    """
    biz = get_business(business_id)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")
    status = str(biz.get("status") or "")
    if status not in ("qualified", "researched"):
        return QualificationResult(
            business_id=biz["id"], accepted=True,
            confidence=biz.get("qualification_confidence") or "high",
            reason=f"preflight not applicable for status {status}",
        )

    html, _stored_url = _stored_homepage(business_id)
    signals = deterministic_fit_signals(biz, html=html)
    reason: Optional[str] = None
    if signals["name_chain"]:
        reason = "business appears to be a chain or corporation, not small & independent"
    elif signals["parked"]:
        reason = "website appears to be parked/under construction, not a live business site"
    elif signals["spam"]:
        reason = "website appears to be spam-like content, not a legitimate small business site"
    elif signals["site_chain_signals"]:
        reason = "website presents chain/franchise evidence: " + ", ".join(
            signals["site_chain_signals"]
        )
    elif not signals["small_independent_signals"]:
        reason = (
            "insufficient evidence that business is small & independent "
            "(no local address, phone, owner or independent marker found)"
        )
    elif not signals["usable_email"]:
        reason = "no legitimate public contact channel (usable public email) found"

    if reason:
        result = _reject(biz, reason, "low")
        record_event(
            "business.preflight_rejected",
            f"Preflight rejected {biz['name']} before research/QC: {reason}",
            entity_type="business", entity_id=biz["id"],
            metadata=json.dumps({"fit_signals": signals, "previous_status": status}),
        )
        return result

    email = signals["usable_email"]
    if email and email != (biz.get("contact_channel") or ""):
        update_business_status(
            biz["id"], status,
            contact_channel=email,
            contact_channel_verified=True,
            contact_channel_source=biz.get("contact_channel_source") or "preflight stored page",
        )
    record_event(
        "business.preflight_passed",
        f"Preflight passed {biz['name']}: usable public email and small/independent fit present",
        entity_type="business", entity_id=biz["id"],
        metadata=json.dumps({"fit_signals": signals}),
    )
    return QualificationResult(
        business_id=biz["id"], accepted=True,
        confidence=biz.get("qualification_confidence") or "medium",
        reason="preflight passed: usable public email and deterministic fit signals present",
    )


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

    # 3. Meaningful, non-parked, non-spam page content.
    text = _visible_text(html)
    if PARKED_PAGE_RE.search(text):
        return _reject(biz, "website appears to be parked/under construction, not a live business site", "low")
    if SPAM_PAGE_RE.search(text):
        return _reject(biz, "website appears to be spam-like content, not a legitimate small business site", "low")
    if len(text) < 60:
        return _reject(biz, "website has insufficient meaningful content to assess customer journey", "low")
    chain_signals = _site_chain_signals(text)
    if chain_signals:
        return _reject(
            biz,
            "website presents chain/franchise evidence: " + ", ".join(chain_signals),
            "low",
        )

    # 4. Require a usable public business email. Try the homepage first, then at
    # most two bounded same-site contact/about pages, then a discovery-recorded
    # public email. Placeholder/noreply addresses are never accepted.
    email = _find_public_email(html)
    contact_source = final_url or website
    if not email and fetch_homepage:
        base = final_url or website
        for contact_url in _contact_page_links(html, base):
            try:
                contact_result = safe_get(
                    contact_url,
                    timeout=CONFIG.request_timeout_seconds,
                    headers={"User-Agent": CONFIG.user_agent},
                )
            except Exception:
                continue
            if contact_result.ok and contact_result.text:
                found = _find_public_email(contact_result.text)
                if found:
                    email = found
                    contact_source = contact_result.final_url or contact_url
                    break
    if not email:
        stored = (biz.get("contact_channel") or "").strip()
        if is_usable_contact_email(stored):
            email = stored
            contact_source = biz.get("contact_channel_source") or "discovery source"
    if not email:
        return _reject(
            biz,
            "no legitimate public contact channel (usable public email) found on website",
            "low",
        )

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
    if "@" in email and ("phone" in " ".join(signals) or "address" in " ".join(signals)):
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

    reasons = [
        f"public contact email: {email}",
        f"small/independent evidence: {size_evidence}",
    ]
    if final_url and final_url != website:
        reasons.append(f"final URL after redirects: {final_url}")

    fit_signals = deterministic_fit_signals(
        biz, html=html, email=email
    )
    update_business_status(
        biz["id"],
        "qualified",
        qualification_confidence=confidence,
        qualification_reason="; ".join(reasons),
        rejected_reason=None,
        contact_channel=email,
        contact_channel_verified=True,
        contact_channel_source=contact_source,
        size_evidence=size_evidence,
        size_uncertainty=size_uncertainty,
    )
    add_business_source(
        biz["id"], "website", contact_source,
        fact=f"Public contact email observed: {email}",
    )
    record_event(
        "business.qualified",
        f"Qualified {name}: {confidence} confidence ({'; '.join(reasons)})",
        entity_type="business",
        entity_id=biz["id"],
        metadata=json.dumps({"fit_signals": fit_signals}),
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
