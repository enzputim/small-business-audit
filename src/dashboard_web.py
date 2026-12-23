"""Web dashboard — local application UI for monitoring and one-click outreach.

Defaults to http://127.0.0.1:5000 (localhost only). When the configured host
and request origin are loopback, a local session and CSRF token are created
automatically without a login page. LAN exposure requires explicit opt-in via
AUDIT_DASHBOARD_HOST=0.0.0.0 and the configured/generated access token. All
mutating actions are POST-only and CSRF-protected.

One human click on Send (or Send All) records the send decision and delivers
through the configured provider. Nothing sends automatically. Provider/SMTP
acceptance is recorded as accepted and is never claimed as delivery.
"""
from __future__ import annotations

import hmac
import ipaddress
import re
import secrets
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from flask import (
    Flask, abort, flash, jsonify, redirect, render_template_string, request,
    send_file, session, url_for,
)

from . import repositories
from .ai_governor import next_reset_iso, today_start_iso
from .config import CONFIG
from .discovery import discover, ingest_candidates
from .qualification import qualify, qualify_all
from .outreach import (
    approve_draft, count_sent_today, draft_outreach, list_ready_drafts,
    reject_draft, send_all_ready, send_approved_draft, send_draft_now,
    submit_for_approval, sync_sent_messages,
)
from .conversations import sync_inbox
from .automation import AutomationScheduler
from .dossier import build_dossier, export_dossier
from .impact import add_manual_impact_tag


_TOKEN_RE = re.compile(r"^[A-Za-z0-9._~-]{16,}$")


def is_valid_dashboard_token(value: Optional[str]) -> bool:
    """Only accept a real token value, never a shell expression or blank."""
    if not value or not isinstance(value, str):
        return False
    return bool(_TOKEN_RE.match(value.strip())) and value.strip() == value


def _load_or_create_secret(filename: str, generator, validator=None) -> str:
    CONFIG.private_dir.mkdir(parents=True, exist_ok=True)
    path = CONFIG.private_dir / filename
    try:
        if path.exists():
            value = path.read_text().strip()
            if value and (validator is None or validator(value)):
                return value
    except Exception:
        pass
    value = generator()
    try:
        path.write_text(value)
        try:
            path.chmod(0o600)
        except Exception:
            pass
    except Exception:
        pass
    return value


def dashboard_token() -> str:
    """Return the configured token only if well-formed, else generated file token."""
    if is_valid_dashboard_token(CONFIG.dashboard_token):
        return CONFIG.dashboard_token
    return _load_or_create_secret(
        ".dashboard_token",
        lambda: secrets.token_urlsafe(32),
        validator=is_valid_dashboard_token,
    )


def _is_loopback_host(host: Optional[str]) -> bool:
    if not host:
        return False
    value = str(host).strip().lower()
    if value.startswith("["):
        value = value[1:].split("]", 1)[0]
    elif value.count(":") == 1:
        value = value.split(":", 1)[0]
    if value == "localhost":
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def _request_is_loopback() -> bool:
    if not _is_loopback_host(request.remote_addr or ""):
        return False
    if not _is_loopback_host(request.host or ""):
        return False
    origin = request.headers.get("Origin") or request.headers.get("Referer")
    if origin:
        try:
            origin_host = urlparse(origin).hostname or ""
        except Exception:
            return False
        if not _is_loopback_host(origin_host):
            return False
    return True


def _loopback_auto_auth_enabled() -> bool:
    return bool(
        getattr(CONFIG, "dashboard_loopback_no_auth", True)
        and _is_loopback_host(CONFIG.dashboard_host)
        and _request_is_loopback()
    )


def _csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def _redact_secrets(text: object) -> str:
    value = str(text or "")
    secrets_to_hide = (
        CONFIG.dashboard_token,
        getattr(CONFIG, "openrouter_api_key", ""),
        getattr(CONFIG, "opencode_password", ""),
    )
    for secret in secrets_to_hide:
        if secret and len(str(secret)) >= 6:
            value = value.replace(str(secret), "[redacted]")
    value = re.sub(
        r"(?i)\b(bearer\s+|api[_-]?key\s*[=:]\s*|password\s*[=:]\s*|token\s*[=:]\s*)\S+",
        r"\1[redacted]",
        value,
    )
    return value


def _safe_text(value: object, limit: int = 240) -> str:
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", _redact_secrets(value))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1] + "…"
    return cleaned


def _safe_multiline(value: object, limit: int = 4000) -> str:
    cleaned = _redact_secrets(value)
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", cleaned)
    cleaned = re.sub(r"\n{4,}", "\n\n\n", cleaned).strip()
    if len(cleaned) > limit:
        cleaned = cleaned[:limit] + "\n…"
    return cleaned


def _safe_url(value: object, limit: int = 500) -> str:
    text = _safe_text(value, limit)
    if not text:
        return ""
    try:
        parsed = urlparse(text)
    except Exception:
        return ""
    if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
        return text
    return ""


STYLE = """
  * { box-sizing: border-box; }
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; background: #f3f4f6; color: #111827; }
  header { background: #0f1b2d; color: #f4efe4; padding: 16px 24px; display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
  header h1 { margin: 0; font-size: 1.25rem; letter-spacing: 0.05em; }
  header p { margin: 4px 0 0; font-size: 0.85rem; color: #cfd6e2; }
  .container { max-width: 1180px; margin: 24px auto; padding: 0 20px; }
  .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin-bottom: 24px; }
  .stat { background: #fff; padding: 16px; border-radius: 10px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); border-top: 4px solid #d9a441; }
  .stat .num { font-size: 1.55rem; font-weight: 700; color: #0f1b2d; }
  .stat .lbl { font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.07em; color: #6b7280; margin-top: 4px; }
  .stat .sub { font-size: 0.72rem; color: #6b7280; margin-top: 4px; }
  .card { background: #fff; border-radius: 10px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); margin-bottom: 20px; overflow: hidden; }
  .card-header { background: #f9fafb; padding: 14px 20px; border-bottom: 1px solid #e5e7eb; display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; flex-wrap: wrap; }
  .card-header h2 { margin: 0; font-size: 1rem; text-transform: uppercase; letter-spacing: 0.06em; color: #374151; }
  .btn { display: inline-block; padding: 8px 14px; border: none; border-radius: 6px; font-size: 0.85rem; font-weight: 600; cursor: pointer; text-decoration: none; margin: 2px 4px 2px 0; }
  .btn:disabled { opacity: 0.6; cursor: wait; }
  .btn-primary { background: #0f1b2d; color: #fff; }
  .btn-primary:hover { background: #1a2e4a; }
  .btn-success { background: #059669; color: #fff; }
  .btn-success:hover { background: #047857; }
  .btn-danger { background: #dc2626; color: #fff; }
  .btn-danger:hover { background: #b91c1c; }
  .btn-outline { background: #fff; color: #374151; border: 1px solid #d1d5db; }
  .btn-outline:hover { background: #f3f4f6; }
  .btn-small { padding: 6px 12px; font-size: 0.8rem; }
  table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
  th, td { padding: 10px 12px; text-align: left; border-bottom: 1px solid #e5e7eb; vertical-align: top; }
  th { background: #f9fafb; font-weight: 600; color: #374151; text-transform: uppercase; font-size: 0.68rem; letter-spacing: 0.05em; }
  tr:hover { background: #f9fafb; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 0.7rem; font-weight: 600; }
  .badge-draft { background: #fef3c7; color: #92400e; }
  .badge-approved { background: #d1fae5; color: #065f46; }
  .badge-sent { background: #bfdbfe; color: #1e40af; }
  .badge-rejected { background: #fee2e2; color: #991b1b; }
  .badge-blocked { background: #fee2e2; color: #991b1b; }
  .badge-deferred { background: #ffedd5; color: #9a3412; }
  .actions { white-space: nowrap; }
  .empty { padding: 24px; color: #6b7280; text-align: center; }
  .flash { padding: 12px 16px; border-radius: 6px; margin-bottom: 16px; font-size: 0.9rem; }
  .flash-success { background: #d1fae5; color: #065f46; border: 1px solid #a7f3d0; }
  .flash-error { background: #fee2e2; color: #991b1b; border: 1px solid #fecaca; }
  .flash-message { background: #e0f2fe; color: #075985; border: 1px solid #bae6fd; }
  a { color: #0f1b2d; text-decoration: underline; }
  a:hover { color: #d9a441; }
  .muted { color: #6b7280; font-size: 0.85rem; }
  .run-section { display: flex; gap: 10px; align-items: center; margin-bottom: 16px; flex-wrap: wrap; }
  #running { display: none; color: #d97706; font-weight: 600; }
  .warning { background: #fff7ed; border: 1px solid #fed7aa; color: #9a3412; padding: 10px 14px; border-radius: 6px; margin-bottom: 16px; font-size: 0.85rem; }
  .note { background: #eff6ff; border: 1px solid #bfdbfe; color: #1e3a8a; padding: 10px 14px; border-radius: 6px; margin: 12px 20px; font-size: 0.82rem; }
  .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; padding: 16px 20px; }
  .kv { background: #f9fafb; border: 1px solid #e5e7eb; border-radius: 8px; padding: 12px; }
  .kv h3 { margin: 0 0 8px; font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.06em; color: #6b7280; }
  .kv p { margin: 4px 0; font-size: 0.86rem; word-break: break-word; }
  .section { padding: 16px 20px; }
  pre { background: #f8fafc; border: 1px solid #e2e8f0; padding: 12px; border-radius: 6px; white-space: pre-wrap; word-break: break-word; font-size: 0.82rem; }
  .fix { border: 1px solid #e5e7eb; border-radius: 8px; padding: 14px; margin: 12px 20px; background: #fff; }
  .fix h3 { margin: 0 0 8px; font-size: 0.95rem; }
  .fix p { margin: 5px 0; font-size: 0.86rem; }
  .tag { display: inline-block; padding: 2px 7px; border-radius: 9px; font-size: 0.68rem; font-weight: 600; background: #e5e7eb; color: #374151; margin-right: 4px; }
  .tag-ok { background: #d1fae5; color: #065f46; }
  .tag-bad { background: #fee2e2; color: #991b1b; }
  .tag-warn { background: #ffedd5; color: #9a3412; }
"""


