# QC Stage E: Final Selection (Deterministic, Zero-AI)

## Role
This stage is DETERMINISTIC - no AI call. It applies fixed selection rules to the approved fixes.

## Input
- All fixes that passed Stages A-D (verdict: approve/confirm)
- Each fix with: issue category, evidence quality, reviewer verdict, recheck verdict

## Selection Algorithm (Zero AI)
```python
def select_final_fixes(approved_fixes):
    """
    Select up to 3 strong, distinct recommendations.
    """
    # 1. Filter: only fixes with ALL stages passing
    candidates = [f for f in approved_fixes 
                  if f.reviewer_verdict == "approve" 
                  and f.recheck_verdict in ("confirmed", "partial")]
    
    # 2. Score each candidate
    for fix in candidates:
        fix.score = 0
        # Evidence quality
        if fix.evidence_confidence == "high": fix.score += 3
        elif fix.evidence_confidence == "medium": fix.score += 2
        else: fix.score += 1
        
        # Reviewer confidence
        if fix.reviewer_confidence == "high": fix.score += 2
        elif fix.reviewer_confidence == "medium": fix.score += 1
        
        # Recheck confirmation
        if fix.recheck_verdict == "confirmed": fix.score += 3
        elif fix.recheck_verdict == "partial": fix.score += 1
        
        # Customer impact severity
        if fix.severity == "high": fix.score += 3
        elif fix.severity == "medium": fix.score += 2
        else: fix.score += 1
        
        # Fix confidence
        if fix.fix_confidence == "high": fix.score += 2
        elif fix.fix_confidence == "medium": fix.score += 1
    
    # 3. Sort by score descending
    candidates.sort(key=lambda f: f.score, reverse=True)
    
    # 4. Select top 3 with DISTINCT categories
    selected = []
    used_categories = set()
    for fix in candidates:
        if fix.category not in used_categories:
            selected.append(fix)
            used_categories.add(fix.category)
        if len(selected) >= 3:
            break
    
    # 5. If fewer than 3 distinct categories, fill with next best regardless of category
    if len(selected) < 3:
        for fix in candidates:
            if fix not in selected:
                selected.append(fix)
            if len(selected) >= 3:
                break
    
    return selected[:3]
```

## Output
- Creates immutable `audit_snapshot` record with:
  - Selected fix IDs (max 3)
  - All evidence URLs/quotes/hashes
  - Reviewer and recheck verdicts
  - Selection scores and reasoning
  - Timestamp and snapshot version

## Constraints
- MAX 3 fixes per business
- Must be DISTINCT issue categories (contradictory_info, missing_contact, unclear_cta, outdated_trust, buried_policy, other)
- If < 3 verified fixes → business marked `audited_partial`, NO cold outreach draft created
- Snapshot is append-only (database triggers prevent update/delete)
- PDF generation uses LATEST snapshot by default (zero live fetch/AI)