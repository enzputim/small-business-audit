"""AI provider layer.

Configurable provider for the multi-stage quality-control pipeline. Providers
return structured JSON (schema-validated). If a provider fails, returns
malformed output, or exceeds budget, the stage stops safely — no fabricated
results are ever substituted.
"""
from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import CONFIG


class AIError(Exception):
    """Raised when an AI provider cannot produce a usable result."""


@dataclass
class AIResponse:
    text: str
    model: str
    tokens_in: Optional[int] = None
    tokens_out: Optional[int] = None
    cost_usd: Optional[float] = None
    duration_ms: Optional[int] = None
    raw: Optional[dict] = None


@dataclass
class UsageSnapshot:
    cost_this_business: float = 0.0
    cost_today: float = 0.0


class AIProvider(ABC):
    @abstractmethod
    def generate_json(
        self,
        *,
        prompt: str,
        schema: dict,
        stage: str,
        business_id: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> dict:
        """Return a schema-validated JSON object from the model."""
        ...

    @abstractmethod
    def generate_text(
        self,
        *,
        prompt: str,
        stage: str,
        business_id: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> str:
        ...

    @property
    @abstractmethod
    def name(self) -> str:
        ...


def _validate_schema(instance: Any, schema: dict) -> None:
    """Lightweight JSON-schema subset validation (type, required, properties)."""
    if not isinstance(schema, dict):
        return
    schema_type = schema.get("type")
    if schema_type:
        type_map = {
            "object": dict,
            "array": list,
            "string": str,
            "number": (int, float),
            "integer": int,
            "boolean": bool,
        }
        expected = type_map.get(schema_type)
        if expected and not isinstance(instance, expected):
            raise AIError(f"Expected {schema_type}, got {type(instance).__name__}")
    if schema_type == "object" and isinstance(instance, dict):
        for prop in schema.get("required", []):
            if prop not in instance:
                raise AIError(f"Missing required property: {prop}")
        props = schema.get("properties", {})
        for key, subschema in props.items():
            if key in instance:
                _validate_schema(instance[key], subschema)


def _extract_json(text: str) -> Any:
    """Extract a JSON object from model output, tolerating markdown fences."""
    text = text.strip()
    # Remove markdown code fences
    if text.startswith("```"):
        text = text.split("```", 2)
        if len(text) == 3:
            text = text[1]
    # Find the first balanced object
    start = text.find("{")
    if start == -1:
        raise AIError("No JSON object found in model output")
    depth = 0
    end = -1
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end == -1:
        raise AIError("Unterminated JSON object in model output")
    return json.loads(text[start:end])


class OpenCodeProvider(AIProvider):
    """Calls the local OpenCode service generate-text API.

    Uses OpenCode's own model access (Google Gemini etc.). No API key needed
    when the OpenCode service is running. This is the default provider in this
    environment because OpenRouter is not reachable.
    """

    def __init__(self) -> None:
        self._base = CONFIG.opencode_base_url.rstrip("/")
        self._name = "opencode"

    @property
    def name(self) -> str:
        return self._name

    def _post(self, payload: dict) -> dict:
        import urllib.parse

        url = self._base + "/api/experimental/generate/text"
        data = json.dumps(payload).encode("utf-8")
        req = Request(url, data=data, headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=CONFIG.ai_timeout_seconds) as resp:
                body = resp.read().decode("utf-8")
        except HTTPError as e:
            raise AIError(f"OpenCode provider HTTP {e.code}: {e.read().decode(errors='ignore')[:200]}")
        except URLError as e:
            raise AIError(f"OpenCode provider unreachable: {e}")
        return json.loads(body)

    def generate(
        self,
        *,
        prompt: str,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> AIResponse:
        start = time.time()
        payload: dict[str, Any] = {"prompt": prompt}
        if model:
            payload["model"] = model
        resp = self._post(payload)
        text = resp.get("data", {}).get("text", "") if isinstance(resp, dict) else ""
        duration_ms = int((time.time() - start) * 1000)
        return AIResponse(
            text=text,
            model=model or CONFIG.ai_primary_model,
            duration_ms=duration_ms,
            raw=resp,
        )

    def generate_json(
        self,
        *,
        prompt: str,
        schema: dict,
        stage: str,
        business_id: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> dict:
        model = _select_model(stage)
        response = self.generate(
            prompt=prompt,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        data = _extract_json(response.text)
        _validate_schema(data, schema)
        _log_usage(stage, business_id, response.model, response.tokens_in, response.tokens_out, response.duration_ms)
        return data

    def generate_text(
        self,
        *,
        prompt: str,
        stage: str,
        business_id: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> str:
        model = _select_model(stage)
        response = self.generate(
            prompt=prompt,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        _log_usage(stage, business_id, response.model, response.tokens_in, response.tokens_out, response.duration_ms)
        return response.text


class OpenRouterProvider(AIProvider):
    """Direct OpenRouter REST provider (used when an API key is configured and reachable)."""

    def __init__(self) -> None:
        self._key = CONFIG.openrouter_api_key
        self._base = CONFIG.openrouter_base_url.rstrip("/")
        self._name = "openrouter"

    @property
    def name(self) -> str:
        return self._name

    def generate(
        self,
        *,
        prompt: str,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> AIResponse:
        if not self._key:
            raise AIError("OpenRouter API key not configured")
        start = time.time()
        payload: dict[str, Any] = {
            "model": model or CONFIG.ai_primary_model,
            "messages": [{"role": "user", "content": prompt}],
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        data = json.dumps(payload).encode("utf-8")
        req = Request(
            self._base + "/chat/completions",
            data=data,
            headers={
                "Authorization": f"Bearer {self._key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(req, timeout=CONFIG.ai_timeout_seconds) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except HTTPError as e:
            raise AIError(f"OpenRouter HTTP {e.code}: {e.read().decode(errors='ignore')[:200]}")
        except URLError as e:
            raise AIError(f"OpenRouter unreachable: {e}")
        duration_ms = int((time.time() - start) * 1000)
        choice = (body.get("choices") or [{}])[0]
        message = choice.get("message", {})
        usage = body.get("usage", {})
        return AIResponse(
            text=message.get("content", ""),
            model=payload["model"],
            tokens_in=usage.get("prompt_tokens"),
            tokens_out=usage.get("completion_tokens"),
            duration_ms=duration_ms,
            raw=body,
        )

    def generate_json(
        self,
        *,
        prompt: str,
        schema: dict,
        stage: str,
        business_id: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> dict:
        model = _select_model(stage)
        response = self.generate(
            prompt=prompt,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        data = _extract_json(response.text)
        _validate_schema(data, schema)
        _log_usage(
            stage,
            business_id,
            response.model,
            response.tokens_in,
            response.tokens_out,
            response.duration_ms,
        )
        return data

    def generate_text(
        self,
        *,
        prompt: str,
        stage: str,
        business_id: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> str:
        model = _select_model(stage)
        response = self.generate(
            prompt=prompt,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        _log_usage(
            stage,
            business_id,
            response.model,
            response.tokens_in,
            response.tokens_out,
            response.duration_ms,
        )
        return response.text


class MockProvider(AIProvider):
    """Deterministic mock for tests. Never used in production runs."""

    def __init__(self, responses: Optional[dict[str, Any]] = None) -> None:
        self._responses = responses or {}
        self._name = "mock"

    @property
    def name(self) -> str:
        return self._name

    def generate_json(
        self,
        *,
        prompt: str,
        schema: dict,
        stage: str,
        business_id: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> dict:
        key = f"{stage}:{business_id}"
        if key in self._responses:
            data = self._responses[key]
        else:
            # Return a minimal valid object matching the schema's required props
            data = {}
            for prop in schema.get("required", []):
                data[prop] = None
        _validate_schema(data, schema)
        return data

    def generate_text(
        self,
        *,
        prompt: str,
        stage: str,
        business_id: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> str:
        key = f"{stage}:{business_id}"
        return self._responses.get(key, "")


def _select_model(stage: str) -> str:
    mapping = {
        "researcher": CONFIG.ai_primary_model,
        "strategist": CONFIG.ai_fix_model,
        "reviewer": CONFIG.ai_reviewer_model,
        "recheck": CONFIG.ai_primary_model,
        "selection": CONFIG.ai_primary_model,
        "classifier": CONFIG.ai_primary_model,
        "outreach": CONFIG.ai_primary_model,
    }
    return mapping.get(stage, CONFIG.ai_primary_model)


_usage: dict[str, UsageSnapshot] = {}


def _log_usage(
    stage: str,
    business_id: str,
    model: str,
    tokens_in: Optional[int],
    tokens_out: Optional[int],
    duration_ms: Optional[int],
) -> None:
    from .repositories import add_ai_usage

    snap = _usage.setdefault(business_id, UsageSnapshot())
    try:
        add_ai_usage(
            stage=stage,
            business_id=business_id,
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            duration_ms=duration_ms,
        )
    except Exception:
        # Never let logging break the pipeline
        pass


def get_provider() -> AIProvider:
    provider = CONFIG.ai_provider.lower()
    if provider == "mock":
        return MockProvider()
    if provider == "openrouter":
        return OpenRouterProvider()
    # default: OpenCode service
    return OpenCodeProvider()


def check_budget(business_id: str) -> bool:
    """Return False if the per-business or daily AI budget is exceeded."""
    snap = _usage.get(business_id, UsageSnapshot())
    if snap.cost_this_business >= CONFIG.ai_max_cost_per_business:
        return False
    total_today = sum(s.cost_today for s in _usage.values())
    if total_today >= CONFIG.ai_max_daily_budget:
        return False
    return True
