# Fixes Needed — Code-Level Changes

These fixes could not be applied during the audit because `src/` contains only
`__pycache__/*.pyc` bytecode (no `.py` source files exist in the repo). Restore
the source from your backup/VCS, then apply the patches below.

## 1. Signal-based refusal detection (src/conversations.py)

**Problem:** `ReplyClassifier.classify()` relies entirely on the AI provider. When
OpenCode is unavailable (empty balance / rate-limited), a refusal like
"please stop emailing me" falls to `unclear` / `manual_review=1` and never
triggers `do_not_contact`.

**Fix:** Add a pre-check before the AI provider call in `ReplyClassifier.classify`:

```python
# Add near the top of the file with the other signal tuples:
REFUSAL_SIGNALS = (
    "please stop", "stop emailing", "unsubscribe", "do not contact",
    "remove me", "no further contact", "do not email",
)

# Inside ReplyClassifier.classify, before calling the AI provider:
text = f"{message.subject or ''} {message.body or ''}".lower()
for sig in REFUSAL_SIGNALS:
    if sig in text:
        return Classification(
            category="no_further_contact",
            confidence="high",
            reasoning=f"Matched refusal signal: {sig}",
            excerpt=text[:120],
        )
```

## 2. Extend placeholder-URL rejection (src/discovery.py)

**Problem:** `is_placeholder_url("http://invalid")` and `is_placeholder_url("http://localhost")`
return `False`. Only `example.com`-style placeholders are rejected.

**Fix:** Add reserved TLDs/domains to `_SKIP_HOST_SUBSTRINGS` or `is_placeholder_url`:
`.invalid`, `.example`, `.test`, `.localhost`, `localhost`, `127.0.0.1`.

## 3. Restore src/*.py source files

**Problem:** `src/` contains only `__pycache__/*.pyc` bytecode. No source files exist
(`app.py`, `config.py`, `db.py`, `repositories.py`, `discovery.py`, `qualification.py`,
`research.py`, `quality_control.py`, `outreach.py`, `email_provider.py`,
`conversations.py`, `pdf.py`, `dashboard_web.py`, `automation.py`, `ai.py`, `net.py`,
`backup.py`, `portfolio.py`).

**Fix:** Recover `.py` source from your backup or version control outside this sandbox.
Without source, future audits and maintenance are significantly harder.

## 4. Auto-mark business "audited" after QA-passed PDF (optional)

**Problem:** In the end-to-end dry run, the business status stayed `qualified` after
research + QC + PDF generation; it was never transitioned to `audited`.

**Fix:** In `src/pdf.py` or `src/automation.py`, after a QA-passed
`generated_audits` row is created for a business, transition that business's
`status` to `audited`.

## Verification after applying fixes

1. `git add .gitignore REQUIREMENTS.md FIXES_NEEDED.md`
2. Confirm `git status` shows no `.env`, `private/`, `data/`, `emails/`, `logs/`,
   `pdfs/`, `src/`, `scripts/`, `tests/`, `agents/` as untracked.
3. Rerun the audit phases — especially Phase 8 (refusal → DNC), Phase 13
   (preservation/privacy), and Phase 14 (full pass/fail matrix).
