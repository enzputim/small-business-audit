"""Web dashboard — local application UI for approving outreach drafts,
viewing discoveries, conversations, and running the daily cycle.

Defaults to http://127.0.0.1:5000 (localhost only). LAN exposure requires
explicit opt-in via AUDIT_DASHBOARD_HOST=0.0.0.0. All routes require a token;
all mutating actions are POST-only and CSRF-protected.

Approval and sending are separate explicit actions. Approving a draft records a
decision; it never sends. Sending requires a second explicit action and reports
honestly whether a provider accepted the message (delivery is not confirmed).
"""
from __future__ import annotations

import hmac
import secrets
from pathlib import Path
from typing import Optional

from flask import (
    Flask, abort, flash, jsonify, redirect, render_template_string, request,
    session, url_for,
)

from . import repositories
from .config import CONFIG
from .discovery import discover, ingest_candidates
from .qualification import qualify, qualify_all
from .outreach import (
    approve_draft, count_sent_today, draft_outreach, list_awaiting_approval,
    reject_draft, send_approved_draft, submit_for_approval,
)
from .conversations import sync_inbox
from .automation import AutomationScheduler


def _load_or_create_secret(filename: str, generator) -> str:
    CONFIG.private_dir.mkdir(parents=True, exist_ok=True)
    path = CONFIG.private_dir / filename
    try:
        if path.exists():
            value = path.read_text().strip()
            if value:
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
    """Return the configured or generated dashboard access token."""
    if CONFIG.dashboard_token:
        return CONFIG.dashboard_token
    return _load_or_create_secret(
        ".dashboard_token", lambda: secrets.token_urlsafe(32)
    )


def _csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


