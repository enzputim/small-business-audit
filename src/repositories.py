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


def get_business_by_domain(domain: str) -> Optional[dict]:
    """Find a business by normalised identity domain (dedup across www/scheme)."""
    if not domain:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT b.* FROM businesses b "
            "JOIN business_identity bi ON bi.business_id=b.id "
            "WHERE bi.identity_type='domain' AND bi.identity_value=? LIMIT 1",
            (domain.lower(),),
        ).fetchone()
        if row:
            return dict(row)
        # Fallback for older records without an identity row.
        rows = conn.execute("SELECT * FROM businesses").fetchall()
        for r in rows:
            w = r["website"] or ""
            host = w.split("://", 1)[-1].split("/", 1)[0].lower()
            if host.startswith("www."):
                host = host[4:]
            if host == domain.lower():
                return dict(r)
        return None


def update_business_status(business_id: str, status: str, **fields: Any) -> None:
    """Update business status and optional columns without overwriting the rest."""
    allowed = {
        "rejected_reason", "qualification_confidence", "qualification_reason",
        "contact_channel", "contact_channel_verified", "contact_channel_source",
        "size_evidence", "size_uncertainty",
    }
    sets = ["status=?", "updated_at=?"]
    values: list[Any] = [status, _now()]
    for key, value in fields.items():
        if key in allowed:
            sets.append(f"{key}=?")
            values.append(int(value) if key == "contact_channel_verified" else value)
    values.append(business_id)
    with transaction() as conn:
        conn.execute(f"UPDATE businesses SET {', '.join(sets)} WHERE id=?", values)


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


def get_business_sources(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM business_sources WHERE business_id=? ORDER BY retrieved_at",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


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


def get_business_by_identity(identity_type: str, identity_value: str) -> Optional[dict]:
    """Find a business by any normalised identity (domain/contact_channel)."""
    if not identity_value:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT b.* FROM businesses b "
            "JOIN business_identity bi ON bi.business_id=b.id "
            "WHERE bi.identity_type=? AND bi.identity_value=? LIMIT 1",
            (identity_type, str(identity_value).strip().lower()),
        ).fetchone()
        return dict(row) if row else None


def get_identity_values(identity_type: str) -> set[str]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT identity_value FROM business_identity WHERE identity_type=?",
            (identity_type,),
        ).fetchall()
        return {str(r["identity_value"]).lower() for r in rows if r["identity_value"]}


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


def get_contacts_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM contacts WHERE business_id=? ORDER BY created_at", (business_id,)
        ).fetchall()
        return [dict(r) for r in rows]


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
    """Record a do-not-contact entry idempotently (UNIQUE business_id, channel)."""
    channel = (channel or "email").strip().lower()
    with transaction() as conn:
        existing = conn.execute(
            "SELECT id FROM do_not_contact WHERE business_id=? AND channel=?",
            (business_id, channel),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE do_not_contact SET reason=?, contact_id=COALESCE(?, contact_id), "
                "requested_at=COALESCE(requested_at, ?), source=COALESCE(source, ?) WHERE id=?",
                (reason, contact_id, requested_at, source, existing["id"]),
            )
            return existing["id"]
        did = _new_id("dnc_")
        conn.execute(
            "INSERT INTO do_not_contact(id, business_id, contact_id, channel, reason, requested_at, source, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (did, business_id, contact_id, channel, reason, requested_at, source, _now()),
        )
    return did


def is_do_not_contact(business_id: str, channel: Optional[str] = None) -> bool:
    with connect() as conn:
        if channel:
            channel = channel.strip().lower()
            row = conn.execute(
                "SELECT 1 FROM do_not_contact WHERE business_id=? AND (channel=? OR channel='all') LIMIT 1",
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


def get_latest_page_content(page_id: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM page_content WHERE page_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (page_id,),
        ).fetchone()
        return dict(row) if row else None


def get_page_by_url(business_id: str, url: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM pages WHERE business_id=? AND (url=? OR final_url=?) ORDER BY inspected_at DESC LIMIT 1",
            (business_id, url, url),
        ).fetchone()
        return dict(row) if row else None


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


def get_evidence_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM evidence WHERE business_id=? ORDER BY created_at",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_evidence(evidence_id: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM evidence WHERE id=?", (evidence_id,)).fetchone()
        return dict(row) if row else None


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


def link_candidate_issue_evidence(candidate_id: str, evidence_id: str) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE candidate_issues SET evidence_id=? WHERE id=?",
            (evidence_id, candidate_id),
        )


def get_candidate_issue(candidate_id: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM candidate_issues WHERE id=?", (candidate_id,)).fetchone()
        return dict(row) if row else None


def update_candidate_issue_status(candidate_id: str, status: str) -> None:
    with transaction() as conn:
        conn.execute("UPDATE candidate_issues SET status=? WHERE id=?", (status, candidate_id))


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


def get_fix_recommendation(fix_id: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM fix_recommendations WHERE id=?", (fix_id,)).fetchone()
        return dict(row) if row else None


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


def get_fix_reviews(fix_recommendation_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM fix_reviews WHERE fix_recommendation_id=? ORDER BY created_at",
            (fix_recommendation_id,),
        ).fetchall()
        return [dict(r) for r in rows]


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


def get_fix_rechecks(fix_recommendation_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM fix_rechecks WHERE fix_recommendation_id=? ORDER BY created_at",
            (fix_recommendation_id,),
        ).fetchall()
        return [dict(r) for r in rows]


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


def get_latest_research_run(business_id: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM research_runs WHERE business_id=? ORDER BY started_at DESC, rowid DESC LIMIT 1",
            (business_id,),
        ).fetchone()
        return dict(row) if row else None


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


def get_ai_cost_for_business(business_id: str, since_iso: Optional[str] = None) -> float:
    with connect() as conn:
        if since_iso:
            row = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) AS c FROM ai_usage WHERE business_id=? AND created_at>=?",
                (business_id, since_iso),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) AS c FROM ai_usage WHERE business_id=?",
                (business_id,),
            ).fetchone()
        return float(row["c"] or 0.0)


def get_ai_cost_since(since_iso: str) -> float:
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) AS c FROM ai_usage WHERE created_at>=?",
            (since_iso,),
        ).fetchone()
        return float(row["c"] or 0.0)


