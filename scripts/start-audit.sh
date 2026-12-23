#!/usr/bin/env bash
# Startup script for the Small-Business Audit system.
#
# Runs the daily cycle (idempotent) and starts the dashboard on localhost by
# default. Local loopback access needs no login (POST actions remain CSRF
# protected); LAN access requires the configured/generated access token.
# No email is ever sent automatically.
#
# .env is read safely by the Python app; it is never shell-sourced here.
# LAN / phone access is opt-in: set AUDIT_DASHBOARD_HOST=0.0.0.0 in .env.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON_BIN="${AUDIT_PYTHON:-python3}"

# Read effective config through Python (safe parsing; no shell evaluation).
read -r HOST PORT < <(
  "$PYTHON_BIN" - <<'PYCFG'
from src.config import CONFIG
print(CONFIG.dashboard_host, CONFIG.dashboard_port)
PYCFG
)

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-5000}"
mkdir -p private/logs
LOG_FILE="private/logs/dashboard.log"

echo "=== Running daily audit cycle ==="
"$PYTHON_BIN" -m src.app init-db >/dev/null
"$PYTHON_BIN" -m src.app run-daily

echo "=== Starting dashboard ==="
"$PYTHON_BIN" -m src.app web > "$LOG_FILE" 2>&1 &
WEB_PID=$!

# Wait for the dashboard readiness endpoint.
READY=0
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then
    READY=1
    break
  fi
  if ! kill -0 "$WEB_PID" 2>/dev/null; then
    break
  fi
  sleep 1
done

if [ "$READY" -ne 1 ]; then
  echo "Dashboard failed to become ready. See $LOG_FILE" >&2
  wait "$WEB_PID" || true
  exit 1
fi

echo "Dashboard ready at http://${HOST}:${PORT}/"
if [ "$HOST" = "127.0.0.1" ] || [ "$HOST" = "localhost" ] || [ "$HOST" = "::1" ]; then
  echo "Local loopback access requires no login (POST actions still require CSRF)."
  echo "Listening on localhost only. For phone access on a trusted network set AUDIT_DASHBOARD_HOST=0.0.0.0."
else
  echo "WARNING: dashboard is exposed on the network (host ${HOST}); access token required."
  if [ -f private/.dashboard_token ]; then
    echo "A generated access token is stored in private/.dashboard_token (do not share or print it)."
  else
    echo "Use the valid AUDIT_DASHBOARD_TOKEN configured in .env (do not share or print it)."
  fi
fi

if [ -n "${DISPLAY:-}" ] && command -v xdg-open >/dev/null 2>&1; then
  xdg-open "http://127.0.0.1:${PORT}/" >/dev/null 2>&1 || true
fi

echo "Press Ctrl+C to stop."
trap 'kill "$WEB_PID" 2>/dev/null || true' INT TERM
wait "$WEB_PID"
