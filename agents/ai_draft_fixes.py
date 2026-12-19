#!/usr/bin/env python3
"""
ai_draft_fixes.py — AI-generated fix drafts for each verified issue.

For every business whose `fixes` JSON contains an "issues" map (e.g., phone_link: true),
calls OpenRouter's chat-completion endpoint to ask the LLM to turn each issue into a concrete
title, description, and category.  The resulting markdown is saved under
data/fix_drafts/<business>.md.

Requires environment variable OPENROUTER_API_KEY.
"""
import json
import os
import sys
from pathlib import Path
import requests

FIXES_DIR = Path("data/fixes")
AI_API_KEY = os.getenv("OPENROUTER_API_KEY")
if not AI_API_KEY:
    print("[ai_draft] OPENROUTER_API_KEY not set – exiting.")
    sys.exit(1)


HEADERS = {"Authorization": f"Bearer {AI_API_KEY}", "Content-Type": "application/json"}


def build_prompt(business_name, issues):
    lines = [
        f"From the live site of {business_name} ({FIXES_DIR.parent.parent / 'originals/audits/' / business_name.replace(' ', '_').replace('.pdf','')}), "
        f"list concrete, actionable fixes for each issue below. "
        f"Use plain English, give a title, short description, and a category (phone link, contact page, meta description, h1, image alt).",
        "",
    ]
    for issue, present in issues.items():
        lines.append(f"Issue: {issue}\nPresent on site: {present}")
    return "\n".join(lines)


def main():
    if not FIXES_DIR.exists():
        print("[ai_draft] No fix files yet – nothing to draft.")
        return

    for fname in sorted(FIXES_DIR.glob("*.json")):
        data = json.loads(fname.read_text())
        biz = data.get("business", "")
        issues = data.get("issues", {})
        prompt = build_prompt(biz, issues)
        resp = requests.post(
            "https://api.openrouter.ai/v1/chat/completions",
            headers=HEADERS,
            json={"model": "openrouter/free", "messages": [{"role": "user", "content": prompt}]},
        )
        try:
            result = resp.json()
            best_choice = result.get("choices", [{}])[0]
            content = best_choice.get("message", {}).get("content", "")
            out_path = FIXES_DIR / f"{biz}.md"
            out_path.write_text(content.strip())
            print(f"[ai_draft] Created {out_path} for {biz}")
        except Exception as e:
            print(f"[ai_draft] Error drafting {fname}: {e}")


if __name__ == "__main__":
    main()