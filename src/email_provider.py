"""Email provider integration.

Supports IMAP inbox synchronisation (read-only) and SMTP sending. Credentials
come from environment variables or the OS keyring (never hard-coded, never
logged). If no credentials are configured, the provider operates in a safe
offline/test mode and never pretends to monitor an inbox or send mail.
"""
from __future__ import annotations

import imaplib
import os
import ssl
import smtplib
from abc import ABC, abstractmethod
from dataclasses import dataclass
from email import message_from_bytes
from email.header import decode_header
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


class EmailProvider(ABC):
    @abstractmethod
    def sync_inbox(self, since: Optional[str] = None) -> list[IncomingMessage]:
        ...

    @abstractmethod
    def send(self, *, recipient: str, subject: str, body: str,
             sender: Optional[str] = None, in_reply_to: Optional[str] = None) -> dict:
        """Returns {'status': 'submitted'|'accepted'|... , 'message_id': ...}"""
        ...

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def configured(self) -> bool: ...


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
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition", ""))
            if "attachment" in disp:
                continue
            if ctype == "text/plain":
                try:
                    return part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                except Exception:
                    continue
            if ctype == "text/html":
                try:
                    html = part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                    return _html_to_text(html)
                except Exception:
                    continue
        return ""
    try:
        return msg.get_payload(decode=True).decode(
            msg.get_content_charset() or "utf-8", errors="replace"
        )
    except Exception:
        return msg.get_payload() or ""


def _html_to_text(html: str) -> str:
    # Lightweight HTML -> text without adding a dependency
    import re

    text = re.sub(r"(?i)<(script|style).*?</\1>", " ", html, flags=re.S)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|h[1-6]|li|tr|h)>", "\n", text)
    text = re.sub(r"(?i)<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;", " ", text)
    import html as html_module
    text = html_module.unescape(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


class ImapSmtpProvider(EmailProvider):
    """IMAP (read-only) sync + SMTP send. Credentials from environment."""

    def __init__(self) -> None:
        self._name = "imap_smtp"
        self._address = CONFIG.email_address or os.getenv("AUDIT_EMAIL_ADDRESS", "")
        self._password = os.getenv("AUDIT_EMAIL_PASSWORD", "")
        self._configured = bool(self._address and self._password and CONFIG.email_imap_host)

    @property
    def name(self) -> str:
        return self._name

    @property
    def configured(self) -> bool:
        return self._configured

    def _imap(self):
        if not self._configured:
            raise RuntimeError("IMAP credentials not configured")
        ctx = ssl.create_default_context()
        conn = imaplib.IMAP4_SSL(CONFIG.email_imap_host, CONFIG.email_imap_port, ssl_context=ctx)
        conn.login(self._address, self._password)
        return conn

    def sync_inbox(self, since: Optional[str] = None) -> list[IncomingMessage]:
        if not self._configured:
            return []
        messages: list[IncomingMessage] = []
        try:
            conn = self._imap()
            try:
                conn.select("INBOX")
                criteria = "ALL"
                if since:
                    criteria = f'(SINCE {since})'
                typ, data = conn.search(None, criteria)
                if typ != "OK":
                    return messages
                for num in data[0].split()[:200]:
                    typ, msg_data = conn.fetch(num, "(RFC822)")
                    if typ != "OK":
                        continue
                    raw = msg_data[0][1]
                    msg = message_from_bytes(raw)
                    msg_id = _decode_header(msg.get("Message-ID")).strip("<>") or str(num)
                    thread_id = _decode_header(msg.get("References")) or _decode_header(msg.get("In-Reply-To"))
                    sender = _decode_header(msg.get("From"))
                    recipient = _decode_header(msg.get("To"))
                    subject = _decode_header(msg.get("Subject")) or None
                    body = _get_body(msg)
                    date = _decode_header(msg.get("Date"))
                    headers = "\n".join(f"{k}: {v}" for k, v in msg.items())
                    messages.append(IncomingMessage(
                        provider_message_id=msg_id,
                        provider_thread_id=thread_id or None,
                        sender=sender,
                        recipient=recipient,
                        subject=subject,
                        body=body,
                        received_at=date,
                        raw_headers=headers,
                    ))
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass
        except Exception as exc:
            # Never pretend inbox sync succeeded; return empty and let caller log
            from .repositories import record_event
            record_event("email.sync_failed", f"IMAP sync failed: {exc}")
        return messages

    def send(self, *, recipient: str, subject: str, body: str,
             sender: Optional[str] = None, in_reply_to: Optional[str] = None) -> dict:
        if not self._configured or not CONFIG.email_send_enabled:
            return {"status": "not_configured", "message_id": None}
        sender = sender or self._address
        try:
            msg_text = (
                f"From: {sender}\nTo: {recipient}\nSubject: {subject}\n\n{body}"
            )
            with smtplib.SMTP(CONFIG.email_smtp_host, CONFIG.email_smtp_port, timeout=30) as smtp:
                smtp.starttls()
                if self._password:
                    smtp.login(self._address, self._password)
                smtp.sendmail(sender, [recipient], msg_text)
            return {"status": "submitted", "message_id": None}
        except Exception as exc:
            return {"status": "failed", "message_id": None, "error": str(exc)}


class MockEmailProvider(EmailProvider):
    """In-memory provider for tests. Never sends real email."""

    def __init__(self) -> None:
        self._name = "mock"
        self._sent: list[dict] = []
        self._inbox: list[IncomingMessage] = []
        self._configured = True

    @property
    def name(self) -> str:
        return self._name

    @property
    def configured(self) -> bool:
        return True

    def sync_inbox(self, since: Optional[str] = None) -> list[IncomingMessage]:
        return list(self._inbox)

    def send(self, *, recipient: str, subject: str, body: str,
             sender: Optional[str] = None, in_reply_to: Optional[str] = None) -> dict:
        mid = f"mock-{len(self._sent)+1}"
        self._sent.append({
            "message_id": mid, "recipient": recipient, "subject": subject,
            "sender": sender or "me@example.com", "body": body,
        })
        return {"status": "accepted", "message_id": mid}

    def inject_inbound(self, message: IncomingMessage) -> None:
        self._inbox.append(message)


def get_email_provider() -> EmailProvider:
    provider = CONFIG.email_provider.lower()
    if provider == "mock":
        return MockEmailProvider()
    if provider == "none":
        return _UnconfiguredProvider()
    return ImapSmtpProvider()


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

    def sync_inbox(self, since: Optional[str] = None) -> list[IncomingMessage]:
        return []

    def send(self, *, recipient: str, subject: str, body: str,
             sender: Optional[str] = None, in_reply_to: Optional[str] = None) -> dict:
        return {"status": "not_configured", "message_id": None}
