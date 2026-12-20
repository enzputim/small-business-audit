"""Network safety helpers used for every outbound HTTP request.

All website fetching goes through this module so that:
- URL schemes are restricted to http/https
- localhost / private / link-local destinations are blocked by default (SSRF)
- redirects are validated hop-by-hop
- responses are capped in size so a huge page cannot exhaust memory

Set ``AUDIT_ALLOW_PRIVATE_NETWORK=true`` only for intentional local testing.
"""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlparse

import requests

from .config import CONFIG

MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5


class UnsafeURLError(ValueError):
    """Raised when a URL is not safe to fetch."""


@dataclass
class FetchResult:
    ok: bool
    status_code: Optional[int]
    url: str
    final_url: str
    text: str = ""
    error: Optional[str] = None
    content_type: Optional[str] = None


def _is_placeholder_host(host: str) -> bool:
    host = (host or "").lower().strip(".")
    return (
        host in {"example.com", "example.org", "example.net"}
        or host.endswith(".example.com")
        or host.endswith(".example.org")
        or host.endswith(".example.net")
        or host.endswith(".example")
        or host.endswith(".invalid")
    )


def is_placeholder_url(url: str) -> bool:
    """True for reserved example/invalid domains (never a real discovery source)."""
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return True
    return _is_placeholder_host(host)


def validate_url(url: str, *, allow_private: Optional[bool] = None) -> str:
    """Validate that a URL is http(s) and resolves only to public addresses.

    Returns the normalised URL. Raises UnsafeURLError otherwise.
    """
    if not url or not isinstance(url, str):
        raise UnsafeURLError("Empty URL")
    raw = url.strip()
    try:
        parsed = urlparse(raw)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise UnsafeURLError(f"Unsupported URL scheme: {parsed.scheme or 'none'}")
        if parsed.username or parsed.password:
            raise UnsafeURLError("URLs with embedded credentials are not allowed")
        host = parsed.hostname
        # Accessing ``port`` validates malformed/non-numeric/out-of-range ports.
        port = parsed.port
    except UnsafeURLError:
        raise
    except (ValueError, UnicodeError) as exc:
        raise UnsafeURLError(f"Invalid URL {url!r}: {exc}") from exc
    if not host:
        raise UnsafeURLError("URL has no hostname")
    if allow_private is None:
        allow_private = CONFIG.allow_private_network
    if allow_private:
        return raw

    # Literal IP address?
    try:
        ip = ipaddress.ip_address(host)
        _check_ip(ip, host)
        return raw
    except ValueError:
        pass

    if host.lower() in ("localhost", "localhost.localdomain") or host.lower().endswith(".localhost"):
        raise UnsafeURLError(f"Blocked local hostname: {host}")

    try:
        infos = socket.getaddrinfo(host, port or (443 if scheme == "https" else 80))
    except (socket.gaierror, OSError, UnicodeError, ValueError) as exc:
        raise UnsafeURLError(f"Could not resolve host {host}: {exc}") from exc
    if not infos:
        raise UnsafeURLError(f"Could not resolve host {host}")
    for family, _type, _proto, _canon, sockaddr in infos:
        addr = sockaddr[0]
        try:
            ip = ipaddress.ip_address(addr.split("%")[0])
        except ValueError:
            raise UnsafeURLError(f"Refusing to fetch {url}: unresolved address {addr}")
        _check_ip(ip, host)
    return raw


def _check_ip(ip: ipaddress._BaseAddress, host: str) -> None:
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise UnsafeURLError(f"Blocked private/non-public address for {host}: {ip}")


def safe_get(
    url: str,
    *,
    timeout: Optional[int] = None,
    headers: Optional[dict] = None,
    max_bytes: int = MAX_RESPONSE_BYTES,
    allow_private: Optional[bool] = None,
) -> FetchResult:
    """Fetch a URL safely with manual redirect validation.

    Returns a FetchResult rather than raising for network/HTTP errors, so callers
    can record an honest access limitation. Unsafe URLs return ok=False with
    error prefixed ``unsafe:``.
    """
    timeout = timeout or CONFIG.request_timeout_seconds
    headers = headers or {"User-Agent": CONFIG.user_agent}
    current = (url or "").strip()
    if current and "://" not in current:
        current = "https://" + current
    for _hop in range(MAX_REDIRECTS + 1):
        try:
            validate_url(current, allow_private=allow_private)
        except UnsafeURLError as exc:
            return FetchResult(
                ok=False, status_code=None, url=url, final_url=current,
                error=f"unsafe: {exc}",
            )
        try:
            response = requests.get(
                current,
                timeout=timeout,
                headers=headers,
                allow_redirects=False,
                stream=True,
            )
        except Exception as exc:
            return FetchResult(
                ok=False, status_code=None, url=url, final_url=current,
                error=f"fetch failed: {exc}",
            )
        try:
            status = int(getattr(response, "status_code", 0) or 0)
            location = None
            try:
                location = response.headers.get("Location") if response.headers else None
            except Exception:
                location = None
            if status in (301, 302, 303, 307, 308) and location:
                next_url = urljoin(current, location)
                try:
                    response.close()
                except Exception:
                    pass
                current = next_url
                continue
            if status >= 400:
                return FetchResult(
                    ok=False, status_code=status, url=url, final_url=current,
                    error=f"HTTP {status}",
                    content_type=(response.headers.get("Content-Type") if response.headers else None),
                )
            chunks = []
            total = 0
            for chunk in response.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    return FetchResult(
                        ok=False, status_code=status, url=url, final_url=current,
                        error=f"response too large (>{max_bytes} bytes)",
                    )
                chunks.append(chunk)
            encoding = getattr(response, "encoding", None) or "utf-8"
            raw = b"".join(chunks)
            text = raw.decode(encoding, errors="replace")
            return FetchResult(
                ok=True,
                status_code=status,
                url=url,
                final_url=current,
                text=text,
                content_type=(response.headers.get("Content-Type") if response.headers else None),
            )
        except Exception as exc:
            return FetchResult(
                ok=False, status_code=None, url=url, final_url=current,
                error=f"read failed: {exc}",
            )
        finally:
            try:
                response.close()
            except Exception:
                pass
    return FetchResult(
        ok=False, status_code=None, url=url, final_url=current,
        error=f"too many redirects (>{MAX_REDIRECTS})",
    )
