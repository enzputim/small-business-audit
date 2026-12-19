#!/usr/bin/env bash
set -e

# Daily workflow: search pending businesses, find fixes, compose email,
# check for responses, generate PDF if requested, and log the run.

# 1. Search pending businesses
python agents/search_businesses.py --list

# 2. Find fixes (creates skeleton fix files)
python agents/find_fixes.py

# 3. Compose email (respects daily limit)
python agents/compose_email.py

# 4. Check for responses (emails with Re: subject)
python agents/check_responses.py

# 5. For any business that replied and asked for PDF, generate it
#    (simple loop: for each business in data/responses.csv with asked_for_pdf=true)
python - <<'PY'
import csv
from pathlib import Path

with Path("data/responses.csv").open() as f:
    rows = list(csv.DictReader(f))

for row in rows:
    if row["asked_for_pdf"].lower() == "true":
        import subprocess
        subprocess.run(["python", "agents/generate_pdf.py", row["business_name"].replace(" ", "_")])
PY

# 6. Update daily log (simple placeholder)
python scripts/update_log.py

echo "Daily workflow complete."
