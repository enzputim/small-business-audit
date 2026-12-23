"""Phase 2 tests: durable audit jobs, batched/resumable QC, audit-once."""
from __future__ import annotations

import re

import pytest

from src import repositories as repo
from src.ai import AIResponse, MockProvider
from src.ai_errors import AIError
from src.automation import AutomationScheduler
from src.config import CONFIG
from src.db import SCHEMA_VERSION, connect, init_db
from src.jobs import enqueue_researched_jobs, process_audit_jobs
from src.quality_control import QualityControl
from tests.helpers import FakeHTTP, make_business, seed_page, set_status

PAGE_TEXT = (
    "Welcome to Test Bakery. Call 020 7946 0958 or email "
    "hello@testbakery.example. We are at 12 High Street, London. "
    "The phone number is plain text and not a clickable telephone link. "
    "The email is plain text. The address is plain text."
)
PAGE_HTML = f"<html><body><p>{PAGE_TEXT}</p></body></html>"


def _setup_business(name: str, website: str, *, status: str = "researched") -> str:
    bid = make_business(name=name, website=website, contact_channel="hello@testbakery.example")
    seed_page(bid, url=website, visible_text=PAGE_TEXT)
    set_status(bid, status)
    return bid


def _responses_for(bid: str, n_issues: int = 1, website: str = "https://testbakery.example/") -> dict:
    base_issues = [
        {
            "title": "Phone number is not a clickable link",
            "url": website,
            "section": "contact block",
            "observation": "The phone number 020 7946 0958 is plain text and not a clickable telephone link.",
            "customer_task": "Call the bakery",
            "why_it_might_matter": "Mobile visitors cannot tap to dial",
            "label": "confirmed", "confidence": "high",
        },
        {
            "title": "Email is not a mailto link",
            "url": website,
            "section": "contact block",
            "observation": "The email hello@testbakery.example is plain text.",
            "customer_task": "Email the bakery",
            "why_it_might_matter": "Visitors must copy the address manually",
            "label": "confirmed", "confidence": "high",
        },
        {
            "title": "Address has no directions link",
            "url": website,
            "section": "homepage",
            "observation": "The address 12 High Street, London is plain text.",
            "customer_task": "Find the bakery",
            "why_it_might_matter": "Visitors cannot open directions easily",
            "label": "confirmed", "confidence": "high",
        },
    ]
    base_fixes = [
        {
            "problem": "Phone number is not a clickable link",
            "customer_needs": "call the bakery",
            "current_difficulty": "Mobile visitors cannot tap to dial",
            "proposed_change": "Wrap the phone number in a tel: link",
            "location": "Contact block",
            "finished_result": "A tappable telephone link",
            "implementable_with_existing_tools": True,
            "specialist_help_required": False,
            "paid_software_required": False,
            "owner_verification": "Tap the link on a phone",
        },
        {
            "problem": "Email is not a mailto link",
            "customer_needs": "email the bakery",
            "current_difficulty": "Visitors must copy the address manually",
            "proposed_change": "Wrap the email in a mailto: link",
            "location": "Contact block",
            "finished_result": "A clickable email link",
            "implementable_with_existing_tools": True,
            "specialist_help_required": False,
            "paid_software_required": False,
            "owner_verification": "Click the email link",
        },
        {
            "problem": "Address has no directions link",
            "customer_needs": "find the bakery",
            "current_difficulty": "Visitors cannot open directions",
            "proposed_change": "Link the address to map directions",
            "location": "Homepage address block",
            "finished_result": "A clickable address with directions",
            "implementable_with_existing_tools": True,
            "specialist_help_required": False,
            "paid_software_required": False,
            "owner_verification": "Click the address on a phone",
        },
    ]

    def strategist(**kwargs):
        ids = re.findall(r"issue_id: (cand_[A-Za-z0-9_]+)", kwargs["prompt"])
        return {"fixes": [
            dict(base_fixes[i % len(base_fixes)], candidate_issue_id=cid)
            for i, cid in enumerate(ids)
        ]}

    def reviewer(**kwargs):
        ids = re.findall(r"fix_id: (fix_[A-Za-z0-9_]+)", kwargs["prompt"])
        return {"reviews": [{
            "fix_id": fid, "verdict": "accept", "reasoning": "Observed",
            "counter_evidence": "", "questions_asked": [],
            "recommendation_valid": True, "proportionate": True,
            "evidence_strong_enough": True,
        } for fid in ids]}

    def recheck(**kwargs):
        ids = re.findall(r"fix_id: (fix_[A-Za-z0-9_]+)", kwargs["prompt"])
        return {"rechecks": [{
            "fix_id": fid, "issue_still_exists": True, "conclusion": "confirmed",
            "counter_evidence_found": "", "notes": "Still present",
        } for fid in ids]}

    return {
        f"researcher:{bid}": {"issues": base_issues[:n_issues]},
        f"strategist:{bid}": strategist,
        f"reviewer:{bid}": reviewer,
        f"recheck:{bid}": recheck,
    }


