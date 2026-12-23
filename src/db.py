"""Persistent SQLite database with schema, migrations, and a repository layer.

The database is the single source of truth. All tables use stable IDs and
created/updated/reviewed timestamps. Nothing is silently overwritten; research
and fix records are versioned so an audit can be traced back to the evidence
and recommendations that produced it.

Private data (contact details, correspondence, tokens) lives in this file only,
under the gitignored private directory.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from .config import CONFIG


SCHEMA_VERSION = 17

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- System configuration / metadata
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Automation job runs (persistent job state across restarts)
CREATE TABLE IF NOT EXISTS automation_runs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL,            -- started | completed | failed
    started_at TEXT NOT NULL,
    ended_at TEXT,
    outcome TEXT,                    -- success | partial_failure | failure
    error TEXT,
    summary TEXT
);

-- System events (audit log)
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    entity_type TEXT,
    entity_id TEXT,
    message TEXT,
    created_at TEXT NOT NULL,
    metadata TEXT
);

-- ---------------------------------------------------------------------------
# Businesses
CREATE TABLE IF NOT EXISTS businesses (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    website TEXT NOT NULL,
    industry TEXT,
    location TEXT,
    country TEXT,
    city TEXT,
    platform TEXT,                       -- only if reliably identified
    platform_verified INTEGER DEFAULT 0,
    size_evidence TEXT,                  -- evidence it is plausibly small/independent
    size_uncertainty TEXT,
    qualification_confidence TEXT,       -- high | medium | low
    qualification_reason TEXT,
    status TEXT NOT NULL,                -- new | qualified | rejected | researched | contacted | ...
    rejected_reason TEXT,
    source TEXT NOT NULL,                -- discovery source
    source_url TEXT,
    contact_channel TEXT,                -- public business contact channel
    contact_channel_verified INTEGER DEFAULT 0,
    contact_channel_source TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Business sources (for dedup & audit trail)
CREATE TABLE IF NOT EXISTS business_sources (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    source_url TEXT,
    fact TEXT,                           -- the fact sourced from here
    retrieved_at TEXT NOT NULL,
    UNIQUE(business_id, source, source_url)
);

-- Normalised identity for dedup
CREATE TABLE IF NOT EXISTS business_identity (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    identity_type TEXT NOT NULL,         -- domain | name | contact_channel
    identity_value TEXT NOT NULL,
    UNIQUE(identity_type, identity_value)
);

-- Contacts (people / roles at a business)
CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    name TEXT,
    role TEXT,
    channel TEXT,                        -- email | form | phone
    value TEXT,                          -- the contact value (private)
    source TEXT,
    source_url TEXT,
    verified INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Do-not-contact / opt-out records
CREATE TABLE IF NOT EXISTS do_not_contact (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    contact_id TEXT REFERENCES contacts(id) ON DELETE SET NULL,
    channel TEXT NOT NULL,
    reason TEXT NOT NULL,
    requested_at TEXT,
    source TEXT,                         -- inbound_reply | manual | bounce
    created_at TEXT NOT NULL,
    UNIQUE(business_id, channel)
);

-- Website pages inspected
CREATE TABLE IF NOT EXISTS pages (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    final_url TEXT,                      -- after redirects
    title TEXT,
    status_code INTEGER,
    inspection_method TEXT,              -- http | browser
    rendered_in_browser INTEGER DEFAULT 0,
    inspected_at TEXT NOT NULL,
    access_limitation TEXT,              -- what could not be accessed/tested
    UNIQUE(business_id, url)
);

-- Page content snapshots (evidence source material)
CREATE TABLE IF NOT EXISTS page_content (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    visible_text TEXT,
    headings TEXT,                       -- JSON list
    links TEXT,                          -- JSON list of {url, text}
    images TEXT,                         -- JSON list of {src, alt}
    screenshot_path TEXT,
    raw_html_hash TEXT,
    created_at TEXT NOT NULL
);

-- Evidence items linked to specific pages
CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    section TEXT,                        -- page section / element selector
    observation TEXT NOT NULL,           -- what was directly observed
    customer_task TEXT,                  -- what the customer is trying to do
    label TEXT NOT NULL,                 -- confirmed | interpretation | unverified
    confidence TEXT,                     -- high | medium | low
    additional_evidence_needed TEXT,
    exists_elsewhere INTEGER DEFAULT 0,  -- info already on another page
    tested INTEGER DEFAULT 0,            -- whether the feature was actually tested
    source_url TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Candidate issues (Stage A output)
CREATE TABLE IF NOT EXISTS candidate_issues (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    evidence_id TEXT REFERENCES evidence(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    url TEXT NOT NULL,
    section TEXT,
    customer_need TEXT,
    why_it_matters TEXT,
    label TEXT NOT NULL,                 -- confirmed | interpretation | unverified
    status TEXT NOT NULL,                -- proposed | challenged | confirmed | rejected
    created_at TEXT NOT NULL
);

-- Fix recommendations (Stage B output), versioned
CREATE TABLE IF NOT EXISTS fix_recommendations (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    candidate_issue_id TEXT REFERENCES candidate_issues(id) ON DELETE SET NULL,
    version INTEGER NOT NULL DEFAULT 1,
    problem TEXT NOT NULL,
    customer_needs TEXT NOT NULL,
    current_difficulty TEXT NOT NULL,
    proposed_change TEXT NOT NULL,
    location TEXT NOT NULL,              -- where the change belongs
    finished_result TEXT NOT NULL,       -- finished customer-facing result
    implementable_with_existing_tools INTEGER DEFAULT 0,
    specialist_help_required INTEGER DEFAULT 0,
    paid_software_required INTEGER DEFAULT 0,
    owner_verification TEXT,             -- how owner verifies
    alternative TEXT,                    -- only if genuinely different & useful
    status TEXT NOT NULL,                -- draft | under_review | approved | rejected | superseded
    rejection_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Adversarial reviews (Stage C output)
CREATE TABLE IF NOT EXISTS fix_reviews (
    id TEXT PRIMARY KEY,
    fix_recommendation_id TEXT NOT NULL REFERENCES fix_recommendations(id) ON DELETE CASCADE,
    reviewer_model TEXT NOT NULL,
    review_version INTEGER NOT NULL DEFAULT 1,
    agrees INTEGER DEFAULT 0,            -- 0 = challenges/disproves, 1 = agrees
    reasoning TEXT NOT NULL,
    counter_evidence TEXT,               -- evidence that disproves the issue
    questions_asked TEXT,                -- JSON list of questions
    recommendation_valid INTEGER DEFAULT 0,
    proportionate INTEGER DEFAULT 0,
    evidence_strong_enough INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

-- Evidence recheck results (Stage D output)
CREATE TABLE IF NOT EXISTS fix_rechecks (
    id TEXT PRIMARY KEY,
    fix_recommendation_id TEXT NOT NULL REFERENCES fix_recommendations(id) ON DELETE CASCADE,
    page_url TEXT NOT NULL,
    rechecked_at TEXT NOT NULL,
    issue_still_exists INTEGER DEFAULT 0,
    counter_evidence_found TEXT,
    fresh_session INTEGER DEFAULT 0,
    conclusion TEXT NOT NULL,            -- confirmed | downgraded | rejected
    created_at TEXT NOT NULL
);

-- Research runs (one per business research pass)
CREATE TABLE IF NOT EXISTS research_runs (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    status TEXT NOT NULL,                -- started | completed | failed
    started_at TEXT NOT NULL,
    ended_at TEXT,
    pages_inspected INTEGER DEFAULT 0,
    evidence_items INTEGER DEFAULT 0,
    candidate_issues INTEGER DEFAULT 0,
    error TEXT,
    ai_models_used TEXT                  -- JSON list
);

-- AI usage log (for budget & audit)
CREATE TABLE IF NOT EXISTS ai_usage (
    id TEXT PRIMARY KEY,
    stage TEXT NOT NULL,                 -- researcher | strategist | reviewer | recheck | selection
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    prompt_template TEXT,
    prompt_template_version TEXT,
    tokens_in INTEGER,
    tokens_out INTEGER,
    cost_usd REAL,
    duration_ms INTEGER,
    created_at TEXT NOT NULL
);

-- Every provider HTTP attempt/reservation (truthful request accounting)
CREATE TABLE IF NOT EXISTS ai_request_attempts (
    id TEXT PRIMARY KEY,
    business_id TEXT,                    -- nullable; never cascade-deleted
    job_id TEXT,
    stage TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    attempt_no INTEGER NOT NULL DEFAULT 1,
    logical_call_id TEXT,
    status TEXT NOT NULL,                -- reserved | in_flight | succeeded | failed | deferred
    http_status INTEGER,
    retry_after TEXT,
    tokens_in INTEGER,
    tokens_out INTEGER,
    cost_usd REAL,
    duration_ms INTEGER,
    error_type TEXT,
    error_message TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT
);

-- Persisted AI circuit breaker (provider/model key)
CREATE TABLE IF NOT EXISTS ai_circuit_state (
    provider TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    open_until TEXT,
    reason TEXT,
    http_status INTEGER,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (provider, model)
);

-- Durable audit jobs (queue + resumable checkpoints)
CREATE TABLE IF NOT EXISTS audit_jobs (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    job_type TEXT NOT NULL DEFAULT 'audit',
    status TEXT NOT NULL DEFAULT 'queued',  -- queued | running | deferred | completed | blocked | cancelled
    stage TEXT NOT NULL DEFAULT 'a',        -- a | b | c | d | e | done
    checkpoint TEXT,                        -- JSON checkpoint of stage outputs
    audit_version INTEGER NOT NULL DEFAULT 1,
    attempts INTEGER NOT NULL DEFAULT 0,
    available_at TEXT,
    locked_at TEXT,
    locked_by TEXT,
    error TEXT,
    result TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

-- Outreach drafts
CREATE TABLE IF NOT EXISTS outreach_drafts (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    research_run_id TEXT REFERENCES research_runs(id) ON DELETE SET NULL,
    fix_recommendation_id TEXT REFERENCES fix_recommendations(id) ON DELETE SET NULL,
    recipient TEXT,                      -- resolved recipient email (private)
    recipient_source TEXT,               -- business_contact | contact | explicit
    kind TEXT NOT NULL DEFAULT 'initial',-- initial | reply
    in_reply_to TEXT,                    -- Message-ID being replied to (threading)
    references_header TEXT,              -- References header value (threading)
    reply_to_inbound_id TEXT,            -- inbound message this reply answers
    attachment_path TEXT,                -- private file path to attach (e.g. requested audit PDF)
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,                -- draft | awaiting_approval | approved | rejected | sent | superseded
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    approved_at TEXT,
    approved_by TEXT,
    sent_at TEXT,
    provider_message_id TEXT,
    send_status TEXT,                    -- submitted | accepted | delivered | bounced | failed
    delivery_confirmed INTEGER DEFAULT 0,
    message_id TEXT,                     -- stable RFC 5322 Message-ID (mirror + send)
    mirror_provider TEXT,
    mirror_uid TEXT,
    mirror_folder TEXT,
    mirror_status TEXT,                  -- not_mirrored | mirrored | mirror_failed | missing | delete_failed | sent_from_gmail | deleted
    mirror_error TEXT,
    mirrored_at TEXT,
    mirror_cleanup_needed INTEGER NOT NULL DEFAULT 0
);

-- Outbound messages (actual sends)
CREATE TABLE IF NOT EXISTS outbound_messages (
    id TEXT PRIMARY KEY,
    outreach_draft_id TEXT NOT NULL REFERENCES outreach_drafts(id) ON DELETE CASCADE,
    recipient TEXT NOT NULL,
    sender TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,                -- submitted | accepted | delivered | bounced | failed
    provider_message_id TEXT,
    provider_thread_id TEXT,
    submitted_at TEXT NOT NULL,
    accepted_at TEXT,
    delivered_at TEXT,
    error TEXT,
    source TEXT NOT NULL DEFAULT 'smtp'  -- smtp | mock | gmail_sent_sync
);

-- Inbound messages (synced from inbox)
CREATE TABLE IF NOT EXISTS inbound_messages (
    id TEXT PRIMARY KEY,
    provider_message_id TEXT NOT NULL,
    provider_thread_id TEXT,
    business_id TEXT REFERENCES businesses(id) ON DELETE SET NULL,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT,
    body TEXT NOT NULL,
    received_at TEXT NOT NULL,
    synced_at TEXT NOT NULL,
    classification TEXT,
    classification_confidence TEXT,      -- high | medium | low
    classification_reasoning TEXT,
    classification_excerpt TEXT,
    manual_review INTEGER DEFAULT 0,
    raw_headers TEXT                     -- JSON
);

-- Conversations
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    outreach_draft_id TEXT REFERENCES outreach_drafts(id) ON DELETE SET NULL,
    status TEXT NOT NULL,                -- open | awaiting_reply | closed | do_not_contact
    last_activity_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Follow-up history
CREATE TABLE IF NOT EXISTS follow_ups (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    outreach_draft_id TEXT REFERENCES outreach_drafts(id) ON DELETE SET NULL,
    sent_at TEXT,
    status TEXT NOT NULL                 -- drafted | awaiting_approval | sent
);

-- Attachments (PDFs, screenshots, etc.)
CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    generated_audit_id TEXT REFERENCES generated_audits(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    mime_type TEXT,
    created_at TEXT NOT NULL
);

-- Generated audits (business-specific PDFs), versioned & evidence-linked
CREATE TABLE IF NOT EXISTS generated_audits (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    research_run_id TEXT REFERENCES research_runs(id) ON DELETE SET NULL,
    version INTEGER NOT NULL DEFAULT 1,
    file_path TEXT NOT NULL,
    status TEXT NOT NULL,                -- draft | qa_passed | awaiting_approval | approved | delivered | superseded
    evidence_snapshot_id TEXT,           -- links to the evidence version used
    audit_snapshot_id TEXT,              -- immutable audit_snapshots row used
    created_at TEXT NOT NULL,
    quality_checked_at TEXT,
    quality_checker TEXT,
    notes TEXT
);

-- Immutable audit snapshots (created at successful Stage E completion)
CREATE TABLE IF NOT EXISTS audit_snapshots (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    research_run_id TEXT REFERENCES research_runs(id) ON DELETE SET NULL,
    schema_version INTEGER NOT NULL DEFAULT 1,
    content_sha256 TEXT NOT NULL,
    content TEXT NOT NULL,               -- canonical JSON: profile, fixes, evidence, reviews, rechecks, contacts
    reviewed_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Conservative impact events from observed replies and manual tags
CREATE TABLE IF NOT EXISTS impact_events (
    id TEXT PRIMARY KEY,
    business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'system',  -- system | manual
    note TEXT,
    inbound_message_id TEXT REFERENCES inbound_messages(id) ON DELETE SET NULL,
    outbound_message_id TEXT REFERENCES outbound_messages(id) ON DELETE SET NULL,
    occurred_at TEXT NOT NULL,
    metadata TEXT,
    created_at TEXT NOT NULL
);

-- Approval records (human oversight for outbound & PDFs)
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,           -- outreach_draft | generated_audit | outbound_message
    entity_id TEXT NOT NULL,
    status TEXT NOT NULL,                -- pending | approved | rejected
    requested_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by TEXT,
    decision_note TEXT
);

-- Daily summary records
CREATE TABLE IF NOT EXISTS daily_summaries (
    id TEXT PRIMARY KEY,
    run_date TEXT NOT NULL,
    businesses_discovered INTEGER DEFAULT 0,
    businesses_qualified INTEGER DEFAULT 0,
    businesses_rejected INTEGER DEFAULT 0,
    websites_researched INTEGER DEFAULT 0,
    issues_confirmed INTEGER DEFAULT 0,
    fixes_approved INTEGER DEFAULT 0,
    outreach_drafts_created INTEGER DEFAULT 0,
    messages_sent INTEGER DEFAULT 0,
    replies_received INTEGER DEFAULT 0,
    pdfs_generated INTEGER DEFAULT 0,
    errors TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(run_date)
);

-- Indexes for dedup & lookup performance
CREATE INDEX IF NOT EXISTS idx_businesses_domain ON businesses(website);
CREATE INDEX IF NOT EXISTS idx_identity_value ON business_identity(identity_value);
CREATE INDEX IF NOT EXISTS idx_pages_business ON pages(business_id);
CREATE INDEX IF NOT EXISTS idx_evidence_business ON evidence(business_id);
CREATE INDEX IF NOT EXISTS idx_fix_business ON fix_recommendations(business_id);
CREATE INDEX IF NOT EXISTS idx_outbound_business ON outreach_drafts(business_id);
CREATE INDEX IF NOT EXISTS idx_inbound_business ON inbound_messages(business_id);
CREATE INDEX IF NOT EXISTS idx_inbound_provider_id ON inbound_messages(provider_message_id);
CREATE INDEX IF NOT EXISTS idx_conversation_business ON conversations(business_id);
CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);
CREATE INDEX IF NOT EXISTS idx_outreach_business_status ON outreach_drafts(business_id, status);
CREATE INDEX IF NOT EXISTS idx_ai_usage_business_created ON ai_usage(business_id, created_at);
CREATE INDEX IF NOT EXISTS idx_approvals_entity ON approvals(entity_type, entity_id, status);
CREATE INDEX IF NOT EXISTS idx_ai_attempts_started ON ai_request_attempts(started_at);
CREATE INDEX IF NOT EXISTS idx_ai_attempts_business ON ai_request_attempts(business_id);
CREATE INDEX IF NOT EXISTS idx_ai_attempts_stage_status ON ai_request_attempts(stage, status);
CREATE INDEX IF NOT EXISTS idx_ai_attempts_logical ON ai_request_attempts(logical_call_id);
CREATE INDEX IF NOT EXISTS idx_audit_jobs_status ON audit_jobs(status, available_at);
CREATE INDEX IF NOT EXISTS idx_audit_jobs_business ON audit_jobs(business_id, job_type);
CREATE UNIQUE INDEX IF NOT EXISTS idx_audit_jobs_active
    ON audit_jobs(business_id, job_type)
    WHERE status IN ('queued', 'running', 'deferred');

CREATE INDEX IF NOT EXISTS idx_audit_snapshots_business
    ON audit_snapshots(business_id, created_at);
CREATE INDEX IF NOT EXISTS idx_impact_events_business
    ON impact_events(business_id, occurred_at);
CREATE TRIGGER IF NOT EXISTS audit_snapshots_immutable_update
BEFORE UPDATE ON audit_snapshots
BEGIN
    SELECT RAISE(ABORT, 'audit_snapshots is immutable');
END;
CREATE TRIGGER IF NOT EXISTS audit_snapshots_immutable_delete
BEFORE DELETE ON audit_snapshots
BEGIN
    SELECT RAISE(ABORT, 'audit_snapshots is immutable');
END;

"""

