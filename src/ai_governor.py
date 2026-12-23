"""Centralised AI request governor.

Every provider HTTP attempt (including failures, retries, deferred attempts,
and calls without a business ID) is reserved atomically in SQLite before the
network call and recorded again on completion. Hard daily and per-business
caps and a persisted circuit breaker are enforced before any request leaves
the process.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Optional
from uuid import uuid4

from .ai_errors import AIError, AIQuotaDeferred
from .config import CONFIG
from .repositories import (
    finish_ai_request_attempt,
    open_ai_circuit,
    reserve_ai_request_attempt,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat()


def today_start_iso() -> str:
    now = _now()
    return now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()


def next_reset_iso() -> str:
    now = _now()
    tomorrow = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return tomorrow.isoformat()


def compute_open_until(retry_after: Optional[str], http_status: Optional[int]) -> str:
    """Resolve circuit open-until from Retry-After or next reset."""
    if retry_after:
        raw = str(retry_after).strip()
        try:
            seconds = int(float(raw))
            if seconds > 0:
                return (_now() + timedelta(seconds=seconds)).isoformat()
        except (TypeError, ValueError):
            pass
        try:
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt > _now():
                return dt.astimezone(timezone.utc).isoformat()
        except Exception:
            pass
    return next_reset_iso()


def _compute_cost(tokens_in: Optional[int], tokens_out: Optional[int]) -> float:
    tin = tokens_in or 0
    tout = tokens_out or 0
    return round(
        (tin / 1000.0) * CONFIG.ai_cost_per_1k_input
        + (tout / 1000.0) * CONFIG.ai_cost_per_1k_output,
        8,
    )


def _is_output_format_error(exc: Exception) -> bool:
    markers = (
        "empty model output", "no json object", "unterminated json",
        "malformed json", "schema validation failed", "expected json",
        "json must be an object", "model output json",
    )
    msg = str(exc).lower()
    return any(m in msg for m in markers)


def execute_governed(
    *,
    provider_name: str,
    model: str,
    stage: str,
    business_id: str,
    call_fn: Callable[[int], Any],
    job_id: Optional[str] = None,
) -> Any:
    """Reserve capacity, execute one logical call with bounded retries, record."""
    logical_call_id = uuid4().hex
    max_retries = min(max(0, int(CONFIG.ai_max_retries)), 1)
    attempt_no = 0
    while True:
        attempt_no += 1
        reservation = reserve_ai_request_attempt(
            stage=stage,
            business_id=business_id or None,
            provider=provider_name,
            model=model,
            job_id=job_id,
            logical_call_id=logical_call_id,
            attempt_no=attempt_no,
            daily_limit=int(CONFIG.ai_daily_request_limit),
            per_business_limit=int(CONFIG.ai_max_requests_per_business),
            today_start_iso=today_start_iso(),
            now_iso=_now_iso(),
            circuit_reset_iso=next_reset_iso(),
        )
        if not reservation.get("reserved"):
            reason = reservation.get("reason") or "deferred"
            open_until = reservation.get("open_until")
            raise AIQuotaDeferred(
                f"AI request deferred ({reason}); open until {open_until or 'next reset'}",
                reason=reason,
                retry_after=open_until,
                http_status=reservation.get("http_status"),
            )
        attempt_id = reservation["attempt_id"]
        start = time.time()
        try:
            response = call_fn(attempt_no)
            duration_ms = int((time.time() - start) * 1000)
            tokens_in = getattr(response, "tokens_in", None)
            tokens_out = getattr(response, "tokens_out", None)
            cost_usd = getattr(response, "cost_usd", None)
            if cost_usd is None:
                cost_usd = _compute_cost(tokens_in, tokens_out)
            finish_ai_request_attempt(
                attempt_id,
                status="succeeded",
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_usd=cost_usd,
                duration_ms=duration_ms,
            )
            if response is not None:
                try:
                    response.duration_ms = duration_ms
                    if response.cost_usd is None:
                        response.cost_usd = cost_usd
                except Exception:
                    pass
            return response
        except AIError as exc:
            duration_ms = int((time.time() - start) * 1000)
            http_status = getattr(exc, "http_status", None)
            retry_after = getattr(exc, "retry_after", None)
            is_quota = http_status == 429 or getattr(exc, "reason", "") == "quota"
            if is_quota:
                open_until = compute_open_until(retry_after, http_status)
                finish_ai_request_attempt(
                    attempt_id,
                    status="failed",
                    http_status=http_status or 429,
                    retry_after=retry_after or open_until,
                    duration_ms=duration_ms,
                    error_type="quota",
                    error_message=str(exc),
                )
                open_ai_circuit(
                    provider=provider_name,
                    model=model,
                    open_until=open_until,
                    reason=f"HTTP {http_status or 429}: {str(exc)[:160]}",
                    http_status=http_status or 429,
                )
                raise AIQuotaDeferred(
                    f"AI quota/rate limit reached ({provider_name}); deferred until {open_until}",
                    reason="quota",
                    retry_after=open_until,
                    http_status=http_status or 429,
                ) from exc
            finish_ai_request_attempt(
                attempt_id,
                status="failed",
                http_status=http_status,
                retry_after=retry_after,
                duration_ms=duration_ms,
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            retryable = (
                bool(exc.retryable)
                and not _is_output_format_error(exc)
                and (http_status is None or http_status in (500, 502, 503, 504))
            )
            if retryable and attempt_no <= max_retries:
                delay = max(0.0, CONFIG.ai_retry_backoff_seconds) * (2 ** (attempt_no - 1))
                if delay > 0:
                    time.sleep(min(delay, 10.0))
                continue
            raise
        except Exception as exc:  # defensive: record and wrap unexpected failures
            duration_ms = int((time.time() - start) * 1000)
            finish_ai_request_attempt(
                attempt_id,
                status="failed",
                duration_ms=duration_ms,
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            raise AIError(f"{provider_name} provider error: {exc}") from exc


def quota_is_open(provider_name: str = "", model: str = "") -> bool:
    from .repositories import get_ai_circuit_state

    for row in get_ai_circuit_state():
        if not row.get("is_open"):
            continue
        if provider_name and row.get("provider") not in (provider_name,):
            continue
        if model and row.get("model") not in (model, ""):
            continue
        return True
    return False