BASE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Small-Business Audit — Control Panel</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>__STYLE__</style>
</head>
<body>
<header>
  <div>
    <h1>Small-Business Audit — Control Panel</h1>
    <p>One-click Send (approval included) · nothing sends automatically · accepted ≠ delivered</p>
  </div>
  <form method="post" action="{{ url_for('logout') }}" style="margin:0;">
    <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <button class="btn btn-outline btn-small" type="submit">Log out</button>
  </form>
</header>

<div class="container">
  {% if lan_exposed %}
  <div class="warning">Dashboard is bound to a non-loopback address ({{ dashboard_host }}). Anyone on that network who knows the access token can reach it.</div>
  {% elif loopback_no_auth %}
  <div class="note">Local loopback access: signed in automatically without a token. POST actions still require CSRF protection.</div>
  {% endif %}
  {% with messages = get_flashed_messages(with_categories=true) %}
    {% if messages %}
      {% for category, message in messages %}
        <div class="flash flash-{{ category }}">{{ message }}</div>
      {% endfor %}
    {% endif %}
  {% endwith %}

  <div class="stats">
    <div class="stat"><div class="num">{{ request_usage.requests_counted }} / {{ ai_daily_cap }}</div><div class="lbl">AI Requests Today</div><div class="sub">per-business cap {{ ai_per_business_cap }}</div></div>
    <div class="stat"><div class="num">{{ request_usage.tokens_in + request_usage.tokens_out }}</div><div class="lbl">Tokens Today</div><div class="sub">in {{ request_usage.tokens_in }} · out {{ request_usage.tokens_out }} · ${{ '%.4f'|format(request_usage.cost_usd) }}</div></div>
    <div class="stat"><div class="num">{{ queue_counts.queued }} / {{ queue_counts.deferred }} / {{ queue_counts.blocked }}</div><div class="lbl">Queue queued / deferred / blocked</div><div class="sub">{{ queue_counts.running }} running · {{ queue_counts.completed }} completed</div></div>
    <div class="stat"><div class="num">{{ counts.businesses_audited }} / {{ counts.businesses_audited_partial }}</div><div class="lbl">Audited / Partial Audits</div><div class="sub">{{ counts.businesses_total }} businesses total</div></div>
    <div class="stat"><div class="num">{{ counts.outreach_ready }}</div><div class="lbl">Drafts Ready</div><div class="sub">queued {{ counts.outreach_drafts }} · daily cap {{ daily_cap }} · {{ remaining_slots }} slot(s) left · cold cap {{ cold_cap }}</div></div>
    <div class="stat"><div class="num">{{ counts.messages_accepted }}</div><div class="lbl">Provider-Accepted Sends</div><div class="sub">accepted ≠ delivered · {{ counts.messages_delivered }} explicitly delivered</div></div>
    <div class="stat"><div class="num">{{ counts.replies_received }}</div><div class="lbl">Replies Received</div></div>
    <div class="stat"><div class="num">{{ counts.pdfs_generated }}</div><div class="lbl">PDFs Generated</div></div>
  </div>

  <div class="run-section">
    <button class="btn btn-primary" onclick="runDaily(this)">Run Daily Cycle Now</button>
    <button class="btn btn-outline" onclick="syncGmail(this)">Sync Gmail (Inbox + Sent)</button>
    <button class="btn btn-outline" onclick="syncInbox(this)">Sync Inbox Only</button>
    <button class="btn btn-outline" onclick="discoverBiz(this)">Discover Businesses</button>
    <span id="running">Running… please wait</span>
  </div>

  <!-- One-click ready drafts -->
  <div class="card">
    <div class="card-header">
      <h2>Ready to Send — One Click</h2>
      <span class="muted">Daily cap {{ daily_cap }} · accepted today {{ sent_today }} · {{ remaining_slots }} remaining · cold cap {{ cold_cap }}. Send records your decision and delivers once; accepted ≠ delivered.</span>
      <button class="btn btn-success btn-small" onclick="sendAllReady(this)" {% if not ready_drafts %}disabled{% endif %}>Send All Ready</button>
    </div>
    {% if ready_drafts %}
    <table>
      <thead><tr><th>Business</th><th>Recipient</th><th>Subject</th><th>Preview</th><th>Gmail Mirror</th><th>Actions</th></tr></thead>
      <tbody>
      {% for d in ready_drafts %}
      <tr>
        <td><strong><a href="{{ url_for('business_dossier', business_id=d.business_id) }}">{{ d.business_name }}</a></strong><div class="muted">{{ d.kind }} · {{ d.status }}</div></td>
        <td class="muted">{{ d.recipient or 'No recipient resolved' }}</td>
        <td>{{ d.subject }}</td>
        <td class="muted">{{ d.body_preview }}</td>
        <td class="muted">{{ d.mirror_status }}{% if d.mirror_error %}<div>{{ d.mirror_error }}</div>{% endif %}</td>
        <td class="actions">
          <button class="btn btn-success btn-small" onclick="sendDraftNow('{{ d.id }}', this)">Send</button>
          <button class="btn btn-danger btn-small" onclick="rejectDraft('{{ d.id }}')">Skip / Reject</button>
          <button class="btn btn-outline btn-small" onclick="viewDraft('{{ d.id }}')">View</button>
        </td>
      </tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}
    <div class="empty">No drafts ready to send.</div>
    {% endif %}
  </div>

  <!-- Request usage -->
  <div class="card">
    <div class="card-header">
      <h2>AI Request Usage</h2>
      <span class="muted">Today UTC · next reset {{ next_reset }} · hard cap {{ ai_daily_cap }} requests · every attempt logged</span>
    </div>
    <div class="grid2">
      <div class="kv">
        <h3>Today</h3>
        <p>Counted: {{ request_usage.requests_counted }} / {{ ai_daily_cap }}</p>
        <p>By status: {% for k, v in request_usage.by_status.items() %}<span class="tag">{{ k }} {{ v }}</span>{% endfor %}</p>
        <p>Tokens in/out: {{ request_usage.tokens_in }} / {{ request_usage.tokens_out }}</p>
        <p>Cost USD: {{ '%.4f'|format(request_usage.cost_usd) }}</p>
      </div>
      <div class="kv">
        <h3>Last 429 / Circuit</h3>
        {% if safe_last_429 %}
        <p>Last 429: {{ safe_last_429.started_at }} · stage {{ safe_last_429.stage }} · provider {{ safe_last_429.provider }} · retry-after {{ safe_last_429.retry_after }}</p>
        {% else %}
        <p>Last 429: none</p>
        {% endif %}
        {% if safe_circuits %}
          {% for c in safe_circuits %}
          <p><span class="tag {{ 'tag-bad' if c.is_open else 'tag-ok' }}">{{ 'OPEN' if c.is_open else 'closed' }}</span> {{ c.provider }}/{{ c.model or '*' }}{% if c.open_until %} · blocked until {{ c.open_until }}{% endif %}{% if c.reason %} · {{ c.reason }}{% endif %}</p>
          {% endfor %}
        {% else %}
          <p>No circuit records.</p>
        {% endif %}
      </div>
    </div>
    <div class="section">
      <h3 style="margin:0 0 8px;font-size:0.85rem;color:#374151;">Stage / status breakdown (today)</h3>
      {% if stage_rows %}
      <table>
        <thead><tr><th>Stage</th><th>Status</th><th>Count</th></tr></thead>
        <tbody>
        {% for row in stage_rows %}
        <tr><td>{{ row.stage }}</td><td>{{ row.status }}</td><td>{{ row.c }}</td></tr>
        {% endfor %}
        </tbody>
      </table>
      {% else %}<div class="muted">No AI attempts today.</div>{% endif %}
    </div>
    <div class="section">
      <h3 style="margin:0 0 8px;font-size:0.85rem;color:#374151;">Recent attempts (sanitized)</h3>
      {% if safe_attempts %}
      <table>
        <thead><tr><th>Started</th><th>Stage</th><th>Status</th><th>HTTP</th><th>Try</th><th>Tokens</th><th>Cost</th><th>Duration</th><th>Error</th></tr></thead>
        <tbody>
        {% for a in safe_attempts %}
        <tr>
          <td class="muted">{{ a.started_at }}</td>
          <td>{{ a.stage }}</td>
          <td>{{ a.status }}</td>
          <td>{{ a.http_status or '' }}</td>
          <td>{{ a.attempt_no }}</td>
          <td>{{ (a.tokens_in or 0) }}/{{ (a.tokens_out or 0) }}</td>
          <td>{{ '%.4f'|format(a.cost_usd or 0) }}</td>
          <td class="muted">{{ a.duration_ms or '' }}{% if a.duration_ms %} ms{% endif %}</td>
          <td class="muted">{{ a.error_type or '' }}{% if a.error_message %}: {{ a.error_message }}{% endif %}</td>
        </tr>
        {% endfor %}
        </tbody>
      </table>
      {% else %}<div class="muted">No recent attempts.</div>{% endif %}
    </div>
  </div>

  <!-- Queue / blocked -->
  <div class="card">
    <div class="card-header">
      <h2>Audit Job Queue &amp; Blocked / Deferred Work</h2>
      <span class="muted">Queued {{ queue_counts.queued }} · running {{ queue_counts.running }} · deferred {{ queue_counts.deferred }} · blocked {{ queue_counts.blocked }} · completed {{ queue_counts.completed }}</span>
    </div>
    {% if safe_jobs %}
    <table>
      <thead><tr><th>Business</th><th>Status</th><th>Stage</th><th>Attempts</th><th>Next retry / available</th><th>Error / reason</th><th>Updated</th></tr></thead>
      <tbody>
      {% for j in safe_jobs %}
      <tr>
        <td><a href="{{ url_for('business_dossier', business_id=j.business_id) }}">{{ j.business_name }}</a></td>
        <td><span class="badge badge-{{ j.status }}">{{ j.status }}</span></td>
        <td>{{ j.stage }}</td>
        <td>{{ j.attempts }}</td>
        <td class="muted">{{ j.available_at or '' }}</td>
        <td class="muted">{{ j.error or '' }}</td>
        <td class="muted">{{ j.updated_at }}</td>
      </tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}
    <div class="empty">No audit jobs recorded.</div>
    {% endif %}
  </div>

  <!-- Discovered businesses -->
  <div class="card">
    <div class="card-header">
      <h2>New Discoveries (Awaiting Qualification)</h2>
      <span class="muted">Run qualification to assess them</span>
    </div>
    {% if discoveries %}
    <table>
      <thead><tr><th>Business</th><th>Website</th><th>Industry</th><th>Location</th><th>Source</th><th>Action</th></tr></thead>
      <tbody>
      {% for b in discoveries %}
      <tr>
        <td><strong><a href="{{ url_for('business_dossier', business_id=b.id) }}">{{ b.name }}</a></strong></td>
        <td><a href="{{ b.website }}" target="_blank" rel="noopener noreferrer">{{ b.website }}</a></td>
        <td>{{ b.industry }}</td>
        <td>{{ b.city }}, {{ b.country }}</td>
        <td>{{ b.source }}</td>
        <td class="actions"><button class="btn btn-outline btn-small" onclick="qualifyBiz('{{ b.id }}')">Qualify</button></td>
      </tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}
    <div class="empty">No new discoveries. Run discovery to find businesses.</div>
    {% endif %}
  </div>

  <!-- Recent activity -->
  <div class="card">
    <div class="card-header"><h2>Recent Activity</h2></div>
    {% if events %}
    <table>
      <thead><tr><th>Time</th><th>Event</th><th>Detail</th></tr></thead>
      <tbody>
      {% for e in events %}
      <tr>
        <td class="muted">{{ e.created_at }}</td>
        <td>{{ e.event_type }}</td>
        <td>{{ e.message }}</td>
      </tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}
    <div class="empty">No recent activity.</div>
    {% endif %}
  </div>
