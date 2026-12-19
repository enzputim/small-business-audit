#!/usr/bin/env python3
"""
verify_fixes.py — real website inspection.

Fetches each business's live homepage and checks for concrete, auditable issues:
- Missing/invalid <title>
- Missing meta description
- No tel: phone link
- No contact link in nav
- Images without alt text
- Missing H1
- Non-secure HTTP (no HTTPS redirect)

Writes results to data/fixes/<business>.json under key "issues" so
compose_email.py only emails fixes that are genuinely present on the site.
"""
import csv
import json
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

DATA = Path("data")
BUSINESSES = DATA / "businesses.csv"
FIXES_DIR = DATA / "fixes"


def fetch(url):
    try:
        r = requests.get(url, timeout=12, headers={"User-Agent": "Mozilla/5.0"})
        return r.status_code, r.url, r.text
    except Exception as e:
        print(f"[verify] cannot fetch {url}: {e}", file=sys.stderr)
        return None, None, None


def inspect(url):
    code, final_url, html = fetch(url)
    if html is None:
        return {"error": "fetch_failed", "code": code}

    soup = BeautifulSoup(html, "html.parser")
    issues = []

    # title
    title = soup.find("title")
    if not title or not title.get_text(strip=True):
        issues.append({"issue": "missing_title", "present": False})

    # meta description
    desc = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    if not desc or not desc.get("content", "").strip():
        issues.append({"issue": "missing_meta_description", "present": False})

    # tel phone link
    tel_links = soup.find_all("a", href=re.compile(r"^tel:", re.I))
    if not tel_links:
        issues.append({"issue": "no_phone_link", "present": False})

    # contact link in nav / footer
    contact_links = soup.find_all("a", href=re.compile(r"contact", re.I))
    if not contact_links:
        issues.append({"issue": "no_contact_page_link", "present": False})

    # H1
    h1 = soup.find("h1")
    if not h1 or not h1.get_text(strip=True):
        issues.append({"issue": "missing_h1", "present": False})

    # images missing alt
    imgs_no_alt = [
        img.get("src") or img.get("data-src")
        for img in soup.find_all("img")
        if not img.get("alt")
    ]
    if imgs_no_alt:
        issues.append(
            {
                "issue": "images_missing_alt_text",
                "present": False,
                "count": len(imgs_no_alt),
            }
        )

    # HTTPS check
    if final_url and final_url.startswith("http://"):
        issues.append({"issue": "not_https", "present": False})

    return {"url_checked": final_url or url, "status_code": code, "issues": issues}


def main():
    FIXES_DIR.mkdir(exist_ok=True)
    businesses = []
    with BUSINESSES.open() as f:
        businesses = list(csv.DictReader(f))

    for b in businesses:
        name = b["business_name"].replace(" ", "_")
        url = b.get("website", "")
        if not url:
            continue

        result = inspect(url)

        fix_path = FIXES_DIR / f"{name}.json"
        fix_data = {}
        if fix_path.exists():
            fix_data = json.loads(fix_path.read_text())
        fix_data["website_inspection"] = result
        fix_path.write_text(json.dumps(fix_data, indent=2))
        print(f"[verify] {b['business_name']}: {len(result.get('issues', []))} issues found")

if __name__ == "__main__":
    main()