class ScriptedProvider(MockProvider):
    """MockProvider that can inject one 429-style outage at a chosen stage."""

    def __init__(self, responses: dict, *, fail_stage: str | None = None):
        super().__init__(responses)
        self.fail_stage = fail_stage
        self.failed_once = False
        self.max_tokens_seen: dict[str, int | None] = {}

    def _generate_raw(self, *, prompt, model, temperature, max_tokens,
                      business_id, stage, schema=None):
        self.max_tokens_seen[stage] = max_tokens
        if stage == self.fail_stage and not self.failed_once:
            self.failed_once = True
            raise AIError(
                f"simulated HTTP 429 at {stage}",
                retryable=True, http_status=429, retry_after="60",
            )
        return super()._generate_raw(
            prompt=prompt, model=model, temperature=temperature,
            max_tokens=max_tokens, business_id=business_id, stage=stage,
            schema=schema,
        )


def _clear_circuit_and_release_job(job_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM ai_circuit_state")
        conn.execute(
            "UPDATE audit_jobs SET available_at='2000-01-01T00:00:00+00:00' WHERE id=?",
            (job_id,),
        )
        conn.commit()


def _attempt_rows(bid: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM ai_request_attempts WHERE business_id=? ORDER BY rowid",
            (bid,),
        ).fetchall()
        return [dict(r) for r in rows]


def test_migration_v14_to_v15_adds_audit_jobs_and_preserves_rows(tmp_path):
    db_path = tmp_path / "legacy.db"
    init_db(db_path)
    with connect(db_path) as conn:
        conn.execute("DROP TABLE audit_jobs")
        conn.execute("UPDATE meta SET value='14' WHERE key='schema_version'")
        conn.commit()
    old_cfg = CONFIG.db_path
    CONFIG.db_path = db_path
    try:
        bid = make_business(name="Legacy Bakery", website="https://legacybakery.example/")
        assert repo.get_business(bid)["name"] == "Legacy Bakery"
        assert init_db(db_path) == SCHEMA_VERSION
        assert repo.get_business(bid)["name"] == "Legacy Bakery"
        with connect(db_path) as conn:
            tables = {
                r["name"] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            version = conn.execute(
                "SELECT value FROM meta WHERE key='schema_version'"
            ).fetchone()["value"]
        assert "audit_jobs" in tables
        assert int(version) == SCHEMA_VERSION
    finally:
        CONFIG.db_path = old_cfg


def test_job_audit_uses_four_qc_requests_and_saves_checkpoint():
    website = "https://jobbakery.example/"
    bid = _setup_business("Job Bakery", website)
    provider = ScriptedProvider(_responses_for(bid, 3, website))
    fetcher = FakeHTTP({website: PAGE_HTML})
    enqueued = repo.enqueue_audit_job(bid)
    assert enqueued["enqueued"] is True
    job_id = enqueued["job_id"]

    processed = process_audit_jobs(
        limit=5,
        provider_factory=lambda b: provider,
        fetcher_factory=lambda b: fetcher,
    )
    assert processed["status"] == "completed"
    assert processed["completed_count"] == 1
    outcome = processed["completed"][0]
    assert outcome["fixes_approved"] == 3
    assert outcome["business_status"] == "audited"
    assert outcome["audit_version"] == 1

    job = repo.get_audit_job(job_id)
    assert job["status"] == "completed" and job["stage"] == "done"
    import json
    checkpoint = json.loads(job["checkpoint"])
    assert len(checkpoint["issue_ids"]) == 3
    assert len(checkpoint["fix_ids"]) == 3
    assert len(checkpoint["approved_fix_ids"]) == 3
    assert repo.get_business(bid)["status"] == "audited"

    rows = _attempt_rows(bid)
    assert [r["stage"] for r in rows] == [
        "researcher", "strategist", "reviewer", "recheck"
    ]
    assert len(rows) == 4
    # Batched output budgets are passed to the provider.
    assert provider.max_tokens_seen["researcher"] >= 3000
    assert provider.max_tokens_seen["strategist"] >= 6000
    assert provider.max_tokens_seen["reviewer"] >= 6000
    assert provider.max_tokens_seen["recheck"] >= 5000


@pytest.mark.parametrize(
    "job_stage,provider_stage",
    [("a", "researcher"), ("b", "strategist"), ("c", "reviewer"), ("d", "recheck")],
)
def test_job_resumes_after_quota_at_each_stage_without_repeating_earlier_stages(
    job_stage, provider_stage
):
    website = "https://resume.example/"
    bid = _setup_business("Resume Bakery", website)
    responses = _responses_for(bid, 1, website)
    failing = ScriptedProvider(responses, fail_stage=provider_stage)
    fetcher = FakeHTTP({website: PAGE_HTML})
    job_id = repo.enqueue_audit_job(bid)["job_id"]

    first = process_audit_jobs(
        limit=5,
        provider_factory=lambda b: failing,
        fetcher_factory=lambda b: fetcher,
    )
    assert first["status"] == "deferred"
    assert first["stopped_due_to_deferral"] is True
    assert first["deferred_count"] == 1
    job = repo.get_audit_job(job_id)
    assert job["status"] == "deferred"
    assert job["stage"] == job_stage
    assert repo.get_business(bid)["status"] == "researched"
    import json
    checkpoint = json.loads(job["checkpoint"])
    assert checkpoint.get("run_id")
    if job_stage in ("b", "c", "d"):
        assert len(checkpoint.get("issue_ids") or []) == 1
    if job_stage in ("c", "d"):
        assert len(checkpoint.get("fix_ids") or []) == 1

    rows = _attempt_rows(bid)
    failed = [r for r in rows if r["status"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["stage"] == provider_stage
    assert failed[0]["http_status"] == 429

    _clear_circuit_and_release_job(job_id)
    healthy = ScriptedProvider(responses)
    second = process_audit_jobs(
        limit=5,
        provider_factory=lambda b: healthy,
        fetcher_factory=lambda b: fetcher,
    )
    assert second["status"] == "completed"
    assert second["completed_count"] == 1
    job = repo.get_audit_job(job_id)
    assert job["status"] == "completed" and job["stage"] == "done"
    assert repo.get_business(bid)["status"] == "audited_partial"

    rows = _attempt_rows(bid)
    succeeded_stages = [r["stage"] for r in rows if r["status"] == "succeeded"]
    assert succeeded_stages == ["researcher", "strategist", "reviewer", "recheck"]
    for stage_name in ("researcher", "strategist", "reviewer", "recheck"):
        count = sum(1 for r in rows if r["stage"] == stage_name)
        if stage_name == provider_stage:
            assert count == 2  # one failed 429 + one successful resume
        else:
            assert count == 1  # earlier/completed stages never repeated


def test_stage_d_fetches_unique_url_once():
    website = "https://uniqueurl.example/"
    bid = _setup_business("Unique URL Bakery", website)
    provider = ScriptedProvider(_responses_for(bid, 3, website))
    fetcher = FakeHTTP({website: PAGE_HTML})
    repo.enqueue_audit_job(bid)
    processed = process_audit_jobs(
        limit=1,
        provider_factory=lambda b: provider,
        fetcher_factory=lambda b: fetcher,
    )
    assert processed["status"] == "completed"
    assert processed["completed"][0]["fixes_approved"] == 3
    # Three fixes share one URL: Stage D performs exactly one fresh fetch.
    assert fetcher.calls == [website]


def test_stage_d_transient_fetch_failure_defers_without_mass_rejection():
    website = "https://transient.example/"
    bid = _setup_business("Transient Bakery", website)
    responses = _responses_for(bid, 2, website)
    provider = ScriptedProvider(responses)
    bad_fetcher = FakeHTTP({
        website: {"ok": False, "status_code": 503, "error": "HTTP 503"}
    })
    job_id = repo.enqueue_audit_job(bid)["job_id"]
    first = process_audit_jobs(
        limit=1,
        provider_factory=lambda b: provider,
        fetcher_factory=lambda b: bad_fetcher,
    )
    assert first["status"] == "deferred"
    assert first["deferred"][0]["reason"] == "fetch_transient"
    job = repo.get_audit_job(job_id)
    assert job["status"] == "deferred" and job["stage"] == "d"
    # Fixes are still under_review (not mass-rejected) and no recheck recorded.
    assert len(repo.get_fix_recommendations(bid, status="under_review")) == 2
    assert repo.get_fix_recommendations(bid, status="rejected") == []
    with connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) AS c FROM fix_rechecks"
        ).fetchone()["c"] == 0
    assert repo.get_business(bid)["status"] == "researched"

    _clear_circuit_and_release_job(job_id)
    good_fetcher = FakeHTTP({website: PAGE_HTML})
    provider2 = ScriptedProvider(responses)
    second = process_audit_jobs(
        limit=1,
        provider_factory=lambda b: provider2,
        fetcher_factory=lambda b: good_fetcher,
    )
    assert second["status"] == "completed"
    assert second["completed"][0]["fixes_approved"] == 2
    assert repo.get_business(bid)["status"] == "audited_partial"


def test_partial_audit_marks_partial_and_queues_no_outreach():
    website = "https://partial.example/"
    bid = _setup_business("Partial Bakery", website)
    provider = ScriptedProvider(_responses_for(bid, 2, website))
    fetcher = FakeHTTP({website: PAGE_HTML})
    repo.enqueue_audit_job(bid)
    processed = process_audit_jobs(
        limit=1,
        provider_factory=lambda b: provider,
        fetcher_factory=lambda b: fetcher,
    )
    assert processed["completed"][0]["fixes_approved"] == 2
    assert processed["completed"][0]["partial"] is True
    assert repo.get_business(bid)["status"] == "audited_partial"

    run = AutomationScheduler().run_daily(trigger="test")
    assert run["stages"]["outreach"]["drafts_created"] == 0
    assert repo.get_outreach_drafts(bid) == []


def test_researched_business_reuses_stored_pages_without_recrawl(monkeypatch):
    website = "https://reuse.example/"
    bid = _setup_business("Reuse Bakery", website, status="qualified")
    import src.automation as automation_module

    def boom(*args, **kwargs):
        raise AssertionError("stored pages should be reused; no crawl expected")

    monkeypatch.setattr(automation_module, "research_business", boom)
    stage_result = AutomationScheduler()._stage_research()
    assert stage_result["websites_researched"] == 1
    assert repo.get_business(bid)["status"] == "researched"

    provider = ScriptedProvider(_responses_for(bid, 1, website))
    fetcher = FakeHTTP({website: PAGE_HTML})
    repo.enqueue_audit_job(bid)
    processed = process_audit_jobs(
        limit=1,
        provider_factory=lambda b: provider,
        fetcher_factory=lambda b: fetcher,
    )
    assert processed["status"] == "completed"
    # Only the Stage D fresh recheck URL was fetched; no research crawl.
    assert fetcher.calls == [website]


def test_audited_business_is_not_re_audited_and_force_creates_new_version():
    website = "https://auditonce.example/"
    bid = _setup_business("Audit Once Bakery", website)
    provider = ScriptedProvider(_responses_for(bid, 1, website))
    fetcher = FakeHTTP({website: PAGE_HTML})
    first_job = repo.enqueue_audit_job(bid)["job_id"]
    first = process_audit_jobs(
        limit=1,
        provider_factory=lambda b: provider,
        fetcher_factory=lambda b: fetcher,
    )
    assert first["status"] == "completed"
    assert repo.get_business(bid)["status"] == "audited_partial"
    assert len(_attempt_rows(bid)) == 4

    # Re-enqueue without force is refused; processing does nothing.
    second_enqueue = repo.enqueue_audit_job(bid)
    assert second_enqueue["enqueued"] is False
    assert second_enqueue["reason"] == "already_audited"
    second_process = process_audit_jobs(
        limit=5,
        provider_factory=lambda b: ScriptedProvider(_responses_for(b, 1)),
        fetcher_factory=lambda b: fetcher,
    )
    assert second_process["processed"] == 0
    assert len(_attempt_rows(bid)) == 4

    # Direct QC pipeline also refuses without explicit force.
    direct = QualityControl(
        bid, provider=ScriptedProvider(_responses_for(bid, 1, website)), fetcher=fetcher
    ).run_full_pipeline(website, reuse_research=True)
    assert direct["status"] == "skipped"
    assert len(_attempt_rows(bid)) == 4

    # Explicit force creates a new audit version/job (previous preserved).
    forced = repo.enqueue_audit_job(bid, force=True)
    assert forced["enqueued"] is True
    assert forced["job"]["audit_version"] == 2
    forced_job = forced["job_id"]
    provider2 = ScriptedProvider(_responses_for(bid, 1, website))
    resumed = process_audit_jobs(
        limit=1,
        provider_factory=lambda b: provider2,
        fetcher_factory=lambda b: fetcher,
    )
    assert resumed["status"] == "completed"
    assert resumed["completed"][0]["audit_version"] == 2
    assert repo.get_audit_job(forced_job)["status"] == "completed"
    assert repo.get_audit_job(first_job)["status"] == "completed"
    assert repo.get_audit_job(first_job)["audit_version"] == 1
    # New audit cycle got its own per-business request allowance.
    assert len(_attempt_rows(bid)) == 8


def test_enqueue_researched_jobs_is_idempotent_and_skips_audited():
    researched = []
    for index in range(7):
        researched.append(
            _setup_business(
                f"Researched {index}",
                f"https://researched{index}.example/",
                status="researched",
            )
        )
    audited = _setup_business(
        "Already Audited", "https://alreadyaudited.example/", status="audited"
    )
    first = enqueue_researched_jobs()
    assert len(first["enqueued"]) == 7
    assert first["queue"]["queued"] == 7
    second = enqueue_researched_jobs()
    assert second["enqueued"] == []
    assert len(second["existing"]) == 7
    assert second["queue"]["queued"] == 7
    assert repo.get_active_audit_job(audited) is None
    for bid in researched:
        assert repo.get_active_audit_job(bid) is not None


def test_process_audit_jobs_stops_on_deferral_and_reports_queue():
    website1 = "https://firstqueue.example/"
    website2 = "https://secondqueue.example/"
    bid1 = _setup_business("First Queue Bakery", website1)
    bid2 = _setup_business("Second Queue Bakery", website2)
    repo.enqueue_audit_job(bid1)
    repo.enqueue_audit_job(bid2)

    def provider_factory(bid):
        site = website1 if bid == bid1 else website2
        return ScriptedProvider(
            _responses_for(bid, 1, site),
            fail_stage="researcher" if bid == bid1 else None,
        )

    processed = process_audit_jobs(
        limit=10,
        provider_factory=provider_factory,
        fetcher_factory=lambda b: FakeHTTP({}),
    )
    assert processed["stopped_due_to_deferral"] is True
    assert processed["processed"] == 1
    assert processed["deferred_count"] == 1
    assert processed["completed_count"] == 0
    assert processed["queue"]["deferred"] == 1
    assert processed["queue"]["queued"] == 1
