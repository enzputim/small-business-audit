"""Email provider integration.

Supports IMAP inbox/sent synchronisation (read-only), Gmail Drafts mirroring
(IMAP APPEND), and SMTP sending. Credentials come from environment variables
(never hard-coded, never logged). If no credentials are configured, the provider
operates in a safe offline mode and never pretends to monitor an inbox, mirror
drafts, or send mail.

A shared MIME builder is used by both SMTP sending and IMAP draft mirroring so
subject, body, attachments, threading headers, and the stable ``Message-ID`` are
identical between the mirrored draft and the sent message.

SMTP acceptance is reported as ``accepted`` — never as ``delivered``.
"""
from __future__ import annotations

import html as html_module
import imaplib
import os
import re
import smtplib
import ssl
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from email import message_from_bytes
from email.header import decode_header
from email.message import EmailMessage
from email.utils import (
    formataddr,
    formatdate,
    getaddresses,
    make_msgid,
    parsedate_to_datetime,
)
from pathlib import Path
from typing import Optional

from .config import CONFIG

AUDIT_DRAFT_HEADER = "X-Small-Business-Audit-Draft"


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


@dataclass
class SentMessage:
    """A message observed in the mailbox's Sent folder (read-only sync)."""
    provider_message_id: str
    provider_thread_id: Optional[str]
    sender: str
    recipient: str
    subject: Optional[str]
    body: str
    sent_at: str
    raw_headers: str
    audit_draft_id: Optional[str] = None


