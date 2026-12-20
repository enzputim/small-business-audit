"""Pytest configuration and fixtures for the small-business audit system."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Ensure the repo src is importable
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src import config as config_module  # noqa: E402
from src.config import CONFIG  # noqa: E402
from src.db import init_db, connect  # noqa: E402
from src import repositories  # noqa: E402
from src.discovery import CandidateBusiness, ingest_candidates  # noqa: E402
from src.ai import MockProvider, get_provider  # noqa: E402
from src.email_provider import MockEmailProvider, IncomingMessage, get_email_provider  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch, tmp_path):
    """Give every test a fresh private dir and DB, and force mock providers."""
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
    monkeypatch.setattr(CONFIG, "max_recommendations_per_business", 3)
    init_db()
    yield


@pytest.fixture
def provider():
    """Mock AI provider pre-loaded with valid responses for all QC stages."""
    return MockProvider()


def stage_response(business_id: str, stage: str, data: dict):
    """Helper to register a mock AI response keyed by stage:business_id."""
    return {f"{stage}:{business_id}": data}


def make_business(name="Test Bakery", website="https://testbakery.example/",
                  industry="bakery", location="London", country="GB", city="London",
                  source="test", status="new"):
    bid = ingest_candidates([
        CandidateBusiness(name=name, website=website, industry=industry,
                          location=location, country=country, city=city,
                          source=source, source_url=website)
    ])[0]
    return bid


def set_qualified(bid):
    from src.repositories import upsert_business
    biz = repositories.get_business(bid)
    upsert_business(
        id=bid, name=biz["name"], website=biz["website"],
        industry=biz.get("industry"), location=biz.get("location"),
        country=biz.get("country"), city=biz.get("city"),
        status="qualified", qualification_confidence="medium",
        qualification_reason="test qualified",
        source=biz.get("source", ""), source_url=biz.get("source_url"),
    )
