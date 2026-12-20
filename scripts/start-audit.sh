#!/usr/bin/env bash
# Startup script for the Small-Business Audit system.
# Runs the daily cycle (discovery, research, QC, outreach drafting),
# then opens the dashboard in your browser so you only need to click "Approve"
# on any drafts. Safe to run repeatedly — the daily cycle is idempotent.
set -e

cd /home/enzputim/auditing-business

# Load environment variables if present
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi

# Ensure the database exists
python3 -m src.app init-db >/dev/null 2>&1 || true

echo "=== Running daily audit cycle ==="
python3 -m src.app run-daily

echo "=== Starting dashboard ==="
# Start the dashboard in the background
python3 -m src.app web > private/logs/dashboard.log 2>&1 &
WEB_PID=$!

# Wait for the dashboard to be ready
for i in $(seq 1 30); do
  if curl -s http://127.0.0.1:5000/ >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

# Open the dashboard in the default browser
xdg-open http://127.0.0.1:5000/ 2>/dev/null || true

echo "Dashboard running at http://127.0.0.1:5000 (or http://100.115.92.26:5000 from your phone)"
echo "Press Ctrl+C to stop."
wait $WEB_PID
