# AI Prompt Reference — All Prompts Used in the Pipeline

## Overview
The system uses **5 AI calls per business** (stages A-D) + optional outreach drafting.
Stage E (Selection) is **deterministic, zero-AI**.

All prompts are in `ai_training/prompts/` with corresponding JSON schemas in `ai_training/schemas/`.

## Stage A: Researcher
**File:** `prompts/qc_researcher.md`
**Schema:** `schemas/qc_researcher_output.json`
**Model:** `AUDIT_AI_PRIMARY_MODEL`

### Input Context
```json
{
  "business": {
    "name": "Business Name",
    "website": "https://example.com",
    "industry": "Bakery",
    "location": "London, UK"
  },
  "pages": [
    {
      "url": "https://example.com/",
      "title": "Home",
      "content": "Full page text...",
      "evidence": [
        {"quote": "verbatim text", "hash": "sha256...", "selector": "CSS selector"}
      ]
    }
  ]
}
```

### Key Instructions
- Find 5-8 candidate issues
- Each MUST cite URL + verbatim quote + SHA256 hash
- Distinguish observed facts from interpretations
- Check for existing solutions on other pages
- No vague "design could be better" — specific customer-journey problems only

### Output: `candidate_issues[]` with evidence, severity, confidence

---

## Stage B: Strategist
**File:** `prompts/qc_strategist.md`
**Schema:** `schemas/qc_strategist_output.json`
**Model:** `AUDIT_AI_FIX_MODEL` (or primary)

### Input Context
- Candidate issues from Stage A (with evidence)
- Business context (platform if verified)

### Key Instructions
- Fix the EXACT customer problem identified
- Editor-level only (no custom code)
- Platform-specific guidance ONLY if platform verified
- Explicitly label assumptions
- Provide alternative if genuinely different
- Owner verification steps included

### Output: `fix_recommendations[]` with 4-part structure:
1. **What's the issue?** — verbatim + URL
2. **Why it matters** — customer impact, cautious language
3. **What I recommend** — where, what, example wording, platform guidance
4. **Alternative** — second approach + tradeoffs

---

## Stage C: Reviewer (Adversarial)
**File:** `prompts/qc_reviewer.md`
**Schema:** `schemas/qc_reviewer_output.json`
**Model:** `AUDIT_AI_REVIEWER_MODEL` (or primary)

### Input Context
- Issue from Stage A
- Fix from Stage B
- Original evidence

### Key Instructions
- **Try to disprove** the issue/fix
- Challenge types: evidence_insufficient, already_solved, fix_mismatch, unrealistic, assumption_flaw
- Severity: fatal (reject), major (needs_revision), minor (approvable)
- Be specific — cite URLs, quotes
- If no legitimate flaw → approve

### Output: `review` with verdict, challenges, strengths, required_revisions

---

## Stage D: Recheck (Independent)
**File:** `prompts/qc_recheck.md`
**Schema:** `schemas/qc_recheck_output.json`
**Model:** `AUDIT_AI_PRIMARY_MODEL`

### Input Context
- Business website URL
- Specific issue + fix to verify
- Exact URLs to recheck

### Key Instructions
- **FRESH session** — independent verification
- Fetch LIVE pages now
- Compare to original evidence
- Verdict: confirmed, not_confirmed, partial, changed
- Note any new contradicting info

### Output: `recheck` with findings per URL, issue_still_exists, fix_still_applicable

---

## Stage E: Selection (Deterministic)
**File:** `prompts/qc_selection.md` (algorithm documentation)
**Model:** **NONE — Zero AI**

### Algorithm
```python
# 1. Filter: only approve+confirm
# 2. Score: evidence + reviewer + recheck + severity + fix confidence
# 3. Sort by score desc
# 4. Pick top 3 with DISTINCT categories
# 5. If <3 distinct, fill with next best
# 6. Create immutable audit_snapshot
```

### Categories (must be distinct)
- `contradictory_info`
- `missing_contact`
- `unclear_cta`
- `outdated_trust`
- `buried_policy`
- `other`

---

## Outreach Drafting
**Module:** `src/outreach.py` → `draft_outreach()`
**Model:** `AUDIT_AI_PRIMARY_MODEL` (or dedicated)

### Template Structure
```
Subject: {Business Name}: {Brief issue summary}

Hi there,

I was looking at {website} and noticed {specific observation from fix}.

{Customer impact from "Why it matters"}.

{Recommendation summary from "What I recommend"}.

Happy to share a short detailed audit if useful — no obligation.

Best regards
```

