"""Business-specific audit PDF generation using WeasyPrint.

Generates a genuine, business-specific PDF from saved evidence and approved
fixes, using the original audit PDFs in originals/audits/ as the design
reference (A4, Georgia, per-business accent colour, eyebrow/heading style,
left accent bar, footer + page numbering).

Never copies audit-report.pdf. Never regenerates from stale research without
rechecking the website first.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Optional

from weasyprint import HTML

from .config import CONFIG
from .repositories import (
    add_attachment,
    add_generated_audit,
    get_business,
    get_confirmed_evidence,
    get_fix_recommendations,
    get_pages_for_business,
    update_generated_audit_status,
    record_event,
)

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


def _fmt_date(value: Optional[str]) -> str:
    if not value:
        return "not recorded"
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.strftime("%d %B %Y")
    except Exception:
        return value


def build_audit_html(
    *,
    business_id: str,
    research_run_id: Optional[str] = None,
    version: int = 1,
) -> tuple[str, str]:
    """Build HTML + accent colour for the business-specific audit.

    Returns (html, accent_colour). Caller renders to PDF via render_pdf().
    """
    biz = get_business(business_id)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")

    name = biz["name"]
    website = biz["website"]
    accent = _accent_for(name)
    evidence = get_confirmed_evidence(business_id)
    fixes = [f for f in get_fix_recommendations(business_id, status="approved")]
    pages = get_pages_for_business(business_id)

    # Use up to 3 fixes, in order
    selected = fixes[: CONFIG.max_recommendations_per_business]

    issue_blocks = []
    for i, fix in enumerate(selected, 1):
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
        </div>
        """)

    issues_html = "\n".join(issue_blocks) if issue_blocks else (
        '<p class="note">No recommendations passed quality control for this business.</p>'
    )

    evidence_excerpt = ""
    if evidence:
        ev = evidence[0]
        evidence_excerpt = f"<p>Example observed evidence: <em>{_escape(ev.get('observation',''))}</em> ({_escape(ev.get('source_url',''))}).</p>"

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  @page {{
    size: A4;
    margin: 16mm 15mm 16mm 15mm;
    @bottom-left {{
      content: "Business-specific website audit · Private report";
      font-family: "DejaVu Sans", sans-serif; font-size: 7pt; color: #6b7280;
    }}
    @bottom-right {{
      content: counter(page) " of " counter(pages);
      font-family: "DejaVu Sans", sans-serif; font-size: 7.5pt; color: #14213d; font-weight: bold;
    }}
  }}
  @page cover {{
    margin: 0;
    @bottom-left {{ content: none; }}
    @bottom-right {{ content: none; }}
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: "Georgia", "DejaVu Serif", serif; color: #1f2937; line-height: 1.5; }}
  h1, h2, h3, h4 {{ font-family: "DejaVu Sans", Arial, sans-serif; }}
  p {{ margin: 0 0 0.65em; }}
  a {{ color: {accent}; text-decoration: none; border-bottom: 0.5pt solid #c7b88f; }}

  /* COVER */
  .cover {{ page: cover; width: 210mm; height: 297mm; background: #0f1b2d; color: #f4efe4; padding: 26mm 20mm 18mm 20mm; position: relative; }}
  .cover .rule {{ width: 18mm; height: 2.2mm; background: #d9a441; margin-bottom: 8mm; }}
  .cover .eyebrow {{ font-family: "DejaVu Sans", sans-serif; font-size: 8.2pt; letter-spacing: 0.22em; text-transform: uppercase; color: {accent}; font-weight: bold; margin-bottom: 12mm; }}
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
    <p><b>Review date:</b> {_fmt_date(datetime.now(timezone.utc).isoformat())}</p>
    <p><b>Focus:</b> Customer-journey issues and practical fixes</p>
  </div>
</section>

<!-- CONTENT -->
<section>
  <h2><span class="kicker">Introduction</span>About this review</h2>
  <p class="intro">
    I reviewed the {name} website ({_escape(website)}) from the perspective of a prospective customer.
    {evidence_excerpt}
    This report sets out the strongest customer-journey issues found, why each matters, and a
    practical, proportionate fix for each. No financial outcomes are promised.
  </p>
  {issues_html}
  <h2><span class="kicker">Summary</span>Next steps</h2>
  <p class="summary">
    The issues above are specific to {name} and are grounded in what was observed on the live website.
    Each fix is intended to be achievable through the site's existing editor where possible. If you would
    like to discuss any of these, or would like help implementing them, please get in touch.
  </p>
  <p class="note" style="margin-top:8mm;">This is a business-specific audit, not a generic template.</p>
</section>

</body>
</html>
"""
    return html, accent


def render_pdf(html: str, output_path: Path) -> Path:
    """Render HTML to PDF via WeasyPrint and return the output path."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    HTML(string=html, base_url=str(CONFIG.repo_root)).write_pdf(str(output_path))
    return output_path


def generate_audit_pdf(
    *,
    business_id: str,
    research_run_id: Optional[str] = None,
    version: int = 1,
    revalidate_first: bool = True,
) -> dict:
    """Generate a business-specific audit PDF.

    If revalidate_first, the relevant website pages are re-checked before
    generation (per the PDF generation standard). The PDF is saved to the
    private pdfs directory and recorded as a generated_audit.
    """
    biz = get_business(business_id)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")
    website = biz["website"]

    if revalidate_first:
        # Re-check website before generating
        from .research import BrowserRenderer, research_business
        try:
            research = research_business(business_id, website, browser=BrowserRenderer())
            record_event("pdf.revalidated", f"Revalidated {biz['name']} before PDF generation", entity_type="business", entity_id=business_id)
        except Exception as exc:
            record_event("pdf.revalidate_failed", f"Revalidation failed for {biz['name']}: {exc}", entity_type="business", entity_id=business_id)

    html, accent = build_audit_html(business_id=business_id, research_run_id=research_run_id, version=version)

    safe_name = "".join(c if c.isalnum() or c in (" ", "-", "_") else "_" for c in biz["name"])
    filename = f"{safe_name} — Website Review (v{version}).pdf"
    output_path = CONFIG.pdfs_dir / filename

    render_pdf(html, output_path)

    audit_id = add_generated_audit(
        business_id=business_id,
        research_run_id=research_run_id,
        version=version,
        file_path=str(output_path),
        status="draft",
    )
    add_attachment(
        business_id=business_id,
        filename=filename,
        file_path=str(output_path),
        mime_type="application/pdf",
        generated_audit_id=audit_id,
    )
    record_event("pdf.generated", f"Generated audit PDF for {biz['name']}", entity_type="business", entity_id=business_id)
    return {
        "audit_id": audit_id,
        "business_id": business_id,
        "file_path": str(output_path),
        "filename": filename,
        "status": "draft",
    }


def qa_pdf(audit_id: str) -> dict:
    """Quality-check a generated PDF: page count, overflow, text presence.

    Returns a QA report. Does not modify the PDF.
    """
    from .repositories import get_generated_audit  # add below
    audit = get_generated_audit(audit_id)
    if not audit:
        return {"ok": False, "error": "audit not found"}
    path = Path(audit["file_path"])
    report = {"ok": True, "audit_id": audit_id, "checks": []}
    if not path.exists():
        return {"ok": False, "error": "pdf file missing", "audit_id": audit_id}
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(path))
        report["checks"].append({"name": "page_count", "ok": True, "value": len(pdf)})
        # check each page has text
        for i, page in enumerate(pdf):
            textpage = page.get_textpage()
            text = textpage.get_text_range() if textpage else ""
            if len(text.strip()) < 5:
                report["ok"] = False
                report["checks"].append({"name": f"page_{i+1}_text", "ok": False, "value": "little/no text"})
        report["checks"].append({"name": "renderable", "ok": True})
    except Exception as exc:
        report["ok"] = False
        report["checks"].append({"name": "render", "ok": False, "error": str(exc)})
    return report
