#!/usr/bin/env bash
# Startup script for the Small-Business Audit system.
#
# Runs the daily cycle (idempotent), starts the dashboard on localhost by default,
# and prints the sign-in instructions. No email is ever sent automatically and
# the dashboard requires the access token.
#
# LAN / phone access is opt-in: set AUDIT_DASHBOARD_HOST=0.0.0.0 in .env.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON_BIN="${AUDIT_PYTHON:-python3}"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

HOST="${AUDIT_DASHBOARD_HOST:-127.0.0.1}"
PORT="${AUDIT_DASHBOARD_PORT:-5000}"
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
if [ -f private/.dashboard_token ]; then
  echo "Access token is stored in private/.dashboard_token — paste it on the sign-in page."
elif [ -n "${AUDIT_DASHBOARD_TOKEN:-}" ]; then
  echo "Use AUDIT_DASHBOARD_TOKEN from .env to sign in."
else
  echo "Generate/read the access token from private/.dashboard_token after startup."
fi

if [ "$HOST" = "127.0.0.1" ] || [ "$HOST" = "localhost" ] || [ "$HOST" = "::1" ]; then
  echo "Listening on localhost only. For phone access on a trusted network set AUDIT_DASHBOARD_HOST=0.0.0.0."
else
  echo "WARNING: dashboard is exposed on the network (host ${HOST}); access token required."
fi

if [ -n "${DISPLAY:-}" ] && command -v xdg-open >/dev/null 2>&1; then
  xdg-open "http://127.0.0.1:${PORT}/" >/dev/null 2>&1 || true
fi

echo "Press Ctrl+C to stop."
trap 'kill "$WEB_PID" 2>/dev/null || true' INT TERM
wait "$WEB_PID"
