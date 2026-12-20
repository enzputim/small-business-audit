"""Repository / data-access layer.

All database access goes through here. Methods return sqlite3.Row objects or
dicts and use stable IDs. Nothing is silently overwritten.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
from uuid import uuid4

from .db import connect, transaction


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid4().hex}" if prefix else uuid4().hex


# --------------------------------------------------------------------------- #
# Meta / events
# --------------------------------------------------------------------------- #
def set_meta(key: str, value: str) -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT INTO meta(key, value, updated_at) VALUES(?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, value, _now()),
        )


def get_meta(key: str) -> Optional[str]:
    with connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None


def record_event(
    event_type: str,
    message: str,
    entity_type: Optional[str] = None,
    entity_id: Optional[str] = None,
    metadata: Optional[str] = None,
) -> str:
    eid = _new_id("evt_")
    with transaction() as conn:
        conn.execute(
            "INSERT INTO events(id, event_type, entity_type, entity_id, message, created_at, metadata) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (eid, event_type, entity_type, entity_id, message, _now(), metadata),
        )
    return eid


# --------------------------------------------------------------------------- #
# Businesses
# --------------------------------------------------------------------------- #
def upsert_business(
    *,
    id: Optional[str] = None,
    name: str,
    website: str,
    industry: Optional[str] = None,
    location: Optional[str] = None,
    country: Optional[str] = None,
    city: Optional[str] = None,
    platform: Optional[str] = None,
    platform_verified: bool = False,
    size_evidence: Optional[str] = None,
    size_uncertainty: Optional[str] = None,
    qualification_confidence: Optional[str] = None,
    qualification_reason: Optional[str] = None,
    status: str = "new",
    rejected_reason: Optional[str] = None,
    source: str = "",
    source_url: Optional[str] = None,
    contact_channel: Optional[str] = None,
    contact_channel_verified: bool = False,
    contact_channel_source: Optional[str] = None,
) -> str:
    bid = id or _new_id("biz_")
    now = _now()
    with transaction() as conn:
        existing = conn.execute("SELECT id FROM businesses WHERE id=?", (bid,)).fetchone()
        if existing:
            conn.execute(
                """UPDATE businesses SET
                    name=?, website=?, industry=?, location=?, country=?, city=?,
                    platform=?, platform_verified=?, size_evidence=?, size_uncertainty=?,
                    qualification_confidence=?, qualification_reason=?, status=?,
                    rejected_reason=?, source=?, source_url=?,
                    contact_channel=?, contact_channel_verified=?, contact_channel_source=?,
                    updated_at=?
                 WHERE id=?""",
                (
                    name, website, industry, location, country, city,
                    platform, int(platform_verified), size_evidence, size_uncertainty,
                    qualification_confidence, qualification_reason, status,
                    rejected_reason, source, source_url,
                    contact_channel, int(contact_channel_verified), contact_channel_source,
                    now, bid,
                ),
            )
        else:
            conn.execute(
                """INSERT INTO businesses
                (id, name, website, industry, location, country, city, platform,
                 platform_verified, size_evidence, size_uncertainty,
                 qualification_confidence, qualification_reason, status,
                 rejected_reason, source, source_url, contact_channel,
                 contact_channel_verified, contact_channel_source, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    bid, name, website, industry, location, country, city, platform,
                    int(platform_verified), size_evidence, size_uncertainty,
                    qualification_confidence, qualification_reason, status,
                    rejected_reason, source, source_url, contact_channel,
                    int(contact_channel_verified), contact_channel_source,
                    now, now,
                ),
            )
    return bid


