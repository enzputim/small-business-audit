# Skill: fix-strategy

Develops practical, evidenced fixes for candidate customer-journey issues.

## Purpose
Turn each candidate issue into a concrete fix that addresses the specific
evidence, not a generic assumption. Explains problem, customer need, current
difficulty, proposed change, location, finished result, implementability, and
verification.

## When to use
- Stage B of the quality-control pipeline (`quality_control.stage_b_strategist`)
- As part of `qc` / `run-daily`

## How it works
For each candidate issue (from Stage A), the strategist receives the actual page
evidence and returns a structured fix. It must NOT recommend: generic SEO, a
redesign, adding reviews, adding a booking system (unless genuinely missing),
speed improvements without evidence, disproportionate paid integrations, or
features that already exist.

## Output
`fix_recommendations` records (versioned, status `under_review`) linked to the
business and candidate issue.

## Safety
- Receives actual research evidence, not AI memory of the site.
- Structured JSON output with schema validation.
- Platform-specific steps only given when the platform is verified.
