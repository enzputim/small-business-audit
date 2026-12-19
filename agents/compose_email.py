#!/usr/bin/env python3
"""
compose_email.py

Creates a plain-text outreach email for a pending business, saves it as
emails/<business>.eml, and records the send in data/counter.yml.
If the daily email limit is reached, the script exits without sending.
"""
import csv
import json
import sys
from pathlib import Path

DATA_FILE = Path("data/businesses.csv")
FIXES_DIR = Path("data/fixes")
EMAILS_DIR = Path("emails")
COUNTER_FILE = Path("data/counter.yml")
PDF_DIR = Path("pdfs")  # placeholder, not used yet


def parse_counter():
    """Read data/counter.yml and return dict with keys: date, emails_sent_today, max_emails_per_day."""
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


def save_counter(counter):
    """Write data/counter.yml in simple key=value format."""
    lines = []
    lines.append(f"date: \"{counter['date']}\"")
    lines.append(f"emails_sent_today: {counter['emails_sent_today']}")
    lines.append(f"max_emails_per_day: {counter['max_emails_per_day']}")
    COUNTER_FILE.write_text("\n".join(lines) + "\n")


def load_pending_businesses():
    with DATA_FILE.open() as f:
        import csv
        return [row for row in csv.DictReader(f) if not row.get("status")]


def load_fixes(business_name):
    path = FIXES_DIR / f"{business_name}.json"
    if path.exists():
        return json.loads(path.read_text())
    return {"business": business_name, "fixes": []}


def compose_email(business):
    name = business["business_name"]
    website = business["website"]
    fixes = load_fixes(name)

    body = f"""Subject: Improving {name}'s online presence

Hi {name},

I noticed a few opportunities to make your website clearer and more effective.
Below are some quick fixes that could improve the visitor experience:

"""
    for i, fix in enumerate(fixes["fixes"], 1):
        body += f"{i}. {fix['title']}: {fix['description']}\n\n"

    body += f"""If you’d like a detailed report that shows exactly how these changes can impact your business, just let me know and I’ll send it over.

Best regards,
[Your Name]
"""
    return body


def save_email(business, email_body):
    filename = EMAILS_DIR / f"{business['business_name'].replace(' ', '_')}.eml"
    filename.write_text(email_body)
    print(f"Email saved for {business['business_name']}")


def main():
    counter = parse_counter()
    today = __import__("datetime").datetime.now().strftime("%Y-%m-%d")
    if counter.get("date") != today:
        counter["date"] = today
        counter["emails_sent_today"] = 0

    if counter["emails_sent_today"] >= counter.get("max_emails_per_day", 20):
        print("Daily email limit reached – exiting.")
        sys.exit(0)

    pending = load_pending_businesses()
    if not pending:
        print("No pending businesses to email.")
        sys.exit(0)

    # For demo, process only the first pending business
    business = pending[0]
    email_body = compose_email(business)
    save_email(business, email_body)

    # Increment counter
    counter["emails_sent_today"] += 1
    save_counter(counter)
    print(f"Recorded email for {business['business_name']} (total today: {counter['emails_sent_today']})")


if __name__ == "__main__":
    main()