def get_business(business_id: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM businesses WHERE id=?", (business_id,)).fetchone()
        return dict(row) if row else None


def get_business_by_website(website: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM businesses WHERE website=?", (website,)
        ).fetchone()
        return dict(row) if row else None


def list_businesses(status: Optional[str] = None) -> list[dict]:
    with connect() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM businesses WHERE status=? ORDER BY created_at DESC", (status,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM businesses ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Business sources & identity (dedup)
# --------------------------------------------------------------------------- #
def add_business_source(
    business_id: str,
    source: str,
    source_url: Optional[str] = None,
    fact: Optional[str] = None,
) -> str:
    sid = _new_id("src_")
    with transaction() as conn:
        existing = conn.execute(
            "SELECT id FROM business_sources WHERE business_id=? AND source=? AND COALESCE(source_url,'')=COALESCE(?, '')",
            (business_id, source, source_url),
        ).fetchone()
        if existing:
            return existing["id"]
        conn.execute(
            "INSERT INTO business_sources(id, business_id, source, source_url, fact, retrieved_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (sid, business_id, source, source_url, fact, _now()),
        )
    return sid


def add_identity(business_id: str, identity_type: str, identity_value: str) -> Optional[str]:
    """Add a normalised identity value. Returns None if already exists (dedup)."""
    with transaction() as conn:
        existing = conn.execute(
            "SELECT id FROM business_identity WHERE identity_type=? AND identity_value=?",
            (identity_type, identity_value),
        ).fetchone()
        if existing:
            return None
        sid = _new_id("ident_")
        conn.execute(
            "INSERT INTO business_identity(id, business_id, identity_type, identity_value) "
            "VALUES(?, ?, ?, ?)",
            (sid, business_id, identity_type, identity_value),
        )
        return sid


def identity_exists(identity_type: str, identity_value: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM business_identity WHERE identity_type=? AND identity_value=? LIMIT 1",
            (identity_type, identity_value),
        ).fetchone()
        return row is not None


# --------------------------------------------------------------------------- #
# Contacts
# --------------------------------------------------------------------------- #
def upsert_contact(
    *,
    id: Optional[str] = None,
    business_id: str,
    name: Optional[str] = None,
    role: Optional[str] = None,
    channel: Optional[str] = None,
    value: Optional[str] = None,
    source: Optional[str] = None,
    source_url: Optional[str] = None,
    verified: bool = False,
) -> str:
    cid = id or _new_id("con_")
    now = _now()
    with transaction() as conn:
        existing = conn.execute("SELECT id FROM contacts WHERE id=?", (cid,)).fetchone()
        if existing:
            conn.execute(
                """UPDATE contacts SET name=?, role=?, channel=?, value=?,
                 source=?, source_url=?, verified=?, updated_at=? WHERE id=?""",
                (name, role, channel, value, source, source_url, int(verified), now, cid),
            )
        else:
            conn.execute(
                """INSERT INTO contacts
                (id, business_id, name, role, channel, value, source, source_url, verified, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (cid, business_id, name, role, channel, value, source, source_url,
                 int(verified), now, now),
            )
    return cid


# --------------------------------------------------------------------------- #
# Do-not-contact
# --------------------------------------------------------------------------- #
def add_do_not_contact(
    *,
    business_id: str,
    channel: str,
    reason: str,
    contact_id: Optional[str] = None,
    requested_at: Optional[str] = None,
    source: Optional[str] = None,
) -> str:
    did = _new_id("dnc_")
    with transaction() as conn:
        conn.execute(
            "INSERT INTO do_not_contact(id, business_id, contact_id, channel, reason, requested_at, source, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (did, business_id, contact_id, channel, reason, requested_at, source, _now()),
        )
    return did


def is_do_not_contact(business_id: str, channel: Optional[str] = None) -> bool:
    with connect() as conn:
        if channel:
            row = conn.execute(
                "SELECT 1 FROM do_not_contact WHERE business_id=? AND channel=? LIMIT 1",
                (business_id, channel),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT 1 FROM do_not_contact WHERE business_id=? LIMIT 1",
                (business_id,),
            ).fetchone()
        return row is not None


# --------------------------------------------------------------------------- #
# Pages & content
# --------------------------------------------------------------------------- #
def upsert_page(
    *,
    id: Optional[str] = None,
    business_id: str,
    url: str,
    final_url: Optional[str] = None,
    title: Optional[str] = None,
    status_code: Optional[int] = None,
    inspection_method: str = "http",
    rendered_in_browser: bool = False,
    access_limitation: Optional[str] = None,
) -> str:
    pid = id or _new_id("page_")
    with transaction() as conn:
        existing = conn.execute(
            "SELECT id FROM pages WHERE business_id=? AND url=?", (business_id, url)
        ).fetchone()
        if existing:
            pid = existing["id"]
            conn.execute(
                """UPDATE pages SET final_url=?, title=?, status_code=?, inspection_method=?,
                 rendered_in_browser=?, access_limitation=?, inspected_at=? WHERE id=?""",
                (
                    final_url, title, status_code, inspection_method,
                    int(rendered_in_browser), access_limitation, _now(), pid,
                ),
            )
        else:
            conn.execute(
                """INSERT INTO pages
                (id, business_id, url, final_url, title, status_code, inspection_method,
                 rendered_in_browser, inspected_at, access_limitation)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    pid, business_id, url, final_url, title, status_code,
                    inspection_method, int(rendered_in_browser), _now(), access_limitation,
                ),
            )
    return pid


