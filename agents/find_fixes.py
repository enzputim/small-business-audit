#!/usr/bin/env python3
"""
find_fixes.py

For each pending business, look for an existing fix definition file
(data/fixes/<business>.json). If none exists, create a skeleton with an empty
list of fixes.  In a full implementation this script would analyse the
website or PDF and generate concrete fix recommendations.
"""
import json
import sys
from pathlib import Path

DATA_FILE = Path("data/businesses.csv")
FIXES_DIR = Path("data/fixes")

OUTPUT_FILE = Path("data/found_fixes.json")


def load_pending():
    with DATA_FILE.open() as f:
        import csv
        return [row for row in csv.DictReader(f) if not row.get("status")]


def ensure_fix_file(business_name):
    path = FIXES_DIR / f"{business_name}.json"
    if not path.exists():
        path.write_text(json.dumps({"business": business_name, "fixes": []}, indent=2))
    return path


def main():
    pending = load_pending()
    result = {}
    for b in pending:
        name = b["business_name"]
        fix_path = ensure_fix_file(name)
        if fix_path.exists():
            data = json.loads(fix_path.read_text())
        else:
            data = {"business": name, "fixes": []}
        result[name] = data
    OUTPUT_FILE.write_text(json.dumps(result, indent=2))
    print(f"Fix definitions created for {len(result)} businesses")


if __name__ == "__main__":
    main()