def _canonical_message_id(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    raw = " ".join(str(value).split()).strip()
    if not raw:
        return None
    ids = re.findall(r"<[^<>]+>", raw)
    if ids:
        return ids[0]
    raw = raw.strip("<>").strip()
    if not raw:
        return None
    return f"<{raw}>"


def build_mime_message(
    *,
    sender_addr: str,
    recipient: str,
    subject: str,
    body: str,
    message_id: Optional[str] = None,
    sender_name: str = "",
    in_reply_to: Optional[str] = None,
    references: Optional[str] = None,
    attachments: Optional[list[str]] = None,
    audit_draft_id: Optional[str] = None,
) -> tuple[EmailMessage, str]:
    """Build the canonical RFC 5322 message used for both mirror and send.

    Returns ``(message, canonical_message_id)``. Raises ``ValueError`` for an
    invalid sender/recipient or missing attachment file.
    """
    sender_bare = _parse_sender(sender_addr)
    if "@" not in sender_bare:
        raise ValueError("Invalid sender address")
    if not recipient or "@" not in recipient:
        raise ValueError("Invalid recipient address")
    domain = sender_bare.split("@", 1)[1] if "@" in sender_bare else None
    mid = _canonical_message_id(message_id) or make_msgid(domain=domain)
    msg = EmailMessage()
    display_name = (sender_name or "").strip()
    msg["From"] = formataddr((display_name, sender_bare)) if display_name else sender_bare
    msg["To"] = recipient
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = mid
    if in_reply_to:
        msg["In-Reply-To"] = _canonical_message_id(in_reply_to) or in_reply_to
    if references:
        msg["References"] = references
    elif in_reply_to:
        msg["References"] = _canonical_message_id(in_reply_to) or in_reply_to
    if audit_draft_id:
        msg[AUDIT_DRAFT_HEADER] = str(audit_draft_id)
    msg.set_content(body or "")
    for path_str in attachments or []:
        p = Path(path_str)
        if not p.exists() or not p.is_file():
            raise ValueError(f"Attachment missing: {p.name}")
        data = p.read_bytes()
        msg.add_attachment(
            data,
            maintype="application",
            subtype="pdf" if p.suffix.lower() == ".pdf" else "octet-stream",
            filename=p.name,
        )
    return msg, mid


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
        message_id: Optional[str] = None,
        audit_draft_id: Optional[str] = None,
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

    @property
    def supports_drafts(self) -> bool:
        return False

    def mirror_draft(
        self,
        *,
        recipient: str,
        subject: str,
        body: str,
        sender: Optional[str] = None,
        message_id: Optional[str] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
        attachments: Optional[list[str]] = None,
        audit_draft_id: Optional[str] = None,
    ) -> dict:
        """Append a draft into the mailbox Drafts folder (optional capability)."""
        return {
            "status": "not_configured",
            "error": "Draft mirroring is not supported by this email provider",
        }

    def fetch_draft(
        self,
        *,
        folder: Optional[str] = None,
        uid: Optional[str] = None,
        message_id: Optional[str] = None,
    ) -> dict:
        """Fetch latest mirrored draft content (optional capability)."""
        return {"status": "not_configured"}

    def delete_draft(
        self,
        *,
        folder: Optional[str] = None,
        uid: Optional[str] = None,
        message_id: Optional[str] = None,
    ) -> dict:
        """Delete a mirrored draft safely (optional capability)."""
        return {"status": "not_configured"}

    def sync_sent(self, since: Optional[str] = None) -> list[SentMessage]:
        """Read sent messages (read-only). Unsupported providers return []."""
        return []

    def status(self) -> dict:
        return {
            "name": self.name,
            "configured": bool(self.configured),
            "send_enabled": bool(self.send_enabled),
            "supports_drafts": bool(self.supports_drafts),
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


def _quote_imap(value: str) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


class ImapSmtpProvider(EmailProvider):
    """IMAP (read-only sync, Drafts mirror) + SMTP send. Credentials from env."""

    _DRAFT_FLAG = "\\Drafts"
    _SENT_FLAG = "\\Sent"
    _DRAFT_FALLBACKS = ("[Gmail]/Drafts", "Drafts")
    _SENT_FALLBACKS = ("[Gmail]/Sent Mail", "[Gmail]/Sent", "Sent Mail", "Sent")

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

    @property
    def supports_drafts(self) -> bool:
        return self.imap_configured

    def status(self) -> dict:
        return {
            "name": self.name,
            "configured": self.configured,
            "imap_configured": self.imap_configured,
            "smtp_configured": self.smtp_configured,
            "send_enabled": self.send_enabled,
            "supports_drafts": self.supports_drafts,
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

    def _detect_special_folder(
        self, conn, special_flag: str, fallbacks: tuple[str, ...]
    ) -> Optional[str]:
        """Detect a special-use folder via IMAP LIST flags, with name fallbacks."""
        names: list[str] = []
        try:
            typ, data = conn.list()
        except Exception:
            typ, data = "NO", []
        if typ == "OK" and data:
            for line in data:
                if isinstance(line, (bytes, bytearray)):
                    line = line.decode("utf-8", errors="replace")
                text = str(line or "").strip()
                if not text:
                    continue
                m = re.match(r'^\(([^)]*)\)\s+(?:"[^"]*"|NIL)\s+(.+)$', text)
                if not m:
                    continue
                flags = m.group(1).split()
                name = m.group(2).strip()
                if name.startswith('"') and name.endswith('"'):
                    name = name[1:-1]
                names.append(name)
                if any(f.lower() == special_flag.lower() for f in flags):
                    return name
        for fallback in fallbacks:
            for name in names:
                if name.lower() == fallback.lower():
                    return name
        return fallbacks[0] if fallbacks else None

    def _find_uids(
        self, conn, folder: str, uid: Optional[str], message_id: Optional[str]
    ) -> list[str]:
        if uid:
            return [str(uid).strip()]
        if not message_id:
            return []
        try:
            typ, _ = conn.select(folder, readonly=True)
            if typ != "OK":
                return []
            typ, data = conn.search(
                None, "HEADER", "Message-ID", _quote_imap(message_id)
            )
        except Exception:
            return []
        if typ != "OK" or not data:
            return []
        return [token.decode(errors="ignore") for token in (data[0] or b"").split()]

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

    def mirror_draft(
        self,
        *,
        recipient: str,
        subject: str,
        body: str,
        sender: Optional[str] = None,
        message_id: Optional[str] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
        attachments: Optional[list[str]] = None,
        audit_draft_id: Optional[str] = None,
    ) -> dict:
        if not self.imap_configured:
            return {
                "status": "not_configured",
                "error": "IMAP is not configured for Gmail Drafts mirroring",
            }
        sender_addr = _parse_sender(sender or self._address)
        try:
            msg, mid = build_mime_message(
                sender_addr=sender_addr,
                recipient=recipient,
                subject=subject,
                body=body,
                message_id=message_id,
                sender_name=CONFIG.email_name,
                in_reply_to=in_reply_to,
                references=references,
                attachments=attachments,
                audit_draft_id=audit_draft_id,
            )
        except ValueError as exc:
            return {"status": "failed", "error": str(exc)}
        try:
            conn = self._imap()
            try:
                folder = self._detect_special_folder(
                    conn, self._DRAFT_FLAG, self._DRAFT_FALLBACKS
                )
                if not folder:
                    return {"status": "failed", "error": "Drafts folder not found"}
                # Avoid duplicate APPENDs on retry: if a draft with this stable
                # Message-ID already exists, return it instead of appending again.
                existing_uids = self._find_uids(conn, folder, None, mid)
                if existing_uids:
                    return {
                        "status": "mirrored",
                        "folder": folder,
                        "uid": existing_uids[-1],
                        "message_id": mid,
                        "deduped": True,
                    }
                typ, data = conn.append(
                    folder,
                    "(\\Draft)",
                    imaplib.Time2Internaldate(time.time()),
                    msg.as_bytes(),
                )
                if typ != "OK":
                    detail = ""
                    try:
                        detail = " ".join(str(d) for d in (data or []) if d)
                    except Exception:
                        detail = ""
                    return {
                        "status": "failed",
                        "error": f"IMAP APPEND failed: {detail[:200] or typ}",
                    }
                uid = ""
                try:
                    response_text = " ".join(str(d) for d in (data or []))
                    match = re.search(r"APPENDUID\s+\d+\s+(\d+)", response_text)
                    if match:
                        uid = match.group(1)
                except Exception:
                    uid = ""
                if not uid:
                    try:
                        uids = self._find_uids(conn, folder, None, mid)
                        uid = uids[-1] if uids else ""
                    except Exception:
                        uid = ""
                return {
                    "status": "mirrored",
                    "folder": folder,
                    "uid": uid,
                    "message_id": mid,
                }
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass
        except Exception as exc:
            return {
                "status": "failed",
                "error": f"IMAP mirror failed: {type(exc).__name__}: {exc}",
            }

    def fetch_draft(
        self,
        *,
        folder: Optional[str] = None,
        uid: Optional[str] = None,
        message_id: Optional[str] = None,
    ) -> dict:
        if not self.imap_configured:
            return {"status": "not_configured"}
        try:
            conn = self._imap()
            try:
                target_folder = folder or self._detect_special_folder(
                    conn, self._DRAFT_FLAG, self._DRAFT_FALLBACKS
                )
                if not target_folder:
                    return {"status": "missing"}
                uids = self._find_uids(conn, target_folder, uid, message_id)
                if not uids:
                    return {"status": "missing"}
                typ, _ = conn.select(target_folder, readonly=True)
                if typ != "OK":
                    return {"status": "missing"}
                typ, msg_data = conn.fetch(uids[-1], "(RFC822)")
                if typ != "OK" or not msg_data or not msg_data[0]:
                    return {"status": "missing"}
                raw = msg_data[0][1]
                if not isinstance(raw, (bytes, bytearray)):
                    return {"status": "missing"}
                msg = message_from_bytes(raw)
                draft = {
                    "folder": target_folder,
                    "uid": uids[-1],
                    "message_id": _canonical_message_id(
                        _decode_header(msg.get("Message-ID"))
                    ),
                    "recipient": _parse_sender(_decode_header(msg.get("To"))),
                    "subject": _decode_header(msg.get("Subject")),
                    "body": _get_body(msg),
                    "in_reply_to": _normalise_msgid(
                        _decode_header(msg.get("In-Reply-To"))
                    ),
                    "references": _decode_header(msg.get("References")).strip() or None,
                    "audit_draft_id": _decode_header(
                        msg.get(AUDIT_DRAFT_HEADER)
                    ).strip() or None,
                }
                return {"status": "found", "draft": draft}
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass
        except Exception as exc:
            return {
                "status": "failed",
                "error": f"IMAP draft fetch failed: {type(exc).__name__}: {exc}",
            }

    def delete_draft(
        self,
        *,
        folder: Optional[str] = None,
        uid: Optional[str] = None,
        message_id: Optional[str] = None,
    ) -> dict:
        if not self.imap_configured:
            return {"status": "not_configured"}
        try:
            conn = self._imap()
            try:
                target_folder = folder or self._detect_special_folder(
                    conn, self._DRAFT_FLAG, self._DRAFT_FALLBACKS
                )
                if not target_folder:
                    return {"status": "not_found"}
                uids = self._find_uids(conn, target_folder, uid, message_id)
                if not uids:
                    return {"status": "not_found"}
                typ, _ = conn.select(target_folder, readonly=False)
                if typ != "OK":
                    return {"status": "failed", "error": "Could not open Drafts folder"}
                for target_uid in uids:
                    typ, _ = conn.store(target_uid, "+FLAGS", "\\Deleted")
                    if typ != "OK":
                        return {
                            "status": "failed",
                            "error": "IMAP STORE failed while deleting mirror",
                        }
                try:
                    conn.expunge()
                except Exception:
                    pass
                return {"status": "deleted"}
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass
        except Exception as exc:
            return {
                "status": "failed",
                "error": f"IMAP draft delete failed: {type(exc).__name__}: {exc}",
            }

    def sync_sent(self, since: Optional[str] = None) -> list[SentMessage]:
        if not self.imap_configured:
            return []
        sent: list[SentMessage] = []
        try:
            conn = self._imap()
            try:
                folder = self._detect_special_folder(
                    conn, self._SENT_FLAG, self._SENT_FALLBACKS
                )
                if not folder:
                    raise RuntimeError("Sent folder not found")
                typ, _ = conn.select(folder, readonly=True)
                if typ != "OK":
                    raise RuntimeError("Could not open Sent folder read-only")
                criteria = "ALL"
                if since:
                    safe_since = re.sub(r"[^A-Za-z0-9\-]", "", since)
                    if safe_since:
                        criteria = f"(SINCE {safe_since})"
                typ, data = conn.search(None, criteria)
                if typ != "OK":
                    raise RuntimeError("IMAP SEARCH failed in Sent folder")
                for num in (data[0] or b"").split()[-200:]:
                    typ, msg_data = conn.fetch(num, "(RFC822)")
                    if typ != "OK" or not msg_data or not msg_data[0]:
                        continue
                    raw = msg_data[0][1]
                    if not isinstance(raw, (bytes, bytearray)):
                        continue
                    msg = message_from_bytes(raw)
                    raw_msg_id = _decode_header(msg.get("Message-ID")).strip()
                    msg_id = _normalise_msgid(raw_msg_id) or f"imap-sent-{num.decode(errors='ignore')}"
                    audit_draft_id = _decode_header(
                        msg.get(AUDIT_DRAFT_HEADER)
                    ).strip() or None
                    headers = "\n".join(
                        f"{k}: {_decode_header(v)}" for k, v in msg.items()
                    )
                    sent.append(SentMessage(
                        provider_message_id=msg_id,
                        provider_thread_id=(
                            _decode_header(msg.get("References")).strip() or None
                        ),
                        sender=_parse_sender(_decode_header(msg.get("From"))),
                        recipient=_parse_sender(_decode_header(msg.get("To"))),
                        subject=_decode_header(msg.get("Subject")) or None,
                        body=_get_body(msg),
                        sent_at=_parse_date(_decode_header(msg.get("Date"))),
                        raw_headers=headers,
                        audit_draft_id=audit_draft_id,
                    ))
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass
        except Exception as exc:
            raise RuntimeError(
                f"IMAP Sent sync failed: {type(exc).__name__}: {exc}"
            ) from exc
        return sent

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
        message_id: Optional[str] = None,
        audit_draft_id: Optional[str] = None,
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
            msg, mid = build_mime_message(
                sender_addr=sender_addr,
                recipient=recipient,
                subject=subject,
                body=body,
                message_id=message_id,
                sender_name=CONFIG.email_name,
                in_reply_to=in_reply_to,
                references=references,
                attachments=attachments,
                audit_draft_id=audit_draft_id,
            )
        except ValueError as exc:
            return {"status": "failed", "provider_message_id": None, "error": str(exc)}
        try:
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
                    "provider_message_id": mid,
                    "error": f"SMTP refused recipient(s): {', '.join(refused.keys())}",
                }
            # Accepted by SMTP relay — delivery is NOT confirmed.
            return {"status": "accepted", "provider_message_id": mid}
        except Exception as exc:
            return {"status": "failed", "provider_message_id": None, "error": str(exc)}


class MockEmailProvider(EmailProvider):
    """In-memory provider for tests. Never sends real email or touches a network."""

    def __init__(self) -> None:
        self._name = "mock"
        self._sent: list[dict] = []
        self._sent_mail: list[SentMessage] = []
        self._inbox: list[IncomingMessage] = []
        self._mirrored: dict[str, dict] = {}
        self._configured = True
        self._send_enabled = True
        self._send_status_override: Optional[str] = None
        self._send_error: Optional[str] = None
        self._mirror_failure: Optional[str] = None
        self._mirror_delete_failure: Optional[str] = None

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

    @property
    def supports_drafts(self) -> bool:
        return bool(self._configured)

    def set_send_failure(self, status: str = "failed", error: str = "simulated failure") -> None:
        self._send_status_override = status
        self._send_error = error

    def clear_send_failure(self) -> None:
        self._send_status_override = None
        self._send_error = None

    def set_mirror_failure(self, error: str = "simulated mirror failure") -> None:
        self._mirror_failure = error

    def clear_mirror_failure(self) -> None:
        self._mirror_failure = None

    def set_mirror_delete_failure(self, error: Optional[str] = "simulated mirror delete failure") -> None:
        self._mirror_delete_failure = error

    def sync_inbox(self, since: Optional[str] = None) -> list[IncomingMessage]:
        return list(self._inbox)

    def mirror_draft(
        self,
        *,
        recipient: str,
        subject: str,
        body: str,
        sender: Optional[str] = None,
        message_id: Optional[str] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
        attachments: Optional[list[str]] = None,
        audit_draft_id: Optional[str] = None,
    ) -> dict:
        if not self._configured:
            return {"status": "not_configured", "error": "Email provider not configured"}
        if self._mirror_failure:
            return {"status": "failed", "error": self._mirror_failure}
        try:
            msg, mid = build_mime_message(
                sender_addr=sender or "me@example.invalid",
                recipient=recipient,
                subject=subject,
                body=body,
                message_id=message_id or f"<mock-draft-{len(self._mirrored) + 1}@example.invalid>",
                sender_name=CONFIG.email_name,
                in_reply_to=in_reply_to,
                references=references,
                attachments=attachments,
                audit_draft_id=audit_draft_id,
            )
        except ValueError as exc:
            return {"status": "failed", "error": str(exc)}
        # Deduplicate by stable Message-ID: re-mirroring returns the same draft.
        for existing in self._mirrored.values():
            if existing["message_id"] == mid:
                return {
                    "status": "mirrored",
                    "folder": existing["folder"],
                    "uid": existing["uid"],
                    "message_id": mid,
                    "deduped": True,
                }
        uid = f"mock-uid-{len(self._mirrored) + 1}"
        folder = "[Gmail]/Drafts"
        self._mirrored[uid] = {
            "folder": folder,
            "uid": uid,
            "message_id": mid,
            "recipient": recipient,
            "sender": sender or "me@example.invalid",
            "subject": subject,
            "body": body,
            "in_reply_to": in_reply_to,
            "references": references,
            "attachments": list(attachments or []),
            "audit_draft_id": audit_draft_id,
            "mirrored_at": datetime.now(timezone.utc).isoformat(),
            "raw": msg.as_bytes(),
        }
        return {"status": "mirrored", "folder": folder, "uid": uid, "message_id": mid}

    def fetch_draft(
        self,
        *,
        folder: Optional[str] = None,
        uid: Optional[str] = None,
        message_id: Optional[str] = None,
    ) -> dict:
        if not self._configured:
            return {"status": "not_configured"}
        found = None
        if uid and uid in self._mirrored:
            found = self._mirrored[uid]
        elif message_id:
            target = _canonical_message_id(message_id) or message_id
            for draft in self._mirrored.values():
                if draft["message_id"] == target:
                    found = draft
                    break
        if not found:
            return {"status": "missing"}
        if folder and found["folder"] != folder:
            return {"status": "missing"}
        return {"status": "found", "draft": dict(found)}

    def delete_draft(
        self,
        *,
        folder: Optional[str] = None,
        uid: Optional[str] = None,
        message_id: Optional[str] = None,
    ) -> dict:
        if not self._configured:
            return {"status": "not_configured"}
        if self._mirror_delete_failure:
            return {"status": "failed", "error": self._mirror_delete_failure}
        target_uid = None
        if uid and uid in self._mirrored:
            target_uid = uid
        elif message_id:
            target_mid = _canonical_message_id(message_id) or message_id
            for key, draft in self._mirrored.items():
                if draft["message_id"] == target_mid:
                    target_uid = key
                    break
        if not target_uid:
            return {"status": "not_found"}
        if folder and self._mirrored[target_uid]["folder"] != folder:
            return {"status": "not_found"}
        self._mirrored.pop(target_uid, None)
        return {"status": "deleted"}

    def sync_sent(self, since: Optional[str] = None) -> list[SentMessage]:
        if not self._configured:
            return []
        return list(self._sent_mail)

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
        message_id: Optional[str] = None,
        audit_draft_id: Optional[str] = None,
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
        mid = message_id or f"<mock-{len(self._sent) + 1}@example.invalid>"
        try:
            msg, canonical_mid = build_mime_message(
                sender_addr=sender or "me@example.invalid",
                recipient=recipient,
                subject=subject,
                body=body,
                message_id=mid,
                sender_name=CONFIG.email_name,
                in_reply_to=in_reply_to,
                references=references,
                attachments=attachments,
                audit_draft_id=audit_draft_id,
            )
        except ValueError as exc:
            return {
                "status": "failed",
                "provider_message_id": None,
                "error": str(exc),
            }
        sent_at = datetime.now(timezone.utc).isoformat()
        stored_attachments = [str(Path(p)) for p in (attachments or [])]
        headers = "\n".join(f"{k}: {v}" for k, v in msg.items())
        self._sent.append({
            "message_id": canonical_mid,
            "provider_message_id": canonical_mid,
            "recipient": recipient,
            "subject": subject,
            "sender": sender or "me@example.invalid",
            "body": body,
            "in_reply_to": in_reply_to,
            "references": references,
            "attachments": stored_attachments,
            "sent_at": sent_at,
            "audit_draft_id": audit_draft_id,
        })
        self._sent_mail.append(SentMessage(
            provider_message_id=canonical_mid,
            provider_thread_id=references or in_reply_to,
            sender=_parse_sender(sender or "me@example.invalid"),
            recipient=_parse_sender(recipient),
            subject=subject,
            body=body,
            sent_at=sent_at,
            raw_headers=headers,
            audit_draft_id=audit_draft_id,
        ))
        return {"status": "accepted", "provider_message_id": canonical_mid}

    @property
    def sent_messages(self) -> list[dict]:
        return list(self._sent)

    @property
    def mirrored_drafts(self) -> list[dict]:
        return [dict(d) for d in self._mirrored.values()]

    def inject_inbound(self, message: IncomingMessage) -> None:
        self._inbox.append(message)

    def simulate_gmail_draft_edit(
        self,
        *,
        draft_id: Optional[str] = None,
        uid: Optional[str] = None,
        recipient: Optional[str] = None,
        subject: Optional[str] = None,
        body: Optional[str] = None,
    ) -> Optional[dict]:
        """Simulate a human editing the mirrored draft in Gmail's UI."""
        target = None
        if uid and uid in self._mirrored:
            target = self._mirrored[uid]
        elif draft_id:
            for draft in self._mirrored.values():
                if draft.get("audit_draft_id") == draft_id:
                    target = draft
                    break
        if target is None:
            return None
        if recipient is not None:
            target["recipient"] = recipient
        if subject is not None:
            target["subject"] = subject
        if body is not None:
            target["body"] = body
        return dict(target)

    def simulate_gmail_draft_delete(
        self, *, draft_id: Optional[str] = None, uid: Optional[str] = None
    ) -> bool:
        """Simulate a human deleting the mirrored draft without sending it."""
        if uid and uid in self._mirrored:
            self._mirrored.pop(uid, None)
            return True
        if draft_id:
            for key, draft in list(self._mirrored.items()):
                if draft.get("audit_draft_id") == draft_id:
                    self._mirrored.pop(key, None)
                    return True
        return False

    def simulate_gmail_sent(
        self,
        *,
        recipient: str,
        subject: str,
        body: str,
        sender: str = "me@example.invalid",
        draft_id: Optional[str] = None,
        message_id: Optional[str] = None,
        sent_at: Optional[str] = None,
        in_reply_to: Optional[str] = None,
        references: Optional[str] = None,
    ) -> SentMessage:
        """Simulate a human sending a mirrored draft from Gmail's UI."""
        mid = message_id or f"<gmail-sent-{len(self._sent_mail) + 1}@example.invalid>"
        headers = (
            f"From: {sender}\nTo: {recipient}\nSubject: {subject}\n"
            f"Message-ID: {mid}\n"
            + (f"{AUDIT_DRAFT_HEADER}: {draft_id}\n" if draft_id else "")
        )
        sent = SentMessage(
            provider_message_id=mid,
            provider_thread_id=references or in_reply_to,
            sender=_parse_sender(sender),
            recipient=_parse_sender(recipient),
            subject=subject,
            body=body,
            sent_at=sent_at or datetime.now(timezone.utc).isoformat(),
            raw_headers=headers,
            audit_draft_id=draft_id,
        )
        self._sent_mail.append(sent)
        # Sending a draft in Gmail removes it from the Drafts folder.
        for key, draft in list(self._mirrored.items()):
            if (draft_id and draft.get("audit_draft_id") == draft_id) or (
                message_id and draft.get("message_id") == _canonical_message_id(message_id)
            ):
                self._mirrored.pop(key, None)
        return sent


class _UnconfiguredProvider(EmailProvider):
    """Safe fallback: no email configured. Never sends, mirrors, or syncs."""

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
        message_id: Optional[str] = None,
        audit_draft_id: Optional[str] = None,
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
