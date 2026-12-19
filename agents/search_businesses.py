#!/usr/bin/env python3
"""
search_businesses.py

Reads data/businesses.csv and returns a JSON list of businesses that have not
been contacted yet (status column empty).  This is the "search" step of the
daily workflow – in a full implementation this script would also query the
web, but for now we rely on the curated CSV.
"""
import csv
import json
import sys
from pathlib import Path

DATA_FILE = Path("data/businesses.csv")
OUTPUT_FILE = Path("data/pending_businesses.json")


def load_businesses():
    with DATA_FILE.open() as f:
        return [row for row in csv.DictReader(f) if not row.get("status")]


def main():
    businesses = load_businesses()
    OUTPUT_FILE.write_text(json.dumps(businesses, indent=2))
    print(f"Pending businesses: {len(businesses)}")
    if len(sys.argv) > 1 and sys.argv[1] == "--list":
        for b in businesses:
            print(b["business_name"])


if __name__ == "__main__":
    main()