</div>

<script>
const CSRF_TOKEN = {{ csrf_token|tojson }};

async function postJson(url, payload) {
  const res = await fetch(url, {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-CSRF-Token': CSRF_TOKEN},
    body: payload ? JSON.stringify(payload) : undefined
  });
  let data = {};
  try { data = await res.json(); } catch (e) { data = {error: 'Unexpected response'}; }
  if (!res.ok) {
    throw new Error(data.error || ('HTTP ' + res.status));
  }
  return data;
}

async function runDaily(btn) {
  const running = document.getElementById('running');
  btn.disabled = true;
  running.style.display = 'inline';
  try {
    const data = await postJson('/api/run-daily');
    const outcome = data.status === 'skipped'
      ? 'Skipped: ' + (data.reason || 'already running')
      : ('Outcome: ' + (data.outcome || 'unknown') + ' (' + Math.round(data.duration_seconds || 0) + 's)');
    alert('Daily cycle complete. ' + outcome);
    location.reload();
  } catch (e) {
    alert('Error: ' + e.message);
  } finally {
    btn.disabled = false;
    running.style.display = 'none';
  }
}

async function syncInbox(btn) {
  btn.disabled = true;
  try {
    const data = await postJson('/api/sync-inbox');
    let msg = 'Synced ' + (data.synced || 0) + ' new message(s)';
    if (data.note) msg += ' — ' + data.note;
    if (data.error) msg += ' — error: ' + data.error;
    alert(msg);
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
  finally { btn.disabled = false; }
}

async function syncGmail(btn) {
  btn.disabled = true;
  try {
    const data = await postJson('/api/sync-gmail');
    const sent = data.sent || {};
    const inbox = data.inbox || {};
    let msg = 'Sent sync: ' + (sent.synced || 0) + ' matched, ' +
      (sent.duplicates || 0) + ' duplicate(s), ' + (sent.missing || 0) + ' missing mirror(s).';
    msg += ' Inbox: ' + (inbox.synced || 0) + ' new message(s).';
    if (sent.note || inbox.note) msg += ' — ' + (sent.note || inbox.note);
    if (sent.error || inbox.error) msg += ' — error: ' + (sent.error || inbox.error);
    alert(msg);
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
  finally { btn.disabled = false; }
}

async function discoverBiz(btn) {
  btn.disabled = true;
  try {
    const data = await postJson('/api/discover');
    alert('Discovered ' + (data.candidates_found || 0) + ' candidate(s); created ' + (data.created || 0) + ' new record(s).');
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
  finally { btn.disabled = false; }
}

async function sendDraftNow(id, btn) {
  if (!confirm('Send this outreach email now? This records your decision and sends once through the configured provider.')) return;
  if (btn) btn.disabled = true;
  try {
    const data = await postJson('/api/outreach/' + encodeURIComponent(id) + '/send-now');
    if (data.status === 'accepted') {
      let msg = 'Provider accepted the message. Delivery is not confirmed.';
      if (data.note) msg += ' ' + data.note;
      if (data.mirror_cleanup_needed) msg += ' Gmail mirror cleanup is pending and will retry on sync.';
      alert(msg);
    } else if (data.status === 'already_sent') {
      alert('Already sent/accepted previously. Not resent.');
    } else {
      alert('Send result: ' + (data.status || 'unknown') + (data.error ? ' — ' + data.error : ''));
    }
    location.reload();
  } catch (e) { alert('Error: ' + e.message); if (btn) btn.disabled = false; }
}

async function sendAllReady(btn) {
  if (!confirm('Send all ready drafts up to today\'s cap? Each is sent once; accepted is not delivery.')) return;
  btn.disabled = true;
  try {
    const data = await postJson('/api/outreach/send-all');
    let msg = 'Accepted ' + (data.accepted_count || 0) + ' of ' + (data.attempted || 0) + ' attempted.';
    if (data.stopped_reason) msg += ' Stopped: ' + data.stopped_reason + '.';
    msg += ' Accepted ≠ delivered.';
    alert(msg);
    location.reload();
  } catch (e) { alert('Error: ' + e.message); btn.disabled = false; }
}

async function rejectDraft(id) {
  if (!confirm('Skip / reject this draft?')) return;
  try {
    await postJson('/api/outreach/' + encodeURIComponent(id) + '/reject');
    alert('Rejected.');
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
}

function viewDraft(id) {
  location.href = '/outreach/' + encodeURIComponent(id);
}

async function qualifyBiz(id) {
  try {
    const data = await postJson('/api/qualify/' + encodeURIComponent(id));
    alert(data.accepted ? 'Qualified.' : ('Rejected: ' + (data.reason || 'not suitable')));
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
}
</script>
</body>
</html>
""".replace("__STYLE__", STYLE)


LOGIN_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Sign in — Small-Business Audit</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f3f4f6; margin: 0; padding: 48px 16px; color: #111827; }
  .card { max-width: 420px; margin: auto; background: #fff; border-radius: 10px; padding: 24px; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }
  h1 { font-size: 1.2rem; margin-top: 0; color: #0f1b2d; }
  p { font-size: 0.9rem; color: #4b5563; }
  input[type=password] { width: 100%; padding: 10px; border: 1px solid #d1d5db; border-radius: 6px; margin: 8px 0 14px; box-sizing: border-box; }
  button { background: #0f1b2d; color: #fff; border: none; padding: 10px 16px; border-radius: 6px; font-weight: 600; cursor: pointer; }
  .error { background: #fee2e2; color: #991b1b; padding: 10px 12px; border-radius: 6px; margin-bottom: 14px; font-size: 0.85rem; }
</style>
</head>
<body>
  <div class="card">
    <h1>Small-Business Audit — Sign in</h1>
    <p>LAN access requires the dashboard token from <code>AUDIT_DASHBOARD_TOKEN</code> (when valid) or the generated <code>private/.dashboard_token</code>.</p>
    {% if error %}<div class="error">{{ error }}</div>{% endif %}
    <form method="post" action="{{ url_for('login') }}">
      <label for="token">Access token</label>
      <input id="token" name="token" type="password" autocomplete="off" required autofocus>
      <button type="submit">Sign in</button>
    </form>
  </div>
</body>
</html>
"""


DOSSIER_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{{ biz.name }} — Business Dossier</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>__STYLE__</style>
</head>
<body>
<header>
  <div>
    <h1>Business Dossier — {{ biz.name }}</h1>
    <p>Whitelisted, sanitized private view · status {{ biz.status }}</p>
  </div>
  <div>
    <a href="{{ url_for('business_dossier_export', business_id=biz.id, format='json') }}" class="btn btn-outline btn-small" style="text-decoration:none;">Export JSON</a>
    <a href="{{ url_for('business_dossier_export', business_id=biz.id, format='md') }}" class="btn btn-outline btn-small" style="text-decoration:none;">Export Markdown</a>
    <a href="{{ url_for('index') }}" class="btn btn-outline btn-small" style="text-decoration:none;">← Dashboard</a>
  </div>
</header>
<div class="container">
  <div class="card">
    <div class="card-header"><h2>Profile &amp; Contact Source</h2><span class="muted">Updated {{ biz.updated_at }}</span></div>
    <div class="grid2">
      <div class="kv">
        <h3>Business</h3>
        <p><strong>{{ biz.name }}</strong></p>
        <p><a href="{{ biz.website }}" target="_blank" rel="noopener noreferrer">{{ biz.website }}</a></p>
        <p>{{ biz.industry or '' }} · {{ biz.city or '' }}{% if biz.city and biz.country %}, {% endif %}{{ biz.country or '' }}</p>
        <p>Status: <span class="badge badge-draft">{{ biz.status }}</span></p>
        <p>Source: {{ biz.source or '' }}{% if biz.source_url %} (<a href="{{ biz.source_url }}" target="_blank" rel="noopener noreferrer">source</a>){% endif %}</p>
        <p class="muted">Created {{ biz.created_at }}</p>
      </div>
      <div class="kv">
        <h3>Qualification &amp; Contact</h3>
        <p>Confidence: {{ biz.qualification_confidence or 'not recorded' }}</p>
        <p>Reason: {{ biz.qualification_reason or biz.rejected_reason or '—' }}</p>
        <p>Public contact channel: {{ biz.contact_channel or 'none recorded' }}</p>
        <p>Contact source: {{ biz.contact_channel_source or '—' }} · verified: {{ 'yes' if biz.contact_channel_verified else 'no' }}</p>
        <p>Size evidence: {{ biz.size_evidence or '—' }}</p>
        <p>Size uncertainty: {{ biz.size_uncertainty or '—' }}</p>
      </div>
      <div class="kv">
        <h3>Snapshot / Review</h3>
        {% if snapshot %}
        <p>Snapshot date: {{ snapshot.reviewed_at or snapshot.created_at }}</p>
        <p>Snapshot id: {{ snapshot.id }} · schema {{ snapshot.schema_version or '' }}</p>
        <p>Content SHA-256: <span class="muted">{{ snapshot.content_sha256 or '' }}</span></p>
        {% else %}
        <p>Snapshot date: not yet captured (immutable audit snapshot is created at successful Stage E completion)</p>
        {% endif %}
        {% if latest_research %}
        <p>Latest research: {{ latest_research.status }} · ended {{ latest_research.ended_at or latest_research.started_at }} · {{ latest_research.pages_inspected }} pages</p>
        {% endif %}
      </div>
    </div>
  </div>

  <div class="card">
    <div class="card-header"><h2>Contacts &amp; Sources</h2></div>
    {% if contacts %}
    <table>
      <thead><tr><th>Name</th><th>Role</th><th>Channel</th><th>Value</th><th>Source</th><th>Verified</th></tr></thead>
      <tbody>
      {% for c in contacts %}
      <tr><td>{{ c.name or '' }}</td><td>{{ c.role or '' }}</td><td>{{ c.channel or '' }}</td><td>{{ c.value or '' }}</td><td class="muted">{{ c.source or '' }} {{ c.source_url or '' }}</td><td>{{ 'yes' if c.verified else 'no' }}</td></tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}<div class="empty">No contacts recorded.</div>{% endif %}
    {% if sources %}
    <table>
      <thead><tr><th>Source</th><th>URL</th><th>Fact</th><th>Retrieved</th></tr></thead>
      <tbody>
      {% for s in sources %}
      <tr><td>{{ s.source }}</td><td class="muted">{{ s.source_url or '' }}</td><td>{{ s.fact or '' }}</td><td class="muted">{{ s.retrieved_at }}</td></tr>
      {% endfor %}
      </tbody>
    </table>
    {% endif %}
  </div>

  <div class="card">
    <div class="card-header"><h2>Evidence (links &amp; quotes)</h2><span class="muted">{{ evidence|length }} item(s)</span></div>
    {% if evidence %}
    <table>
      <thead><tr><th>Source URL</th><th>Section</th><th>Observation quote</th><th>Customer task</th><th>Label</th><th>Confidence</th><th>Captured</th></tr></thead>
      <tbody>
      {% for e in evidence %}
      <tr>
        <td class="muted"><a href="{{ e.source_url }}" target="_blank" rel="noopener noreferrer">{{ e.source_url }}</a></td>
        <td>{{ e.section or '' }}</td>
        <td>{{ e.observation }}</td>
        <td>{{ e.customer_task or '' }}</td>
        <td><span class="tag">{{ e.label }}</span></td>
        <td>{{ e.confidence or '' }}</td>
        <td class="muted">{{ e.created_at }}</td>
      </tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}<div class="empty">No evidence items recorded.</div>{% endif %}
  </div>

  <div class="card">
    <div class="card-header"><h2>Fixes, Review &amp; Recheck</h2><span class="muted">{{ fixes|length }} fix record(s) · approved {{ fixes|selectattr('status', 'equalto', 'approved')|list|length }}</span></div>
    {% if fixes %}
      {% for f in fixes %}
      <div class="fix">
        <h3>{{ f.problem }} <span class="tag {{ 'tag-ok' if f.status == 'approved' else 'tag-warn' }}">{{ f.status }}</span></h3>
        <p><strong>Proposed change:</strong> {{ f.proposed_change }}</p>
        <p><strong>Location:</strong> {{ f.location }}</p>
        <p><strong>Customer needs:</strong> {{ f.customer_needs }}</p>
        <p><strong>Current difficulty:</strong> {{ f.current_difficulty }}</p>
        <p><strong>Finished result:</strong> {{ f.finished_result }}</p>
        <p><strong>Owner verification:</strong> {{ f.owner_verification or '—' }}</p>
        {% if f.alternative %}<p><strong>Alternative:</strong> {{ f.alternative }}</p>{% endif %}
        {% if f.rejection_reason %}<p><strong>Rejection reason:</strong> {{ f.rejection_reason }}</p>{% endif %}
        <p class="muted">Tools: implementable={{ 'yes' if f.implementable_with_existing_tools else 'no' }} · specialist={{ 'yes' if f.specialist_help_required else 'no' }} · paid={{ 'yes' if f.paid_software_required else 'no' }}</p>
        <p><strong>Review:</strong></p>
        {% if f.reviews %}
          {% for r in f.reviews %}
          <p class="muted"><span class="tag {{ 'tag-ok' if r.agrees else 'tag-bad' }}">{{ 'agrees' if r.agrees else 'challenges' }}</span> {{ r.reasoning }}{% if r.counter_evidence %} · counter-evidence: {{ r.counter_evidence }}{% endif %} · {{ r.created_at }}</p>
          {% endfor %}
        {% else %}<p class="muted">No review recorded.</p>{% endif %}
        <p><strong>Recheck:</strong></p>
        {% if f.rechecks %}
          {% for rc in f.rechecks %}
          <p class="muted"><span class="tag {{ 'tag-ok' if rc.conclusion == 'confirmed' else 'tag-bad' }}">{{ rc.conclusion }}</span> issue still exists: {{ 'yes' if rc.issue_still_exists else 'no' }} · {{ rc.page_url }}{% if rc.counter_evidence_found %} · {{ rc.counter_evidence_found }}{% endif %} · {{ rc.rechecked_at }}</p>
          {% endfor %}
        {% else %}<p class="muted">No recheck recorded.</p>{% endif %}
      </div>
      {% endfor %}
    {% else %}<div class="empty">No fix recommendations recorded.</div>{% endif %}
  </div>

  <div class="card">
    <div class="card-header"><h2>Drafts &amp; Actual Sent Email</h2></div>
    {% if drafts %}
      {% for d in drafts %}
      <div class="section">
        <p><strong>{{ d.subject }}</strong> <span class="tag">{{ d.status }}</span> <span class="tag">{{ d.kind }}</span></p>
        <p class="muted">To: {{ d.recipient or 'no recipient' }} · source: {{ d.recipient_source or '—' }} · Gmail mirror: {{ d.mirror_status }}{% if d.mirror_error %} ({{ d.mirror_error }}){% endif %}</p>
        <pre>{{ d.body }}</pre>
        {% if d.outbound %}
        <table>
          <thead><tr><th>Status</th><th>Source</th><th>Recipient</th><th>Subject</th><th>Body</th><th>Submitted</th><th>Accepted</th><th>Delivered</th><th>Provider ID</th><th>Error</th></tr></thead>
          <tbody>
          {% for o in d.outbound %}
          <tr>
            <td><span class="tag">{{ o.status }}</span></td>
            <td class="muted">{{ o.source or '' }}</td>
            <td class="muted">{{ o.recipient }}</td>
            <td>{{ o.subject }}</td>
            <td><pre>{{ o.body }}</pre></td>
            <td class="muted">{{ o.submitted_at or '' }}</td>
            <td class="muted">{{ o.accepted_at or '' }}</td>
            <td class="muted">{{ o.delivered_at or 'not confirmed' }}</td>
            <td class="muted">{{ o.provider_message_id or '' }}</td>
            <td class="muted">{{ o.error or '' }}</td>
          </tr>
          {% endfor %}
          </tbody>
        </table>
        {% else %}
        <p class="muted">No outbound message recorded for this draft (not sent).</p>
        {% endif %}
      </div>
      {% endfor %}
    {% else %}<div class="empty">No outreach drafts recorded.</div>{% endif %}
  </div>

  <div class="card">
    <div class="card-header"><h2>Generated Audit PDFs</h2><span class="muted">{{ pdfs|length }} version(s)</span></div>
    {% if pdfs %}
    <table>
      <thead><tr><th>Version</th><th>Status</th><th>File</th><th>Created</th><th>QA checked</th><th>Notes</th></tr></thead>
      <tbody>
      {% for p in pdfs %}
      <tr><td>v{{ p.version }}</td><td><span class="tag">{{ p.status }}</span></td><td class="muted">{{ p.file_name }}</td><td class="muted">{{ p.created_at }}</td><td class="muted">{{ p.quality_checked_at or '' }}</td><td class="muted">{{ p.notes or '' }}</td></tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}<div class="empty">No audit PDFs generated.</div>{% endif %}
  </div>

  <div class="card">
    <div class="card-header"><h2>Inbound Replies</h2><span class="muted">{{ inbound|length }} message(s)</span></div>
    {% if inbound %}
      {% for m in inbound %}
      <div class="section">
        <p><strong>{{ m.subject or '(no subject)' }}</strong> <span class="tag">{{ m.classification or 'unclassified' }}</span> <span class="tag">{{ m.classification_confidence or '' }}</span>{% if m.manual_review %}<span class="tag tag-warn">manual review</span>{% endif %}</p>
        <p class="muted">From: {{ m.sender }} · received {{ m.received_at }}</p>
        {% if m.classification_reasoning %}<p class="muted">Reasoning: {{ m.classification_reasoning }}</p>{% endif %}
        <pre>{{ m.body }}</pre>
        {% if m.raw_headers %}<details><summary class="muted">Raw headers</summary><pre>{{ m.raw_headers }}</pre></details>{% endif %}
      </div>
      {% endfor %}
    {% else %}<div class="empty">No inbound replies recorded.</div>{% endif %}
  </div>

  <div class="card">
    <div class="card-header"><h2>Impact Events</h2><span class="muted">{{ impact|length }} event(s)</span></div>
    {% if impact %}
    <table>
      <thead><tr><th>Type</th><th>Source</th><th>Note</th><th>Occurred</th><th>Inbound</th><th>Outbound</th></tr></thead>
      <tbody>
      {% for i in impact %}
      <tr><td><span class="tag">{{ i.event_type }}</span></td><td>{{ i.source }}</td><td>{{ i.note or '' }}</td><td class="muted">{{ i.occurred_at }}</td><td class="muted">{{ i.inbound_message_id or '' }}</td><td class="muted">{{ i.outbound_message_id or '' }}</td></tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}<div class="empty">No impact events recorded yet.</div>{% endif %}
    <form id="impact-tag-form" method="post" action="/api/business/{{ biz.id }}/impact-tag" style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap;">
      <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
      <input name="event_type" value="manual_tag" aria-label="Impact tag type" style="max-width:180px;">
      <input name="note" placeholder="Manual impact tag note" aria-label="Manual impact tag note" required style="min-width:240px;">
      <button type="submit" class="btn btn-small">Add manual tag</button>
    </form>
    <script>
    (function () {
      var form = document.getElementById("impact-tag-form");
      if (!form) return;
      form.addEventListener("submit", function (ev) {
        ev.preventDefault();
        var data = new FormData(form);
        fetch(form.action, {method: "POST", body: data, credentials: "same-origin"})
          .then(function (r) { return r.json(); })
          .then(function (d) { if (d && d.id) { window.location.reload(); } })
          .catch(function () {});
      });
    })();
    </script>
  </div>

  <div class="card">
    <div class="card-header"><h2>Recent Business Events</h2></div>
    {% if events %}
    <table>
      <thead><tr><th>Time</th><th>Event</th><th>Detail</th></tr></thead>
      <tbody>
      {% for e in events %}
      <tr><td class="muted">{{ e.created_at }}</td><td>{{ e.event_type }}</td><td>{{ e.message }}</td></tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}<div class="empty">No business events recorded.</div>{% endif %}
  </div>
