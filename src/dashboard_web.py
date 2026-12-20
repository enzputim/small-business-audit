"""Web dashboard — local application UI for approving outreach drafts,
viewing discoveries, conversations, and running the daily cycle.

Runs on http://localhost:5000. No terminal commands needed once running.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from flask import Flask, render_template_string, redirect, url_for, request, jsonify, flash

from .config import CONFIG
from . import repositories
from .discovery import discover, ingest_candidates
from .qualification import qualify_all
from .research import BrowserRenderer, research_business
from .quality_control import QualityControl
from .outreach import (
    draft_outreach, submit_for_approval, approve_draft, reject_draft,
    list_awaiting_approval, count_sent_today,
)
from .conversations import sync_inbox
from .automation import AutomationScheduler
from .pdf import generate_audit_pdf, qa_pdf


app = Flask(__name__)
app.secret_key = b"small-business-audit-dev-key"


# --------------------------------------------------------------------------- #
# Shared HTML (single file, inline CSS/JS for simplicity)
# --------------------------------------------------------------------------- #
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
  header { background: #0f1b2d; color: #f4efe4; padding: 16px 24px; }
  header h1 { margin: 0; font-size: 1.25rem; letter-spacing: 0.05em; }
  header p { margin: 4px 0 0; font-size: 0.85rem; color: #cfd6e2; }
  .container { max-width: 1100px; margin: 24px auto; padding: 0 20px; }
  .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin-bottom: 24px; }
  .stat { background: #fff; padding: 16px; border-radius: 10px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); border-top: 4px solid #d9a441; }
  .stat .num { font-size: 1.75rem; font-weight: 700; color: #0f1b2d; }
  .stat .lbl { font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.08em; color: #6b7280; margin-top: 4px; }
  .card { background: #fff; border-radius: 10px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); margin-bottom: 20px; overflow: hidden; }
  .card-header { background: #f9fafb; padding: 14px 20px; border-bottom: 1px solid #e5e7eb; display: flex; justify-content: space-between; align-items: flex-end; }
  .card-header h2 { margin: 0; font-size: 1rem; text-transform: uppercase; letter-spacing: 0.06em; color: #374151; }
  .btn { display: inline-block; padding: 8px 14px; border: none; border-radius: 6px; font-size: 0.85rem; font-weight: 600; cursor: pointer; text-decoration: none; margin: 2px 4px 2px 0; }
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
  th, td { padding: 10px 12px; text-align: left; border-bottom: 1px solid #e5e7eb; }
  th { background: #f9fafb; font-weight: 600; color: #374151; text-transform: uppercase; font-size: 0.7rem; letter-spacing: 0.05em; }
  tr:hover { background: #f9fafb; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 0.7rem; font-weight: 600; }
  .badge-draft { background: #fef3c7; color: #92400e; }
  .badge-approved { background: #d1fae5; color: #065f46; }
  .badge-sent { background: #bfdbfe; color: #1e40af; }
  .badge-rejected { background: #fee2e2; color: #991b1b; }
  .badge-open { background: #dbeafe; color: #1e3a8a; }
  .badge-closed { background: #e5e7eb; color: #374151; }
  .actions { white-space: nowrap; }
  .empty { padding: 24px; color: #6b7280; text-align: center; }
  .flash { padding: 12px 16px; border-radius: 6px; margin-bottom: 16px; font-size: 0.9rem; }
  .flash-success { background: #d1fae5; color: #065f46; border: 1px solid #a7f3d0; }
  .flash-error { background: #fee2e2; color: #991b1b; border: 1px solid #fecaca; }
  a { color: #0f1b2d; text-decoration: underline; }
  a:hover { color: #d9a441; }
  .muted { color: #6b7280; font-size: 0.85rem; }
  .run-section { display: flex; gap: 10px; align-items: center; margin-bottom: 16px; flex-wrap: wrap; }
  #running { display: none; color: #d97706; font-weight: 600; }
</style>
</head>
<body>
<header>
  <h1>Small-Business Audit — Control Panel</h1>
  <p>Local dashboard · Approve outreach, review discoveries, run the daily cycle</p>
</header>

<div class="container">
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
    <div class="stat"><div class="num">{{ counts.messages_sent }}</div><div class="lbl">Messages Sent</div></div>
    <div class="stat"><div class="num">{{ counts.replies_received }}</div><div class="lbl">Replies</div></div>
    <div class="stat"><div class="num">{{ counts.pdfs_generated }}</div><div class="lbl">PDFs Generated</div></div>
  </div>

  <div class="run-section">
    <button class="btn btn-primary" onclick="runDaily()">Run Daily Cycle Now</button>
    <button class="btn btn-outline" onclick="location.href='{{ url_for('sync_inbox_web') }}'">Sync Inbox</button>
    <button class="btn btn-outline" onclick="location.href='{{ url_for('discover_web') }}'">Discover Businesses</button>
    <span id="running">Running… please wait</span>
  </div>

  <!-- Pending approvals -->
  <div class="card">
    <div class="card-header">
      <h2>Outreach Drafts Awaiting Your Approval</h2>
      <span class="muted">Nothing sends until you click Approve</span>
    </div>
    {% if pending_drafts %}
    <table>
      <thead><tr><th>Business</th><th>Subject</th><th>Preview</th><th>Status</th><th>Actions</th></tr></thead>
      <tbody>
      {% for d in pending_drafts %}
      <tr>
        <td><strong>{{ d.business_name }}</strong></td>
        <td>{{ d.subject }}</td>
        <td class="muted">{{ d.body_preview }}</td>
        <td><span class="badge badge-draft">Draft</span></td>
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
        <td><a href="{{ b.website }}" target="_blank">{{ b.website }}</a></td>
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
async function runDaily() {
  const btn = document.querySelector('button[onclick="runDaily()"]');
  const running = document.getElementById('running');
  btn.disabled = true;
  running.style.display = 'inline';
  try {
    const res = await fetch('/api/run-daily', { method: 'POST' });
    const data = await res.json();
    alert('Daily cycle complete: ' + data.outcome + ' (' + Math.round(data.duration_seconds) + 's)');
    location.reload();
  } catch (e) {
    alert('Error: ' + e.message);
  } finally {
    btn.disabled = false;
    running.style.display = 'none';
  }
}

async function approveDraft(id) {
  if (!confirm('Approve this outreach draft for sending?')) return;
  try {
    await fetch('/api/outreach/' + id + '/approve', { method: 'POST' });
    alert('Approved.');
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
}

async function rejectDraft(id) {
  if (!confirm('Reject this draft?')) return;
  try {
    await fetch('/api/outreach/' + id + '/reject', { method: 'POST' });
    alert('Rejected.');
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
}

function viewDraft(id) {
  location.href = '/outreach/' + id;
}

async function qualifyBiz(id) {
  try {
    await fetch('/api/qualify/' + id, { method: 'POST' });
    alert('Qualified.');
    location.reload();
  } catch (e) { alert('Error: ' + e.message); }
}
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
@app.route("/")
def index():
    counts = repositories.get_dashboard_counts()
    pending = list_awaiting_approval()
    # enrich drafts with business name
    enriched = []
    for d in pending:
        biz = repositories.get_business(d["business_id"])
        enriched.append({
            "id": d["id"],
            "business_name": biz["name"] if biz else d["business_id"],
            "subject": d["subject"],
            "body_preview": (d["body"] or "")[:140] + ("…" if len(d["body"] or "") > 140 else ""),
        })
    discoveries = repositories.get_businesses_by_status("new")[:10]
    events = repositories.get_recent_events(15)
    return render_template_string(
        BASE_HTML,
        counts=counts,
        pending_drafts=enriched,
        discoveries=discoveries,
        events=events,
    )


@app.route("/sync-inbox")
def sync_inbox_web():
    result = sync_inbox()
    flash(f"Synced {result.get('synced', 0)} new messages.", "success")
    return redirect(url_for("index"))


@app.route("/discover")
def discover_web():
    candidates = discover()
    created = ingest_candidates(candidates)
    flash(f"Discovered {len(candidates)} candidates, created {created} new records.", "success")
    return redirect(url_for("index"))


@app.route("/api/run-daily", methods=["POST"])
def api_run_daily():
    scheduler = AutomationScheduler()
    result = scheduler.run_daily(trigger="web")
    return jsonify(result)


@app.route("/api/outreach/<outreach_id>/approve", methods=["POST"])
def api_approve(outreach_id):
    # find who is approving - for now use a default
    approve_draft(outreach_id, decided_by="web-user")
    return jsonify({"status": "approved"})


@app.route("/api/outreach/<outreach_id>/reject", methods=["POST"])
def api_reject(outreach_id):
    reject_draft(outreach_id, decided_by="web-user")
    return jsonify({"status": "rejected"})


@app.route("/api/qualify/<business_id>", methods=["POST"])
def api_qualify(business_id):
    from .repositories import get_business
    biz = get_business(business_id)
    if not biz:
        return jsonify({"error": "not found"}), 404
    q = qualify(business_id, fetch_homepage=True)
    return jsonify({"accepted": q.accepted, "reason": q.reason})


@app.route("/outreach/<outreach_id>")
def view_outreach(outreach_id):
    from .repositories import get_business
    from .db import connect
    with connect() as conn:
        row = conn.execute("SELECT * FROM outreach_drafts WHERE id=?", (outreach_id,)).fetchone()
        if not row:
            return "Draft not found", 404
        d = dict(row)
        biz = repositories.get_business(d["business_id"])
    return render_template_string("""
    <!DOCTYPE html>
    <html lang="en"><head><meta charset="utf-8"><title>Review Draft</title>
    <style>body{font-family:system-ui,sans-serif;background:#f3f4f6;padding:24px} .card{background:#fff;border-radius:10px;padding:24px;max-width:700px;margin:auto;box-shadow:0 1px 3px rgba(0,0,0,0.1)} pre{background:#f8fafc;border:1px solid #e2e8f0;padding:14px;border-radius:6px;white-space:pre-wrap;word-break:break-word} .btns{margin-top:18px} .btn{padding:10px 20px;border:none;border-radius:6px;font-weight:600;cursor:pointer;margin-right:8px} .ok{background:#059669;color:#fff} .no{background:#dc2626;color:#fff} .back{background:#0f1b2d;color:#fff;text-decoration:none;display:inline-block;padding:10px 20px;border-radius:6px;margin-right:8px}</style></head>
    <body>
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
        <div><strong style="font-size:1.1rem">{{ biz_name }}</strong><div class="muted" style="font-size:0.85rem">{{ subject }}</div></div>
        <a href="/" class="btn back">← Back</a>
      </div>
      <div class="muted" style="margin-bottom:12px">To: {{ recipient }} · From: {{ sender }}</div>
      <pre>{{ body }}</pre>
      <div class="btns">
        <button class="btn ok" onclick="approve()">Approve & Send</button>
        <button class="btn no" onclick="reject()">Reject</button>
      </div>
    </div>
    <script>
    async function approve(){
      if(!confirm('Approve this draft for sending?')) return;
      await fetch('/api/outreach/{{ id }}/approve',{method:'POST'});
      location.href='/';
    }
    async function reject(){
      if(!confirm('Reject this draft?')) return;
      await fetch('/api/outreach/{{ id }}/reject',{method:'POST'});
      location.href='/';
    }
    </script>
    </body></html>
    """,
        biz_name=biz["name"] if biz else "",
        subject=d["subject"],
        body=d["body"],
        id=outreach_id,
        recipient="owner@example.com",
        sender="me@example.com",
    )


def run(host="0.0.0.0", port=5000, debug=False):
    app.run(host=host, port=port, debug=debug)