def add_page_content(
    *,
    page_id: str,
    visible_text: Optional[str] = None,
    headings: Optional[str] = None,
    links: Optional[str] = None,
    images: Optional[str] = None,
    screenshot_path: Optional[str] = None,
    raw_html_hash: Optional[str] = None,
) -> str:
    cid = _new_id("cnt_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO page_content
            (id, page_id, visible_text, headings, links, images, screenshot_path, raw_html_hash, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (cid, page_id, visible_text, headings, links, images, screenshot_path, raw_html_hash, _now()),
        )
    return cid


def get_pages_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM pages WHERE business_id=? ORDER BY inspected_at", (business_id,)
        ).fetchall()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Evidence
# --------------------------------------------------------------------------- #
def add_evidence(
    *,
    page_id: str,
    business_id: str,
    section: Optional[str] = None,
    observation: str,
    customer_task: Optional[str] = None,
    label: str = "unverified",
    confidence: str = "low",
    additional_evidence_needed: Optional[str] = None,
    exists_elsewhere: bool = False,
    tested: bool = False,
    source_url: str,
) -> str:
    eid = _new_id("ev_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO evidence
            (id, page_id, business_id, section, observation, customer_task, label, confidence,
             additional_evidence_needed, exists_elsewhere, tested, source_url, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                eid, page_id, business_id, section, observation, customer_task,
                label, confidence, additional_evidence_needed,
                int(exists_elsewhere), int(tested), source_url, _now(),
            ),
        )
    return eid


def get_confirmed_evidence(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM evidence WHERE business_id=? AND label='confirmed' ORDER BY created_at",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Candidate issues
# --------------------------------------------------------------------------- #
def add_candidate_issue(
    *,
    business_id: str,
    evidence_id: Optional[str] = None,
    title: str,
    description: str,
    url: str,
    section: Optional[str] = None,
    customer_need: Optional[str] = None,
    why_it_matters: Optional[str] = None,
    label: str = "unverified",
) -> str:
    iid = _new_id("cand_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO candidate_issues
            (id, business_id, evidence_id, title, description, url, section,
             customer_need, why_it_matters, label, status, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'proposed', ?)""",
            (
                iid, business_id, evidence_id, title, description, url, section,
                customer_need, why_it_matters, label, _now(),
            ),
        )
    return iid


# --------------------------------------------------------------------------- #
# Fix recommendations (versioned)
# --------------------------------------------------------------------------- #
def add_fix_recommendation(
    *,
    business_id: str,
    candidate_issue_id: Optional[str] = None,
    version: int = 1,
    problem: str,
    customer_needs: str,
    current_difficulty: str,
    proposed_change: str,
    location: str,
    finished_result: str,
    implementable_with_existing_tools: bool = False,
    specialist_help_required: bool = False,
    paid_software_required: bool = False,
    owner_verification: Optional[str] = None,
    alternative: Optional[str] = None,
    status: str = "draft",
) -> str:
    fid = _new_id("fix_")
    now = _now()
    with transaction() as conn:
        conn.execute(
            """INSERT INTO fix_recommendations
            (id, business_id, candidate_issue_id, version, problem, customer_needs,
             current_difficulty, proposed_change, location, finished_result,
             implementable_with_existing_tools, specialist_help_required,
             paid_software_required, owner_verification, alternative, status,
             rejection_reason, created_at, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                fid, business_id, candidate_issue_id, version, problem, customer_needs,
                current_difficulty, proposed_change, location, finished_result,
                int(implementable_with_existing_tools), int(specialist_help_required),
                int(paid_software_required), owner_verification, alternative, status,
                None, now, now,
            ),
        )
    return fid


def update_fix_status(fix_id: str, status: str, rejection_reason: Optional[str] = None) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE fix_recommendations SET status=?, rejection_reason=?, updated_at=? WHERE id=?",
            (status, rejection_reason, _now(), fix_id),
        )