# Per-version migration SQL/operations. Each entry runs once in order.
# Version 1 is the base SCHEMA applied directly in init_db.
MIGRATIONS = {
    17: {
        "add_columns": [
            ("generated_audits", "audit_snapshot_id", "TEXT"),
        ],
        "sql": [
            "CREATE TABLE IF NOT EXISTS audit_snapshots ("
            " id TEXT PRIMARY KEY,"
            " business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,"
            " research_run_id TEXT REFERENCES research_runs(id) ON DELETE SET NULL,"
            " schema_version INTEGER NOT NULL DEFAULT 1,"
            " content_sha256 TEXT NOT NULL,"
            " content TEXT NOT NULL,"
            " reviewed_at TEXT NOT NULL,"
            " created_at TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS impact_events ("
            " id TEXT PRIMARY KEY,"
            " business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,"
            " event_type TEXT NOT NULL,"
            " source TEXT NOT NULL DEFAULT 'system',"
            " note TEXT,"
            " inbound_message_id TEXT REFERENCES inbound_messages(id) ON DELETE SET NULL,"
            " outbound_message_id TEXT REFERENCES outbound_messages(id) ON DELETE SET NULL,"
            " occurred_at TEXT NOT NULL,"
            " metadata TEXT,"
            " created_at TEXT NOT NULL)",
            "CREATE INDEX IF NOT EXISTS idx_audit_snapshots_business "
            "ON audit_snapshots(business_id, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_impact_events_business "
            "ON impact_events(business_id, occurred_at)",
            "CREATE TRIGGER IF NOT EXISTS audit_snapshots_immutable_update "
            "BEFORE UPDATE ON audit_snapshots BEGIN "
            "SELECT RAISE(ABORT, 'audit_snapshots is immutable'); END",
            "CREATE TRIGGER IF NOT EXISTS audit_snapshots_immutable_delete "
            "BEFORE DELETE ON audit_snapshots BEGIN "
            "SELECT RAISE(ABORT, 'audit_snapshots is immutable'); END",
        ],
    },
    16: {
        "add_columns": [
            ("outreach_drafts", "message_id", "TEXT"),
            ("outreach_drafts", "mirror_provider", "TEXT"),
            ("outreach_drafts", "mirror_uid", "TEXT"),
            ("outreach_drafts", "mirror_folder", "TEXT"),
            ("outreach_drafts", "mirror_status", "TEXT"),
            ("outreach_drafts", "mirror_error", "TEXT"),
            ("outreach_drafts", "mirrored_at", "TEXT"),
            ("outreach_drafts", "mirror_cleanup_needed", "INTEGER NOT NULL DEFAULT 0"),
            ("outbound_messages", "source", "TEXT NOT NULL DEFAULT 'smtp'"),
        ],
        "sql": [
            "CREATE INDEX IF NOT EXISTS idx_outreach_message_id "
            "ON outreach_drafts(message_id)",
            "CREATE INDEX IF NOT EXISTS idx_outbound_provider_msg "
            "ON outbound_messages(provider_message_id)",
            "CREATE INDEX IF NOT EXISTS idx_outbound_draft "
            "ON outbound_messages(outreach_draft_id)",
        ],
    },
    15: {
        "sql": [
            "CREATE TABLE IF NOT EXISTS audit_jobs ("
            " id TEXT PRIMARY KEY,"
            " business_id TEXT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,"
            " job_type TEXT NOT NULL DEFAULT 'audit',"
            " status TEXT NOT NULL DEFAULT 'queued',"
            " stage TEXT NOT NULL DEFAULT 'a',"
            " checkpoint TEXT,"
            " audit_version INTEGER NOT NULL DEFAULT 1,"
            " attempts INTEGER NOT NULL DEFAULT 0,"
            " available_at TEXT, locked_at TEXT, locked_by TEXT,"
            " error TEXT, result TEXT,"
            " created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT)",
            "CREATE INDEX IF NOT EXISTS idx_audit_jobs_status "
            "ON audit_jobs(status, available_at)",
            "CREATE INDEX IF NOT EXISTS idx_audit_jobs_business "
            "ON audit_jobs(business_id, job_type)",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_audit_jobs_active "
            "ON audit_jobs(business_id, job_type) "
            "WHERE status IN ('queued', 'running', 'deferred')",
        ],
    },
    14: {
        "sql": [
            "CREATE TABLE IF NOT EXISTS ai_request_attempts ("
            " id TEXT PRIMARY KEY, business_id TEXT, job_id TEXT, stage TEXT NOT NULL,"
            " provider TEXT, model TEXT, attempt_no INTEGER NOT NULL DEFAULT 1,"
            " logical_call_id TEXT, status TEXT NOT NULL, http_status INTEGER,"
            " retry_after TEXT, tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL,"
            " duration_ms INTEGER, error_type TEXT, error_message TEXT,"
            " started_at TEXT NOT NULL, finished_at TEXT)",
            "CREATE TABLE IF NOT EXISTS ai_circuit_state ("
            " provider TEXT NOT NULL, model TEXT NOT NULL DEFAULT '', open_until TEXT,"
            " reason TEXT, http_status INTEGER, updated_at TEXT NOT NULL,"
            " PRIMARY KEY (provider, model))",
            "CREATE INDEX IF NOT EXISTS idx_ai_attempts_started "
            "ON ai_request_attempts(started_at)",
            "CREATE INDEX IF NOT EXISTS idx_ai_attempts_business "
            "ON ai_request_attempts(business_id)",
            "CREATE INDEX IF NOT EXISTS idx_ai_attempts_stage_status "
            "ON ai_request_attempts(stage, status)",
            "CREATE INDEX IF NOT EXISTS idx_ai_attempts_logical "
            "ON ai_request_attempts(logical_call_id)",
        ],
    },
    13: {
        "add_columns": [
            ("outreach_drafts", "recipient", "TEXT"),
            ("outreach_drafts", "recipient_source", "TEXT"),
            ("outreach_drafts", "kind", "TEXT NOT NULL DEFAULT 'initial'"),
            ("outreach_drafts", "in_reply_to", "TEXT"),
            ("outreach_drafts", "references_header", "TEXT"),
            ("outreach_drafts", "reply_to_inbound_id", "TEXT"),
            ("outreach_drafts", "attachment_path", "TEXT"),
        ],
        "sql": [
            # Deduplicate any inbound rows before enforcing provider uniqueness.
            "DELETE FROM inbound_messages WHERE rowid NOT IN "
            "(SELECT MIN(rowid) FROM inbound_messages GROUP BY provider_message_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_inbound_provider_unique "
            "ON inbound_messages(provider_message_id)",
            # Renumber pre-existing duplicate (business_id, version) audit rows
            # to fresh, conflict-free versions rather than deleting audit history.
            "CREATE TEMP TABLE _migration_generated_audit_versions AS "
            "SELECT d.id AS id, m.max_version + ROW_NUMBER() OVER ("
            "  PARTITION BY d.business_id ORDER BY d.created_at, d.rid"
            ") AS new_version "
            "FROM ("
            "  SELECT id, business_id, created_at, rowid AS rid, "
            "         ROW_NUMBER() OVER ("
            "           PARTITION BY business_id, version ORDER BY created_at, rowid"
            "         ) AS duplicate_rank "
            "  FROM generated_audits"
            ") d JOIN ("
            "  SELECT business_id, MAX(version) AS max_version "
            "  FROM generated_audits GROUP BY business_id"
            ") m ON m.business_id = d.business_id "
            "WHERE d.duplicate_rank > 1",
            "UPDATE generated_audits SET version = ("
            "  SELECT f.new_version FROM temp._migration_generated_audit_versions f "
            "  WHERE f.id = generated_audits.id"
            ") WHERE id IN (SELECT id FROM temp._migration_generated_audit_versions)",
            "DROP TABLE temp._migration_generated_audit_versions",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_generated_audits_business_version "
            "ON generated_audits(business_id, version)",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_reply_draft_inbound "
            "ON outreach_drafts(reply_to_inbound_id) WHERE reply_to_inbound_id IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS idx_outreach_business_status "
            "ON outreach_drafts(business_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_ai_usage_business_created "
            "ON ai_usage(business_id, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_approvals_entity "
            "ON approvals(entity_type, entity_id, status)",
        ],
    },
}


