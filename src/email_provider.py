"""Email provider integration.

Supports IMAP inbox synchronisation (read-only) and SMTP sending. Credentials
come from environment variables (never hard-coded, never logged). If no
credentials are configured, the provider operates in a safe offline mode and
never pretends to monitor an inbox or send mail.

SMTP acceptance is reported as ``accepted`` — never as ``delivered``.
"""
from __future__ import annotations

import html as html_module
import imaplib
import os
import re
import smtplib
import ssl
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email import message_from_bytes
from email.header import decode_header
from email.message import EmailMessage
from email.parser import Parser
from email.utils import formataddr, formatdate, getaddresses, make_msgid, parsedate_to_datetime
from pathlib import Path
from typing import Optional

from .config import CONFIG


@dataclass
class IncomingMessage:
    provider_message_id: str
    provider_thread_id: Optional[str]
    sender: str
    recipient: str
    subject: Optional[str]
    body: str
    received_at: str
    raw_headers: str
    # Optional threading metadata (parsed from RFC 5322 headers)
    message_id: Optional[str] = None
    in_reply_to: Optional[str] = None
    references: Optional[str] = None


class EmailProvider(ABC):
    @abstractmethod
    def sync_inbox(self, since: Optional[str] = None) -> list[IncomingMessage]:
        ...

    @abstractmethod
    def send(
        self,
        *,
        recipient: str,
        subject: str,
        body: str,
        sender: Optional[str] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
        attachments: Optional[list[str]] = None,
    ) -> dict:
        """Send a message.

        Returns {'status': 'accepted'|'failed'|'not_configured'|'send_disabled',
        'provider_message_id': <Message-ID or None>, 'error': <optional>}.
        Provider/SMTP acceptance is never claimed as delivery.
        """
        ...

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def configured(self) -> bool: ...

    @property
    def send_enabled(self) -> bool:
        return bool(getattr(self, "configured", False) and CONFIG.email_send_enabled)

    def status(self) -> dict:
        return {
            "name": self.name,
            "configured": bool(self.configured),
            "send_enabled": bool(self.send_enabled),
        }


def _decode_header(value: Optional[str]) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    out = []
    for text, charset in parts:
        if isinstance(text, bytes):
            out.append(text.decode(charset or "utf-8", errors="replace"))
        else:
            out.append(text)
    return " ".join(out)


def _get_body(msg) -> str:
    if msg.is_multipart():
        plain: Optional[str] = None
        html_body: Optional[str] = None
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition", ""))
            if "attachment" in disp:
                continue
            if ctype == "text/plain" and plain is None:
                try:
                    payload = part.get_payload(decode=True) or b""
                    plain = payload.decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                except Exception:
                    continue
            elif ctype == "text/html" and html_body is None:
                try:
                    payload = part.get_payload(decode=True) or b""
                    html_body = payload.decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                except Exception:
                    continue
        if plain is not None:
            return plain
        if html_body is not None:
            return _html_to_text(html_body)
        return ""
    try:
        payload = msg.get_payload(decode=True)
        if payload is not None:
            return payload.decode(
                msg.get_content_charset() or "utf-8", errors="replace"
            )
    except Exception:
        pass
    return msg.get_payload() or ""


