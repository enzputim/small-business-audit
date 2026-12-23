"""Business-specific audit PDF generation using WeasyPrint.

Generates a genuine, business-specific PDF from saved evidence and approved
fixes, using the original audit PDFs in originals/audits/ as the design
reference (A4, Georgia, per-business accent colour, eyebrow/heading style,
left accent bar, footer + page numbering).

Never copies audit-report.pdf. Never regenerates from stale research without
revalidating the live evidence pages first (unless explicitly disabled).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from weasyprint import HTML

from .config import CONFIG
from .net import FetchResult, safe_get
from .repositories import (
    add_attachment,
    add_generated_audit,
    get_audit_snapshot,
    get_business,
    get_candidate_issue,
    get_evidence,
    get_fix_recommendations,
    get_generated_audit,
    get_generated_audits_for_business,
    get_latest_audit_snapshot,
    get_latest_page_content,
    get_next_audit_version,
    get_pages_for_business,
    record_event,
    update_generated_audit_status,
)
from .snapshots import parse_snapshot_content

ACCENT_COLOURS = {
    "Bob's Canvas Shop": "#1D4E68",
    "Insight Music School": "#2B3A67",
    "Jacksonville Pottery": "#8C4A27",
    "Mom's Pet Grooming": "#5B3A29",
    "Nibbles Ice Cream": "#9D174D",
    "Safe Roads Driver Training": "#0F3D3E",
    "St. Joseph BJJ & MMA": "#991B1B",
    "Sunshine Locals": "#B45309",
    "The Clean Finatics Ltd.": "#0E7490",
    "The Secret Kingdoms": "#2E4A3D",
    "Just In Cakes Co.": "#9D174D",
    "Les Fleurs (Bristol)": "#2E4A3D",
    "Biscuit Clothing": "#5B3A29",
    "Black Fox Bindery": "#1D4E68",
    "Andrew Walker Ceramics": "#8C4A27",
    "Billy's Bikes": "#0E7490",
}

DEFAULT_ACCENT = "#14213d"


def _accent_for(business_name: str) -> str:
    return ACCENT_COLOURS.get(business_name, DEFAULT_ACCENT)


def _escape(text: Optional[str]) -> str:
    return escape(text or "")


_CJK_FONT_CANDIDATES = (
    "/mnt/shared/fonts/notocjk/NotoSansCJK-Regular.ttc",
    "/mnt/chromeos/fonts/notocjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansJP-Regular.otf",
)


def _cjk_font_face_css() -> str:
    """Return an @font-face rule for a local CJK font when one is installed.

    Audit PDFs can quote non-Latin text and URLs from the business website.
    Without a CJK fallback those glyphs render as empty boxes even though the
    underlying PDF text is correct.
    """
    for candidate in _CJK_FONT_CANDIDATES:
        path = Path(candidate)
        if path.is_file():
            return (
                '@font-face { font-family: "AuditCJK"; '
                f'src: url("file://{path.as_posix()}"); }}'
            )
    return ""


def _fmt_date(value: Optional[str]) -> str:
    if not value:
        return "not recorded"
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.strftime("%d %B %Y")
    except Exception:
        return value


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _selected_fixes(business_id: str) -> list[dict]:
    fixes = get_fix_recommendations(business_id, status="approved")
    fixes = sorted(fixes, key=lambda f: (f.get("created_at") or "", f.get("id") or ""))
    return fixes[: max(1, int(CONFIG.max_recommendations_per_business))]


def _evidence_for_fix(fix: dict, pages_by_id: dict[str, dict]) -> dict:
    """Collect traceable evidence linked to a fix.

    Returns keys: issue, evidence, page, page_content, snapshot_hash.
    """
    issue = None
    evidence = None
    if fix.get("candidate_issue_id"):
        issue = get_candidate_issue(fix["candidate_issue_id"])
    if issue and issue.get("evidence_id"):
        evidence = get_evidence(issue["evidence_id"])
    if not evidence:
        # Fall back to confirmed evidence for the URL if no direct link exists.
        if issue and issue.get("url"):
            evidence = get_evidence_for_url(fix["business_id"], issue["url"])
    page = None
    page_content = None
    page_id = evidence.get("page_id") if evidence else None
    if page_id:
        page = pages_by_id.get(page_id)
        if page is None:
            for p in get_pages_for_business(fix["business_id"]):
                if p["id"] == page_id:
                    page = p
                    break
        page_content = get_latest_page_content(page_id)
    return {
        "issue": issue,
        "evidence": evidence,
        "page": page,
        "page_content": page_content,
        "snapshot_hash": (page_content or {}).get("raw_html_hash") or "",
    }


def get_evidence_for_url(business_id: str, url: str) -> Optional[dict]:
    from .db import connect
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM evidence WHERE business_id=? AND source_url=? "
            "ORDER BY created_at DESC LIMIT 1",
            (business_id, url),
        ).fetchone()
        return dict(row) if row else None


def _evidence_snapshot_id(business_id: str, biz: dict, fixes: list[dict]) -> str:
    pages_by_id = {p["id"]: p for p in get_pages_for_business(business_id)}
    bundle = []
    for fix in fixes:
        bundle.append({
            "fix_id": fix["id"],
            "problem": fix.get("problem"),
            "proposed_change": fix.get("proposed_change"),
            "evidence": {
                k: v for k, v in _evidence_for_fix(fix, pages_by_id).items()
                if k in ("issue", "evidence", "page", "page_content")
            },
        })
    payload = json.dumps(
        {"business": {"name": biz.get("name"), "website": biz.get("website")},
         "fixes": bundle},
        sort_keys=True, default=str,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def build_audit_html(
    *,
    business_id: str,
    research_run_id: Optional[str] = None,
    version: int = 1,
    revalidation: Optional[dict] = None,
    evidence_snapshot_id: Optional[str] = None,
    snapshot: Optional[dict] = None,
) -> tuple[str, str]:
    """Build HTML + accent colour for the business-specific audit.

    Requires at least one approved recommendation. When an immutable snapshot
    is supplied, the profile, fixes, evidence and review date are rendered from
    that snapshot (no live fetch and no mutable-DB substitution). Returns
    (html, accent_colour).
    """
    snapshot_content = parse_snapshot_content(snapshot) if snapshot else {}
    snapshot_profile = snapshot_content.get("profile") or {}
    biz = get_business(business_id) or snapshot_profile
    if not biz:
        raise ValueError(f"Unknown business {business_id}")

    name = snapshot_profile.get("name") or biz.get("name") or ""
    website = snapshot_profile.get("website") or biz.get("website") or ""
    accent = _accent_for(name)
    snapshot_fixes = []
    for entry in snapshot_content.get("fixes") or []:
        item = dict(entry)
        item["id"] = entry.get("fix_id") or entry.get("id")
        snapshot_fixes.append(item)
    if snapshot_fixes:
        selected = snapshot_fixes
    else:
        selected = _selected_fixes(business_id)
    if not selected:
        raise ValueError(
            "No approved fixes exist for this business; generate the PDF only "
            "after quality control has approved recommendations."
        )
    if not evidence_snapshot_id:
        if snapshot:
            evidence_snapshot_id = snapshot.get("content_sha256") or ""
        else:
            evidence_snapshot_id = _evidence_snapshot_id(business_id, biz, selected)
    pages_by_id = {p["id"]: p for p in get_pages_for_business(business_id)}
    reviewed_at = (snapshot or {}).get("reviewed_at") or _now()
    snapshot_identity_html = ""
    snapshot_note_html = ""
    if snapshot:
        snapshot_identity_html = (
            f"<p><b>Audit snapshot:</b> {_escape(snapshot.get('id') or '')} · "
            f"reviewed {_escape(_fmt_date(reviewed_at))}</p>"
        )
        snapshot_note_html = (
            f" Audit snapshot: {_escape(snapshot.get('id') or '')} "
            f"(reviewed {_escape(_fmt_date(reviewed_at))})."
        )

    issue_blocks = []
    for i, fix in enumerate(selected, 1):
        if snapshot_fixes and isinstance(fix.get("evidence"), dict):
            trace = fix.get("evidence") or {}
        else:
            trace = _evidence_for_fix(fix, pages_by_id)
        issue = trace["issue"] or {}
        evidence = trace["evidence"] or {}
        page = trace["page"] or {}
        observation = (
            evidence.get("observation")
            or issue.get("description")
            or fix.get("problem")
            or ""
        )
        source_url = (
            evidence.get("source_url")
            or issue.get("url")
            or page.get("url")
            or ""
        )
        section = evidence.get("section") or issue.get("section") or ""
        evidence_id = evidence.get("id") or issue.get("evidence_id") or "not recorded"
        page_id = page.get("id") or evidence.get("page_id") or "not recorded"
        snapshot_hash = trace["snapshot_hash"]

        trace_html = f"""
          <div class="evidence">
            <div class="lbl">Observed evidence</div>
            <p>{_escape(observation)}</p>
            <p class="trace"><strong>Source:</strong> {_escape(source_url)}
            {f' · <strong>Section:</strong> {_escape(section)}' if section else ''}</p>
            <p class="trace"><strong>Traceability:</strong>
            fix {_escape(fix.get('id') or 'not recorded')} · issue {_escape(issue.get('id') or 'not recorded')} ·
            evidence {_escape(evidence_id)} · page {_escape(page_id)}
            {f' · snapshot {_escape(snapshot_hash[:16])}' if snapshot_hash else ''}</p>
          </div>
        """

        issue_blocks.append(f"""
        <div class="problem-card">
          <div class="head"><div class="num">{i}.</div><h3>{_escape(fix['problem'])}</h3></div>
          <div class="lbl">What's the issue?</div>
          <p>{_escape(fix.get('customer_needs') or fix.get('current_difficulty'))}</p>
          <div class="lbl">Why it matters</div>
          <p>{_escape(fix.get('current_difficulty'))}</p>
          <div class="lbl">What I recommend</div>
          <p>{_escape(fix.get('proposed_change'))}</p>
          <p><strong>Where:</strong> {_escape(fix.get('location'))}</p>
          <p><strong>Finished result:</strong> {_escape(fix.get('finished_result'))}</p>
          <p><strong>Owner verification:</strong> {_escape(fix.get('owner_verification') or 'Check the published page as a visitor.')}</p>
          {f'<div class="lbl">Alternative</div><p>{_escape(fix.get("alternative"))}</p>' if fix.get("alternative") else ''}
          {trace_html}
        </div>
        """)

    issues_html = "\n".join(issue_blocks)

    revalidation_html = ""
    if revalidation:
        checked = revalidation.get("pages") or []
        if checked:
            items = []
            for item in checked[:10]:
                status = "reachable" if item.get("ok") else "unreachable"
                headings = item.get("headings") or []
                heading_text = f" · headings: {_escape('; '.join(headings[:3]))}" if headings else ""
                items.append(
                    f"<li>{_escape(item.get('url', ''))} — {status}{heading_text}</li>"
                )
            revalidation_html = (
                '<div class="reval"><strong>Live recheck before generation:</strong> '
                f"{len(checked)} page(s) checked at "
                f"{_escape(revalidation.get('checked_at', _now()))}."
                f"<ul>{''.join(items)}</ul></div>"
            )

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  {_cjk_font_face_css()}
  @page {{
    size: A4;
    margin: 16mm 15mm 16mm 15mm;
    @bottom-left {{ content: none; }}
    @bottom-right {{ content: none; }}
  }}
  @page cover {{
    margin: 0;
    @bottom-left {{ content: none; }}
    @bottom-right {{ content: none; }}
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: "Georgia", "DejaVu Serif", "AuditCJK", serif; color: #1f2937; line-height: 1.5; }}
  h1, h2, h3, h4 {{ font-family: "DejaVu Sans", Arial, "AuditCJK", sans-serif; }}
  p {{ margin: 0 0 0.65em; }}
  a {{ color: {accent}; text-decoration: none; border-bottom: 0.5pt solid #c7b88f; }}

  /* COVER */
  .cover {{ page: cover; width: 210mm; height: 297mm; background: #0f1b2d; color: #f4efe4; padding: 26mm 20mm 18mm 20mm; position: relative; }}
  .cover .rule {{ width: 18mm; height: 2.2mm; background: #d9a441; margin-bottom: 8mm; }}
  .cover .eyebrow {{ font-family: "DejaVu Sans", sans-serif; font-size: 8.2pt; letter-spacing: 0.22em; text-transform: uppercase; color: #d9a441; font-weight: bold; margin-bottom: 12mm; }}
  .cover h1 {{ font-size: 26pt; line-height: 1.1; margin: 0 0 7mm; color: #fbf8f0; font-weight: bold; }}
  .cover .accent-bar {{ position: absolute; left: 0; top: 0; bottom: 0; width: 6mm; background: {accent}; }}
  .cover .meta {{ font-size: 9.5pt; color: #cfd6e2; margin-top: 6mm; }}
  .cover .meta b {{ color: #fbf8f0; }}

  h2 {{ font-size: 17pt; color: #14213d; margin: 0 0 3.5mm; page-break-after: avoid; }}
  h2 .kicker {{ display: block; font-size: 7.5pt; letter-spacing: 0.2em; text-transform: uppercase; color: {accent}; margin-bottom: 2mm; font-weight: bold; }}
  h3 {{ font-size: 11.5pt; color: #14213d; margin: 6mm 0 2mm; page-break-after: avoid; }}
  .intro {{ font-size: 10.5pt; line-height: 1.55; color: #374151; margin-bottom: 5mm; }}
  .page-break {{ page-break-before: always; }}

  .problem-card {{ border: 0.6pt solid #ddd6c6; border-top: 1.8pt solid {accent}; padding: 3mm 3.5mm 2.6mm; background: #ffffff; page-break-inside: avoid; margin-bottom: 3mm; }}
  .problem-card .head {{ display: flex; align-items: baseline; gap: 3mm; margin-bottom: 1mm; }}
  .problem-card .num {{ font-family: "DejaVu Sans", sans-serif; font-size: 15pt; font-weight: bold; color: {accent}; line-height: 1; }}
  .problem-card h3 {{ margin: 0; font-size: 11pt; color: #14213d; line-height: 1.25; }}
  .problem-card .lbl {{ font-family: "DejaVu Sans", sans-serif; font-size: 6.6pt; font-weight: bold; letter-spacing: 0.14em; text-transform: uppercase; color: #a16207; margin-top: 1.5mm; }}
  .problem-card p {{ margin: 0 0 0.8mm; font-size: 9.2pt; line-height: 1.4; }}
  .evidence {{ margin-top: 2mm; padding-top: 1.5mm; border-top: 0.5pt solid #e5e7eb; }}
  .trace {{ font-size: 7.6pt; color: #4b5563; word-break: break-word; }}
  .reval {{ font-size: 8pt; color: #374151; margin-top: 4mm; padding: 2mm 3mm; border: 0.5pt solid #ddd6c6; background: #faf8f2; }}
  .reval ul {{ margin: 1mm 0 0; padding-left: 5mm; }}

  .summary {{ font-size: 10.5pt; line-height: 1.55; color: #374151; margin-top: 6mm; }}
  .note {{ font-size: 8.5pt; color: #4b5563; }}
</style>
</head>
<body>

<!-- COVER -->
<section class="cover">
  <div class="accent-bar"></div>
  <div class="rule"></div>
  <div class="eyebrow">Website Customer-Journey Review</div>
  <h1>{_escape(name)}</h1>
  <div class="meta">
    <p><b>Website reviewed:</b> {_escape(website)}</p>
    <p><b>Review date:</b> {_escape(_fmt_date(reviewed_at))}</p>
    {snapshot_identity_html}
    <p><b>Focus:</b> Customer-journey issues and practical fixes</p>
    <p><b>Report version:</b> v{version}</p>
  </div>
</section>

<!-- CONTENT -->
<section>
  <h2><span class="kicker">Introduction</span>About this review</h2>
  <p class="intro">
    I reviewed the {_escape(name)} website ({_escape(website)}) from the perspective of a prospective customer.
    This report sets out the strongest customer-journey issues found, why each matters, and a
    practical, proportionate fix for each. No financial outcomes are promised.
  </p>
  {revalidation_html}
  {issues_html}
  <h2><span class="kicker">Summary</span>Next steps</h2>
  <p class="summary">
    The issues above are specific to {_escape(name)} and are grounded in what was observed on the live website.
    Each fix is intended to be achievable through the site's existing editor where possible. If you would
    like to discuss any of these, or would like help implementing them, please get in touch.
  </p>
  <p class="note" style="margin-top:8mm;">This is a business-specific audit, not a generic template.
  Evidence snapshot: {_escape(evidence_snapshot_id)}.{snapshot_note_html}</p>
</section>

</body>
</html>
"""
    return html_doc, accent


