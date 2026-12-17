# Small-Business Website Audit Project

This folder collects the small-business website audit / outreach project — 17 businesses audited, November–December 2026. Completed 17 December 2026.

## Start here

| If you need… | Open |
|---|---|
| The main audit report (CV link) | [`index.html`](index.html) — live at enzputim.github.io/small-business-audit/ |
| All 17 audit PDFs | [`originals/audits/`](originals/audits/) |
| Outreach record (6 businesses) | [`originals/notes/small_business_website_fixes_audit_handoff (1).md`](originals/notes/small_business_website_fixes_audit_handoff%20(1).md) |
| Full catalogue + CV numbers | [`originals/AUDIT_INDEX.md`](originals/AUDIT_INDEX.md) |
| CV / LinkedIn / interview text | [`cv/CV_PROJECT_ENTRY.md`](cv/CV_PROJECT_ENTRY.md) |
| Audit checklist tool | [`audit-kit/`](audit-kit/) |

## Folder map

```text
auditing-business/
├── README.md                                 ← this file
├── index.html                                ← main audit report (served via GitHub Pages)
├── audit-report.pdf                          ← PDF version of the report
├── cv/
│   └── CV_PROJECT_ENTRY.md                   ← CV entry, LinkedIn text, interview answer
├── audit-kit/
│   ├── small-business-audit-checklist.pdf    ← 24-question audit checklist with scoring sheet
│   ├── small-business-audit-checklist.html
│   └── small-business-audit-checklist.md
├── originals/
│   ├── README.md                             ← what's here + headline CV numbers
│   ├── AUDIT_INDEX.md                        ← catalogue of every audit + CV totals
│   ├── audits/                               ← 17 website review PDFs (3 issues each)
│   ├── emails/                               ← empty; add exported sent-emails if you have them
│   └── notes/
│       └── small_business_website_fixes_audit_handoff (1).md  ← outreach record for 6 businesses
```

## What you did (headline numbers for your CV)

From `originals/AUDIT_INDEX.md`:

- **17 unique small businesses** audited — each received a written website customer-journey review with 3 prioritised issues, "why it matters" and "what I recommend" fixes
- **6 of those 17** were contacted by email with a free review offer (documented in the outreach handoff)
- **51 specific issues** identified across the 17 audits (3 per business)
- Dates: **November–December 2026**
- Prepared by **Enzo (enzputim@gmail.com)**

Sectors covered: bakery, florist, clothing boutique, bookbinding studio, pottery classes, bike shop, canvas/marine upholstery, music lessons, pet grooming, ice cream, driving school, martial arts, local business directory, commercial cleaning, bookshop.

## What the report covers (`index.html`)

The main report explains the project, lists the 5 most common problems found across all 17 websites (with real examples and fixes), shows 3 detailed audit case studies, and lists every business audited. All 17 individual audit PDFs are in `originals/audits/` for verification.

## GitHub Pages

The live site is at: **https://enzputim.github.io/small-business-audit/**  
Serves `index.html` as the homepage. Put this link on your CV.

## Rebuilding the PDFs

The report PDF was generated from `index.html` with WeasyPrint. The audit checklist PDF was generated from `audit-kit/small-business-audit-checklist.html`.

```bash
pip install weasyprint
python3 -c "from weasyprint import HTML; HTML('index.html').write_pdf('audit-report.pdf')"
python3 -c "from weasyprint import HTML; HTML('audit-kit/small-business-audit-checklist.html').write_pdf('audit-kit/small-business-audit-checklist.pdf')"
```
