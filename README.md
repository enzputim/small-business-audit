# Small-Business Website Audit Project

This repository contains 21 small-business website audits. Each review covers three specific issues found on the live website, why each issue matters, and a practical fix the owner can make in their site editor — no rebuild required.

## Start here

| If you need… | Open |
|---|---|
| The main audit report | [`index.html`](index.html) — live at enzputim.github.io/small-business-audit/ |
| PDF version of the report | [`audit-report.pdf`](audit-report.pdf) |
| All 21 audit PDFs | [`audits/`](audits/) |
| Full catalogue | [`audits/AUDIT_INDEX.md`](audits/AUDIT_INDEX.md) |

## Folder map

```text
auditing-business/
├── README.md              ← this file
├── index.html             ← main audit report (served via GitHub Pages)
├── audit-report.pdf       ← PDF version of the report
├── AUDIT_PROCESS.md       ← methodology: how audits are conducted
├── BUSINESS_FINDER.md     ← how businesses are discovered & qualified
├── FIX_STANDARDS.md       ← quality bar for every recommendation
└── audits/
    ├── README.md          ← what's here + headline numbers
    ├── AUDIT_INDEX.md     ← catalogue of every audit
    └── *.pdf              ← 21 website review PDFs (3 issues each)
```

## What was done

I audited the websites of 21 small businesses. Each audit followed the same structure: three specific issues found on the live website, why each issue costs the business money, and a practical editor-level fix — no rebuild required.

**Headline numbers:**
- 21 website audits
- 63 specific issues identified (3 per audit)
- 21 full audit reports in the repository

Sectors covered: bakery, florist, clothing boutique, bookbinding studio, pottery classes, bike shop, canvas/marine upholstery, music lessons, pet grooming, ice cream, driving school, martial arts, local business directory, commercial cleaning, bookshop, coffee/Vietnamese, Japanese bakery, garden center.

## What the report covers (`index.html`)

The report explains the project, lists the five most common problems found across all 21 audits (with real examples and fixes), and lists every business audited. All 21 individual audit PDFs are in `audits/` for verification.

## GitHub Pages

The live site is at: **https://enzputim.github.io/small-business-audit/**

## Rebuilding the PDFs

The report PDF was generated from `index.html` with WeasyPrint:

```bash
pip install weasyprint
python3 -c "from weasyprint import HTML; HTML('index.html').write_pdf('audit-report.pdf')"
```

Individual audit PDFs in `audits/` were generated with the same tool using a consistent 3-page template matching the original 16 audit format.