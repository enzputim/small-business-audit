"""Assemble complete per-business dossiers and export them under private/.

A dossier combines profile/contact details, immutable review snapshot metadata,
sources, evidence, fixes with reviews/rechecks, drafts and actual sent messages,
generated PDFs, inbound replies (raw headers/body + classifications), and
conservative impact events. Exports are written only under ``private/dossiers``.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .config import CONFIG
from .repositories import (
    get_approvals_for_business,
    get_attachments_for_business,
    get_audit_snapshots_for_business,
    get_business,
    get_business_sources,
    get_contacts_for_business,
    get_conversations_for_business,
    get_do_not_contact_for_business,
    get_events_for_business,
    get_evidence_for_business,
    get_fix_recommendations,
    get_fix_rechecks,
    get_fix_reviews,
    get_generated_audits_for_business,
    get_impact_events_for_business,
    get_inbound_messages_for_business,
    get_latest_research_run,
    get_outbound_messages_for_draft,
    get_outreach_drafts,
    get_research_runs_for_business,
)
from .snapshots import collect_fix_trace, parse_snapshot_content


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_filename_part(name: str) -> str:
    normalised = unicodedata.normalize("NFKD", name or "")
    ascii_name = normalised.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9 _-]+", "_", ascii_name).strip(" ._-")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:80] or "business"


def build_dossier(business_id: str) -> dict[str, Any]:
    """Assemble the complete dossier for one business from DB + stored files."""
    biz = get_business(business_id)
    if not biz:
        raise ValueError(f"Unknown business {business_id}")

    contacts = get_contacts_for_business(business_id)
    sources = get_business_sources(business_id)
    evidence = get_evidence_for_business(business_id)
    pages = None
    raw_fixes = get_fix_recommendations(business_id)
    fixes: list[dict[str, Any]] = []
    for fix in raw_fixes:
        trace = collect_fix_trace(business_id, fix, pages)
        fixes.append({
            **fix,
            "evidence": trace,
            "reviews": get_fix_reviews(fix["id"]),
            "rechecks": get_fix_rechecks(fix["id"]),
        })

    drafts: list[dict[str, Any]] = []
    sent_messages: list[dict[str, Any]] = []
    for draft in get_outreach_drafts(business_id):
        outbound = get_outbound_messages_for_draft(draft["id"])
        sent_messages.extend(outbound)
        drafts.append({**draft, "outbound": outbound})
    sent_messages.sort(key=lambda m: (m.get("submitted_at") or "", m.get("id") or ""), reverse=True)

    inbound = get_inbound_messages_for_business(business_id)
    replies: list[dict[str, Any]] = []
    for msg in inbound:
        replies.append({
            **msg,
            "raw_headers": msg.get("raw_headers") or "",
            "body": msg.get("body") or "",
            "classification": msg.get("classification"),
            "classification_confidence": msg.get("classification_confidence"),
            "classification_reasoning": msg.get("classification_reasoning"),
            "classification_excerpt": msg.get("classification_excerpt"),
            "manual_review": bool(msg.get("manual_review")),
        })

    snapshots = get_audit_snapshots_for_business(business_id)
    latest_snapshot = None
    snapshot_summaries = []
    for snap in snapshots:
        summary = {
            "id": snap.get("id"),
            "business_id": snap.get("business_id"),
            "research_run_id": snap.get("research_run_id"),
            "schema_version": snap.get("schema_version"),
            "content_sha256": snap.get("content_sha256"),
            "reviewed_at": snap.get("reviewed_at"),
            "created_at": snap.get("created_at"),
        }
        snapshot_summaries.append(summary)
        if latest_snapshot is None:
            latest_snapshot = {
                **summary,
                "content": parse_snapshot_content(snap),
            }

    research_runs = get_research_runs_for_business(business_id)
    latest_research = get_latest_research_run(business_id)
    review_date = None
    if latest_snapshot and latest_snapshot.get("reviewed_at"):
        review_date = latest_snapshot["reviewed_at"]
    elif latest_research:
        review_date = latest_research.get("ended_at") or latest_research.get("started_at")

    pdfs = get_generated_audits_for_business(business_id)
    attachments = get_attachments_for_business(business_id)
    impact_events = get_impact_events_for_business(business_id)
    conversations = get_conversations_for_business(business_id)
    do_not_contact = get_do_not_contact_for_business(business_id)
    approvals = get_approvals_for_business(business_id)
    events = get_events_for_business(business_id, limit=200)

    return {
        "generated_at": _now_iso(),
        "business_id": business_id,
        "business": biz,
        "profile": {
            "name": biz.get("name"),
            "website": biz.get("website"),
            "location": biz.get("location"),
            "city": biz.get("city"),
            "country": biz.get("country"),
            "industry": biz.get("industry"),
            "status": biz.get("status"),
            "source": biz.get("source"),
            "source_url": biz.get("source_url"),
            "contact_channel": biz.get("contact_channel"),
            "contact_channel_source": biz.get("contact_channel_source"),
            "contact_channel_verified": bool(biz.get("contact_channel_verified")),
            "qualification_confidence": biz.get("qualification_confidence"),
            "qualification_reason": biz.get("qualification_reason"),
        },
        "contacts": contacts,
        "contact_channel": biz.get("contact_channel"),
        "contact_channel_source": biz.get("contact_channel_source"),
        "review_date": review_date,
        "snapshot": latest_snapshot,
        "snapshots": snapshot_summaries,
        "sources": sources,
        "evidence": evidence,
        "fixes": fixes,
        "drafts": drafts,
        "sent_messages": sent_messages,
        "pdfs": pdfs,
        "attachments": attachments,
        "replies": replies,
        "inbound": inbound,
        "impact_events": impact_events,
        "conversations": conversations,
        "do_not_contact": do_not_contact,
        "approvals": approvals,
        "research_runs": research_runs,
        "latest_research": latest_research,
        "events": events,
    }


def _md_escape(value: Any) -> str:
    return str(value if value is not None else "")


def dossier_to_markdown(dossier: dict[str, Any]) -> str:
    profile = dossier.get("profile") or {}
    lines: list[str] = []
    lines.append(f"# Business Dossier — {_md_escape(profile.get('name'))}")
    lines.append("")
    lines.append(f"- Business ID: {_md_escape(dossier.get('business_id'))}")
    lines.append(f"- Website: {_md_escape(profile.get('website'))}")
    lines.append(f"- Location: {_md_escape(profile.get('location') or profile.get('city'))}")
    lines.append(f"- Country: {_md_escape(profile.get('country'))}")
    lines.append(f"- Industry: {_md_escape(profile.get('industry'))}")
    lines.append(f"- Status: {_md_escape(profile.get('status'))}")
    lines.append(f"- Review date: {_md_escape(dossier.get('review_date') or 'not recorded')}")
    lines.append(f"- Generated: {_md_escape(dossier.get('generated_at'))}")
    lines.append("")

    snap = dossier.get("snapshot")
    lines.append("## Immutable Audit Snapshot")
    if snap:
        lines.append(f"- Snapshot ID: {_md_escape(snap.get('id'))}")
        lines.append(f"- Reviewed at: {_md_escape(snap.get('reviewed_at'))}")
        lines.append(f"- Content SHA-256: {_md_escape(snap.get('content_sha256'))}")
        lines.append(f"- Schema version: {_md_escape(snap.get('schema_version'))}")
    else:
        lines.append("No immutable audit snapshot recorded yet.")
    lines.append("")

    lines.append("## Contacts and Sources")
    contacts = dossier.get("contacts") or []
    if contacts:
        for c in contacts:
            lines.append(
                f"- {_md_escape(c.get('name'))} ({_md_escape(c.get('role'))}) · "
                f"{_md_escape(c.get('channel'))}: {_md_escape(c.get('value'))} · "
                f"source: {_md_escape(c.get('source'))} {_md_escape(c.get('source_url') or '')}"
            )
    else:
        lines.append("- Contact channel: "
                     f"{_md_escape(dossier.get('contact_channel'))} "
                     f"(source: {_md_escape(dossier.get('contact_channel_source'))})")
    for s in dossier.get("sources") or []:
        lines.append(
            f"- Source: {_md_escape(s.get('source'))} · {_md_escape(s.get('source_url'))} · "
            f"{_md_escape(s.get('fact'))}"
        )
    lines.append("")

    lines.append("## Evidence")
    for e in dossier.get("evidence") or []:
        lines.append(
            f"- [{_md_escape(e.get('label'))}/{_md_escape(e.get('confidence'))}] "
            f"{_md_escape(e.get('source_url'))} · {_md_escape(e.get('section'))}: "
            f"{_md_escape(e.get('observation'))}"
        )
    if not dossier.get("evidence"):
        lines.append("No evidence recorded.")
    lines.append("")

    lines.append("## Fixes")
    for f in dossier.get("fixes") or []:
        lines.append(f"### {_md_escape(f.get('problem'))} ({_md_escape(f.get('status'))})")
        lines.append(f"- Fix ID: {_md_escape(f.get('id'))}")
        lines.append(f"- Proposed change: {_md_escape(f.get('proposed_change'))}")
        lines.append(f"- Location: {_md_escape(f.get('location'))}")
        lines.append(f"- Finished result: {_md_escape(f.get('finished_result'))}")
        if f.get("rejection_reason"):
            lines.append(f"- Rejection reason: {_md_escape(f.get('rejection_reason'))}")
        trace = f.get("evidence") or {}
        if trace.get("quote"):
            lines.append(f"- Evidence quote: {_md_escape(trace.get('quote'))}")
        if trace.get("source_url"):
            lines.append(f"- Evidence URL: {_md_escape(trace.get('source_url'))}")
        for r in f.get("reviews") or []:
            lines.append(
                f"- Review: agrees={bool(r.get('agrees'))} · "
                f"{_md_escape(r.get('reasoning'))}"
            )
        for rc in f.get("rechecks") or []:
            lines.append(
                f"- Recheck: {_md_escape(rc.get('conclusion'))} · "
                f"issue_still_exists={bool(rc.get('issue_still_exists'))} · "
                f"{_md_escape(rc.get('page_url'))}"
            )
        lines.append("")
    if not dossier.get("fixes"):
        lines.append("No fixes recorded.")
        lines.append("")

    lines.append("## Drafts and Sent Messages")
    for d in dossier.get("drafts") or []:
        lines.append(
            f"- Draft {_md_escape(d.get('id'))} [{_md_escape(d.get('kind'))}/"
            f"{_md_escape(d.get('status'))}] mirror: {_md_escape(d.get('mirror_status'))} · "
            f"to {_md_escape(d.get('recipient'))} · subject: {_md_escape(d.get('subject'))}"
        )
        for o in d.get("outbound") or []:
            lines.append(
                f"  - Outbound {_md_escape(o.get('id'))} status={_md_escape(o.get('status'))} "
                f"source={_md_escape(o.get('source'))} submitted={_md_escape(o.get('submitted_at'))} "
                f"accepted={_md_escape(o.get('accepted_at'))} "
                f"delivered={_md_escape(o.get('delivered_at') or 'not confirmed')}"
            )
    if not dossier.get("drafts"):
        lines.append("No drafts recorded.")
    lines.append("")

    lines.append("## Generated PDFs")
    for p in dossier.get("pdfs") or []:
        lines.append(
            f"- v{_md_escape(p.get('version'))} [{_md_escape(p.get('status'))}] "
            f"{_md_escape(Path(p.get('file_path') or '').name)} · "
            f"created {_md_escape(p.get('created_at'))}"
        )
    if not dossier.get("pdfs"):
        lines.append("No PDFs generated.")
    lines.append("")

    lines.append("## Replies")
    for m in dossier.get("replies") or []:
        lines.append(
            f"### {_md_escape(m.get('subject') or '(no subject)')} — "
            f"{_md_escape(m.get('classification') or 'unclassified')} "
            f"({_md_escape(m.get('classification_confidence') or '')})"
        )
        lines.append(f"- From: {_md_escape(m.get('sender'))}")
        lines.append(f"- Received: {_md_escape(m.get('received_at'))}")
        lines.append(f"- Manual review: {bool(m.get('manual_review'))}")
        if m.get("classification_reasoning"):
            lines.append(f"- Reasoning: {_md_escape(m.get('classification_reasoning'))}")
        lines.append(f"- Body:\n\n```\n{_md_escape(m.get('body'))}\n```")
        if m.get("raw_headers"):
            lines.append(f"- Raw headers:\n\n```\n{_md_escape(m.get('raw_headers'))}\n```")
        lines.append("")
    if not dossier.get("replies"):
        lines.append("No replies recorded.")
        lines.append("")

    lines.append("## Impact Events")
    for i in dossier.get("impact_events") or []:
        lines.append(
            f"- {_md_escape(i.get('occurred_at'))} · {_md_escape(i.get('event_type'))} · "
            f"source={_md_escape(i.get('source'))} · {_md_escape(i.get('note'))}"
        )
    if not dossier.get("impact_events"):
        lines.append("No impact events recorded.")
    lines.append("")

    lines.append("## Recent Events")
    for ev in dossier.get("events") or []:
        lines.append(
            f"- {_md_escape(ev.get('created_at'))} · {_md_escape(ev.get('event_type'))} · "
            f"{_md_escape(ev.get('message'))}"
        )
    lines.append("")
    return "\n".join(lines)


def export_dossier(business_id: str, fmt: str = "json") -> Path:
    """Write a JSON or Markdown dossier export under private/dossiers only."""
    fmt_norm = (fmt or "json").strip().lower()
    if fmt_norm in ("md", "markdown"):
        fmt_norm = "md"
        suffix = "md"
    elif fmt_norm == "json":
        suffix = "json"
    else:
        raise ValueError("Unsupported dossier export format; use json or md")
    dossier = build_dossier(business_id)
    out_dir = CONFIG.private_dir / "dossiers"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = _safe_filename_part((dossier.get("profile") or {}).get("name") or "business")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    filename = f"{safe} - Dossier ({business_id}) - {stamp}.{suffix}"
    path = out_dir / filename
    root = out_dir.resolve()
    resolved = path.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError("Dossier export path escapes private dossiers directory") from exc
    if suffix == "json":
        content = json.dumps(dossier, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    else:
        content = dossier_to_markdown(dossier)
    path.write_text(content, encoding="utf-8")
    try:
        path.chmod(0o600)
    except Exception:
        pass
    return path
