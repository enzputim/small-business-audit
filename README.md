# Small-Business Website Audit Project

This folder holds 16 small-business website audits. Each review covers three specific issues found on the live website, why each issue matters, and a practical fix the owner can make in their site editor.

## Start here

| If you need… | Open |
|---|---|
| The main audit report | [`index.html`](index.html) — live at enzputim.github.io/small-business-audit/ |
| PDF version of the report | [`audit-report.pdf`](audit-report.pdf) |
| All 16 audit PDFs | [`originals/audits/`](originals/audits/) |
| Full catalogue | [`originals/AUDIT_INDEX.md`](originals/AUDIT_INDEX.md) |

## Folder map

```text
auditing-business/
├── README.md                                 ← this file
├── index.html                                ← main audit report (served via GitHub Pages)
├── audit-report.pdf                          ← PDF version of the report
└── originals/
    ├── README.md                             ← what's here + headline numbers
    ├── AUDIT_INDEX.md                        ← catalogue of every audit
    └── audits/                               ← 16 website review PDFs (3 issues each)
```

## What was done

I audited the websites of 16 small businesses. Each audit followed the same structure: three specific issues found on the live website, why each issue costs the business money, and a practical editor-level fix — no rebuild required.

**Headline numbers:**
- 16 website audits
- 48 specific issues identified (3 per audit)
- 16 full audit reports in the repository

Sectors covered: bakery, florist, clothing boutique, bookbinding studio, pottery classes, bike shop, canvas/marine upholstery, music lessons, pet grooming, ice cream, driving school, martial arts, local business directory, commercial cleaning, bookshop.

## What the report covers (`index.html`)

The report explains the project, lists the five most common problems found across all 16 audits (with real examples and fixes), shows three detailed audit case studies, and lists every business audited. All 16 individual audit PDFs are in `originals/audits/` for verification.

## GitHub Pages

The live site is at: **https://enzputim.github.io/small-business-audit/**

## Rebuilding the PDFs

The report PDF was generated from `index.html` with WeasyPrint:

```bash
pip install weasyprint
python3 -c "from weasyprint import HTML; HTML('index.html').write_pdf('audit-report.pdf')"
```
