"""Shared AI exception types (kept separate to avoid import cycles)."""
from __future__ import annotations


class AIError(Exception):
    """Raised when an AI provider cannot produce a usable result."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        http_status: int | None = None,
        retry_after: str | None = None,
    ):
        super().__init__(message)
        self.retryable = retryable
        self.http_status = http_status
        self.retry_after = retry_after


class AIQuotaDeferred(AIError):
    """Raised when AI work must stop/defer (quota/429/circuit/cap)."""

    def __init__(
        self,
        message: str,
        *,
        reason: str = "quota",
        retry_after: str | None = None,
        http_status: int | None = None,
    ):
        super().__init__(
            message, retryable=False, http_status=http_status, retry_after=retry_after
        )
        self.reason = reason
        self.retry_after = retry_after


class StageDeferred(Exception):
    """Raised when a stage cannot complete now but can safely resume later.

    Used for transient network/fetch failures so work is deferred instead of
    being mass-rejected or re-crawled.
    """

    def __init__(
        self,
        message: str,
        *,
        reason: str = "transient",
        retry_after: str | None = None,
    ):
        super().__init__(message)
        self.reason = reason
        self.retry_after = retry_after