def connect(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = db_path or CONFIG.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


@contextmanager
def transaction(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)


def _apply_migration(conn: sqlite3.Connection, version: int) -> None:
    migration = MIGRATIONS.get(version)
    if not migration:
        return
    if isinstance(migration, str):
        conn.executescript(migration)
        return
    for table, column, definition in migration.get("add_columns", []):
        if not _column_exists(conn, table, column):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    for statement in migration.get("sql", []):
        conn.execute(statement)


def init_db(db_path: Optional[Path] = None) -> int:
    """Initialise the database, run migrations, return schema version."""
    # Strip SQL/Python comments from the schema script
    clean_lines = []
    for line in SCHEMA.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#") or stripped.startswith("--"):
            continue
        clean_lines.append(line)
    clean_schema = "\n".join(clean_lines)
    with transaction(db_path) as conn:
        conn.executescript(clean_schema)
        # Record / migrate schema version
        row = conn.execute(
            "SELECT value FROM meta WHERE key='schema_version'"
        ).fetchone()
        current = int(row["value"]) if row else 0
        if current < SCHEMA_VERSION:
            for version in range(max(1, current + 1), SCHEMA_VERSION + 1):
                _apply_migration(conn, version)
            conn.execute(
                "INSERT INTO meta(key, value, updated_at) VALUES('schema_version', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (str(SCHEMA_VERSION), _now()),
            )
        else:
            # Ensure latest indexes/columns exist even if a DB was hand-edited.
            _apply_migration(conn, SCHEMA_VERSION)
        return SCHEMA_VERSION


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
