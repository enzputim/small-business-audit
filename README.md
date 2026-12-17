# Auditing-business folder

This folder collects everything from your small-business website audit / outreach project and turns the work into something reusable for a CV or portfolio. Completed 16 December 2026.

## Start here

| If you need… | Open |
|---|---|
| The shareable paper / writing sample | [`paper/small-business-mistakes-paper.pdf`](paper/small-business-mistakes-paper.pdf) (10 pages, print-ready) |
| Editable source of the paper | [`paper/small-business-mistakes-paper.html`](paper/small-business-mistakes-paper.html) |
| Sources and figures behind the paper | [`paper/SOURCES.md`](paper/SOURCES.md) |
| CV / LinkedIn / interview text | [`cv/CV_PROJECT_ENTRY.md`](cv/CV_PROJECT_ENTRY.md) — ready to paste, real numbers filled in |
| A practical audit tool | [`audit-kit/small-business-audit-checklist.pdf`](audit-kit/small-business-audit-checklist.pdf) (3 pages) and its editable sources |
| Your original audits and outreach record | [`originals/`](originals/) — 11 website review PDFs + handoff for 6 contacted businesses |

## Folder map

```text
auditing-business/
├── README.md                                 ← this file
├── originals/
│   ├── README.md                             ← what's here + headline CV numbers
│   ├── AUDIT_INDEX.md                        ← catalogue of every audit + CV totals
│   ├── audits/                               ← 11 website review PDFs (12 files)
│   ├── emails/                               ← empty; add exported sent-emails if you have them
│   └── notes/
│       └── small_business_website_fixes_audit_handoff (1).md  ← outreach record for 6 businesses
├── paper/
│   ├── small-business-mistakes-paper.pdf     ← main deliverable (10 pages)
│   ├── small-business-mistakes-paper.html    ← editable styled source
│   └── SOURCES.md                            ← sources, key figures, verification notes
├── cv/
│   └── CV_PROJECT_ENTRY.md                   ← CV entry, LinkedIn text, interview answer (filled in)
└── audit-kit/
    ├── small-business-audit-checklist.pdf    ← 8 areas, 24 questions, scoring sheet
    ├── small-business-audit-checklist.html   ← editable styled source
    └── small-business-audit-checklist.md     ← editable Markdown source
```

## What you did (headline numbers for your CV)

From `originals/AUDIT_INDEX.md`:

- **11 unique businesses** received a written website customer-journey review (3 prioritised issues each, with "why it matters" + "what I recommend" + copy blocks), dated 28 Nov 2026.
- **6 businesses** documented in the outreach handoff with contact emails, anchor issues and 2 further verified website issues each (a separate group — no overlap with the 11 review PDFs).
- **17 unique small businesses engaged** across outreach and written reviews.
- Prepared by **Enzo (enzputim@gmail.com)**.

Sectors covered: canvas/marine upholstery, music tuition, pottery studio, pet grooming, ice cream, driver training, martial arts, local business directory, commercial cleaning, bookshop, cakes, florist, clothing, bindery, ceramics, bike shop.

## What the paper says (short version)

**The Mistakes That Sink Small Businesses** is a 10-page, source-cited brief covering eight recurring risks:

1. Running on empty — no cash cushion
2. Building something nobody is buying — no market need
3. Chasing a hot trend — bad timing
4. Underpricing and bad unit economics
5. Borrowing fast, expensive money to plug losses
6. Blurring business and personal money
7. Betting on an insurance policy you never read
8. Doing it by hand — not adopting or not finishing the right tools

Each section has three "Audit yourself" questions, and the brief ends with a one-table summary, a method-and-limitations section, and full source links. All figures come from official public data (BLS Business Employment Dynamics, Federal Reserve Small Business Credit Survey, CB Insights, SBA Office of Advocacy) and are cited with URLs in `paper/SOURCES.md`.

## Rebuilding the PDFs

The PDFs were generated with WeasyPrint from the HTML files. To regenerate after editing the HTML:

```bash
python3 -m venv .venv && .venv/bin/pip install weasyprint
cd paper && ../.venv/bin/python -c "from weasyprint import HTML; HTML('small-business-mistakes-paper.html').write_pdf('small-business-mistakes-paper.pdf')"
cd ../audit-kit && ../.venv/bin/python -c "from weasyprint import HTML; HTML('small-business-audit-checklist.html').write_pdf('small-business-audit-checklist.pdf')"
```