def render_pdf(html: str, output_path: Path) -> Path:
    """Render HTML to PDF via WeasyPrint and return the output path."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    HTML(string=html, base_url=str(CONFIG.repo_root)).write_pdf(str(output_path))
    return output_path


def _visible_text(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()


def _headings(html: str) -> list[str]:
    soup = BeautifulSoup(html or "", "html.parser")
    out = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4"]):
        text = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
        if text:
            out.append(text)
    return out[:20]


def _fresh_fetch(
    url: str, fetcher: Optional[Callable[[str], FetchResult]] = None
) -> FetchResult:
    if fetcher is not None:
        result = fetcher(url)
        if isinstance(result, FetchResult):
            return result
        if isinstance(result, str):
            return FetchResult(ok=True, status_code=200, url=url, final_url=url, text=result)
        if isinstance(result, dict):
            return FetchResult(
                ok=bool(result.get("ok")),
                status_code=result.get("status_code"),
                url=url,
                final_url=result.get("final_url") or url,
                text=result.get("text") or "",
                error=result.get("error"),
            )
        return FetchResult(ok=False, status_code=None, url=url, final_url=url, error="invalid fetch result")
    return safe_get(
        url,
        timeout=CONFIG.request_timeout_seconds,
        headers={"User-Agent": CONFIG.user_agent},
    )


def _evidence_urls(business_id: str) -> list[str]:
    biz = get_business(business_id)
    fixes = _selected_fixes(business_id)
    pages_by_id = {p["id"]: p for p in get_pages_for_business(business_id)}
    urls: list[str] = []
    for fix in fixes:
        trace = _evidence_for_fix(fix, pages_by_id)
        for candidate in (
            (trace["evidence"] or {}).get("source_url"),
            (trace["issue"] or {}).get("url"),
            (trace["page"] or {}).get("url"),
        ):
            if candidate and candidate not in urls:
                urls.append(candidate)
    if not urls and biz and biz.get("website"):
        urls.append(biz["website"])
    return urls[:10]


def revalidate_business_evidence(
    business_id: str,
    fetcher: Optional[Callable[[str], FetchResult]] = None,
) -> dict:
    """Freshly fetch the evidence URLs and record a heading check."""
    urls = _evidence_urls(business_id)
    pages_by_id = {p["id"]: p for p in get_pages_for_business(business_id)}
    stored_headings_by_url: dict[str, list[str]] = {}
    for page in get_pages_for_business(business_id):
        content = get_latest_page_content(page["id"]) or {}
        try:
            headings = json.loads(content.get("headings") or "[]")
        except Exception:
            headings = []
        if isinstance(headings, list):
            for u in (page.get("url"), page.get("final_url")):
                if u:
                    stored_headings_by_url[u] = [str(h) for h in headings if h]

    report = {
        "business_id": business_id,
        "checked_at": _now(),
        "pages": [],
        "ok": True,
        "error": None,
        "heading_matches": 0,
    }
    if not urls:
        report["ok"] = False
        report["error"] = "No evidence URL available for revalidation"
        return report

    for url in urls:
        try:
            result = _fresh_fetch(url, fetcher)
        except Exception as exc:
            report["pages"].append({
                "url": url, "ok": False, "status_code": None,
                "error": str(exc), "headings": [], "heading_match": False,
            })
            report["ok"] = False
            report["error"] = report["error"] or f"{url}: {exc}"
            continue
        fresh_text = _visible_text(result.text or "")
        headings = _headings(result.text or "")
        stored = stored_headings_by_url.get(url) or stored_headings_by_url.get(result.final_url or "") or []
        stored_norm = [re.sub(r"\s+", " ", h).strip().lower() for h in stored if h]
        fresh_blob = " ".join(headings).lower() + " " + fresh_text.lower()
        heading_match = bool(
            stored_norm and any(h and h in fresh_blob for h in stored_norm)
        )
        if not stored_norm:
            heading_match = bool(headings)
        page_ok = bool(result.ok and fresh_text.strip())
        report["pages"].append({
            "url": url,
            "final_url": result.final_url,
            "ok": page_ok,
            "status_code": result.status_code,
            "error": result.error,
            "headings": headings[:8],
            "heading_match": heading_match,
            "text_length": len(fresh_text),
        })
        if heading_match:
            report["heading_matches"] += 1
        if not page_ok:
            report["ok"] = False
            report["error"] = report["error"] or (
                f"{url}: {result.error or f'HTTP {result.status_code}'}"
            )
    return report


def _safe_filename_part(name: str) -> str:
    # Transliterate accented characters (e.g. City Càphê -> City Caphe)
    # instead of dropping them into underscores.
    normalised = unicodedata.normalize("NFKD", name or "")
    ascii_name = normalised.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9 _-]+", "_", ascii_name).strip(" ._-")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:80] or "business"


def _choose_version_and_path(business_id: str, name: str, version: Optional[int]) -> tuple[int, Path]:
    existing = get_generated_audits_for_business(business_id)
    existing_versions = {int(a.get("version") or 0) for a in existing}
    CONFIG.pdfs_dir.mkdir(parents=True, exist_ok=True)
    pdf_root = CONFIG.pdfs_dir.resolve()

    def path_for(v: int) -> Path:
        filename = f"{_safe_filename_part(name)} - Website Review (v{v}).pdf"
        candidate = (CONFIG.pdfs_dir / filename)
        resolved = candidate.resolve()
        try:
            resolved.relative_to(pdf_root)
        except ValueError as exc:
            raise ValueError("PDF output path escapes private pdfs directory") from exc
        return candidate

    if version is not None:
        v = int(version)
        if v < 1:
            raise ValueError("PDF version must be >= 1")
        if v in existing_versions or path_for(v).exists():
            raise FileExistsError(
                f"Audit PDF v{v} already exists for this business; refusing to overwrite"
            )
        return v, path_for(v)

    v = get_next_audit_version(business_id)
    while v in existing_versions or path_for(v).exists():
        v += 1
    return v, path_for(v)


def generate_audit_pdf(
    *,
    business_id: str,
    research_run_id: Optional[str] = None,
    version: Optional[int] = None,
    revalidate_first: Optional[bool] = None,
    fetcher: Optional[Callable[[str], FetchResult]] = None,
) -> dict:
    """Generate a business-specific audit PDF from approved fixes/evidence.

    Revalidation checks the live evidence pages first (unless disabled via
    ``revalidate_first=False`` or ``AUDIT_PDF_REVALIDATE=false``). Unreachable
    evidence blocks generation so a stale report is never sent.
    """
    snapshot = (
        get_latest_audit_snapshot(business_id)
        if getattr(CONFIG, "pdf_from_snapshot", True)
        else None
    )
    snapshot_content = parse_snapshot_content(snapshot) if snapshot else {}
    snapshot_profile = snapshot_content.get("profile") or {}
    snapshot_fixes = snapshot_content.get("fixes") or []
    biz = get_business(business_id) or (snapshot_profile or None)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")
    if snapshot_fixes:
        selected = snapshot_fixes
    else:
        selected = _selected_fixes(business_id)
    if not selected:
        raise ValueError(
            "No approved fixes exist for this business; refusing to generate a "
            "business-specific audit PDF without verified recommendations."
        )

    if revalidate_first is None:
        revalidate_first = CONFIG.pdf_revalidate_before_generate

    revalidation: Optional[dict] = None
    if revalidate_first:
        revalidation = revalidate_business_evidence(business_id, fetcher=fetcher)
        if not revalidation.get("ok"):
            record_event(
                "pdf.revalidate_failed",
                f"Revalidation failed for {biz.get('name')}: {revalidation.get('error')}",
                entity_type="business", entity_id=business_id,
            )
            raise RuntimeError(
                f"Live revalidation failed before PDF generation: {revalidation.get('error')}"
            )
        record_event(
            "pdf.revalidated",
            f"Revalidated {len(revalidation.get('pages', []))} page(s) for {biz.get('name')}",
            entity_type="business", entity_id=business_id,
        )
        if research_run_id is None:
            from .repositories import get_latest_research_run
            latest = get_latest_research_run(business_id)
            research_run_id = latest["id"] if latest else None

    if research_run_id is None and snapshot:
        research_run_id = (
            snapshot.get("research_run_id")
            or snapshot_content.get("research_run_id")
        )

    if version is None:
        chosen_version, output_path = _choose_version_and_path(
            business_id, biz.get("name") or "business", None
        )
    else:
        chosen_version, output_path = _choose_version_and_path(
            business_id, biz.get("name") or "business", version
        )

    used_snapshot = snapshot if snapshot_fixes else None
    snapshot_id = snapshot.get("id") if used_snapshot else None
    if used_snapshot:
        evidence_snapshot_id = used_snapshot.get("content_sha256") or ""
    else:
        evidence_snapshot_id = _evidence_snapshot_id(business_id, biz, selected)
    html_doc, _accent = build_audit_html(
        business_id=business_id,
        research_run_id=research_run_id,
        version=chosen_version,
        revalidation=revalidation,
        evidence_snapshot_id=evidence_snapshot_id,
        snapshot=used_snapshot,
    )

    # Render to a temporary path first, then atomically publish (never overwrite).
    tmp_path = output_path.with_name(output_path.name + ".tmp")
    try:
        render_pdf(html_doc, tmp_path)
        if output_path.exists():
            raise FileExistsError(f"Refusing to overwrite existing audit PDF: {output_path.name}")
        os.replace(tmp_path, output_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass

    filename = output_path.name
    audit_id = add_generated_audit(
        business_id=business_id,
        research_run_id=research_run_id,
        version=chosen_version,
        file_path=str(output_path),
        status="draft",
        evidence_snapshot_id=evidence_snapshot_id,
        audit_snapshot_id=snapshot_id,
    )
    add_attachment(
        business_id=business_id,
        filename=filename,
        file_path=str(output_path),
        mime_type="application/pdf",
        generated_audit_id=audit_id,
    )
    qa = qa_pdf(audit_id)
    record_event(
        "pdf.generated" if qa.get("ok") else "pdf.qa_failed",
        f"Generated audit PDF v{chosen_version} for {biz.get('name')} (QA {'PASS' if qa.get('ok') else 'FAIL'})",
        entity_type="business", entity_id=business_id,
    )
    return {
        "audit_id": audit_id,
        "business_id": business_id,
        "version": chosen_version,
        "file_path": str(output_path),
        "filename": filename,
        "status": "qa_passed" if qa.get("ok") else "qa_failed",
        "qa": qa,
        "revalidation": revalidation,
        "evidence_snapshot_id": evidence_snapshot_id,
        "snapshot_id": snapshot_id,
        "snapshot_reviewed_at": used_snapshot.get("reviewed_at") if used_snapshot else None,
        "from_snapshot": bool(used_snapshot),
    }


def find_or_generate_snapshot_pdf(business_id: str) -> dict:
    """Return an existing QA-passed snapshot PDF or generate one (0 AI/fetch).

    Reuses the latest QA-passed PDF tied to the latest immutable snapshot when
    it still exists on disk; otherwise generates a versioned PDF from the
    snapshot with ``revalidate_first=False`` (no live recrawl).
    """
    snapshot = get_latest_audit_snapshot(business_id)
    if snapshot:
        for audit in get_generated_audits_for_business(business_id):
            if (
                audit.get("status") == "qa_passed"
                and audit.get("audit_snapshot_id") == snapshot.get("id")
            ):
                path = Path(audit.get("file_path") or "")
                if path.exists() and path.is_file():
                    return {
                        "audit_id": audit["id"],
                        "business_id": business_id,
                        "version": audit.get("version"),
                        "file_path": str(path),
                        "filename": path.name,
                        "status": "qa_passed",
                        "qa": {"ok": True, "reused": True},
                        "revalidation": None,
                        "evidence_snapshot_id": snapshot.get("content_sha256"),
                        "snapshot_id": snapshot.get("id"),
                        "snapshot_reviewed_at": snapshot.get("reviewed_at"),
                        "from_snapshot": True,
                        "reused": True,
                    }
    return generate_audit_pdf(business_id=business_id, revalidate_first=False)


def _norm_text(value: str) -> str:
    text = value or ""
    # PDF extractors can represent a hyphen at a line wrap as U+FFFE, and
    # typographic dashes may differ from the stored ASCII text. Normalise those
    # and strip zero-width markers before comparing content presence.
    text = text.replace("\ufffe", "-").replace("\u00ad", "-")
    text = re.sub(r"[\u200b-\u200d\u2060\ufeff]", "", text)
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def _text_present(expected: str, full_text: str, compact_text: str) -> bool:
    """Check expected text appears in extracted PDF text.

    PDF text extraction can insert spaces between adjacent CJK glyphs (for
    example "もっと見る" extracted as "もっと 見る"), so fall back to a
    whitespace-insensitive comparison for content-presence checks.
    """
    norm = _norm_text(expected)
    if not norm:
        return False
    if norm in full_text:
        return True
    return re.sub(r"\s+", "", norm) in compact_text


def qa_pdf(audit_id: str) -> dict:
    """Quality-check a generated PDF: pages, text, traceability, visual render.

    Persists the QA status on the generated_audits row. Does not modify the PDF.
    """
    audit = get_generated_audit(audit_id)
    if not audit:
        return {"ok": False, "error": "audit not found", "audit_id": audit_id, "checks": []}
    report: dict = {"ok": True, "audit_id": audit_id, "checks": []}
    path = Path(audit["file_path"])
    if not path.exists() or not path.is_file():
        report["ok"] = False
        report["checks"].append({"name": "file_exists", "ok": False, "error": "pdf file missing"})
        _persist_qa(audit_id, report)
        return report

    # Generated PDFs must stay inside the private pdfs directory.
    try:
        path.resolve().relative_to(CONFIG.pdfs_dir.resolve())
        report["checks"].append({"name": "private_location", "ok": True})
    except ValueError:
        report["ok"] = False
        report["checks"].append({
            "name": "private_location", "ok": False,
            "error": "PDF is outside the private pdfs directory",
        })
        _persist_qa(audit_id, report)
        return report

    snapshot = (
        get_audit_snapshot(audit.get("audit_snapshot_id"))
        if audit.get("audit_snapshot_id") else None
    )
    snapshot_content = parse_snapshot_content(snapshot) if snapshot else {}
    snapshot_fixes = []
    for entry in snapshot_content.get("fixes") or []:
        item = dict(entry)
        item["id"] = entry.get("fix_id") or entry.get("id")
        snapshot_fixes.append(item)
    biz = get_business(audit["business_id"]) or (snapshot_content.get("profile") or {})
    fixes = snapshot_fixes or _selected_fixes(audit["business_id"])
    try:
        import pypdfium2 as pdfium
        from PIL import ImageStat

        pdf = pdfium.PdfDocument(str(path))
        try:
            page_count = len(pdf)
            report["checks"].append({
                "name": "page_count", "ok": page_count >= 1, "value": page_count,
            })
            if page_count < 1:
                report["ok"] = False
            texts: list[str] = []
            for i, page in enumerate(pdf):
                textpage = page.get_textpage()
                text = textpage.get_text_range() if textpage else ""
                texts.append(text or "")
                if len((text or "").strip()) < 5:
                    report["ok"] = False
                    report["checks"].append({
                        "name": f"page_{i + 1}_text", "ok": False,
                        "value": "little/no text",
                    })
                # Visual render check: page must not be blank.
                try:
                    bitmap = page.render(scale=0.5)
                    image = bitmap.to_pil().convert("L")
                    stddev = ImageStat.Stat(image).stddev[0]
                    non_blank = stddev > 1.0 and image.size[0] > 10 and image.size[1] > 10
                    report["checks"].append({
                        "name": f"page_{i + 1}_render", "ok": bool(non_blank),
                        "value": round(float(stddev), 2),
                    })
                    if not non_blank:
                        report["ok"] = False
                except Exception as exc:
                    report["ok"] = False
                    report["checks"].append({
                        "name": f"page_{i + 1}_render", "ok": False,
                        "error": str(exc),
                    })
            report["checks"].append({"name": "renderable", "ok": True})
            full_text = _norm_text(" ".join(texts))
            compact_text = re.sub(r"\s+", "", full_text)

            name = biz.get("name") or ""
            website = biz.get("website") or ""
            name_ok = bool(name and _norm_text(name) in full_text)
            host = urlparse(website if "://" in website else f"https://{website}").hostname or website
            website_ok = bool(
                (website and _norm_text(website) in full_text)
                or (host and _norm_text(host) in full_text)
            )
            report["checks"].append({"name": "business_name", "ok": name_ok})
            report["checks"].append({"name": "business_website", "ok": website_ok})
            if not name_ok or not website_ok:
                report["ok"] = False

            fix_checks = []
            for fix in fixes:
                problem_ok = _text_present(fix.get("problem") or "", full_text, compact_text)
                change_ok = _text_present(
                    fix.get("proposed_change") or "", full_text, compact_text
                )
                fix_checks.append({"name": f"fix_{fix['id']}", "ok": problem_ok and change_ok})
                if not (problem_ok and change_ok):
                    report["ok"] = False
            report["checks"].append({
                "name": "approved_fixes_present",
                "ok": bool(fixes) and all(c["ok"] for c in fix_checks),
                "value": len(fixes),
            })

            placeholders = ("example.com", "example.org", "owner@example", "lorem ipsum", "no recommendations passed")
            placeholder_found = [p for p in placeholders if p in full_text]
            bracket_placeholders = re.findall(
                r"\[[^\]\r\n]{2,80}\]|\{[^{}\r\n]{2,80}\}|<[^<>\r\n]{2,80}>",
                full_text,
            )
            placeholder_found.extend(bracket_placeholders[:10])
            report["checks"].append({
                "name": "no_placeholder_content", "ok": not placeholder_found,
                "value": placeholder_found,
            })
            if placeholder_found:
                report["ok"] = False

            trace_ok = all(
                f"evidence {(_norm_text(audit.get('evidence_snapshot_id') or ''))}" in full_text
                or "traceability" in full_text
                for _ in [0]
            )
            report["checks"].append({
                "name": "evidence_traceability", "ok": trace_ok and "source:" in full_text,
            })
            if not trace_ok:
                report["ok"] = False
        finally:
            try:
                pdf.close()
            except Exception:
                pass
    except Exception as exc:
        report["ok"] = False
        report["checks"].append({"name": "render", "ok": False, "error": str(exc)})

    _persist_qa(audit_id, report)
    return report


def _persist_qa(audit_id: str, report: dict) -> None:
    status = "qa_passed" if report.get("ok") else "qa_failed"
    try:
        update_generated_audit_status(
            audit_id,
            status,
            quality_checked_at=_now(),
            quality_checker="automated_qa",
            notes=json.dumps(report.get("checks", []))[:4000],
        )
    except Exception:
        pass
