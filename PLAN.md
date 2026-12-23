# Restructuring Plan

## 1. Branch Restructuring
- Rename `main` → `automation` (the automated system code)
- Rename `gh-pages` → `main` (the showcase branch for admission officers)
- Push both to origin

## 2. Send 5 Email Drafts
- Current drafts in `awaiting_approval` status for:
  1. Happy Sky Japanese Bakery (FAQ missing contact details)
  2. Windmill Flowers (sold-out workshop on homepage)
  3. Phlox (small URL detail)
  4. City Càphê (lunch ordering CTA)
  5. Titanias Garden (Sunday delivery inconsistency)
- Send via CLI using `python3 -m src.app outreach send` or dashboard equivalent
- Capture send confirmation (Message-ID, timestamp)

## 3. Create Evidence for Each Sent Email
- Generate PDF evidence for each sent email (subject, body, recipient, timestamp, Message-ID)
- Store in `private/evidence/emails/` on automation branch
- Also create human-readable markdown summaries

## 4. AI Training Folder
- In `automation` branch: Structured JSON/YAML for AI consumption (prompts, schemas, workflows)
- In `main` branch: Human-readable .md guides (workflow overview, how-to-run, key concepts)

## 5. Update Report (index.html on main branch)
- Combine all 21 businesses (16 original + 5 new) in one table
- No separation/indication between original and new
- Update stats (21 audits, 63 issues)
- Keep original audit PDFs in originals/, add new ones if generated

## 6. Sync Changes
- Push automation branch
- Push main branch (formerly gh-pages)
- Ensure GitHub Pages still serves from main branch