# --------------------------------------------------------------------------- #
# AI request attempts / circuit state (truthful request accounting)
# --------------------------------------------------------------------------- #
_ATTEMPT_COUNTED_STATUSES = ("reserved", "in_flight", "succeeded", "failed")


def reserve_ai_request_attempt(
    *,
    stage: str,
    business_id: Optional[str],
    provider: str,
    model: str,
    job_id: Optional[str] = None,
    logical_call_id: Optional[str] = None,
    attempt_no: int = 1,
    daily_limit: Optional[int] = None,
    per_business_limit: Optional[int] = None,
    today_start_iso: str,
    now_iso: str,
    circuit_reset_iso: Optional[str] = None,
) -> dict:
    """Atomically check circuit/caps and reserve one HTTP attempt.

    Returns {'reserved': True, 'attempt_id': ...} or
    {'reserved': False, 'reason': ..., 'open_until': ..., 'attempt_id': ...}
    A deferred row is recorded for blocked attempts so nothing is invisible.
    """
    aid = _new_id("aia_")
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            # 1. Circuit breaker check (provider-specific row or provider-wide '').
            circ_rows = conn.execute(
                "SELECT * FROM ai_circuit_state WHERE provider=? AND model IN (?, '') "
                "AND open_until IS NOT NULL AND open_until > ? ORDER BY open_until DESC",
                (provider, model, now_iso),
            ).fetchall()
            if circ_rows:
                circ = circ_rows[0]
                conn.execute(
                    "INSERT INTO ai_request_attempts "
                    "(id, business_id, job_id, stage, provider, model, attempt_no,"
                    " logical_call_id, status, error_type, error_message, started_at, finished_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'deferred', 'circuit_open', ?, ?, ?)",
                    (aid, business_id or None, job_id, stage, provider, model, attempt_no,
                     logical_call_id, str(circ["reason"] or "circuit open")[:200],
                     now_iso, now_iso),
                )
                conn.commit()
                return {
                    "reserved": False,
                    "reason": "circuit_open",
                    "attempt_id": aid,
                    "open_until": circ["open_until"],
                    "http_status": circ["http_status"],
                }

            # 2. Daily request cap (all providers/stages/businesses).
            if daily_limit is not None and daily_limit > 0:
                row = conn.execute(
                    "SELECT COUNT(*) AS c FROM ai_request_attempts "
                    "WHERE started_at >= ? AND status IN ('reserved','in_flight','succeeded','failed')",
                    (today_start_iso,),
                ).fetchone()
                if int(row["c"] or 0) >= daily_limit:
                    conn.execute(
                        "INSERT INTO ai_request_attempts "
                        "(id, business_id, job_id, stage, provider, model, attempt_no,"
                        " logical_call_id, status, error_type, error_message, started_at, finished_at) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'deferred', 'daily_cap', ?, ?, ?)",
                        (aid, business_id or None, job_id, stage, provider, model, attempt_no,
                         logical_call_id, f"daily request cap reached ({daily_limit})",
                         now_iso, now_iso),
                    )
                    conn.commit()
                    return {
                        "reserved": False,
                        "reason": "daily_cap",
                        "attempt_id": aid,
                        "open_until": circuit_reset_iso,
                    }

            # 3. Per-business cap (per audit cycle, includes retries/repairs).
            # An explicit forced re-audit starts a new job/cycle; outreach for
            # the cycle still counts after the job completes.
            if business_id and per_business_limit is not None and per_business_limit > 0:
                cycle = conn.execute(
                    "SELECT created_at FROM audit_jobs WHERE business_id=? "
                    "AND job_type='audit' ORDER BY created_at DESC, rowid DESC LIMIT 1",
                    (business_id,),
                ).fetchone()
                if cycle:
                    row = conn.execute(
                        "SELECT COUNT(*) AS c FROM ai_request_attempts "
                        "WHERE business_id=? AND started_at >= ? "
                        "AND status IN ('reserved','in_flight','succeeded','failed')",
                        (business_id, cycle["created_at"]),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT COUNT(*) AS c FROM ai_request_attempts "
                        "WHERE business_id=? AND status IN ('reserved','in_flight','succeeded','failed')",
                        (business_id,),
                    ).fetchone()
                if int(row["c"] or 0) >= per_business_limit:
                    conn.execute(
                        "INSERT INTO ai_request_attempts "
                        "(id, business_id, job_id, stage, provider, model, attempt_no,"
                        " logical_call_id, status, error_type, error_message, started_at, finished_at) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'deferred', 'business_cap', ?, ?, ?)",
                        (aid, business_id, job_id, stage, provider, model, attempt_no,
                         logical_call_id, f"per-business request cap reached ({per_business_limit})",
                         now_iso, now_iso),
                    )
                    conn.commit()
                    return {
                        "reserved": False,
                        "reason": "business_cap",
                        "attempt_id": aid,
                        "open_until": None,
                    }

            conn.execute(
                "INSERT INTO ai_request_attempts "
                "(id, business_id, job_id, stage, provider, model, attempt_no,"
                " logical_call_id, status, started_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'in_flight', ?)",
                (aid, business_id or None, job_id, stage, provider, model, attempt_no,
                 logical_call_id, now_iso),
            )
            conn.commit()
            return {"reserved": True, "attempt_id": aid}
        except Exception:
            conn.rollback()
            raise


def finish_ai_request_attempt(
    attempt_id: str,
    *,
    status: str,
    http_status: Optional[int] = None,
    retry_after: Optional[str] = None,
    tokens_in: Optional[int] = None,
    tokens_out: Optional[int] = None,
    cost_usd: Optional[float] = None,
    duration_ms: Optional[int] = None,
    error_type: Optional[str] = None,
    error_message: Optional[str] = None,
    finished_at: Optional[str] = None,
) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE ai_request_attempts SET status=?, http_status=?, retry_after=?, "
            "tokens_in=?, tokens_out=?, cost_usd=?, duration_ms=?, error_type=?, "
            "error_message=?, finished_at=? WHERE id=?",
            (
                status, http_status, retry_after, tokens_in, tokens_out, cost_usd,
                duration_ms, error_type,
                (str(error_message)[:300] if error_message else None),
                finished_at or _now(), attempt_id,
            ),
        )


def open_ai_circuit(
    *,
    provider: str,
    model: str,
    open_until: str,
    reason: str,
    http_status: Optional[int] = None,
) -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT INTO ai_circuit_state(provider, model, open_until, reason, http_status, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(provider, model) DO UPDATE SET open_until=excluded.open_until, "
            "reason=excluded.reason, http_status=excluded.http_status, updated_at=excluded.updated_at",
            (provider, model or "", open_until, reason[:300], http_status, _now()),
        )