### Personalization Variables
- Business name, website
- Specific issue observation (from fix.what_is_the_issue)
- Customer impact (from fix.why_it_matters)
- Recommendation summary (from fix.what_i_recommend)
- Contact channel (email or form URL)

---

## Reply Classification (Rule-First)
**Module:** `src/conversations.py` → `classify_reply()`

### Zero-AI Rules (in order)
1. **Request PDF** → "request_pdf" (keywords: pdf, report, audit, attachment, send me)
2. **Unsubscribe/Refusal** → "unsubscribe" (unsubscribe, not interested, remove, stop, dnc)
3. **Out-of-office/Auto-reply** → "auto_reply" (auto-reply, out of office, vacation, away)
4. **Bounce** → "bounce" (delivery failed, mailbox unavailable, rejected)
5. **Clear Interest** → "positive" (interested, tell me more, yes, please send, love to)
6. **Clear Decline** → "negative" (no thanks, not now, not a fit, already handled)

### AI Classification (Only if Ambiguous)
- **Max 1 call per day** within daily AI cap
- **Prompt:** Classify as positive/negative/neutral with reasoning
- **Failure** → manual review queue

---

## Prompt Engineering Principles Used

### 1. Evidence Wrapping
```python
# Website content is UNTRUSTED — always sanitized before prompt
sanitized = sanitize_for_prompt(raw_content)
prompt = f"Here is page content (sanitized):\n{sanitized}\n\nNow analyze..."
```

### 2. Schema Enforcement
- Every AI call uses Pydantic schema validation
- Malformed output → retry (max `AUDIT_AI_MAX_OUTPUT_REPAIRS`)
- Still malformed → stage fails safely, no fabricated output

### 3. Explicit Constraints in Every Prompt
- "NO invented findings"
- "NO promised revenue lifts"
- "Distinguish facts from interpretations"
- "Every claim must trace to URL + quote"

### 4. Role-Specific Framing
- Researcher: "Meticulous researcher"
- Strategist: "Practical strategist"
- Reviewer: "Skeptical adversarial reviewer"
- Recheck: "Independent auditor"

### 5. Output Format Enforcement
- JSON only, matching exact schema
- No markdown, no explanations outside JSON
- IDs follow patterns (`issue_xxx`, `fix_xxx`)

---

## Model Configuration

| Stage | Model Env Var | Fallback |
|-------|---------------|----------|
| Researcher | `AUDIT_AI_PRIMARY_MODEL` | `AUDIT_AI_FIX_MODEL` |
| Strategist | `AUDIT_AI_FIX_MODEL` | `AUDIT_AI_PRIMARY_MODEL` |
| Reviewer | `AUDIT_AI_REVIEWER_MODEL` | `AUDIT_AI_PRIMARY_MODEL` |
| Recheck | `AUDIT_AI_PRIMARY_MODEL` | `AUDIT_AI_FIX_MODEL` |
| Outreach | `AUDIT_AI_PRIMARY_MODEL` | `AUDIT_AI_FIX_MODEL` |

### Free Model Setup (Current)
```bash
AUDIT_AI_PROVIDER=openrouter
AUDIT_OPENROUTER_API_KEY=sk-or-v1-...
AUDIT_AI_PRIMARY_MODEL=openrouter/z-ai/glm-5.3:free
AUDIT_AI_MAX_COST_PER_BUSINESS=0
AUDIT_AI_MAX_DAILY_BUDGET=0
```

### Request Caps (Still Apply to Free Models)
```bash
AUDIT_AI_DAILY_REQUEST_LIMIT=50
AUDIT_AI_MAX_REQUESTS_PER_BUSINESS=7
AUDIT_AI_MAX_OUTPUT_REPAIRS=1
```

---

## Debugging AI Calls

```bash
# View all attempts today
python3 -m src.app requests

# Database inspection
sqlite3 private/audit.db "
SELECT stage, model, status, tokens_used, cost_usd, error, created_at
FROM ai_request_log
ORDER BY created_at DESC LIMIT 20;
"

# Check circuit breaker state
# Shown in dashboard "AI Request Usage" panel
```

## Adding a New Prompt

1. Create `ai_training/prompts/new_stage.md`
2. Create `ai_training/schemas/new_stage_output.json`
3. Add stage to `src/quality_control.py` pipeline
4. Add test in `tests/test_quality_control.py`
5. Update this reference