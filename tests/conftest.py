"""Pytest configuration and fixtures for the small-business audit system.

Every test gets an isolated private directory/database and mock AI/email
providers. Real outbound HTTP is blocked so the suite is deterministic and
never sends real email or contacts real websites.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src import ai as ai_module  # noqa: E402
from src import outreach as outreach_module  # noqa: E402
from src.config import CONFIG  # noqa: E402
from src.db import init_db  # noqa: E402


class _MockOutreachProvider(ai_module.AIProvider):
    """Deterministic test provider for AI-composed outreach drafts."""

    @property
    def name(self) -> str:
        return "mock"

    def _generate_raw(
        self, *, prompt, model, temperature, max_tokens, business_id, stage,
        schema=None,
    ):
        if stage != "outreach":
            raise ai_module.AIError(f"No mock response configured for {stage}:{business_id}")
        import json as _json
        import re

        def field(label: str) -> str:
            match = re.search(rf"^{re.escape(label)}: (.+)$", prompt, re.MULTILINE)
            return match.group(1).strip() if match else ""

        name = field("Business name")
        website = field("Website")
        problem = field("Observed issue")
        needs = field("Customer impact") or "find what they need"
        body = (
            "Hi,\n\n"
            f"I was looking at {name}'s website ({website}) and noticed one small thing: "
            f"{problem}. It can make things a little harder for a visitor who wants to "
            f"{needs}. I've put together a short, practical suggestion that should fit the "
            "tools the site already uses and does not need a rebuild. If it would be useful, "
            "I'd be happy to send the full details, with no pressure either way.\n\n"
            "Best regards\n"
        )
        data = {"subject": f"A quick note about {name}'s website", "body": body}
        return ai_module.AIResponse(
            text=_json.dumps(data), model="mock",
            tokens_in=ai_module._estimate_tokens(prompt),
            tokens_out=ai_module._estimate_tokens(_json.dumps(data)),
            cost_usd=0.0, duration_ms=0,
        )


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch, tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    monkeypatch.setattr(CONFIG, "private_dir", private)
    monkeypatch.setattr(CONFIG, "db_path", private / "audit.db")
    monkeypatch.setattr(CONFIG, "pdfs_dir", private / "pdfs")
    monkeypatch.setattr(CONFIG, "emails_dir", private / "emails")
    monkeypatch.setattr(CONFIG, "backup_dir", private / "backups")
    monkeypatch.setattr(CONFIG, "log_dir", private / "logs")
    monkeypatch.setattr(CONFIG, "screenshots_dir", private / "screenshots")
    monkeypatch.setattr(CONFIG, "ai_provider", "mock")
    monkeypatch.setattr(CONFIG, "email_provider", "mock")
    monkeypatch.setattr(CONFIG, "max_new_prospects_per_run", 5)
    monkeypatch.setattr(CONFIG, "crawl_limit", 10)
    monkeypatch.setattr(CONFIG, "crawl_depth", 3)
    monkeypatch.setattr(CONFIG, "max_recommendations_per_business", 3)
    monkeypatch.setattr(CONFIG, "discovery_offline", True)
    monkeypatch.setattr(CONFIG, "discovery_sources_json", "")
    monkeypatch.setattr(CONFIG, "discovery_web_search_enabled", False)
    monkeypatch.setattr(CONFIG, "discovery_osm_enabled", False)
    monkeypatch.setattr(CONFIG, "discovery_countries", ["GB"])
    monkeypatch.setattr(CONFIG, "discovery_cities", ["London"])
    monkeypatch.setattr(CONFIG, "discovery_industries", ["bakery"])
    monkeypatch.setattr(CONFIG, "pdf_revalidate_before_generate", False)
    monkeypatch.setattr(CONFIG, "request_delay_seconds", 0.0)
    monkeypatch.setattr(CONFIG, "request_timeout_seconds", 5)
    monkeypatch.setattr(CONFIG, "respect_robots_txt", True)
    monkeypatch.setattr(CONFIG, "allow_private_network", False)
    monkeypatch.setattr(CONFIG, "ai_max_retries", 1)
    monkeypatch.setattr(CONFIG, "ai_max_output_repairs", 1)
    monkeypatch.setattr(CONFIG, "ai_daily_request_limit", 50)
    monkeypatch.setattr(CONFIG, "ai_max_requests_per_business", 7)
    monkeypatch.setattr(CONFIG, "discovery_ai_scoring", False)
    monkeypatch.setattr(CONFIG, "max_cold_outreach_per_day", 3)
    monkeypatch.setattr(CONFIG, "max_replies_per_day", 5)
    monkeypatch.setattr(CONFIG, "dashboard_loopback_no_auth", True)
    monkeypatch.setattr(CONFIG, "pdf_from_snapshot", True)
    monkeypatch.setattr(CONFIG, "min_verified_fixes", 3)
    monkeypatch.setattr(CONFIG, "max_fixes_per_business", 3)
    monkeypatch.setattr(CONFIG, "ai_retry_backoff_seconds", 0.0)
    monkeypatch.setattr(CONFIG, "ai_max_cost_per_business", 10.0)
    monkeypatch.setattr(CONFIG, "ai_max_daily_budget", 100.0)
    monkeypatch.setattr(CONFIG, "ai_timeout_seconds", 5)
    monkeypatch.setattr(CONFIG, "opencode_password", "test-password")
    monkeypatch.setattr(CONFIG, "openrouter_api_key", "test-openrouter-key")
    monkeypatch.setattr(CONFIG, "email_address", "sender@test.invalid")
    monkeypatch.setattr(CONFIG, "email_name", "Test Sender")
    monkeypatch.setattr(CONFIG, "email_send_enabled", True)
    monkeypatch.setattr(CONFIG, "max_outreach_per_day", 5)
    monkeypatch.setattr(CONFIG, "dashboard_host", "127.0.0.1")
    monkeypatch.setattr(CONFIG, "dashboard_port", 5000)
    monkeypatch.setattr(CONFIG, "dashboard_token", "test-dashboard-token-0123456789")
    monkeypatch.setattr(CONFIG, "automation_enabled", True)
    monkeypatch.setattr(CONFIG, "automation_scheduler", "cron")
    monkeypatch.setattr(CONFIG, "automation_cron", "0 9 * * *")
    monkeypatch.setattr(CONFIG, "automation_timezone", "Europe/London")
    monkeypatch.setattr(CONFIG, "outreach_subject_prefix", "")

    # Never allow accidental live HTTP from tests. Individual tests that
    # exercise net.safe_get monkeypatch requests.get with a fake response.
    def _blocked(*args, **kwargs):
        raise AssertionError("real network request blocked during tests")

    monkeypatch.setattr("src.net.requests.get", _blocked)
    # Outreach drafting always composes via AI; use a deterministic mock that
    # produces a compliant, business-specific draft in isolated tests.
    monkeypatch.setattr(outreach_module, "get_provider", lambda: _MockOutreachProvider())

    init_db()
    ai_module._usage.clear()
    yield