def get_ai_circuit_state(now_iso: Optional[str] = None) -> list[dict]:
    now_iso = now_iso or _now()
    with connect() as conn:
        rows = conn.execute(
            "SELECT *, CASE WHEN open_until IS NOT NULL AND open_until > ? "
            "THEN 1 ELSE 0 END AS is_open FROM ai_circuit_state ORDER BY updated_at DESC",
            (now_iso,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_ai_request_counts_today(today_start_iso: str) -> dict:
    with connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS c FROM ai_request_attempts "
            "WHERE started_at >= ? GROUP BY status",
            (today_start_iso,),
        ).fetchall()
        by_status = {r["status"]: int(r["c"]) for r in rows}
        counted = sum(
            v for k, v in by_status.items() if k in _ATTEMPT_COUNTED_STATUSES
        )
        tok = conn.execute(
            "SELECT COALESCE(SUM(tokens_in),0) AS tin, COALESCE(SUM(tokens_out),0) AS tout, "
            "COALESCE(SUM(cost_usd),0) AS cost FROM ai_request_attempts WHERE started_at >= ?",
            (today_start_iso,),
        ).fetchone()
        last_429 = conn.execute(
            "SELECT * FROM ai_request_attempts WHERE http_status=429 "
            "ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        return {
            "requests_counted": counted,
            "by_status": by_status,
            "tokens_in": int(tok["tin"] or 0),
            "tokens_out": int(tok["tout"] or 0),
            "cost_usd": float(tok["cost"] or 0.0),
            "last_429": dict(last_429) if last_429 else None,
        }


def get_ai_requests_by_stage_status(today_start_iso: Optional[str] = None) -> list[dict]:
    with connect() as conn:
        if today_start_iso:
            rows = conn.execute(
                "SELECT stage, status, COUNT(*) AS c FROM ai_request_attempts "
                "WHERE started_at >= ? GROUP BY stage, status ORDER BY stage, status",
                (today_start_iso,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT stage, status, COUNT(*) AS c FROM ai_request_attempts "
                "GROUP BY stage, status ORDER BY stage, status"
            ).fetchall()
        return [dict(r) for r in rows]


def get_ai_requests_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM ai_request_attempts WHERE business_id=? "
            "ORDER BY started_at DESC, rowid DESC",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_recent_ai_attempts(limit: int = 30) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM ai_request_attempts ORDER BY started_at DESC, rowid DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Outreach drafts
# --------------------------------------------------------------------------- #
def add_outreach_draft(
    *,
    business_id: str,
    research_run_id: Optional[str] = None,
    fix_recommendation_id: Optional[str] = None,
    recipient: Optional[str] = None,
    recipient_source: Optional[str] = None,
    kind: str = "initial",
    in_reply_to: Optional[str] = None,
    references_header: Optional[str] = None,
    reply_to_inbound_id: Optional[str] = None,
    attachment_path: Optional[str] = None,
    subject: str,
    body: str,
    status: str = "draft",
    message_id: Optional[str] = None,
) -> str:
    oid = _new_id("out_")
    now = _now()
    with transaction() as conn:
        conn.execute(
            """INSERT INTO outreach_drafts
            (id, business_id, research_run_id, fix_recommendation_id, recipient,
             recipient_source, kind, in_reply_to, references_header,
             reply_to_inbound_id, attachment_path, subject, body, status,
             message_id, mirror_status, created_at, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (oid, business_id, research_run_id, fix_recommendation_id, recipient,
             recipient_source, kind, in_reply_to, references_header,
             reply_to_inbound_id, attachment_path, subject, body, status,
             message_id, "not_mirrored", now, now),
        )
    return oid


def get_outreach_draft_by_id(draft_id: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM outreach_drafts WHERE id=?", (draft_id,)).fetchone()
        return dict(row) if row else None


def get_active_outreach_draft(business_id: str, kind: str = "initial") -> Optional[dict]:
    """Return the latest non-rejected/superseded draft for a business/kind."""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM outreach_drafts WHERE business_id=? AND kind=? "
            "AND status IN ('draft','awaiting_approval','approved','ready_to_send','sent') "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (business_id, kind),
        ).fetchone()
        return dict(row) if row else None


def get_outreach_draft_for_inbound(inbound_id: str) -> Optional[dict]:
    """Return an existing reply draft for a specific inbound message (idempotency)."""
    if not inbound_id:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM outreach_drafts WHERE reply_to_inbound_id=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (inbound_id,),
        ).fetchone()
        return dict(row) if row else None


def update_outreach_status(
    outreach_id: str,
    status: str,
    *,
    approved_at: Optional[str] = None,
    approved_by: Optional[str] = None,
    sent_at: Optional[str] = None,
    provider_message_id: Optional[str] = None,
    send_status: Optional[str] = None,
    delivery_confirmed: Optional[bool] = None,
    recipient: Optional[str] = None,
    message_id: Optional[str] = None,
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
    if recipient is not None:
        fields.append("recipient=?"); values.append(recipient)
    if message_id is not None:
        fields.append("message_id=?"); values.append(message_id)
    values.append(outreach_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE outreach_drafts SET {', '.join(fields)} WHERE id=?", values
        )


_UNSET = object()


def update_outreach_mirror(
    outreach_id: str,
    *,
    mirror_provider: Any = _UNSET,
    mirror_uid: Any = _UNSET,
    mirror_folder: Any = _UNSET,
    mirror_status: Any = _UNSET,
    mirror_error: Any = _UNSET,
    mirrored_at: Any = _UNSET,
    mirror_cleanup_needed: Any = _UNSET,
    message_id: Any = _UNSET,
) -> None:
    """Update Gmail mirror tracking fields (None clears a field)."""
    mapping = (
        ("mirror_provider", mirror_provider),
        ("mirror_uid", mirror_uid),
        ("mirror_folder", mirror_folder),
        ("mirror_status", mirror_status),
        ("mirror_error", mirror_error),
        ("mirrored_at", mirrored_at),
        ("mirror_cleanup_needed", mirror_cleanup_needed),
        ("message_id", message_id),
    )
    fields = ["updated_at=?"]
    values: list[Any] = [_now()]
    for column, value in mapping:
        if value is _UNSET:
            continue
        if column == "mirror_cleanup_needed":
            value = int(bool(value))
        fields.append(f"{column}=?")
        values.append(value)
    values.append(outreach_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE outreach_drafts SET {', '.join(fields)} WHERE id=?", values
        )


def update_outreach_content(
    outreach_id: str,
    *,
    recipient: Optional[str] = None,
    subject: Optional[str] = None,
    body: Optional[str] = None,
) -> None:
    """Persist refreshed draft content (e.g. edits made in Gmail Drafts)."""
    fields = ["updated_at=?"]
    values: list[Any] = [_now()]
    if recipient is not None:
        fields.append("recipient=?"); values.append(recipient)
    if subject is not None:
        fields.append("subject=?"); values.append(subject)
    if body is not None:
        fields.append("body=?"); values.append(body)
    values.append(outreach_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE outreach_drafts SET {', '.join(fields)} WHERE id=?", values
        )


def get_outreach_draft_by_message_id(message_id: str) -> Optional[dict]:
    if not message_id:
        return None
    raw = str(message_id).strip()
    bare = raw.strip("<>")
    with connect() as conn:
        row = conn.execute(
            "SELECT od.* FROM outreach_drafts od "
            "WHERE od.message_id=? OR replace(replace(od.message_id,'<',''),'>','')=? "
            "ORDER BY od.created_at DESC, od.rowid DESC LIMIT 1",
            (raw, bare),
        ).fetchone()
        if row:
            return dict(row)
        row = conn.execute(
            "SELECT od.* FROM outbound_messages om "
            "JOIN outreach_drafts od ON od.id=om.outreach_draft_id "
            "WHERE om.provider_message_id=? OR "
            "replace(replace(om.provider_message_id,'<',''),'>','')=? "
            "ORDER BY om.submitted_at DESC, om.rowid DESC LIMIT 1",
            (raw, bare),
        ).fetchone()
        return dict(row) if row else None


def get_outbound_message_by_provider_message_id(message_id: str) -> Optional[dict]:
    if not message_id:
        return None
    raw = str(message_id).strip()
    bare = raw.strip("<>")
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM outbound_messages "
            "WHERE provider_message_id=? OR "
            "replace(replace(provider_message_id,'<',''),'>','')=? "
            "ORDER BY submitted_at DESC, rowid DESC LIMIT 1",
            (raw, bare),
        ).fetchone()
        return dict(row) if row else None


def get_mirrored_drafts(statuses: tuple[str, ...] = ("mirrored",)) -> list[dict]:
    if not statuses:
        return []
    placeholders = ",".join("?" for _ in statuses)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM outreach_drafts WHERE mirror_status IN ({placeholders}) "
            "ORDER BY created_at, rowid",
            statuses,
        ).fetchall()
        return [dict(r) for r in rows]


def get_drafts_needing_mirror_cleanup() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM outreach_drafts WHERE mirror_cleanup_needed=1 "
            "ORDER BY created_at, rowid"
        ).fetchall()
        return [dict(r) for r in rows]


def count_sent_today_by_kind(kind: str, today_date: str) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM outbound_messages om "
            "JOIN outreach_drafts od ON od.id=om.outreach_draft_id "
            "WHERE od.kind=? AND date(COALESCE(om.accepted_at, om.submitted_at))=? "
            "AND om.status IN ('accepted','delivered')",
            (kind, today_date),
        ).fetchone()
        return int(row["c"]) if row else 0


def count_drafts_mirrored_today(kind: str, day_prefix: str) -> int:
    """Count drafts of a kind successfully mirrored on a given UTC date."""
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM outreach_drafts "
            "WHERE kind=? AND mirror_status IN "
            "('mirrored','missing','delete_failed','sent_from_gmail','deleted') "
            "AND mirrored_at IS NOT NULL AND substr(mirrored_at, 1, 10)=?",
            (kind, day_prefix),
        ).fetchone()
        return int(row["c"]) if row else 0


def business_has_inbound(business_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM inbound_messages WHERE business_id=? LIMIT 1",
            (business_id,),
        ).fetchone()
        return row is not None


def business_has_bounced(business_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM outbound_messages om "
            "JOIN outreach_drafts od ON od.id=om.outreach_draft_id "
            "WHERE od.business_id=? AND om.status='bounced' LIMIT 1",
            (business_id,),
        ).fetchone()
        if row:
            return True
        row = conn.execute(
            "SELECT 1 FROM outreach_drafts WHERE business_id=? AND send_status='bounced' LIMIT 1",
            (business_id,),
        ).fetchone()
        return row is not None


def business_has_successful_send(
    business_id: str, exclude_draft_id: Optional[str] = None
) -> bool:
    with connect() as conn:
        params: list[Any] = [business_id]
        clause = ""
        if exclude_draft_id:
            clause = " AND od.id != ?"
            params.append(exclude_draft_id)
        row = conn.execute(
            "SELECT 1 FROM outbound_messages om "
            "JOIN outreach_drafts od ON od.id=om.outreach_draft_id "
            "WHERE od.business_id=? AND om.status IN ('accepted','delivered')"
            + clause + " LIMIT 1",
            params,
        ).fetchone()
        if row:
            return True
        row = conn.execute(
            "SELECT 1 FROM outreach_drafts WHERE business_id=? AND status='sent'"
            + (" AND id != ?" if exclude_draft_id else "") + " LIMIT 1",
            [business_id] + ([exclude_draft_id] if exclude_draft_id else []),
        ).fetchone()
        return row is not None


def business_has_active_conversation(business_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM conversations WHERE business_id=? "
            "AND status IN ('open','awaiting_reply') LIMIT 1",
            (business_id,),
        ).fetchone()
        return row is not None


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
            "SELECT * FROM outreach_drafts "
            "WHERE status IN ('ready_to_send','awaiting_approval') "
            "ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]


def get_approved_outreach_drafts() -> list[dict]:
    """Approved drafts explicitly ready for the separate send action."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM outreach_drafts WHERE status='approved' ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]


def get_ready_outreach_drafts() -> list[dict]:
    """Drafts ready for one-click human send (legacy awaiting/approved included)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM outreach_drafts "
            "WHERE status IN ('awaiting_approval','approved','ready_to_send') "
            "ORDER BY created_at, rowid"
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
    source: str = "smtp",
    accepted_at: Optional[str] = None,
    submitted_at: Optional[str] = None,
) -> str:
    mid = _new_id("msg_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO outbound_messages
            (id, outreach_draft_id, recipient, sender, subject, body, status,
             provider_message_id, provider_thread_id, submitted_at,
             accepted_at, source)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                mid, outreach_draft_id, recipient, sender, subject, body, status,
                provider_message_id, provider_thread_id, submitted_at or _now(),
                accepted_at, source,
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
    provider_message_id: Optional[str] = None,
) -> None:
    fields = ["status=?"]
    values: list[Any] = [status]
    if accepted_at is not None:
        fields.append("accepted_at=?"); values.append(accepted_at)
    if delivered_at is not None:
        fields.append("delivered_at=?"); values.append(delivered_at)
    if error is not None:
        fields.append("error=?"); values.append(error)
    if provider_message_id is not None:
        fields.append("provider_message_id=?"); values.append(provider_message_id)
    values.append(message_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE outbound_messages SET {', '.join(fields)} WHERE id=?", values
        )


def update_outbound_from_sent_sync(
    message_id: str,
    *,
    recipient: str,
    subject: str,
    body: str,
    provider_message_id: Optional[str],
    accepted_at: Optional[str],
    source: str = "gmail_sent_sync",
) -> None:
    """Update a prior submitted/failed row with actual sent content observed in Gmail."""
    with transaction() as conn:
        conn.execute(
            "UPDATE outbound_messages SET recipient=?, subject=?, body=?, status='accepted', "
            "provider_message_id=COALESCE(?, provider_message_id), accepted_at=?, "
            "error=NULL, source=? WHERE id=?",
            (recipient, subject, body, provider_message_id, accepted_at, source, message_id),
        )


def get_outbound_messages_for_draft(draft_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM outbound_messages WHERE outreach_draft_id=? ORDER BY submitted_at DESC, rowid DESC",
            (draft_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def find_outbound_message_for_bounce(text: str) -> Optional[dict]:
    """Best-effort match of a bounce report to a previously accepted/sent message."""
    if not text:
        return None
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM outbound_messages WHERE status IN ('submitted','accepted','delivered') "
            "ORDER BY submitted_at DESC LIMIT 100"
        ).fetchall()
        for row in rows:
            d = dict(row)
            mid = d.get("provider_message_id") or ""
            if mid and mid in text:
                return d
            if d.get("recipient") and d["recipient"].lower() in text.lower():
                return d
        return None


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
        existing = conn.execute(
            "SELECT id FROM inbound_messages WHERE provider_message_id=?",
            (provider_message_id,),
        ).fetchone()
        if existing:
            return existing["id"]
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


def get_inbound_messages_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM inbound_messages WHERE business_id=? "
            "ORDER BY received_at DESC, rowid DESC",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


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


def update_conversation_status(conversation_id: str, status: str) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE conversations SET status=?, last_activity_at=? WHERE id=?",
            (status, _now(), conversation_id),
        )


def get_conversation(conversation_id: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        return dict(row) if row else None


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
    audit_snapshot_id: Optional[str] = None,
) -> str:
    aid = _new_id("audit_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO generated_audits
            (id, business_id, research_run_id, version, file_path, status,
             evidence_snapshot_id, audit_snapshot_id, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (aid, business_id, research_run_id, version, file_path, status,
             evidence_snapshot_id, audit_snapshot_id, _now()),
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


def get_generated_audits_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM generated_audits WHERE business_id=? ORDER BY version DESC, created_at DESC",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_next_audit_version(business_id: str) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS v FROM generated_audits WHERE business_id=?",
            (business_id,),
        ).fetchone()
        return int(row["v"] or 0) + 1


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
        existing = conn.execute(
            "SELECT id FROM approvals WHERE entity_type=? AND entity_id=? AND status='pending' "
            "ORDER BY requested_at DESC LIMIT 1",
            (entity_type, entity_id),
        ).fetchone()
        if existing:
            return existing["id"]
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


def get_approval_for_entity(
    entity_type: str,
    entity_id: str,
    status: Optional[str] = None,
) -> Optional[dict]:
    with connect() as conn:
        if status:
            row = conn.execute(
                "SELECT * FROM approvals WHERE entity_type=? AND entity_id=? AND status=? "
                "ORDER BY requested_at DESC, rowid DESC LIMIT 1",
                (entity_type, entity_id, status),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM approvals WHERE entity_type=? AND entity_id=? "
                "ORDER BY requested_at DESC, rowid DESC LIMIT 1",
                (entity_type, entity_id),
            ).fetchone()
        return dict(row) if row else None


def decide_approval_for_entity(
    entity_type: str,
    entity_id: str,
    status: str,
    *,
    decided_by: Optional[str] = None,
    decision_note: Optional[str] = None,
) -> bool:
    """Update the latest pending approval for an entity. Returns True if found."""
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM approvals WHERE entity_type=? AND entity_id=? AND status='pending' "
            "ORDER BY requested_at DESC, rowid DESC LIMIT 1",
            (entity_type, entity_id),
        ).fetchone()
        if not row:
            return False
        approval_id = row["id"]
    update_approval(
        approval_id, status, decided_by=decided_by, decision_note=decision_note
    )
    return True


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


def mark_interrupted_automation_runs() -> int:
    """Mark prior runs left in 'started' state as failed/interrupted (crash recovery)."""
    with transaction() as conn:
        rows = conn.execute(
            "SELECT id FROM automation_runs WHERE status='started'"
        ).fetchall()
        if not rows:
            return 0
        conn.execute(
            "UPDATE automation_runs SET status='completed', ended_at=?, outcome='failure', "
            "error=COALESCE(error, 'Interrupted before completion (recovered after restart)') "
            "WHERE status='started'",
            (_now(),),
        )
        return len(rows)


def get_automation_runs(limit: int = 10) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM automation_runs ORDER BY started_at DESC, rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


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
    """Match an inbound sender to a business via outbound recipient, draft, or contact."""
    from email.utils import parseaddr

    email_addr = parseaddr(sender_email or "")[1].lower() or (sender_email or "").strip().lower()
    if not email_addr:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT DISTINCT od.business_id FROM outbound_messages om "
            "JOIN outreach_drafts od ON od.id = om.outreach_draft_id "
            "WHERE lower(om.recipient)=? LIMIT 1",
            (email_addr,),
        ).fetchone()
        if row:
            return row["business_id"]
        row = conn.execute(
            "SELECT business_id FROM outreach_drafts WHERE lower(recipient)=? "
            "ORDER BY created_at DESC LIMIT 1",
            (email_addr,),
        ).fetchone()
        if row:
            return row["business_id"]
        row = conn.execute(
            "SELECT business_id FROM contacts WHERE channel='email' AND lower(value)=? LIMIT 1",
            (email_addr,),
        ).fetchone()
        if row:
            return row["business_id"]
        row = conn.execute(
            "SELECT id AS business_id FROM businesses WHERE lower(contact_channel)=? LIMIT 1",
            (email_addr,),
        ).fetchone()
        return row["business_id"] if row else None


def link_inbound_to_conversation(inbound_id: str, conversation_id: str) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE inbound_messages SET conversation_id=? WHERE id=?",
            (conversation_id, inbound_id),
        )


def link_inbound_to_business(
    inbound_id: str,
    *,
    business_id: Optional[str] = None,
    conversation_id: Optional[str] = None,
) -> None:
    fields = []
    values: list[Any] = []
    if business_id is not None:
        fields.append("business_id=?")
        values.append(business_id)
    if conversation_id is not None:
        fields.append("conversation_id=?")
        values.append(conversation_id)
    if not fields:
        return
    values.append(inbound_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE inbound_messages SET {', '.join(fields)} WHERE id=?", values
        )


def get_outreach_draft(business_id: str, status: Optional[str] = "sent") -> Optional[dict]:
    with connect() as conn:
        if status:
            row = conn.execute(
                "SELECT * FROM outreach_drafts WHERE business_id=? AND status=? ORDER BY created_at DESC LIMIT 1",
                (business_id, status),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM outreach_drafts WHERE business_id=? ORDER BY created_at DESC LIMIT 1",
                (business_id,),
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


def get_events_for_business(business_id: str, limit: int = 50) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM events WHERE entity_type='business' AND entity_id=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (business_id, max(1, int(limit))),
        ).fetchall()
        return [dict(r) for r in rows]


def _table_exists(conn, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
        (table_name,),
    ).fetchone()
    return row is not None


def get_latest_audit_snapshot(business_id: str) -> Optional[dict]:
    """Return the latest immutable audit snapshot if the table exists."""
    with connect() as conn:
        if not _table_exists(conn, "audit_snapshots"):
            return None
        row = conn.execute(
            "SELECT * FROM audit_snapshots WHERE business_id=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (business_id,),
        ).fetchone()
        return dict(row) if row else None


def add_audit_snapshot(
    *,
    business_id: str,
    research_run_id: Optional[str],
    schema_version: int,
    content_sha256: str,
    content: str,
    reviewed_at: str,
    created_at: Optional[str] = None,
) -> str:
    sid = _new_id("snap_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO audit_snapshots
            (id, business_id, research_run_id, schema_version, content_sha256,
             content, reviewed_at, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
            (sid, business_id, research_run_id, int(schema_version),
             content_sha256, content, reviewed_at, created_at or _now()),
        )
    return sid


def get_audit_snapshot(snapshot_id: str) -> Optional[dict]:
    if not snapshot_id:
        return None
    with connect() as conn:
        if not _table_exists(conn, "audit_snapshots"):
            return None
        row = conn.execute(
            "SELECT * FROM audit_snapshots WHERE id=?", (snapshot_id,)
        ).fetchone()
        return dict(row) if row else None


def get_audit_snapshots_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        if not _table_exists(conn, "audit_snapshots"):
            return []
        rows = conn.execute(
            "SELECT * FROM audit_snapshots WHERE business_id=? "
            "ORDER BY created_at DESC, rowid DESC",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def add_impact_event(
    *,
    business_id: str,
    event_type: str,
    source: str = "system",
    note: Optional[str] = None,
    inbound_message_id: Optional[str] = None,
    outbound_message_id: Optional[str] = None,
    occurred_at: Optional[str] = None,
    metadata: Optional[str] = None,
) -> str:
    iid = _new_id("imp_")
    with transaction() as conn:
        conn.execute(
            """INSERT INTO impact_events
            (id, business_id, event_type, source, note, inbound_message_id,
             outbound_message_id, occurred_at, metadata, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (iid, business_id, event_type, source or "system", note,
             inbound_message_id, outbound_message_id, occurred_at or _now(),
             metadata, _now()),
        )
    return iid


def impact_event_exists(
    business_id: str,
    event_type: str,
    *,
    inbound_message_id: Optional[str] = None,
    outbound_message_id: Optional[str] = None,
) -> bool:
    with connect() as conn:
        if not _table_exists(conn, "impact_events"):
            return False
        row = conn.execute(
            "SELECT 1 FROM impact_events WHERE business_id=? AND event_type=? "
            "AND COALESCE(inbound_message_id, '')=? AND COALESCE(outbound_message_id, '')=? LIMIT 1",
            (business_id, event_type, inbound_message_id or "",
             outbound_message_id or ""),
        ).fetchone()
        return row is not None


def get_impact_events_for_business(business_id: str) -> list[dict]:
    """Return conservative impact events if the table exists (Phase 6)."""
    with connect() as conn:
        if not _table_exists(conn, "impact_events"):
            return []
        rows = conn.execute(
            "SELECT * FROM impact_events WHERE business_id=? "
            "ORDER BY occurred_at DESC, rowid DESC",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_outbound_messages_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT om.* FROM outbound_messages om "
            "JOIN outreach_drafts od ON od.id=om.outreach_draft_id "
            "WHERE od.business_id=? ORDER BY om.submitted_at DESC, om.rowid DESC",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_attachments_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM attachments WHERE business_id=? "
            "ORDER BY created_at DESC, rowid DESC",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_do_not_contact_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM do_not_contact WHERE business_id=? ORDER BY created_at",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_research_runs_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM research_runs WHERE business_id=? "
            "ORDER BY started_at DESC, rowid DESC",
            (business_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_approvals_for_business(business_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT a.* FROM approvals a "
            "JOIN outreach_drafts d ON d.id=a.entity_id "
            "WHERE a.entity_type='outreach_draft' AND d.business_id=? "
            "ORDER BY a.requested_at DESC, a.rowid DESC",
            (business_id,),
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
            "businesses_researched": count("businesses", "WHERE status IN ('researched','audited','audited_partial')"),
            "businesses_audited": count("businesses", "WHERE status='audited'"),
            "businesses_audited_partial": count("businesses", "WHERE status='audited_partial'"),
            "pages_inspected": count("pages"),
            "evidence_items": count("evidence"),
            "candidate_issues": count("candidate_issues"),
            "fixes_draft": count("fix_recommendations", "WHERE status='draft'"),
            "fixes_under_review": count("fix_recommendations", "WHERE status='under_review'"),
            "fixes_approved": count("fix_recommendations", "WHERE status='approved'"),
            "fixes_rejected": count("fix_recommendations", "WHERE status='rejected'"),
            "outreach_drafts": count("outreach_drafts", "WHERE status='draft'"),
            "outreach_awaiting_approval": count("outreach_drafts", "WHERE status IN ('awaiting_approval','ready_to_send')"),
            "outreach_approved": count("outreach_drafts", "WHERE status='approved'"),
            "outreach_ready": count("outreach_drafts", "WHERE status IN ('awaiting_approval','approved','ready_to_send')"),
            "outreach_ready_to_send": count("outreach_drafts", "WHERE status='ready_to_send'"),
            "outreach_mirrored": count("outreach_drafts", "WHERE mirror_status='mirrored'"),
            "outreach_mirror_failed": count("outreach_drafts", "WHERE mirror_status='mirror_failed'"),
            "outreach_mirror_missing": count("outreach_drafts", "WHERE mirror_status='missing'"),
            "outreach_sent": count("outreach_drafts", "WHERE status='sent'"),
            "messages_submitted": count("outbound_messages", "WHERE status='submitted'"),
            "messages_accepted": count("outbound_messages", "WHERE status='accepted'"),
            "messages_delivered": count("outbound_messages", "WHERE status='delivered'"),
            "messages_bounced": count("outbound_messages", "WHERE status='bounced'"),
            "messages_failed": count("outbound_messages", "WHERE status='failed'"),
            # messages_sent means accepted OR delivered (provider-confirmed handoff; not guaranteed delivery)
            "messages_sent": count("outbound_messages", "WHERE status IN ('accepted','delivered')"),
            "replies_received": count("inbound_messages"),
            "conversations_open": count("conversations", "WHERE status='open'"),
            "pdfs_generated": count("generated_audits"),
            "pdfs_qa_passed": count("generated_audits", "WHERE status IN ('qa_passed','awaiting_approval','approved','delivered')"),
            "do_not_contact": count("do_not_contact"),
        }


def get_portfolio_metrics() -> dict[str, int]:
    """Return aggregate public-safe metrics directly grounded in stored evidence."""
    with connect() as conn:
        def scalar(sql: str, params=()) -> int:
            row = conn.execute(sql, params).fetchone()
            return int(row[0] or 0)

        positive = ("interested", "more_info", "request_pdf", "question", "discuss_fix")
        placeholders = ",".join("?" for _ in positive)
        return {
            "audits_completed": scalar(
                "SELECT COUNT(DISTINCT business_id) FROM generated_audits "
                "WHERE status IN ('qa_passed','awaiting_approval','approved','delivered')"
            ),
            "businesses_contacted": scalar(
                "SELECT COUNT(DISTINCT od.business_id) FROM outbound_messages om "
                "JOIN outreach_drafts od ON od.id=om.outreach_draft_id "
                "WHERE om.status IN ('accepted','delivered')"
            ),
            "messages_delivered": scalar(
                "SELECT COUNT(*) FROM outbound_messages WHERE status='delivered' AND delivered_at IS NOT NULL"
            ),
            "replies_received": scalar("SELECT COUNT(*) FROM inbound_messages"),
            "businesses_interested": scalar(
                f"SELECT COUNT(DISTINCT business_id) FROM inbound_messages "
                f"WHERE business_id IS NOT NULL AND classification IN ({placeholders})",
                positive,
            ),
            "audits_requested": scalar(
                "SELECT COUNT(*) FROM inbound_messages WHERE classification='request_pdf'"
            ),
            "verified_implementations": 0,
            "measured_outcomes": 0,
            "businesses_rejected": scalar("SELECT COUNT(*) FROM businesses WHERE status='rejected'"),
            "do_not_contact": scalar("SELECT COUNT(*) FROM do_not_contact"),
        }


# --------------------------------------------------------------------------- #
# Durable audit jobs (queue + resumable checkpoints)
# --------------------------------------------------------------------------- #
_AUDIT_JOB_ACTIVE_STATUSES = ("queued", "running", "deferred")


def get_audit_job(job_id: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM audit_jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None


def get_active_audit_job(
    business_id: str, job_type: str = "audit"
) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM audit_jobs WHERE business_id=? AND job_type=? "
            "AND status IN ('queued','running','deferred') "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (business_id, job_type),
        ).fetchone()
        return dict(row) if row else None


def get_latest_audit_job(
    business_id: str, job_type: str = "audit"
) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM audit_jobs WHERE business_id=? AND job_type=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (business_id, job_type),
        ).fetchone()
        return dict(row) if row else None


def get_audit_jobs(
    status: Optional[str] = None,
    business_id: Optional[str] = None,
    limit: int = 100,
) -> list[dict]:
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("status=?")
        params.append(status)
    if business_id:
        clauses.append("business_id=?")
        params.append(business_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(max(1, int(limit)))
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM audit_jobs{where} "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            params,
        ).fetchall()
        return [dict(r) for r in rows]


def enqueue_audit_job(
    business_id: str,
    *,
    job_type: str = "audit",
    force: bool = False,
    stage: str = "a",
    checkpoint: Optional[str] = None,
) -> dict:
    """Atomically enqueue one audit job with audit-once protection.

    Returns {'enqueued': bool, 'job_id': ..., 'reason': ..., 'job': ...}.
    Refuses to create a second active job for the same business/job_type.
    Without explicit force, refuses when the business is already audited or
    has a completed audit job. Explicit force creates a new audit version.
    """
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            biz = conn.execute(
                "SELECT id, status FROM businesses WHERE id=?", (business_id,)
            ).fetchone()
            if not biz:
                conn.rollback()
                raise ValueError(f"Unknown business {business_id}")

            active = conn.execute(
                "SELECT * FROM audit_jobs WHERE business_id=? AND job_type=? "
                "AND status IN ('queued','running','deferred') "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (business_id, job_type),
            ).fetchone()
            if active:
                conn.commit()
                return {
                    "enqueued": False,
                    "reason": "active_job_exists",
                    "job_id": active["id"],
                    "job": dict(active),
                }

            completed = conn.execute(
                "SELECT * FROM audit_jobs WHERE business_id=? AND job_type=? "
                "AND status='completed' ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (business_id, job_type),
            ).fetchone()
            if not force and (
                completed or biz["status"] in ("audited", "audited_partial")
            ):
                conn.commit()
                return {
                    "enqueued": False,
                    "reason": "already_audited",
                    "job_id": completed["id"] if completed else None,
                    "job": dict(completed) if completed else None,
                }

            max_version = conn.execute(
                "SELECT COALESCE(MAX(audit_version), 0) AS v FROM audit_jobs "
                "WHERE business_id=? AND job_type=?",
                (business_id, job_type),
            ).fetchone()["v"]
            version = int(max_version or 0) + 1
            jid = _new_id("job_")
            now = _now()
            conn.execute(
                "INSERT INTO audit_jobs "
                "(id, business_id, job_type, status, stage, checkpoint, "
                " audit_version, attempts, available_at, created_at, updated_at) "
                "VALUES(?, ?, ?, 'queued', ?, ?, ?, 0, NULL, ?, ?)",
                (jid, business_id, job_type, stage, checkpoint, version, now, now),
            )
            row = conn.execute(
                "SELECT * FROM audit_jobs WHERE id=?", (jid,)
            ).fetchone()
            conn.commit()
            return {
                "enqueued": True,
                "reason": "created",
                "job_id": jid,
                "job": dict(row),
            }
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise


def claim_next_audit_job(
    worker_id: str, now_iso: Optional[str] = None
) -> Optional[dict]:
    """Atomically claim the next runnable job (queued, or deferred due)."""
    now = now_iso or _now()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT * FROM audit_jobs WHERE status='queued' "
                "AND (available_at IS NULL OR available_at <= ?) "
                "ORDER BY created_at, rowid LIMIT 1",
                (now,),
            ).fetchone()
            if not row:
                row = conn.execute(
                    "SELECT * FROM audit_jobs WHERE status='deferred' "
                    "AND (available_at IS NULL OR available_at <= ?) "
                    "ORDER BY available_at, created_at, rowid LIMIT 1",
                    (now,),
                ).fetchone()
            if not row:
                conn.commit()
                return None
            conn.execute(
                "UPDATE audit_jobs SET status='running', locked_at=?, locked_by=?, "
                "attempts=attempts+1, updated_at=? WHERE id=? AND status=?",
                (now, worker_id, now, row["id"], row["status"]),
            )
            updated = conn.execute(
                "SELECT * FROM audit_jobs WHERE id=?", (row["id"],)
            ).fetchone()
            conn.commit()
            return dict(updated)
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise


def update_audit_job_checkpoint(
    job_id: str,
    *,
    stage: Optional[str] = None,
    checkpoint: Optional[str] = None,
    status: Optional[str] = None,
    available_at: Optional[str] = None,
    error: Optional[str] = None,
    result: Optional[str] = None,
    clear_lock: bool = False,
) -> None:
    fields: list[str] = ["updated_at=?"]
    values: list[Any] = [_now()]
    if stage is not None:
        fields.append("stage=?"); values.append(stage)
    if checkpoint is not None:
        fields.append("checkpoint=?"); values.append(checkpoint)
    if status is not None:
        fields.append("status=?"); values.append(status)
    if available_at is not None:
        fields.append("available_at=?"); values.append(available_at)
    if error is not None:
        fields.append("error=?"); values.append(str(error)[:1000])
    if result is not None:
        fields.append("result=?"); values.append(result)
    if clear_lock:
        fields.append("locked_at=NULL")
        fields.append("locked_by=NULL")
    values.append(job_id)
    with transaction() as conn:
        conn.execute(
            f"UPDATE audit_jobs SET {', '.join(fields)} WHERE id=?", values
        )


def defer_audit_job(
    job_id: str,
    *,
    stage: str,
    checkpoint: Optional[str],
    reason: str,
    available_at: Optional[str],
    error: Optional[str] = None,
) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE audit_jobs SET status='deferred', stage=?, checkpoint=?, "
            "available_at=?, error=?, locked_at=NULL, locked_by=NULL, updated_at=? "
            "WHERE id=?",
            (stage, checkpoint, available_at, f"{reason}: {error or ''}"[:1000],
             _now(), job_id),
        )


def complete_audit_job(
    job_id: str,
    *,
    stage: str = "done",
    checkpoint: Optional[str] = None,
    result: Optional[str] = None,
) -> None:
    now = _now()
    with transaction() as conn:
        conn.execute(
            "UPDATE audit_jobs SET status='completed', stage=?, checkpoint=?, "
            "result=?, error=NULL, available_at=NULL, locked_at=NULL, "
            "locked_by=NULL, completed_at=?, updated_at=? WHERE id=?",
            (stage, checkpoint, result, now, now, job_id),
        )


def block_audit_job(
    job_id: str,
    *,
    stage: str,
    checkpoint: Optional[str],
    reason: str,
    error: Optional[str] = None,
) -> None:
    with transaction() as conn:
        conn.execute(
            "UPDATE audit_jobs SET status='blocked', stage=?, checkpoint=?, "
            "error=?, locked_at=NULL, locked_by=NULL, updated_at=? WHERE id=?",
            (stage, checkpoint, f"{reason}: {error or ''}"[:1000], _now(), job_id),
        )


def recover_stale_audit_jobs(
    stale_before_iso: Optional[str] = None,
) -> int:
    """Return abandoned running jobs to the deferred queue (crash recovery)."""
    now = _now()
    cutoff = stale_before_iso or now
    with transaction() as conn:
        cur = conn.execute(
            "UPDATE audit_jobs SET status='deferred', available_at=?, "
            "locked_at=NULL, locked_by=NULL, "
            "error=COALESCE(error, 'recovered stale running job'), updated_at=? "
            "WHERE status='running' AND (locked_at IS NULL OR locked_at < ?)",
            (now, now, cutoff),
        )
        return int(cur.rowcount or 0)


def get_audit_job_counts() -> dict[str, int]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS c FROM audit_jobs GROUP BY status"
        ).fetchall()
        counts = {r["status"]: int(r["c"]) for r in rows}
        for key in ("queued", "running", "deferred", "completed", "blocked"):
            counts.setdefault(key, 0)
        return counts
