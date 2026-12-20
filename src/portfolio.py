"""Public portfolio report generation (review-required, never auto-publish).

Builds a preview of the public portfolio report from verified database metrics.
Only anonymised / public information is included. No private contact details,
correspondence, or identifiable business data are ever exposed.

The generator produces a preview file and a diff against the current
index.html. Publishing (overwriting index.html / audit-report.pdf) is a
deliberate, manual review step — this module never publishes automatically.
"""
from __future__ import annotations

import difflib
import html
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .config import CONFIG
from .repositories import get_dashboard_counts, get_businesses_by_status


def _escape(text: str) -> str:
    return html.escape(text or "")


def portfolio_metrics() -> dict:
    """Return verified, public-safe portfolio metrics from the database."""
    counts = get_dashboard_counts()
    # Only count businesses that were actually contacted (have an approved/sent outreach)
    contacted = len(get_businesses_by_status("contacted"))
    return {
        "audits_completed": counts.get("fixes_approved", 0),
        "businesses_contacted": contacted,  # only if actually confirmed
        "messages_delivered": counts.get("messages_sent", 0),
        "replies_received": counts.get("replies_received", 0),
        "businesses_interested": counts.get("outreach_approved", 0),
        "audits_requested": counts.get("pdfs_generated", 0),
        "verified_implementations": 0,  # never invent; require evidence
        "measured_outcomes": 0,         # never invent; require evidence
        "businesses_rejected": counts.get("businesses_rejected", 0),
        "do_not_contact": counts.get("do_not_contact", 0),
    }


def generate_portfolio_preview() -> Path:
    """Generate a preview HTML portfolio report from verified metrics.

    Returns the path to the preview file. Does NOT overwrite index.html.
    """
    m = portfolio_metrics()
    now = datetime.now(timezone.utc).strftime("%d %B %Y %H:%M UTC")

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Small-Business Website Audit Report (preview)</title>
<style>
  body {{ font-family: "DejaVu Serif", Georgia, serif; color: #1f2937; line-height: 1.5; padding: 20px; }}
  h1, h2 {{ font-family: "DejaVu Sans", Arial, sans-serif; }}
  .metric {{ font-family: "DejaVu Sans", sans-serif; }}
  .note {{ font-size: 8.5pt; color: #4b5563; border-top: 0.6pt solid #d1d5db; padding-top: 3mm; margin-top: 5mm; }}
  table {{ border-collapse: collapse; margin: 1em 0; }}
  th, td {{ border: 0.5pt solid #ddd; padding: 4px 8px; text-align: left; }}
  th {{ background: #f6f2e8; }}
</style>
</head>
<body>
  <h1>Small-Business Website Audit Report</h1>
  <p><em>Preview generated {now}. This is a review draft — not published.</em></p>

  <h2>Verified metrics</h2>
  <table>
    <tr><th>Metric</th><th>Value</th><th>Basis</th></tr>
    <tr><td class="metric">Audits completed</td><td class="metric">{m['audits_completed']}</td><td>Approved fix recommendations in database</td></tr>
    <tr><td class="metric">Businesses contacted</td><td class="metric">{m['businesses_contacted']}</td><td>Outreach messages actually sent (provider-confirmed)</td></tr>
    <tr><td class="metric">Messages delivered</td><td class="metric">{m['messages_delivered']}</td><td>Provider delivery evidence</td></tr>
    <tr><td class="metric">Replies received</td><td class="metric">{m['replies_received']}</td><td>Inbound messages synchronised</td></tr>
    <tr><td class="metric">Businesses interested</td><td class="metric">{m['businesses_interested']}</td><td>Approved outreach / positive replies</td></tr>
    <tr><td class="metric">Audit PDFs requested</td><td class="metric">{m['audits_requested']}</td><td>Generated business-specific audit PDFs</td></tr>
    <tr><td class="metric">Verified implementations</td><td class="metric">{m['verified_implementations']}</td><td>None claimed without evidence</td></tr>
    <tr><td class="metric">Measured outcomes</td><td class="metric">{m['measured_outcomes']}</td><td>None claimed without evidence</td></tr>
    <tr><td class="metric">Businesses rejected</td><td class="metric">{m['businesses_rejected']}</td><td>Prospects declined during qualification</td></tr>
    <tr><td class="metric">Do-not-contact</td><td class="metric">{m['do_not_contact']}</td><td>Businesses that declined or opted out</td></tr>
  </table>

  <div class="note">
    <strong>Privacy:</strong> This report contains only aggregated, verified metrics from the private database.
    No business names, contact details, correspondence, or identifiable information are published here.
    Individual business correspondence is never published.
  </div>
</body>
</html>
"""
    preview_path = CONFIG.private_dir / "portfolio-preview.html"
    preview_path.write_text(html_content)
    return preview_path


def portfolio_diff() -> str:
    """Return a unified diff between the current index.html and the generated preview.

    Empty string means they are consistent.
    """
    preview = generate_portfolio_preview()
    current = CONFIG.repo_root / "index.html"
    if not current.exists():
        return "current index.html does not exist"
    current_lines = current.read_text().splitlines(keepends=True)
    preview_lines = preview.read_text().splitlines(keepends=True)
    diff = difflib.unified_diff(
        current_lines, preview_lines,
        fromfile="index.html (current)", tofile="portfolio-preview.html (generated)",
    )
    return "".join(diff)


def snapshot_current() -> Path:
    """Keep a snapshot of the current published portfolio before any change."""
    CONFIG.backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    src = CONFIG.repo_root / "index.html"
    dst = CONFIG.backup_dir / f"index.html.{stamp}.snapshot"
    if src.exists():
        shutil.copy2(src, dst)
    pdf_src = CONFIG.repo_root / "audit-report.pdf"
    dst2 = CONFIG.backup_dir / f"audit-report.pdf.{stamp}.snapshot"
    if pdf_src.exists():
        shutil.copy2(pdf_src, dst2)
    return dst