BASE_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Small-Business Audit — Control Panel</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  * { box-sizing: border-box; }
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; background: #f3f4f6; color: #111827; }
  header { background: #0f1b2d; color: #f4efe4; padding: 16px 24px; display: flex; justify-content: space-between; align-items: center; gap: 12px; }
  header h1 { margin: 0; font-size: 1.25rem; letter-spacing: 0.05em; }
  header p { margin: 4px 0 0; font-size: 0.85rem; color: #cfd6e2; }
  .container { max-width: 1100px; margin: 24px auto; padding: 0 20px; }
  .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin-bottom: 24px; }
  .stat { background: #fff; padding: 16px; border-radius: 10px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); border-top: 4px solid #d9a441; }
  .stat .num { font-size: 1.75rem; font-weight: 700; color: #0f1b2d; }
  .stat .lbl { font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.08em; color: #6b7280; margin-top: 4px; }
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
  table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
  th, td { padding: 10px 12px; text-align: left; border-bottom: 1px solid #e5e7eb; vertical-align: top; }
  th { background: #f9fafb; font-weight: 600; color: #374151; text-transform: uppercase; font-size: 0.7rem; letter-spacing: 0.05em; }
  tr:hover { background: #f9fafb; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 0.7rem; font-weight: 600; }
  .badge-draft { background: #fef3c7; color: #92400e; }
  .badge-approved { background: #d1fae5; color: #065f46; }
  .badge-sent { background: #bfdbfe; color: #1e40af; }
  .badge-rejected { background: #fee2e2; color: #991b1b; }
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
</style>
</head>
<body>
<header>
  <div>
    <h1>Small-Business Audit — Control Panel</h1>
    <p>Local dashboard · Approve and send outreach explicitly · nothing sends automatically</p>
  </div>
  <form method="post" action="{{ url_for('logout') }}" style="margin:0;">
    <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <button class="btn btn-outline btn-small" type="submit">Log out</button>
  </form>
</header>

<div class="container">
  {% if lan_exposed %}
  <div class="warning">Dashboard is bound to a non-loopback address ({{ dashboard_host }}). Anyone on that network who knows the access token can reach it.</div>
  {% endif %}
  {% with messages = get_flashed_messages(with_categories=true) %}
    {% if messages %}
      {% for category, message in messages %}
        <div class="flash flash-{{ category }}">{{ message }}</div>
      {% endfor %}
    {% endif %}
  {% endwith %}

  <div class="stats">
    <div class="stat"><div class="num">{{ counts.businesses_total }}</div><div class="lbl">Businesses</div></div>
    <div class="stat"><div class="num">{{ counts.businesses_qualified }}</div><div class="lbl">Qualified</div></div>
    <div class="stat"><div class="num">{{ counts.businesses_rejected }}</div><div class="lbl">Rejected</div></div>
    <div class="stat"><div class="num">{{ counts.fixes_approved }}</div><div class="lbl">Fixes Approved</div></div>
    <div class="stat"><div class="num badge badge-draft">{{ counts.outreach_awaiting_approval }}</div><div class="lbl">Awaiting Approval</div></div>
    <div class="stat"><div class="num">{{ counts.messages_sent }}</div><div class="lbl">Provider-Accepted (not delivery)</div></div>
    <div class="stat"><div class="num">{{ counts.replies_received }}</div><div class="lbl">Replies</div></div>
    <div class="stat"><div class="num">{{ counts.pdfs_generated }}</div><div class="lbl">PDFs Generated</div></div>
  </div>

  <div class="run-section">
    <button class="btn btn-primary" onclick="runDaily(this)">Run Daily Cycle Now</button>
    <button class="btn btn-outline" onclick="syncInbox(this)">Sync Inbox</button>
    <button class="btn btn-outline" onclick="discoverBiz(this)">Discover Businesses</button>
    <span id="running">Running… please wait</span>
  </div>

  <!-- Pending approvals -->
  <div class="card">
    <div class="card-header">
      <h2>Outreach Drafts Awaiting Your Approval</h2>
      <span class="muted">Approving records your decision — it does NOT send. Sending is a separate action.</span>
    </div>
    {% if pending_drafts %}
    <table>
      <thead><tr><th>Business</th><th>Recipient</th><th>Subject</th><th>Preview</th><th>Actions</th></tr></thead>
      <tbody>
      {% for d in pending_drafts %}
      <tr>
        <td><strong>{{ d.business_name }}</strong></td>
        <td class="muted">{{ d.recipient or 'No recipient resolved' }}</td>
        <td>{{ d.subject }}</td>
        <td class="muted">{{ d.body_preview }}</td>
        <td class="actions">
          <button class="btn btn-success btn-small" onclick="approveDraft('{{ d.id }}')">Approve</button>
          <button class="btn btn-danger btn-small" onclick="rejectDraft('{{ d.id }}')">Reject</button>
          <button class="btn btn-outline btn-small" onclick="viewDraft('{{ d.id }}')">View</button>
        </td>
      </tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}
    <div class="empty">No drafts awaiting approval.</div>
    {% endif %}
  </div>

  <!-- Approved drafts ready for explicit send -->
  <div class="card">
    <div class="card-header">
      <h2>Approved — Ready to Send</h2>
      <span class="muted">Send uses the configured email provider. Delivery is never confirmed on SMTP acceptance.</span>
    </div>
    {% if approved_drafts %}
    <table>
      <thead><tr><th>Business</th><th>Recipient</th><th>Subject</th><th>Provider status</th><th>Actions</th></tr></thead>
      <tbody>
      {% for d in approved_drafts %}
      <tr>
        <td><strong>{{ d.business_name }}</strong></td>
        <td class="muted">{{ d.recipient or 'No recipient resolved' }}</td>
        <td>{{ d.subject }}</td>
        <td class="muted">{{ d.send_status or 'not sent yet' }}</td>
        <td class="actions">
          <button class="btn btn-success btn-small" onclick="sendDraft('{{ d.id }}')">Send Approved</button>
          <button class="btn btn-danger btn-small" onclick="rejectDraft('{{ d.id }}')">Reject</button>
          <button class="btn btn-outline btn-small" onclick="viewDraft('{{ d.id }}')">View</button>
        </td>
      </tr>
      {% endfor %}
      </tbody>
    </table>
    {% else %}
    <div class="empty">No approved drafts waiting to send.</div>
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
        <td><strong>{{ b.name }}</strong></td>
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
const DASHBOARD_TOKEN_HINT = "Use the login token to authenticate.";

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

async function discoverBiz(btn) {
  btn.disabled = true;
  try {
    const data = await postJson('/api/discover');
    alert('Discovered ' + (data.candidates_found || 0) + ' candidate(s); created ' + (data.created || 0) + ' new record(s).');
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
  finally { btn.disabled = false; }
}

async function approveDraft(id) {
  if (!confirm('Approve this outreach draft? This records approval but does NOT send it.')) return;
  try {
    const data = await postJson('/api/outreach/' + encodeURIComponent(id) + '/approve');
    alert(data.note || 'Approved. Use Send Approved to send it.');
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
}

async function sendDraft(id) {
  if (!confirm('Send this approved outreach email now?')) return;
  try {
    const data = await postJson('/api/outreach/' + encodeURIComponent(id) + '/send');
    if (data.status === 'accepted') {
      alert('Provider accepted the message. Delivery is not confirmed.');
    } else if (data.status === 'already_sent') {
      alert('Already sent/accepted previously. Not resent.');
    } else if (data.status === 'not_configured' || data.status === 'send_disabled' || data.status === 'rate_limited') {
      alert('Not sent: ' + (data.error || data.status));
    } else {
      alert('Send result: ' + (data.status || 'unknown') + (data.error ? ' — ' + data.error : ''));
    }
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
}

async function rejectDraft(id) {
  if (!confirm('Reject this draft?')) return;
  try {
    const data = await postJson('/api/outreach/' + encodeURIComponent(id) + '/reject');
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
"""


LOGIN_HTML = """
<!DOCTYPE html>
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
    <p>Paste the dashboard access token (configured in <code>AUDIT_DASHBOARD_TOKEN</code> or stored in <code>private/.dashboard_token</code>).</p>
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
            if request.method == "GET" and request.args.get("token"):
                # Strip the token from the address bar after establishing session.
                return redirect(request.path)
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

    def _enrich(drafts: list[dict]) -> list[dict]:
        enriched = []
        for d in drafts:
            biz = repositories.get_business(d["business_id"])
            body = d.get("body") or ""
            enriched.append({
                "id": d["id"],
                "business_name": biz["name"] if biz else d["business_id"],
                "subject": d["subject"],
                "recipient": d.get("recipient") or "",
                "send_status": d.get("send_status") or "",
                "body_preview": body[:140] + ("…" if len(body) > 140 else ""),
            })
        return enriched

    @flask_app.route("/")
    def index():
        counts = repositories.get_dashboard_counts()
        pending = _enrich(list_awaiting_approval())
        approved = _enrich(repositories.get_approved_outreach_drafts())
        discoveries = repositories.get_businesses_by_status("new")[:10]
        events = repositories.get_recent_events(15)
        token = _csrf_token()
        lan_exposed = CONFIG.dashboard_host not in ("127.0.0.1", "localhost", "::1")
        return render_template_string(
            BASE_HTML,
            counts=counts,
            pending_drafts=pending,
            approved_drafts=approved,
            discoveries=discoveries,
            events=events,
            csrf_token=token,
            lan_exposed=lan_exposed,
            dashboard_host=CONFIG.dashboard_host,
        )

    @flask_app.route("/api/sync-inbox", methods=["POST"])
    def api_sync_inbox():
        try:
            result = sync_inbox()
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        return jsonify(result)

    @flask_app.route("/api/discover", methods=["POST"])
    def api_discover():
        try:
            candidates = discover()
            created = ingest_candidates(candidates)
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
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
            return jsonify({"error": str(exc)}), 500
        return jsonify(result)

    @flask_app.route("/api/outreach/<outreach_id>/approve", methods=["POST"])
    def api_approve(outreach_id):
        if not repositories.get_outreach_draft_by_id(outreach_id):
            return jsonify({"error": "draft not found"}), 404
        try:
            approve_draft(outreach_id, decided_by="web-user")
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({
            "status": "approved",
            "sent": False,
            "note": "Approved — not sent. Use Send Approved when ready.",
        })

    @flask_app.route("/api/outreach/<outreach_id>/reject", methods=["POST"])
    def api_reject(outreach_id):
        if not repositories.get_outreach_draft_by_id(outreach_id):
            return jsonify({"error": "draft not found"}), 404
        try:
            reject_draft(outreach_id, decided_by="web-user")
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"status": "rejected"})

    @flask_app.route("/api/outreach/<outreach_id>/send", methods=["POST"])
    def api_send(outreach_id):
        if not repositories.get_outreach_draft_by_id(outreach_id):
            return jsonify({"error": "draft not found"}), 404
        try:
            result = send_approved_draft(outreach_id)
        except ValueError as exc:
            return jsonify({"status": "blocked", "error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"status": "failed", "error": str(exc)}), 500
        http_status = 200
        if result.get("status") == "failed":
            http_status = 502
        return jsonify(result), http_status

    @flask_app.route("/api/qualify/<business_id>", methods=["POST"])
    def api_qualify(business_id):
        biz = repositories.get_business(business_id)
        if not biz:
            return jsonify({"error": "not found"}), 404
        try:
            q = qualify(business_id, fetch_homepage=True)
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        return jsonify({
            "accepted": q.accepted,
            "reason": q.reason,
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
        <style>body{font-family:system-ui,sans-serif;background:#f3f4f6;padding:24px} .card{background:#fff;border-radius:10px;padding:24px;max-width:760px;margin:auto;box-shadow:0 1px 3px rgba(0,0,0,0.1)} pre{background:#f8fafc;border:1px solid #e2e8f0;padding:14px;border-radius:6px;white-space:pre-wrap;word-break:break-word} .btns{margin-top:18px} .btn{padding:10px 20px;border:none;border-radius:6px;font-weight:600;cursor:pointer;margin-right:8px;text-decoration:none;display:inline-block} .ok{background:#059669;color:#fff} .send{background:#1d4ed8;color:#fff} .no{background:#dc2626;color:#fff} .back{background:#0f1b2d;color:#fff} .muted{color:#6b7280;font-size:0.85rem}</style></head>
        <body>
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;gap:12px">
            <div><strong style="font-size:1.1rem">{{ biz_name }}</strong><div class="muted">{{ subject }}</div></div>
            <a href="/" class="btn back">← Back</a>
          </div>
          <div class="muted" style="margin-bottom:4px">Status: {{ status }} · Send status: {{ send_status }}</div>
          <div class="muted" style="margin-bottom:12px">To: {{ recipient }} · From: {{ sender }}</div>
          <pre>{{ body }}</pre>
          <div class="btns">
            {% if status in ('draft', 'awaiting_approval') %}
              <button class="btn ok" onclick="postAction('approve')">Approve (does not send)</button>
            {% endif %}
            {% if status == 'approved' %}
              <button class="btn send" onclick="postAction('send')">Send Approved</button>
            {% endif %}
            {% if status != 'sent' and status != 'rejected' %}
              <button class="btn no" onclick="postAction('reject')">Reject</button>
            {% endif %}
          </div>
        </div>
        <script>
        const CSRF_TOKEN = {{ csrf_token|tojson }};
        async function postAction(action) {
          const confirmMsg = action === 'approve'
            ? 'Approve this draft? This does NOT send it.'
            : (action === 'send' ? 'Send this approved outreach email now?' : 'Reject this draft?');
          if (!confirm(confirmMsg)) return;
          const res = await fetch('/api/outreach/{{ id }}/' + action, {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-CSRF-Token': CSRF_TOKEN}
          });
          let data = {};
          try { data = await res.json(); } catch(e) {}
          if (!res.ok) { alert('Error: ' + (data.error || res.status)); return; }
          if (action === 'approve') alert(data.note || 'Approved. It has NOT been sent.');
          else if (action === 'send') alert('Send result: ' + (data.status || 'unknown') + (data.error ? ' — ' + data.error : ''));
          location.href = '/';
        }
        </script>
        </body></html>
        """,
            biz_name=biz["name"] if biz else "",
            subject=d["subject"],
            body=d["body"],
            id=outreach_id,
            recipient=recipient,
            sender=sender,
            status=d.get("status") or "",
            send_status=d.get("send_status") or "not sent",
            csrf_token=token,
        )

    return flask_app




def run(host: Optional[str] = None, port: Optional[int] = None, debug: bool = False):
    bind_host = host if host is not None else CONFIG.dashboard_host
    bind_port = int(port if port is not None else CONFIG.dashboard_port)
    if bind_host not in ("127.0.0.1", "localhost", "::1"):
        print(
            f"WARNING: dashboard binding to non-loopback address {bind_host}. "
            "Only do this on a trusted network; access token required."
        )
    token = dashboard_token()
    print(
        f"Dashboard token loaded. Open http://{bind_host}:{bind_port}/ "
        f"and sign in with the token from AUDIT_DASHBOARD_TOKEN or private/.dashboard_token"
    )
    print(f"Token hint (do not share): {token[:4]}…{token[-4:]}" if len(token) > 8 else token)
    flask_app = create_app()
    flask_app.run(host=bind_host, port=bind_port, debug=debug)