def get_fix_recommendations(business_id: str, status: Optional[str] = None) -> list[dict]:
    with connect() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM fix_recommendations WHERE business_id=? AND status=? ORDER BY created_at",
                (business_id, status),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM fix_recommendations WHERE business_id=? ORDER BY created_at",
                (business_id,),
            ).fetchall()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Fix reviews
# --------------------------------------------------------------------------- #
def add_fix_review(
    *,
    fix_recommendation_id: str,
    reviewer_model: str,
    review_version: int = 1,
    agrees: bool = False,
    reasoning: str,
    counter_evidence: Optional[str] = None,
    questions_asked: Optional[str] = None,
    recommendation_valid: bool = False,
    proportionate: bool = False,
    evidence_strong_enough: bool = False,
) -> str:
    rid = _new_id("rev_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO fix_reviews
            (id, fix_recommendation_id, reviewer_model, review_version, agrees,
             reasoning, counter_evidence, questions_asked, recommendation_valid,
             proportionate, evidence_strong_enough, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                rid, fix_recommendation_id, reviewer_model, review_version,
                int(agrees), reasoning, counter_evidence, questions_asked,
                int(recommendation_valid), int(proportionate), int(evidence_strong_enough),
                _now(),
            ),
        )
    return rid


# --------------------------------------------------------------------------- #
# Fix rechecks
# --------------------------------------------------------------------------- #
def add_fix_recheck(
    *,
    fix_recommendation_id: str,
    page_url: str,
    issue_still_exists: bool,
    counter_evidence_found: Optional[str] = None,
    fresh_session: bool = False,
    conclusion: str = "rejected",
) -> str:
    rid = _new_id("rechk_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO fix_rechecks
            (id, fix_recommendation_id, page_url, rechecked_at, issue_still_exists,
             counter_evidence_found, fresh_session, conclusion, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                rid, fix_recommendation_id, page_url, _now(),
                int(issue_still_exists), counter_evidence_found, int(fresh_session),
                conclusion, _now(),
            ),
        )
    return rid


