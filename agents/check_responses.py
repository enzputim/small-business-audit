#!/usr/bin/env python3
"""
check_responses.py

Scans the emails/ folder for reply messages (subject containing 'Re:').
For each response, updates data/businesses.csv status to 'replied' and records
details in data/responses.csv (including whether they asked for more details).
"""
import csv
import json
import sys
from pathlib import Path

DATA_FILE = Path("data/businesses.csv")
EMAILS_DIR = Path("emails")
RESPONSES_FILE = Path("data/responses.csv")


def load_businesses():
    if DATA_FILE.exists():
        with DATA_FILE.open() as f:
            return list(csv.DictReader(f))
    return []


def save_businesses(businesses):
    fieldnames = ["business_name", "website", "industry", "email", "status"]
    with DATA_FILE.open("w") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(businesses)


def already_logged(business_name):
    if RESPONSES_FILE.exists():
        with RESPONSES_FILE.open() as f:
            return any(row.get("business_name") == business_name for row in csv.DictReader(f))
    return False


def log_response(business_name, asked_for_pdf=False):
    fieldnames = ["business_name", "date", "asked_for_pdf"]
    row = {
        "business_name": business_name,
        "date": __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "asked_for_pdf": str(asked_for_pdf),
    }
    with RESPONSES_FILE.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        # write header if file empty
        f.seek(0, 2)
        if f.tell() == 0:
            writer.writeheader()
        writer.writerow(row)


def parse_subject(text):
    for line in text.splitlines():
        if line.lower().startswith("subject:"):
            return line.split(":", 1)[1].strip()
    return ""


def main():
    businesses = load_businesses()
    processed = False

    for eml_file in EMAILS_DIR.glob("*.eml"):
        text = eml_file.read_text()
        subject = parse_subject(text)
        if "re:" not in subject.lower():
            continue

        # Determine which business this reply refers to
        business_name = eml_file.stem.replace("_", " ")
        # mark as replied in master CSV
        for b in businesses:
            if b["business_name"].replace(" ", "_") == eml_file.stem:
                b["status"] = "replied"
                processed = True

        # Check if they asked for more / pdf
        asked = "pdf" in text.lower() or "report" in text.lower()
        log_response(business_name, asked_for_pdf=asked)

    if processed:
        save_businesses(businesses)

    print("Responses checked and logged.")


if __name__ == "__main__":
    main()