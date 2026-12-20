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
from src.config import CONFIG  # noqa: E402
from src.db import init_db  # noqa: E402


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
    monkeypatch.setattr(CONFIG, "discovery_countries", ["GB"])
    monkeypatch.setattr(CONFIG, "discovery_cities", ["London"])
    monkeypatch.setattr(CONFIG, "discovery_industries", ["bakery"])
    monkeypatch.setattr(CONFIG, "pdf_revalidate_before_generate", False)
    monkeypatch.setattr(CONFIG, "request_delay_seconds", 0.0)
    monkeypatch.setattr(CONFIG, "request_timeout_seconds", 5)
    monkeypatch.setattr(CONFIG, "respect_robots_txt", True)
    monkeypatch.setattr(CONFIG, "allow_private_network", False)
    monkeypatch.setattr(CONFIG, "ai_max_retries", 1)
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

    init_db()
    ai_module._usage.clear()
    yield