# --------------------------------------------------------------------------- #
# Research runs
# --------------------------------------------------------------------------- #
def add_research_run(
    *,
    business_id: str,
    status: str = "started",
) -> str:
    rid = _new_id("res_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO research_runs
            (id, business_id, status, started_at, pages_inspected, evidence_items,
             candidate_issues, error, ai_models_used)
            VALUES(?, ?, ?, ?, 0, 0, 0, NULL, NULL)""",
            (rid, business_id, status, _now()),
        )
    return rid


def update_research_run(
    *,
    run_id: str,
    status: Optional[str] = None,
    pages_inspected: Optional[int] = None,
    evidence_items: Optional[int] = None,
    candidate_issues: Optional[int] = None,
    error: Optional[str] = None,
    ai_models_used: Optional[str] = None,
) -> None:
    fields = []
    values: list[Any] = []
    if status is not None:
        fields.append("status=?"); values.append(status)
    if pages_inspected is not None:
        fields.append("pages_inspected=?"); values.append(pages_inspected)
    if evidence_items is not None:
        fields.append("evidence_items=?"); values.append(evidence_items)
    if candidate_issues is not None:
        fields.append("candidate_issues=?"); values.append(candidate_issues)
    if error is not None:
        fields.append("error=?"); values.append(error)
    if ai_models_used is not None:
        fields.append("ai_models_used=?"); values.append(ai_models_used)
    if not fields:
        return
    fields.append("ended_at=?"); values.append(_now())
    values.append(run_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE research_runs SET {', '.join(fields)} WHERE id=?", values
        )


# --------------------------------------------------------------------------- #
# AI usage
# --------------------------------------------------------------------------- #
def add_ai_usage(
    *,
    stage: str,
    business_id: str,
    model: str,
    prompt_template: Optional[str] = None,
    prompt_template_version: Optional[str] = None,
    tokens_in: Optional[int] = None,
    tokens_out: Optional[int] = None,
    cost_usd: Optional[float] = None,
    duration_ms: Optional[int] = None,
) -> str:
    aid = _new_id("ai_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO ai_usage
            (id, stage, business_id, model, prompt_template, prompt_template_version,
             tokens_in, tokens_out, cost_usd, duration_ms, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (aid, stage, business_id, model, prompt_template, prompt_template_version,
             tokens_in, tokens_out, cost_usd, duration_ms, _now()),
        )
    return aid


# --------------------------------------------------------------------------- #
# Outreach drafts
# --------------------------------------------------------------------------- #
def add_outreach_draft(
    *,
    business_id: str,
    research_run_id: Optional[str] = None,
    fix_recommendation_id: Optional[str] = None,
    subject: str,
    body: str,
    status: str = "draft",
) -> str:
    oid = _new_id("out_")
    now = _now()
    with transaction() as conn:
        conn.execute(
            """INSERT INTO outreach_drafts
            (id, business_id, research_run_id, fix_recommendation_id, subject, body,
             status, created_at, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (oid, business_id, research_run_id, fix_recommendation_id, subject, body,
             status, now, now),
        )
    return oid


def update_outreach_status(
    outreach_id: str,
    status: str,
    *,
    approved_at: Optional[str] = None,
    approved_by: Optional[str] = None,
    sent_at: Optional[str] = None,
    provider_message_id: Optional[str] = None,
    send_status: Optional[str] = None,
    delivery_confirmed: bool = False,
) -> None:
    fields = ["status=?", "updated_at=?"]
    values: list[Any] = [status, _now()]
    if approved_at is not None:
        fields.append("approved_at=?"); values.append(approved_at)
    if approved_by is not None:
        fields.append("approved_by=?"); values.append(approved_by)
    if sent_at is not None:
        fields.append("sent_at=?"); values.append(sent_at)
    if provider_message_id is not None:
        fields.append("provider_message_id=?"); values.append(provider_message_id)
    if send_status is not None:
        fields.append("send_status=?"); values.append(send_status)
    if delivery_confirmed is not None:
        fields.append("delivery_confirmed=?"); values.append(int(delivery_confirmed))
    values.append(outreach_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE outreach_drafts SET {', '.join(fields)} WHERE id=?", values
        )


def get_outreach_drafts(business_id: str, status: Optional[str] = None) -> list[dict]:
    with connect() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM outreach_drafts WHERE business_id=? AND status=? ORDER BY created_at",
                (business_id, status),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM outreach_drafts WHERE business_id=? ORDER BY created_at DESC",
                (business_id,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_pending_approvals() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM outreach_drafts WHERE status='awaiting_approval' ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Outbound messages
# --------------------------------------------------------------------------- #
def add_outbound_message(
    *,
    outreach_draft_id: str,
    recipient: str,
    sender: str,
    subject: str,
    body: str,
    status: str = "submitted",
    provider_message_id: Optional[str] = None,
    provider_thread_id: Optional[str] = None,
) -> str:
    mid = _new_id("msg_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO outbound_messages
            (id, outreach_draft_id, recipient, sender, subject, body, status,
             provider_message_id, provider_thread_id, submitted_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                mid, outreach_draft_id, recipient, sender, subject, body, status,
                provider_message_id, provider_thread_id, _now(),
            ),
        )
    return mid


def update_outbound_status(
    message_id: str,
    status: str,
    *,
    accepted_at: Optional[str] = None,
    delivered_at: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    fields = ["status=?"]
    values: list[Any] = [status]
    if accepted_at is not None:
        fields.append("accepted_at=?"); values.append(accepted_at)
    if delivered_at is not None:
        fields.append("delivered_at=?"); values.append(delivered_at)
    if error is not None:
        fields.append("error=?"); values.append(error)
    values.append(message_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE outbound_messages SET {', '.join(fields)} WHERE id=?", values
        )


# --------------------------------------------------------------------------- #
# Inbound messages
# --------------------------------------------------------------------------- #
def add_inbound_message(
    *,
    provider_message_id: str,
    provider_thread_id: Optional[str] = None,
    business_id: Optional[str] = None,
    conversation_id: Optional[str] = None,
    sender: str,
    recipient: str,
    subject: Optional[str] = None,
    body: str,
    received_at: str,
    classification: Optional[str] = None,
    classification_confidence: Optional[str] = None,
    classification_reasoning: Optional[str] = None,
    classification_excerpt: Optional[str] = None,
    manual_review: bool = False,
    raw_headers: Optional[str] = None,
) -> str:
    mid = _new_id("inb_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO inbound_messages
            (id, provider_message_id, provider_thread_id, business_id, conversation_id,
             sender, recipient, subject, body, received_at, synced_at,
             classification, classification_confidence, classification_reasoning,
             classification_excerpt, manual_review, raw_headers)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                mid, provider_message_id, provider_thread_id, business_id, conversation_id,
                sender, recipient, subject, body, received_at, _now(),
                classification, classification_confidence, classification_reasoning,
                classification_excerpt, int(manual_review), raw_headers,
            ),
        )
    return mid


def inbound_exists(provider_message_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM inbound_messages WHERE provider_message_id=? LIMIT 1",
            (provider_message_id,),
        ).fetchone()
        return row is not None


# --------------------------------------------------------------------------- #
# Conversations
# --------------------------------------------------------------------------- #
def add_conversation(
    *,
    business_id: str,
    outreach_draft_id: Optional[str] = None,
    status: str = "open",
) -> str:
    cid = _new_id("conv_")
    now = _now()
    with transaction() as conn:
        conn.execute(
            """INSERT INTO conversations
            (id, business_id, outreach_draft_id, status, last_activity_at, created_at)
            VALUES(?, ?, ?, ?, ?, ?)""",
            (cid, business_id, outreach_draft_id, status, now, now),
        )
    return cid


def update_conversation_activity(conversation_id: str) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE conversations SET last_activity_at=? WHERE id=?", (_now(), conversation_id)
        )


# --------------------------------------------------------------------------- #
# Follow-ups
# --------------------------------------------------------------------------- #
def add_follow_up(
    *,
    conversation_id: str,
    outreach_draft_id: Optional[str] = None,
    status: str = "drafted",
) -> str:
    fid = _new_id("fu_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO follow_ups
            (id, conversation_id, outreach_draft_id, status)
            VALUES(?, ?, ?, ?)""",
            (fid, conversation_id, outreach_draft_id, status),
        )
    return fid


# --------------------------------------------------------------------------- #
# Generated audits
# --------------------------------------------------------------------------- #
def add_generated_audit(
    *,
    business_id: str,
    research_run_id: Optional[str] = None,
    version: int = 1,
    file_path: str,
    status: str = "draft",
    evidence_snapshot_id: Optional[str] = None,
) -> str:
    aid = _new_id("audit_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO generated_audits
            (id, business_id, research_run_id, version, file_path, status,
             evidence_snapshot_id, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
            (aid, business_id, research_run_id, version, file_path, status,
             evidence_snapshot_id, _now()),
        )
    return aid


def update_generated_audit_status(
    audit_id: str,
    status: str,
    *,
    quality_checked_at: Optional[str] = None,
    quality_checker: Optional[str] = None,
    notes: Optional[str] = None,
) -> None:
    fields = ["status=?"]
    values: list[Any] = [status]
    if quality_checked_at is not None:
        fields.append("quality_checked_at=?"); values.append(quality_checked_at)
    if quality_checker is not None:
        fields.append("quality_checker=?"); values.append(quality_checker)
    if notes is not None:
        fields.append("notes=?"); values.append(notes)
    values.append(audit_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE generated_audits SET {', '.join(fields)} WHERE id=?", values
        )


def get_generated_audit(audit_id: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM generated_audits WHERE id=?", (audit_id,)).fetchone()
        return dict(row) if row else None


# --------------------------------------------------------------------------- #
# Attachments
# --------------------------------------------------------------------------- #
def add_attachment(
    *,
    business_id: str,
    filename: str,
    file_path: str,
    mime_type: Optional[str] = None,
    conversation_id: Optional[str] = None,
    generated_audit_id: Optional[str] = None,
) -> str:
    aid = _new_id("att_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO attachments
            (id, business_id, conversation_id, generated_audit_id, filename,
             file_path, mime_type, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
            (aid, business_id, conversation_id, generated_audit_id, filename,
             file_path, mime_type, _now()),
        )
    return aid


# --------------------------------------------------------------------------- #
# Approvals
# --------------------------------------------------------------------------- #
def add_approval(
    *,
    entity_type: str,
    entity_id: str,
    status: str = "pending",
) -> str:
    aid = _new_id("appr_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO approvals
            (id, entity_type, entity_id, status, requested_at)
            VALUES(?, ?, ?, ?, ?)""",
            (aid, entity_type, entity_id, status, _now()),
        )
    return aid


def update_approval(
    approval_id: str,
    status: str,
    *,
    decided_by: Optional[str] = None,
    decision_note: Optional[str] = None,
) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE approvals SET status=?, decided_at=?, decided_by=?, decision_note=? WHERE id=?",
            (status, _now(), decided_by, decision_note, approval_id),
        )