def _html_to_text(html: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?is)<br\s*/?>", "\n", text)
    text = re.sub(r"(?is)</(p|div|h[1-6]|li|tr)>", "\n", text)
    text = re.sub(r"(?is)<[^>]+>", " ", text)
    text = html_module.unescape(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _parse_sender(value: str) -> str:
    """Extract lowercase bare address from a header value."""
    addresses = getaddresses([value or ""])
    for _name, addr in addresses:
        if addr:
            return addr.strip().lower()
    return (value or "").strip().lower()


def _parse_date(value: Optional[str]) -> str:
    if not value:
        return datetime.now(timezone.utc).isoformat()
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        return str(value)


def _normalise_msgid(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    raw = " ".join(str(value).split())
    ids = re.findall(r"<[^<>]+>", raw)
    if ids:
        return " ".join(ids)
    raw = raw.strip()
    if not raw:
        return None
    return raw if raw.startswith("<") and raw.endswith(">") else f"<{raw}>"


class ImapSmtpProvider(EmailProvider):
    """IMAP (read-only) sync + SMTP send. Credentials from environment."""

    def __init__(self) -> None:
        self._name = "imap_smtp"
        self._address = CONFIG.email_address or os.getenv("AUDIT_EMAIL_ADDRESS", "")
        self._password = os.getenv("AUDIT_EMAIL_PASSWORD", "")
        self._imap_host = CONFIG.email_imap_host
        self._smtp_host = CONFIG.email_smtp_host

    @property
    def name(self) -> str:
        return self._name

    @property
    def imap_configured(self) -> bool:
        return bool(self._address and self._password and self._imap_host)

    @property
    def smtp_configured(self) -> bool:
        return bool(self._address and self._password and self._smtp_host)

    @property
    def configured(self) -> bool:
        return self.imap_configured or self.smtp_configured

    @property
    def send_enabled(self) -> bool:
        return bool(self.smtp_configured and CONFIG.email_send_enabled)

    def status(self) -> dict:
        return {
            "name": self.name,
            "configured": self.configured,
            "imap_configured": self.imap_configured,
            "smtp_configured": self.smtp_configured,
            "send_enabled": self.send_enabled,
        }

    def _imap(self):
        if not self.imap_configured:
            raise RuntimeError("IMAP credentials not configured")
        ctx = ssl.create_default_context()
        conn = imaplib.IMAP4_SSL(
            self._imap_host, CONFIG.email_imap_port, ssl_context=ctx, timeout=30
        )
        conn.login(self._address, self._password)
        return conn

    def sync_inbox(self, since: Optional[str] = None) -> list[IncomingMessage]:
        if not self.imap_configured:
            return []
        messages: list[IncomingMessage] = []
        try:
            conn = self._imap()
            try:
                # Always read-only: synchronising must never mark messages read.
                conn.select("INBOX", readonly=True)
                criteria = "ALL"
                if since:
                    safe_since = re.sub(r"[^A-Za-z0-9\-]", "", since)
                    if safe_since:
                        criteria = f"(SINCE {safe_since})"
                typ, data = conn.search(None, criteria)
                if typ != "OK":
                    return messages
                # IMAP message sequence numbers are ascending; take the newest
                # 200 (the tail) rather than the oldest 200.
                for num in (data[0] or b"").split()[-200:]:
                    typ, msg_data = conn.fetch(num, "(RFC822)")
                    if typ != "OK" or not msg_data or not msg_data[0]:
                        continue
                    raw = msg_data[0][1]
                    if not isinstance(raw, (bytes, bytearray)):
                        continue
                    msg = message_from_bytes(raw)
                    raw_msg_id = _decode_header(msg.get("Message-ID")).strip()
                    msg_id = _normalise_msgid(raw_msg_id) or f"imap-{num.decode(errors='ignore')}"
                    references = _decode_header(msg.get("References")).strip() or None
                    in_reply_to = _decode_header(msg.get("In-Reply-To")).strip() or None
                    thread_id = references or in_reply_to
                    sender = _parse_sender(_decode_header(msg.get("From")))
                    recipient = _parse_sender(_decode_header(msg.get("To")))
                    subject = _decode_header(msg.get("Subject")) or None
                    body = _get_body(msg)
                    received_at = _parse_date(_decode_header(msg.get("Date")))
                    headers = "\n".join(f"{k}: {_decode_header(v)}" for k, v in msg.items())
                    messages.append(IncomingMessage(
                        provider_message_id=msg_id,
                        provider_thread_id=thread_id,
                        sender=sender,
                        recipient=recipient,
                        subject=subject,
                        body=body,
                        received_at=received_at,
                        raw_headers=headers,
                        message_id=_normalise_msgid(raw_msg_id),
                        in_reply_to=_normalise_msgid(in_reply_to),
                        references=references,
                    ))
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass
        except Exception as exc:
            # Never pretend inbox sync succeeded; return empty and let caller log.
            from .repositories import record_event
            record_event("email.sync_failed", f"IMAP sync failed: {type(exc).__name__}: {exc}")
        return messages

    def send(
        self,
        *,
        recipient: str,
        subject: str,
        body: str,
        sender: Optional[str] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
        attachments: Optional[list[str]] = None,
    ) -> dict:
        if not self.smtp_configured:
            return {"status": "not_configured", "provider_message_id": None}
        if not CONFIG.email_send_enabled:
            return {"status": "send_disabled", "provider_message_id": None}
        sender_addr = _parse_sender(sender or self._address)
        if "@" not in sender_addr:
            return {"status": "failed", "provider_message_id": None, "error": "Invalid sender address"}
        if not recipient or "@" not in recipient:
            return {"status": "failed", "provider_message_id": None, "error": "Invalid recipient address"}
        try:
            msg = EmailMessage()
            display_name = CONFIG.email_name.strip()
            msg["From"] = formataddr((display_name, sender_addr)) if display_name else sender_addr
            msg["To"] = recipient
            msg["Subject"] = subject
            msg["Date"] = formatdate(localtime=False)
            domain = sender_addr.split("@", 1)[1] if "@" in sender_addr else None
            message_id = make_msgid(domain=domain)
            msg["Message-ID"] = message_id
            if in_reply_to:
                msg["In-Reply-To"] = _normalise_msgid(in_reply_to) or in_reply_to
            if references:
                msg["References"] = references
            elif in_reply_to:
                msg["References"] = _normalise_msgid(in_reply_to) or in_reply_to
            msg.set_content(body or "")
            for path_str in attachments or []:
                p = Path(path_str)
                if not p.exists() or not p.is_file():
                    return {
                        "status": "failed",
                        "provider_message_id": None,
                        "error": f"Attachment missing: {p.name}",
                    }
                data = p.read_bytes()
                msg.add_attachment(
                    data,
                    maintype="application",
                    subtype="pdf" if p.suffix.lower() == ".pdf" else "octet-stream",
                    filename=p.name,
                )
            smtp_cls = smtplib.SMTP_SSL if CONFIG.email_smtp_port == 465 else smtplib.SMTP
            with smtp_cls(self._smtp_host, CONFIG.email_smtp_port, timeout=30) as smtp:
                if CONFIG.email_smtp_port != 465:
                    smtp.starttls(context=ssl.create_default_context())
                if self._password:
                    smtp.login(self._address, self._password)
                refused = smtp.send_message(msg)
            if refused:
                return {
                    "status": "failed",
                    "provider_message_id": message_id,
                    "error": f"SMTP refused recipient(s): {', '.join(refused.keys())}",
                }
            # Accepted by SMTP relay — delivery is NOT confirmed.
            return {"status": "accepted", "provider_message_id": message_id}
        except Exception as exc:
            return {"status": "failed", "provider_message_id": None, "error": str(exc)}


class MockEmailProvider(EmailProvider):
    """In-memory provider for tests. Never sends real email."""

    def __init__(self) -> None:
        self._name = "mock"
        self._sent: list[dict] = []
        self._inbox: list[IncomingMessage] = []
        self._configured = True
        self._send_enabled = True
        self._send_status_override: Optional[str] = None
        self._send_error: Optional[str] = None

    @property
    def name(self) -> str:
        return self._name

    @property
    def configured(self) -> bool:
        return self._configured

    @property
    def send_enabled(self) -> bool:
        return bool(self._configured and self._send_enabled)

    @send_enabled.setter
    def send_enabled(self, value: bool) -> None:
        self._send_enabled = bool(value)

    def set_send_failure(self, status: str = "failed", error: str = "simulated failure") -> None:
        self._send_status_override = status
        self._send_error = error

    def clear_send_failure(self) -> None:
        self._send_status_override = None
        self._send_error = None

    def sync_inbox(self, since: Optional[str] = None) -> list[IncomingMessage]:
        return list(self._inbox)

    def send(
        self,
        *,
        recipient: str,
        subject: str,
        body: str,
        sender: Optional[str] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
        attachments: Optional[list[str]] = None,
    ) -> dict:
        if not self._configured:
            return {"status": "not_configured", "provider_message_id": None}
        if not self._send_enabled:
            return {"status": "send_disabled", "provider_message_id": None}
        if self._send_status_override and self._send_status_override != "accepted":
            return {
                "status": self._send_status_override,
                "provider_message_id": None,
                "error": self._send_error,
            }
        mid = f"<mock-{len(self._sent) + 1}@example.invalid>"
        # Validate attachments exist without reading or sending anything real.
        stored_attachments: list[str] = []
        for path_str in attachments or []:
            p = Path(path_str)
            if not p.exists() or not p.is_file():
                return {
                    "status": "failed",
                    "provider_message_id": None,
                    "error": f"Attachment missing: {p.name}",
                }
            stored_attachments.append(str(p))
        self._sent.append({
            "message_id": mid,
            "provider_message_id": mid,
            "recipient": recipient,
            "subject": subject,
            "sender": sender or "me@example.invalid",
            "body": body,
            "in_reply_to": in_reply_to,
            "references": references,
            "attachments": stored_attachments,
            "sent_at": datetime.now(timezone.utc).isoformat(),
        })
        return {"status": "accepted", "provider_message_id": mid}

    @property
    def sent_messages(self) -> list[dict]:
        return list(self._sent)

    def inject_inbound(self, message: IncomingMessage) -> None:
        self._inbox.append(message)


class _UnconfiguredProvider(EmailProvider):
    """Safe fallback: no email configured. Never sends, never syncs."""

    def __init__(self) -> None:
        self._name = "unconfigured"

    @property
    def name(self) -> str:
        return self._name

    @property
    def configured(self) -> bool:
        return False

    @property
    def send_enabled(self) -> bool:
        return False

    def sync_inbox(self, since: Optional[str] = None) -> list[IncomingMessage]:
        return []

    def send(
        self,
        *,
        recipient: str,
        subject: str,
        body: str,
        sender: Optional[str] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
        attachments: Optional[list[str]] = None,
    ) -> dict:
        return {"status": "not_configured", "provider_message_id": None}


def get_email_provider() -> EmailProvider:
    provider = (CONFIG.email_provider or "none").lower()
    if provider == "mock":
        return MockEmailProvider()
    if provider == "none":
        return _UnconfiguredProvider()
    if provider == "imap_smtp":
        return ImapSmtpProvider()
    return _UnconfiguredProvider()
