# Small-Business Website Audit Project

This folder collects the small-business website audit project — 17 websites audited, each with a written review of three specific issues, why each matters, and a practical fix.

## Start here

| If you need… | Open |
|---|---|
| The main audit report | [`index.html`](index.html) — live at enzputim.github.io/small-business-audit/ |
| PDF version of the report | [`audit-report.pdf`](audit-report.pdf) |
| All 17 audit PDFs | [`originals/audits/`](originals/audits/) |
| Outreach record (6 businesses) | [`originals/notes/small_business_website_fixes_audit_handoff (1).md`](originals/notes/small_business_website_fixes_audit_handoff%20(1).md) |
| Full catalogue | [`originals/AUDIT_INDEX.md`](originals/AUDIT_INDEX.md) |

## Folder map

```text
auditing-business/
├── README.md                                 ← this file
├── index.html                                ← main audit report (served via GitHub Pages)
├── audit-report.pdf                          ← PDF version of the report
├── originals/
│   ├── README.md                             ← what's here + headline numbers
│   ├── AUDIT_INDEX.md                        ← catalogue of every audit
│   ├── audits/                               ← 17 website review PDFs (3 issues each)
│   ├── emails/                               ← empty; add exported sent-emails if you have them
│   └── notes/
│       └── small_business_website_fixes_audit_handoff (1).md  ← outreach record for 6 businesses
```

## What was done

I audited the websites of 17 small businesses. Each audit followed the same structure: three specific issues found on the live website, why each issue costs the business money, and a practical editor-level fix — no rebuild required.

**Headline numbers:**
- 17 website audits
- 51 specific issues identified (3 per audit)
- 17 full audit reports in the repository

Sectors covered: bakery, florist, clothing boutique, bookbinding studio, pottery classes, bike shop, canvas/marine upholstery, music lessons, pet grooming, ice cream, driving school, martial arts, local business directory, commercial cleaning, bookshop.

## What the report covers (`index.html`)

The report explains the project, lists the five most common problems found across all 17 audits (with real examples and fixes), shows three detailed audit case studies, and lists every business audited. All 17 individual audit PDFs are in `originals/audits/` for verification.

## GitHub Pages

The live site is at: **https://enzputim.github.io/small-business-audit/**

## Rebuilding the PDFs

The report PDF was generated from `index.html` with WeasyPrint:

```bash
pip install weasyprint
python3 -c "from weasyprint import HTML; HTML('index.html').write_pdf('audit-report.pdf')"
```