# --------------------------------------------------------------------------- #
# Automation runs
# --------------------------------------------------------------------------- #
def add_automation_run(
    *,
    id: str,
    name: str,
    status: str = "started",
) -> None:
    with transaction() as conn:
        conn.execute(
            """INSERT INTO automation_runs
            (id, name, status, started_at, ended_at, outcome, error, summary)
            VALUES(?, ?, ?, ?, NULL, NULL, NULL, NULL)""",
            (id, name, status, _now()),
        )


def complete_automation_run(
    *,
    id: str,
    outcome: str,
    summary: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE automation_runs SET status='completed', ended_at=?, outcome=?, error=?, summary=? WHERE id=?",
            (_now(), outcome, error, summary, id),
        )


# --------------------------------------------------------------------------- #
# Daily summaries
# --------------------------------------------------------------------------- #
def add_daily_summary(
    *,
    run_date: str,
    **counts: int,
) -> str:
    sid = _new_id("daily_")
    defaults = {
        "businesses_discovered": 0,
        "businesses_qualified": 0,
        "businesses_rejected": 0,
        "websites_researched": 0,
        "issues_confirmed": 0,
        "fixes_approved": 0,
        "outreach_drafts_created": 0,
        "messages_sent": 0,
        "replies_received": 0,
        "pdfs_generated": 0,
        "errors": "",
    }
    defaults.update(counts)
    with transaction() as conn:
        # Upsert so re-runs the same day update rather than violate UNIQUE(run_date)
        conn.execute(
            """INSERT INTO daily_summaries
            (id, run_date, businesses_discovered, businesses_qualified,
             businesses_rejected, websites_researched, issues_confirmed,
             fixes_approved, outreach_drafts_created, messages_sent,
             replies_received, pdfs_generated, errors, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_date) DO UPDATE SET
              businesses_discovered=excluded.businesses_discovered,
              businesses_qualified=excluded.businesses_qualified,
              businesses_rejected=excluded.businesses_rejected,
              websites_researched=excluded.websites_researched,
              issues_confirmed=excluded.issues_confirmed,
              fixes_approved=excluded.fixes_approved,
              outreach_drafts_created=excluded.outreach_drafts_created,
              messages_sent=excluded.messages_sent,
              replies_received=excluded.replies_received,
              pdfs_generated=excluded.pdfs_generated,
              errors=excluded.errors,
              created_at=excluded.created_at""",
            (
                sid, run_date,
                defaults["businesses_discovered"], defaults["businesses_qualified"],
                defaults["businesses_rejected"], defaults["websites_researched"],
                defaults["issues_confirmed"], defaults["fixes_approved"],
                defaults["outreach_drafts_created"], defaults["messages_sent"],
                defaults["replies_received"], defaults["pdfs_generated"],
                defaults["errors"], _now(),
            ),
        )
    return sid


