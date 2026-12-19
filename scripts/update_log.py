#!/usr/bin/env python3
"""
update_log.py

Appends a line to logs/daily_log_YYYY-MM-DD.md indicating the date,
number of emails sent, and any PDFs generated.  This provides a simple
audit trail that satisfies Tier 3 (process tracking).
"""
import sys
from datetime import datetime
from pathlib import Path

LOG_DIR = Path("logs")
COUNTER_FILE = Path("data/counter.yml")

def parse_counter():
    data = {"date": "", "emails_sent_today": 0, "max_emails_per_day": 20}
    if COUNTER_FILE.exists():
        with COUNTER_FILE.open() as f:
            for line in f:
                line = line.strip()
                if "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip('"')
                    if key in data:
                        data[key] = int(val) if key != "date" else val
    return data

def main():
    counter = parse_counter()
    today = datetime.now().strftime("%Y-%m-%d")
    log_file = LOG_DIR / f"daily_log_{today}.md"

    # ensure logs dir exists
    LOG_DIR.mkdir(exist_ok=True)

    line = f"- {today}: sent {counter['emails_sent_today']} emails, generated {len(list(Path('pdfs').glob('*.pdf')))} PDFs\n"
    with log_file.open("a") as f:
        f.write(line)

    print(f"Log updated: {log_file}")

if __name__ == "__main__":
    main()