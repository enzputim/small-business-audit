# Skill: pdf-qa

Quality-assures generated business-specific audit PDFs before approval.

## Purpose
Render and inspect the generated PDF for overflow, broken page breaks, missing
fonts, awkward spacing, unreadable sections, and confirm it contains correct
business-specific evidence (not a copy of the portfolio report).

## When to use
- After `python -m src.app pdf <id>` generates a draft PDF
- Before marking a PDF ready for approval/delivery

## How it works
`qa_pdf()` opens the generated PDF with pypdfium2 and checks:
- Page count
- Each page has extractable text (not blank/broken)
- Renderable without errors
- Business name and website appear in the text (business-specific)
- PDF hash differs from `audit-report.pdf` (not a copy)

## Output
QA report dict (`ok`, list of checks). The `generated_audits` record is updated
with `quality_checked_at` and `quality_checker`.

## Safety
- Never overwrites original audit PDFs in `originals/audits/`.
- Generated PDFs stored in `private/pdfs/` as versioned files linked to evidence.