# --------------------------------------------------------------------------- #
# Additional accessors used by conversations / inbox
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Additional accessors used by conversations / inbox
# --------------------------------------------------------------------------- #
def update_inbound_classification(
    inbound_id: str,
    *,
    category: str,
    confidence: str,
    reasoning: Optional[str] = None,
    excerpt: Optional[str] = None,
    manual_review: bool = False,
) -> None:
    with transaction() as conn:
        conn.execute(
            """UPDATE inbound_messages SET classification=?, classification_confidence=?,
             classification_reasoning=?, classification_excerpt=?, manual_review=?
             WHERE id=?""",
            (category, confidence, reasoning, excerpt, int(manual_review), inbound_id),
        )


def get_business_by_sender(sender_email: str) -> Optional[str]:
    """Match an inbound sender to a business via outbound message recipients."""
    with connect() as conn:
        row = conn.execute(
            "SELECT DISTINCT od.business_id FROM outbound_messages om "
            "JOIN outreach_drafts od ON od.id = om.outreach_draft_id "
            "WHERE lower(om.recipient)=lower(?) LIMIT 1",
            (sender_email,),
        ).fetchone()
        return row["business_id"] if row else None


def link_inbound_to_conversation(inbound_id: str, conversation_id: str) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE inbound_messages SET conversation_id=? WHERE id=?",
            (conversation_id, inbound_id),
        )