</div>
</body>
</html>
""".replace("__STYLE__", STYLE)


def create_app() -> Flask:
    flask_app = Flask(__name__)
    secret_file = CONFIG.private_dir / ".dashboard_secret"
    if secret_file.exists():
        try:
            secret = secret_file.read_text().strip()
        except Exception:
            secret = ""
    else:
        secret = ""
    if not secret:
        secret = _load_or_create_secret(
            ".dashboard_secret", lambda: secrets.token_hex(32)
        )
    flask_app.secret_key = secret
    flask_app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=False,  # localhost HTTP; use HTTPS reverse proxy for LAN if needed
        MAX_CONTENT_LENGTH=1024 * 1024,
    )

    def _token_matches(candidate: Optional[str]) -> bool:
        if not candidate:
            return False
        return hmac.compare_digest(str(candidate), dashboard_token())

    def _is_api() -> bool:
        return request.path.startswith("/api/")

    @flask_app.before_request
    def _authenticate():
        if request.path in ("/login", "/healthz"):
            return None
        if request.path.startswith("/static/"):
            return None
        supplied = (
            request.headers.get("X-Dashboard-Token")
            or request.args.get("token")
            or request.form.get("token")
        )
        if supplied and _token_matches(supplied):
            session["authenticated"] = True
            session.permanent = False
            _csrf_token()
            if request.method == "GET" and request.args.get("token"):
                # Strip the token from the address bar after establishing session.
                return redirect(request.path)
        if not session.get("authenticated") and _loopback_auto_auth_enabled():
            session["authenticated"] = True
            session.permanent = False
            _csrf_token()
        if not session.get("authenticated"):
            if _is_api():
                return jsonify({"error": "authentication required"}), 401
            return redirect(url_for("login", next=request.path))
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if request.path != "/login":
                supplied_csrf = (
                    request.headers.get("X-CSRF-Token")
                    or request.form.get("csrf_token")
                )
                expected = session.get("_csrf_token")
                if not expected or not supplied_csrf or not hmac.compare_digest(
                    str(supplied_csrf), str(expected)
                ):
                    if _is_api():
                        return jsonify({"error": "CSRF validation failed"}), 403
                    abort(403)
        return None

    @flask_app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "connect-src 'self'; base-uri 'self'; form-action 'self'",
        )
        if request.path != "/healthz":
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @flask_app.route("/healthz")
    def healthz():
        return jsonify({"ok": True, "service": "small-business-audit-dashboard"})

    @flask_app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.method == "POST":
            candidate = request.form.get("token", "")
            if _token_matches(candidate):
                session.clear()
                session["authenticated"] = True
                _csrf_token()
                return redirect(url_for("index"))
            error = "Invalid access token."
        return render_template_string(LOGIN_HTML, error=error), (401 if error else 200)

    @flask_app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        return redirect(url_for("login"))

    def _enrich_drafts(drafts: list[dict]) -> list[dict]:
        enriched = []
        for d in drafts:
            biz = repositories.get_business(d["business_id"])
            body = d.get("body") or ""
            mirror_status = d.get("mirror_status") or "not mirrored"
            mirror_error = _safe_text(d.get("mirror_error") or "", 140)
            enriched.append({
                "id": d["id"],
                "business_id": d["business_id"],
                "business_name": _safe_text(
                    biz["name"] if biz else d["business_id"], 200
                ),
                "kind": _safe_text(d.get("kind") or "initial", 40),
                "status": _safe_text(d.get("status") or "", 40),
                "subject": _safe_text(d["subject"], 300),
                "recipient": _safe_text(d.get("recipient") or "", 240),
                "recipient_source": _safe_text(d.get("recipient_source") or "", 80),
                "send_status": _safe_text(d.get("send_status") or "", 40),
                "body_preview": _safe_text(body[:180], 180) + ("…" if len(body) > 180 else ""),
                "mirror_status": _safe_text(mirror_status, 80),
                "mirror_error": mirror_error,
            })
        return enriched

    def _request_panel() -> dict:
        today = today_start_iso()
        usage = repositories.get_ai_request_counts_today(today)
        stage_rows = repositories.get_ai_requests_by_stage_status(today)
        circuits = repositories.get_ai_circuit_state()
        attempts = repositories.get_recent_ai_attempts(20)
        last_429 = usage.get("last_429")
        safe_last_429 = None
        if last_429:
            safe_last_429 = {
                key: _safe_text(last_429.get(key), 160) if isinstance(last_429.get(key), str)
                else last_429.get(key)
                for key in (
                    "started_at", "stage", "provider", "model",
                    "http_status", "retry_after", "status",
                )
            }
        safe_circuits = [{
            "provider": c.get("provider") or "",
            "model": c.get("model") or "",
            "is_open": bool(c.get("is_open")),
            "open_until": c.get("open_until") or "",
            "http_status": c.get("http_status"),
            "reason": _safe_text(c.get("reason") or "", 160),
            "updated_at": c.get("updated_at") or "",
        } for c in circuits]
        safe_attempts = [{
            "started_at": a.get("started_at") or "",
            "finished_at": a.get("finished_at") or "",
            "stage": a.get("stage") or "",
            "status": a.get("status") or "",
            "http_status": a.get("http_status"),
            "attempt_no": a.get("attempt_no") or 1,
            "provider": a.get("provider") or "",
            "model": a.get("model") or "",
            "tokens_in": a.get("tokens_in") or 0,
            "tokens_out": a.get("tokens_out") or 0,
            "cost_usd": a.get("cost_usd") or 0.0,
            "duration_ms": a.get("duration_ms"),
            "error_type": a.get("error_type") or "",
            "error_message": _safe_text(a.get("error_message") or "", 180),
        } for a in attempts]
        safe_usage = {
            "requests_counted": int(usage.get("requests_counted") or 0),
            "by_status": {
                _safe_text(k, 40): int(v or 0)
                for k, v in (usage.get("by_status") or {}).items()
            },
            "tokens_in": int(usage.get("tokens_in") or 0),
            "tokens_out": int(usage.get("tokens_out") or 0),
            "cost_usd": float(usage.get("cost_usd") or 0.0),
        }
        return {
            "usage": safe_usage,
            "stage_rows": stage_rows,
            "safe_last_429": safe_last_429,
            "safe_circuits": safe_circuits,
            "safe_attempts": safe_attempts,
        }

    @flask_app.route("/")
    def index():
        counts = repositories.get_dashboard_counts()
        ready = _enrich_drafts(list_ready_drafts())
        discoveries = repositories.get_businesses_by_status("new")[:10]
        events = [{
            "created_at": e.get("created_at") or "",
            "event_type": e.get("event_type") or "",
            "message": _safe_text(e.get("message") or "", 260),
        } for e in repositories.get_recent_events(15)]
        panel = _request_panel()
        queue_counts = repositories.get_audit_job_counts()
        jobs = repositories.get_audit_jobs(limit=20)
        businesses = {b["id"]: b["name"] for b in repositories.get_all_businesses()}
        safe_jobs = [{
            "id": j.get("id") or "",
            "business_id": j.get("business_id") or "",
            "business_name": businesses.get(j.get("business_id"), j.get("business_id") or ""),
            "status": j.get("status") or "",
            "stage": j.get("stage") or "",
            "attempts": j.get("attempts") or 0,
            "available_at": j.get("available_at") or "",
            "error": _safe_text(j.get("error") or "", 180),
            "updated_at": j.get("updated_at") or "",
        } for j in jobs]
        daily_cap = int(CONFIG.max_outreach_per_day)
        sent_today = count_sent_today()
        remaining_slots = max(0, daily_cap - sent_today) if daily_cap > 0 else None
        token = _csrf_token()
        lan_exposed = not _is_loopback_host(CONFIG.dashboard_host)
        return render_template_string(
            BASE_HTML,
            counts=counts,
            ready_drafts=ready,
            discoveries=discoveries,
            events=events,
            csrf_token=token,
            lan_exposed=lan_exposed,
            loopback_no_auth=_loopback_auto_auth_enabled(),
            dashboard_host=CONFIG.dashboard_host,
            request_usage=panel["usage"],
            stage_rows=panel["stage_rows"],
            safe_last_429=panel["safe_last_429"],
            safe_circuits=panel["safe_circuits"],
            safe_attempts=panel["safe_attempts"],
            ai_daily_cap=int(CONFIG.ai_daily_request_limit),
            ai_per_business_cap=int(CONFIG.ai_max_requests_per_business),
            next_reset=next_reset_iso(),
            queue_counts=queue_counts,
            safe_jobs=safe_jobs,
            daily_cap=daily_cap,
            cold_cap=int(CONFIG.max_cold_outreach_per_day),
            sent_today=sent_today,
            remaining_slots=remaining_slots,
        )

    @flask_app.route("/business/<business_id>")
    def business_dossier(business_id):
        try:
            raw_dossier = build_dossier(business_id)
        except ValueError:
            return "Business not found", 404
        raw_biz = raw_dossier["business"]
        biz = {
            "id": _safe_text(raw_biz.get("id"), 80),
            "name": _safe_text(raw_biz.get("name"), 200),
            "website": _safe_url(raw_biz.get("website"), 400),
            "industry": _safe_text(raw_biz.get("industry"), 120),
            "city": _safe_text(raw_biz.get("city"), 120),
            "country": _safe_text(raw_biz.get("country"), 120),
            "status": _safe_text(raw_biz.get("status"), 60),
            "source": _safe_text(raw_biz.get("source"), 120),
            "source_url": _safe_url(raw_biz.get("source_url"), 400),
            "qualification_confidence": _safe_text(raw_biz.get("qualification_confidence"), 40),
            "qualification_reason": _safe_text(raw_biz.get("qualification_reason"), 500),
            "rejected_reason": _safe_text(raw_biz.get("rejected_reason"), 500),
            "contact_channel": _safe_text(raw_biz.get("contact_channel"), 240),
            "contact_channel_source": _safe_text(raw_biz.get("contact_channel_source"), 120),
            "contact_channel_verified": bool(raw_biz.get("contact_channel_verified")),
            "size_evidence": _safe_text(raw_biz.get("size_evidence"), 500),
            "size_uncertainty": _safe_text(raw_biz.get("size_uncertainty"), 500),
            "created_at": _safe_text(raw_biz.get("created_at"), 60),
            "updated_at": _safe_text(raw_biz.get("updated_at"), 60),
        }
        contacts = [{
            "name": _safe_text(c.get("name"), 160),
            "role": _safe_text(c.get("role"), 160),
            "channel": _safe_text(c.get("channel"), 40),
            "value": _safe_text(c.get("value"), 240),
            "source": _safe_text(c.get("source"), 120),
            "source_url": _safe_url(c.get("source_url"), 400),
            "verified": bool(c.get("verified")),
        } for c in raw_dossier.get("contacts") or []]
        sources = [{
            "source": _safe_text(s.get("source"), 120),
            "source_url": _safe_url(s.get("source_url"), 400),
            "fact": _safe_text(s.get("fact"), 500),
            "retrieved_at": _safe_text(s.get("retrieved_at"), 60),
        } for s in raw_dossier.get("sources") or []]
        evidence = [{
            "source_url": _safe_url(e.get("source_url"), 400),
            "section": _safe_text(e.get("section"), 160),
            "observation": _safe_text(e.get("observation"), 1200),
            "customer_task": _safe_text(e.get("customer_task"), 300),
            "label": _safe_text(e.get("label"), 40),
            "confidence": _safe_text(e.get("confidence"), 40),
            "created_at": _safe_text(e.get("created_at"), 60),
        } for e in raw_dossier.get("evidence") or []]
        fixes = []
        for f in raw_dossier.get("fixes") or []:
            fixes.append({
                "id": f["id"],
                "problem": _safe_text(f.get("problem"), 600),
                "customer_needs": _safe_text(f.get("customer_needs"), 600),
                "current_difficulty": _safe_text(f.get("current_difficulty"), 600),
                "proposed_change": _safe_multiline(f.get("proposed_change"), 1200),
                "location": _safe_text(f.get("location"), 300),
                "finished_result": _safe_text(f.get("finished_result"), 600),
                "implementable_with_existing_tools": bool(f.get("implementable_with_existing_tools")),
                "specialist_help_required": bool(f.get("specialist_help_required")),
                "paid_software_required": bool(f.get("paid_software_required")),
                "owner_verification": _safe_text(f.get("owner_verification"), 400),
                "alternative": _safe_text(f.get("alternative"), 600),
                "status": _safe_text(f.get("status"), 40),
                "rejection_reason": _safe_text(f.get("rejection_reason") or "", 300),
                "reviews": [{
                    "reviewer_model": _safe_text(r.get("reviewer_model"), 120),
                    "agrees": bool(r.get("agrees")),
                    "reasoning": _safe_text(r.get("reasoning") or "", 600),
                    "counter_evidence": _safe_text(r.get("counter_evidence") or "", 600),
                    "recommendation_valid": bool(r.get("recommendation_valid")),
                    "proportionate": bool(r.get("proportionate")),
                    "evidence_strong_enough": bool(r.get("evidence_strong_enough")),
                    "created_at": _safe_text(r.get("created_at"), 60),
                } for r in f.get("reviews") or []],
                "rechecks": [{
                    "page_url": _safe_url(rc.get("page_url"), 400),
                    "issue_still_exists": bool(rc.get("issue_still_exists")),
                    "counter_evidence_found": _safe_text(rc.get("counter_evidence_found") or "", 600),
                    "conclusion": _safe_text(rc.get("conclusion"), 60),
                    "rechecked_at": _safe_text(rc.get("rechecked_at"), 60),
                } for rc in f.get("rechecks") or []],
            })
        drafts = []
        for d in raw_dossier.get("drafts") or []:
            outbound = []
            for o in d.get("outbound") or []:
                outbound.append({
                    "recipient": _safe_text(o.get("recipient"), 240),
                    "sender": _safe_text(o.get("sender"), 240),
                    "subject": _safe_text(o.get("subject"), 300),
                    "body": _safe_multiline(o.get("body") or "", 4000),
                    "status": _safe_text(o.get("status"), 40),
                    "source": _safe_text(o.get("source") or "smtp", 40),
                    "provider_message_id": _safe_text(o.get("provider_message_id"), 240),
                    "submitted_at": _safe_text(o.get("submitted_at"), 60),
                    "accepted_at": _safe_text(o.get("accepted_at"), 60),
                    "delivered_at": _safe_text(o.get("delivered_at"), 60),
                    "error": _safe_text(o.get("error") or "", 240),
                })
            drafts.append({
                "id": d["id"],
                "kind": _safe_text(d.get("kind") or "initial", 40),
                "status": _safe_text(d.get("status"), 40),
                "recipient": _safe_text(d.get("recipient"), 240),
                "recipient_source": _safe_text(d.get("recipient_source"), 80),
                "subject": _safe_text(d.get("subject"), 300),
                "body": _safe_multiline(d.get("body") or "", 6000),
                "mirror_status": _safe_text(d.get("mirror_status") or "not mirrored", 80),
                "mirror_error": _safe_text(d.get("mirror_error") or "", 180),
                "outbound": outbound,
            })
        pdfs = [{
            "version": p.get("version") or 1,
            "status": _safe_text(p.get("status"), 40),
            "file_name": _safe_text(Path(p.get("file_path") or "").name, 200),
            "created_at": _safe_text(p.get("created_at"), 60),
            "quality_checked_at": _safe_text(p.get("quality_checked_at"), 60),
            "notes": _safe_text(p.get("notes") or "", 240),
        } for p in raw_dossier.get("pdfs") or []]
        inbound = [{
            "sender": _safe_text(m.get("sender"), 240),
            "subject": _safe_text(m.get("subject"), 300),
            "body": _safe_multiline(m.get("body") or "", 4000),
            "raw_headers": _safe_multiline(m.get("raw_headers") or "", 4000),
            "received_at": _safe_text(m.get("received_at"), 60),
            "classification": _safe_text(m.get("classification"), 60),
            "classification_confidence": _safe_text(m.get("classification_confidence"), 40),
            "classification_reasoning": _safe_text(m.get("classification_reasoning") or "", 400),
            "manual_review": bool(m.get("manual_review")),
        } for m in raw_dossier.get("replies") or []]
        impact = [{
            "event_type": _safe_text(i.get("event_type"), 80),
            "source": _safe_text(i.get("source"), 80),
            "note": _safe_text(i.get("note") or "", 400),
            "occurred_at": _safe_text(i.get("occurred_at"), 60),
            "inbound_message_id": _safe_text(i.get("inbound_message_id"), 120),
            "outbound_message_id": _safe_text(i.get("outbound_message_id"), 120),
        } for i in raw_dossier.get("impact_events") or []]
        raw_snapshot = raw_dossier.get("snapshot")
        snapshot = None
        if raw_snapshot:
            snapshot = {
                "id": _safe_text(raw_snapshot.get("id"), 120),
                "schema_version": _safe_text(raw_snapshot.get("schema_version"), 40),
                "content_sha256": _safe_text(raw_snapshot.get("content_sha256"), 120),
                "created_at": _safe_text(raw_snapshot.get("created_at"), 60),
                "reviewed_at": _safe_text(raw_snapshot.get("reviewed_at"), 60),
            }
        raw_research = raw_dossier.get("latest_research")
        latest_research = None
        if raw_research:
            latest_research = {
                "status": _safe_text(raw_research.get("status"), 40),
                "started_at": _safe_text(raw_research.get("started_at"), 60),
                "ended_at": _safe_text(raw_research.get("ended_at"), 60),
                "pages_inspected": int(raw_research.get("pages_inspected") or 0),
                "error": _safe_text(raw_research.get("error") or "", 240),
            }
        events = [{
            "created_at": _safe_text(e.get("created_at"), 60),
            "event_type": _safe_text(e.get("event_type"), 80),
            "message": _safe_text(e.get("message") or "", 300),
        } for e in (raw_dossier.get("events") or [])[:25]]
        return render_template_string(
            DOSSIER_HTML,
            biz=biz,
            contacts=contacts,
            sources=sources,
            evidence=evidence,
            fixes=fixes,
            drafts=drafts,
            pdfs=pdfs,
            inbound=inbound,
            impact=impact,
            snapshot=snapshot,
            latest_research=latest_research,
            events=events,
            review_date=_safe_text(raw_dossier.get("review_date"), 60),
            csrf_token=_csrf_token(),
        )

    @flask_app.route("/business/<business_id>/export")
    def business_dossier_export(business_id):
        fmt = request.args.get("format", "json").lower()
        try:
            path = export_dossier(business_id, fmt=fmt)
        except ValueError as exc:
            return jsonify({"error": _safe_text(exc)}), 400
        return send_file(
            str(path),
            as_attachment=True,
            download_name=path.name,
        )

    @flask_app.route("/api/business/<business_id>/impact-tag", methods=["POST"])
    def api_impact_tag(business_id):
        if not repositories.get_business(business_id):
            return jsonify({"error": "not found"}), 404
        payload = request.get_json(silent=True) or {}
        note = payload.get("note") or request.form.get("note") or ""
        event_type = payload.get("event_type") or request.form.get("event_type") or "manual_tag"
        try:
            event_id = add_manual_impact_tag(
                business_id, note, event_type=event_type
            )
        except ValueError as exc:
            return jsonify({"error": _safe_text(exc)}), 400
        return jsonify({
            "status": "recorded",
            "id": event_id,
            "source": "manual",
        })

    @flask_app.route("/api/sync-inbox", methods=["POST"])
    def api_sync_inbox():
        try:
            result = sync_inbox()
        except Exception as exc:
            return jsonify({"error": _safe_text(exc)}), 500
        return jsonify(result)

    @flask_app.route("/api/sync-gmail", methods=["POST"])
    def api_sync_gmail():
        try:
            sent = sync_sent_messages()
        except Exception as exc:
            sent = {"status": "error", "error": _safe_text(exc)}
        if isinstance(sent, dict) and sent.get("error"):
            sent = {**sent, "error": _safe_text(sent["error"], 240)}
        try:
            inbox = sync_inbox()
        except Exception as exc:
            inbox = {"status": "error", "error": _safe_text(exc)}
        if isinstance(inbox, dict) and inbox.get("error"):
            inbox = {**inbox, "error": _safe_text(inbox["error"], 240)}
        return jsonify({"sent": sent, "inbox": inbox})

    @flask_app.route("/api/discover", methods=["POST"])
    def api_discover():
        try:
            candidates = discover()
            created = ingest_candidates(candidates)
        except Exception as exc:
            return jsonify({"error": _safe_text(exc)}), 500
        return jsonify({
            "candidates_found": len(candidates),
            "created": len(created),
            "candidate_ids": created,
        })

    @flask_app.route("/api/run-daily", methods=["POST"])
    def api_run_daily():
        try:
            scheduler = AutomationScheduler()
            result = scheduler.run_daily(trigger="web")
        except Exception as exc:
            return jsonify({"error": _safe_text(exc)}), 500
        return jsonify(result)

    @flask_app.route("/api/outreach/<outreach_id>/approve", methods=["POST"])
    def api_approve(outreach_id):
        if not repositories.get_outreach_draft_by_id(outreach_id):
            return jsonify({"error": "draft not found"}), 404
        try:
            approve_draft(outreach_id, decided_by="web-user")
        except Exception as exc:
            return jsonify({"error": _safe_text(exc)}), 400
        return jsonify({
            "status": "approved",
            "sent": False,
            "note": "Approved — not sent. Use Send when ready.",
        })

    @flask_app.route("/api/outreach/<outreach_id>/reject", methods=["POST"])
    def api_reject(outreach_id):
        if not repositories.get_outreach_draft_by_id(outreach_id):
            return jsonify({"error": "draft not found"}), 404
        try:
            reject_draft(outreach_id, decided_by="web-user")
        except Exception as exc:
            return jsonify({"error": _safe_text(exc)}), 400
        return jsonify({"status": "rejected"})

    def _sanitize_send_result(result: dict) -> dict:
        clean = dict(result)
        if clean.get("error"):
            clean["error"] = _safe_text(clean["error"], 240)
        if isinstance(clean.get("results"), list):
            clean["results"] = [
                {**r, "error": _safe_text(r.get("error"), 240)} if r.get("error") else dict(r)
                for r in clean["results"] if isinstance(r, dict)
            ]
        return clean

    @flask_app.route("/api/outreach/<outreach_id>/send-now", methods=["POST"])
    def api_send_now(outreach_id):
        if not repositories.get_outreach_draft_by_id(outreach_id):
            return jsonify({"error": "draft not found"}), 404
        try:
            result = send_draft_now(outreach_id, decided_by="web-user")
        except ValueError as exc:
            return jsonify({"status": "blocked", "error": _safe_text(exc)}), 400
        except Exception as exc:
            return jsonify({"status": "failed", "error": _safe_text(exc)}), 500
        clean = _sanitize_send_result(result)
        http_status = 502 if clean.get("status") == "failed" else 200
        return jsonify(clean), http_status

    @flask_app.route("/api/outreach/send-all", methods=["POST"])
    def api_send_all():
        try:
            result = send_all_ready(decided_by="web-user")
        except Exception as exc:
            return jsonify({"status": "failed", "error": _safe_text(exc)}), 500
        clean = _sanitize_send_result(result)
        http_status = 502 if clean.get("stopped_reason") == "failed" else 200
        return jsonify(clean), http_status

    @flask_app.route("/api/outreach/<outreach_id>/send", methods=["POST"])
    def api_send(outreach_id):
        if not repositories.get_outreach_draft_by_id(outreach_id):
            return jsonify({"error": "draft not found"}), 404
        try:
            result = send_approved_draft(outreach_id)
        except ValueError as exc:
            return jsonify({"status": "blocked", "error": _safe_text(exc)}), 400
        except Exception as exc:
            return jsonify({"status": "failed", "error": _safe_text(exc)}), 500
        clean = _sanitize_send_result(result)
        http_status = 502 if clean.get("status") == "failed" else 200
        return jsonify(clean), http_status

    @flask_app.route("/api/qualify/<business_id>", methods=["POST"])
    def api_qualify(business_id):
        biz = repositories.get_business(business_id)
        if not biz:
            return jsonify({"error": "not found"}), 404
        try:
            q = qualify(business_id, fetch_homepage=True)
        except Exception as exc:
            return jsonify({"error": _safe_text(exc)}), 500
        return jsonify({
            "accepted": q.accepted,
            "reason": _safe_text(q.reason, 300),
            "confidence": q.confidence,
        })

    @flask_app.route("/outreach/<outreach_id>")
    def view_outreach(outreach_id):
        d = repositories.get_outreach_draft_by_id(outreach_id)
        if not d:
            return "Draft not found", 404
        biz = repositories.get_business(d["business_id"])
        sender = CONFIG.email_address or "(sender not configured)"
        recipient = d.get("recipient") or "(no recipient resolved)"
        token = _csrf_token()
        return render_template_string("""
        <!DOCTYPE html>
        <html lang="en"><head><meta charset="utf-8"><title>Review Draft</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>body{font-family:system-ui,sans-serif;background:#f3f4f6;padding:24px} .card{background:#fff;border-radius:10px;padding:24px;max-width:760px;margin:auto;box-shadow:0 1px 3px rgba(0,0,0,0.1)} pre{background:#f8fafc;border:1px solid #e2e8f0;padding:14px;border-radius:6px;white-space:pre-wrap;word-break:break-word} .btns{margin-top:18px} .btn{padding:10px 20px;border:none;border-radius:6px;font-weight:600;cursor:pointer;margin-right:8px;text-decoration:none;display:inline-block} .send{background:#059669;color:#fff} .no{background:#dc2626;color:#fff} .back{background:#0f1b2d;color:#fff} .muted{color:#6b7280;font-size:0.85rem}</style></head>
        <body>
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;gap:12px">
            <div><strong style="font-size:1.1rem">{{ biz_name }}</strong><div class="muted">{{ subject }}</div></div>
            <div><a href="/business/{{ business_id }}" class="btn back">Dossier</a> <a href="/" class="btn back">← Back</a></div>
          </div>
          <div class="muted" style="margin-bottom:4px">Status: {{ status }} · Send status: {{ send_status }}</div>
          <div class="muted" style="margin-bottom:12px">To: {{ recipient }} · From: {{ sender }}</div>
          <pre>{{ body }}</pre>
          <div class="btns">
            {% if status in ('awaiting_approval', 'approved', 'ready_to_send') %}
              <button class="btn send" onclick="postAction('send-now')">Send Now (one click)</button>
            {% endif %}
            {% if status != 'sent' and status != 'rejected' %}
              <button class="btn no" onclick="postAction('reject')">Reject</button>
            {% endif %}
          </div>
        </div>
        <script>
        const CSRF_TOKEN = {{ csrf_token|tojson }};
        async function postAction(action) {
          const confirmMsg = action === 'send-now'
            ? 'Send this outreach email now? This records your decision and sends once.'
            : 'Reject this draft?';
          if (!confirm(confirmMsg)) return;
          const res = await fetch('/api/outreach/{{ id }}/' + action, {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-CSRF-Token': CSRF_TOKEN}
          });
          let data = {};
          try { data = await res.json(); } catch(e) {}
          if (!res.ok) { alert('Error: ' + (data.error || res.status)); return; }
          if (action === 'send-now') {
            let msg = 'Send result: ' + (data.status || 'unknown');
            if (data.error) msg += ' — ' + data.error;
            if (data.note) msg += ' ' + data.note;
            if (data.mirror_cleanup_needed) msg += ' Gmail mirror cleanup is pending and will retry on sync.';
            alert(msg);
          }
          location.href = '/';
        }
        </script>
        </body></html>
        """,
            biz_name=biz["name"] if biz else "",
            business_id=d["business_id"],
            subject=_safe_text(d["subject"], 300),
            body=_safe_multiline(d["body"], 8000),
            id=outreach_id,
            recipient=_safe_text(recipient, 240),
            sender=_safe_text(sender, 240),
            status=_safe_text(d.get("status") or "", 40),
            send_status=_safe_text(d.get("send_status") or "not sent", 40),
            csrf_token=token,
        )

    return flask_app


def run(host: Optional[str] = None, port: Optional[int] = None, debug: bool = False):
    bind_host = host if host is not None else CONFIG.dashboard_host
    bind_port = int(port if port is not None else CONFIG.dashboard_port)
    loopback_bind = _is_loopback_host(bind_host)
    if not loopback_bind:
        print(
            f"WARNING: dashboard binding to non-loopback address {bind_host}. "
            "Only do this on a trusted network; access token required."
        )
        # Ensure a real token exists for LAN mode without printing it.
        token_file = CONFIG.private_dir / ".dashboard_token"
        if not is_valid_dashboard_token(CONFIG.dashboard_token):
            dashboard_token()
            print(
                "Configured AUDIT_DASHBOARD_TOKEN is missing/invalid/unsafe; "
                f"using a generated token stored in {token_file} (do not share)."
            )
        else:
            print(
                "LAN access requires the valid configured AUDIT_DASHBOARD_TOKEN "
                "(do not share)."
            )
        print(f"Open http://{bind_host}:{bind_port}/ and sign in with the access token.")
    elif getattr(CONFIG, "dashboard_loopback_no_auth", True):
        print(
            f"Dashboard ready at http://{bind_host}:{bind_port}/ — local loopback "
            "access requires no login (CSRF still enforced)."
        )
    else:
        print(
            f"Dashboard ready at http://{bind_host}:{bind_port}/ — sign in with the "
            "configured access token."
        )
    print("Press Ctrl+C to stop.")
    flask_app = create_app()
    flask_app.run(host=bind_host, port=bind_port, debug=debug)
