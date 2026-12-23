"""Phase 1 tests: truthful AI request accounting, caps, circuit breaker."""
from __future__ import annotations

import sqlite3

import pytest

from src import ai as ai_module
from src import repositories as repo
from src.ai import AIProvider, AIResponse, MockProvider
from src.ai_errors import AIError, AIQuotaDeferred
from src.config import CONFIG
from src.db import SCHEMA_VERSION, connect, init_db
from tests.helpers import make_business

SCHEMA = {
    "type": "object",
    "required": ["issues"],
    "properties": {"issues": {"type": "array", "items": {"type": "object"}}},
}


class FlakyProvider(AIProvider):
    def __init__(self, errors: list[AIError | None], text: str = '{"issues": []}'):
        self._errors = list(errors)
        self._text = text
        self.calls = 0

    @property
    def name(self) -> str:
        return "flaky"

    def _generate_raw(self, *, prompt, model, temperature, max_tokens,
                      business_id, stage, schema=None):
        self.calls += 1
        if self._errors:
            err = self._errors.pop(0)
            if err is not None:
                raise err
        return AIResponse(text=self._text, model=model, tokens_in=5, tokens_out=3,
                          cost_usd=0.0, duration_ms=1)


def _attempts(bid: str | None = None):
    with connect() as conn:
        if bid:
            rows = conn.execute(
                "SELECT * FROM ai_request_attempts WHERE business_id=?", (bid,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM ai_request_attempts").fetchall()
        return [dict(r) for r in rows]


def test_migration_v13_to_v14_adds_tables_and_preserves_rows(tmp_path):
    db_path = tmp_path / "legacy.db"
    init_db(db_path)
    # Simulate a v13 database: drop new tables, set schema version back.
    with connect(db_path) as conn:
        conn.execute("DROP TABLE ai_request_attempts")
        conn.execute("DROP TABLE ai_circuit_state")
        conn.execute("UPDATE meta SET value='13' WHERE key='schema_version'")
        conn.commit()
    # Insert a pre-existing business row through the app (works on v13 schema).
    old_cfg = CONFIG.db_path
    CONFIG.db_path = db_path
    try:
        bid = make_business(name="Legacy Bakery", website="https://legacy.example/")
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
        assert {"ai_request_attempts", "ai_circuit_state"} <= tables
        assert int(version) == SCHEMA_VERSION
    finally:
        CONFIG.db_path = old_cfg


def test_every_attempt_logged_including_failure_and_no_business():
    bid = make_business()
    provider = MockProvider({"discovery_scoring:": {"issues": []}})
    # A no-business call is logged with nullable business_id.
    provider.generate_json(prompt="p", schema=SCHEMA, stage="discovery_scoring",
                           business_id="")
    rows = _attempts()
    assert len(rows) == 1
    assert rows[0]["business_id"] is None
    assert rows[0]["status"] == "succeeded"

    # A failed HTTP attempt is logged too.
    failing = FlakyProvider([AIError("boom 500", retryable=False, http_status=500)])
    with pytest.raises(AIError):
        failing.generate_json(prompt="p", schema=SCHEMA, stage="researcher",
                              business_id=bid)
    rows = _attempts(bid)
    assert len(rows) == 1
    assert rows[0]["status"] == "failed"
    assert rows[0]["http_status"] == 500
    assert rows[0]["error_type"] == "AIError"


def test_daily_cap_blocks_before_http_and_failed_calls_count():
    bid = make_business()
    CONFIG.ai_daily_request_limit = 2
    failing = FlakyProvider([
        AIError("bad", retryable=False, http_status=400),
        AIError("bad", retryable=False, http_status=400),
    ])
    for _ in range(2):
        with pytest.raises(AIError):
            failing.generate_json(prompt="p", schema=SCHEMA, stage="researcher",
                                  business_id=bid)
    assert failing.calls == 2
    with pytest.raises(AIQuotaDeferred) as exc:
        failing.generate_json(prompt="p", schema=SCHEMA, stage="researcher",
                              business_id=bid)
    assert exc.value.reason == "daily_cap"
    # No third HTTP call was made; deferred row recorded.
    assert failing.calls == 2
    rows = _attempts(bid)
    assert len(rows) == 3
    assert any(r["status"] == "deferred" and r["error_type"] == "daily_cap" for r in rows)


def test_per_business_cap_blocks_calls():
    bid = make_business()
    CONFIG.ai_max_requests_per_business = 2
    provider = MockProvider({"researcher:" + bid: {"issues": []}})
    provider.generate_json(prompt="p", schema=SCHEMA, stage="researcher", business_id=bid)
    provider.generate_json(prompt="p", schema=SCHEMA, stage="researcher", business_id=bid)
    with pytest.raises(AIQuotaDeferred) as exc:
        provider.generate_json(prompt="p", schema=SCHEMA, stage="researcher",
                               business_id=bid)
    assert exc.value.reason == "business_cap"


def test_429_logs_once_opens_circuit_and_does_not_retry():
    bid = make_business()
    provider = FlakyProvider([
        AIError("HTTP 429 quota", retryable=True, http_status=429, retry_after="60"),
        None, None,
    ])
    with pytest.raises(AIQuotaDeferred) as exc:
        provider.generate_json(prompt="p", schema=SCHEMA, stage="researcher",
                               business_id=bid)
    assert exc.value.http_status == 429
    assert provider.calls == 1  # never retried 429
    rows = _attempts(bid)
    assert len(rows) == 1
    assert rows[0]["status"] == "failed" and rows[0]["http_status"] == 429
    circuit = repo.get_ai_circuit_state()
    assert circuit and circuit[0]["is_open"] == 1
    # Subsequent call is deferred before HTTP while circuit open.
    with pytest.raises(AIQuotaDeferred) as exc2:
        provider.generate_json(prompt="p", schema=SCHEMA, stage="researcher",
                               business_id=bid)
    assert exc2.value.reason == "circuit_open"
    assert provider.calls == 1
    rows = _attempts(bid)
    assert len(rows) == 2 and rows[1]["status"] == "deferred"


def test_transient_5xx_allows_at_most_one_retry():
    bid = make_business()
    CONFIG.ai_max_retries = 5  # capped to one transient retry
    provider = FlakyProvider([
        AIError("502", retryable=True, http_status=502),
        None,
    ])
    result = provider.generate_json(prompt="p", schema=SCHEMA, stage="researcher",
                                    business_id=bid)
    assert result == {"issues": []}
    assert provider.calls == 2
    rows = _attempts(bid)
    assert len(rows) == 2
    assert [r["status"] for r in rows] == ["failed", "succeeded"]

    # More than one transient failure stops after two attempts.
    provider2 = FlakyProvider([
        AIError("502", retryable=True, http_status=502),
        AIError("503", retryable=True, http_status=503),
        None,
    ])
    with pytest.raises(AIError):
        provider2.generate_json(prompt="p", schema=SCHEMA, stage="researcher",
                                business_id=bid)
    assert provider2.calls == 2


def test_malformed_output_repair_is_counted_and_capped():
    bid = make_business()
    bad = MockProvider({"researcher:" + bid: {"wrong": True}})
    with pytest.raises(AIError):
        bad.generate_json(prompt="p", schema=SCHEMA, stage="researcher", business_id=bid)
    # The HTTP/mock attempt was still accounted for.
    assert len(_attempts(bid)) == 1

    # QualityControl output repair issues at most one extra counted request.
    from src.quality_control import QualityControl

    qc = QualityControl(bid, provider=bad)
    with pytest.raises(AIError):
        qc._generate_json(prompt="p", schema=SCHEMA, stage="researcher")
    # 1 prior call + 1 initial QC call + 1 repair = 3 counted attempts.
    assert len(_attempts(bid)) == 3


def test_requests_cli_runs(capsys):
    from src.app import cmd_requests

    cmd_requests()
    out = capsys.readouterr().out
    assert "AI Request Usage" in out
    assert "Circuit state" in out