def get_outreach_draft(business_id: str, status: str = "sent") -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM outreach_drafts WHERE business_id=? AND status=? ORDER BY created_at DESC LIMIT 1",
            (business_id, status),
        ).fetchone()
        return dict(row) if row else None


def get_all_businesses() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM businesses ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_businesses_by_status(status: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM businesses WHERE status=? ORDER BY created_at DESC", (status,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_conversations_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM conversations WHERE business_id=? ORDER BY last_activity_at DESC",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_recent_events(limit: int = 50) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM events ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_dashboard_counts() -> dict[str, int]:
    with connect() as conn:
        def count(table: str, where: str = "", params=()) -> int:
            row = conn.execute(f"SELECT COUNT(*) AS c FROM {table} {where}", params).fetchone()
            return row["c"]

        return {
            "businesses_total": count("businesses"),
            "businesses_qualified": count("businesses", "WHERE status='qualified'"),
            "businesses_rejected": count("businesses", "WHERE status='rejected'"),
            "businesses_researched": count("businesses", "WHERE status='researched'"),
            "pages_inspected": count("pages"),
            "evidence_items": count("evidence"),
            "candidate_issues": count("candidate_issues"),
            "fixes_draft": count("fix_recommendations", "WHERE status='draft'"),
            "fixes_under_review": count("fix_recommendations", "WHERE status='under_review'"),
            "fixes_approved": count("fix_recommendations", "WHERE status='approved'"),
            "fixes_rejected": count("fix_recommendations", "WHERE status='rejected'"),
            "outreach_drafts": count("outreach_drafts", "WHERE status='draft'"),
            "outreach_awaiting_approval": count("outreach_drafts", "WHERE status='awaiting_approval'"),
            "outreach_approved": count("outreach_drafts", "WHERE status='approved'"),
            "messages_sent": count("outbound_messages", "WHERE status IN ('accepted','delivered')"),
            "replies_received": count("inbound_messages"),
            "conversations_open": count("conversations", "WHERE status='open'"),
            "pdfs_generated": count("generated_audits"),
            "do_not_contact": count("do_not_contact"),
        }
