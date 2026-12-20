# Skill: adversarial-review

Independently challenges every proposed fix before it is approved.

## Purpose
Actively try to DISPROVE each recommendation. Does not simply agree with the
first model. Checks for existing info elsewhere, misinterpretation, temporary
access problems, irrelevance, already-implemented fixes, simpler solutions, and
proportionality.

## When to use
- Stage C of the quality-control pipeline (`stage_c_reviewer`)
- Before any fix is used in outreach or a PDF

## How it works
For each fix recommendation, the reviewer receives the proposed change and
answers a strict set of challenge questions. Returns verdict (accept/reject/
downgrade), reasoning, counter-evidence, questions asked, and validity flags.
A rejection or weak evidence downgrades/rejects the fix.

## Output
`fix_reviews` records linked to each fix recommendation. Rejected fixes are
marked `rejected` with a reason.

## Safety
- Preferably a different model from the strategist (configurable via
  `AUDIT_AI_REVIEWER_MODEL`).
- Structured JSON output with schema validation.
- A fix that fails review never reaches outreach or PDF.
