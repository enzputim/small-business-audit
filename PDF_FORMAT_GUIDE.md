# PDF Format Guide — How to Create Audit PDFs That Match the Standard

This document explains the exact visual specification for the 3-page audit PDFs. Follow this precisely so every PDF in the collection looks identical in structure, typography, and layout.

---

## Page Structure (3 Pages Exactly)

| Page | Content |
|------|---------|
| **Page 1 (Cover)** | Dark navy background, business name, eyebrow, subtitle, meta line (website + focus) |
| **Page 2** | Custom intro paragraph → Issue 1 → Issue 2 (starts here or page 3) |
| **Page 3** | Remaining issues → Summary → Footer |

**No extra pages. No blank pages. Exactly 3 pages.**

---

## Typography & Colors

| Element | Font | Size | Color | Notes |
|---------|------|------|-------|-------|
| Body text | DejaVu Serif / Georgia | 10pt | #1f2937 | Line height 1.5 |
| Headings (h1-h4) | DejaVu Sans / Arial | varies | #14213d | |
| Eyebrow (cover) | DejaVu Sans | 8.2pt | *accent* | Uppercase, letter-spacing 0.22em |
| Business name (cover h1) | DejaVu Sans | 30pt | #fbf8f0 | Bold, line-height 1.08 |
| Subtitle (cover) | DejaVu Serif | 13pt | #cfd6e2 | |
| Meta line | DejaVu Sans | 9pt | #95a3b8 | "Website reviewed: [url] \| Focus: [summary]" |
| Section h2 | DejaVu Sans | 17pt | #14213d | With kicker span above |
| Kicker (h2 .kicker) | DejaVu Sans | 7.5pt | *accent* | **Uppercase**, letter-spacing 0.2em |
| Issue h3 | DejaVu Sans | 11.5pt | #14213d | Numbered "1." "2." "3." |
| Subsection h4 | DejaVu Sans | 10pt | *accent* | **Sentence case** (not uppercase!) |
| Intro lede | DejaVu Serif | 11pt | #374151 | First paragraph after cover |
| Footer left | DejaVu Sans | 7pt | #6b7280 | "Prepared by Enzo \| enzputim@gmail.com" |
| Footer right | DejaVu Sans | 7.5pt | #14213d | "Business Name — Website Review Page X of 3" |

### Accent Colors (Per Business)
Each business gets a unique accent color used for: eyebrow, rule, kicker, h4, issue borders, left accent bar.
- Happy Sky: `#8B4513` (Saddle Brown)
- Windmill Flowers: `#228B22` (Forest Green)
- Phlox: `#DA70D6` (Orchid)
- City Càphê: `#D2691E` (Chocolate)
- Titanias Garden: `#8FBC8F` (Dark Sea Green)

---

## Page 1 — Cover (Separate @page cover)

```
┌─────────────────────────────────────────────────────────┐
│  ████  ← Left accent bar (4mm wide, full height)        │
│                                                         │
│  [Rule: 18mm wide, 2.2mm high, accent color]           │
│                                                         │
│  WEBSITE CUSTOMER-JOURNEY REVIEW  ← Eyebrow            │
│                                                         │
│  Business Name                                          │
│                                                         │
│  Three specific issues found on the live website,      │
│  why each costs the business money, and a practical    │
│  editor-level fix — no rebuild required.               │
│                                                         │
│  Website reviewed: https://example.com  |  Focus: ...  │
│                                                         │
│  (Footer suppressed on cover page)                     │
└─────────────────────────────────────────────────────────┘
```

- Background: `#0f1b2d` (dark navy)
- Text: `#f4efe4` (cream)
- Accent rule: 18mm × 2.2mm in accent color
- Eyebrow: "WEBSITE CUSTOMER-JOURNEY REVIEW" in accent color, uppercase, letter-spacing 0.22em
- **Left accent bar**: 4mm wide, full page height, accent color, positioned at left edge (bleeds into margin)

---

## Page 2 — Issues Begin

Flows continuously from cover (no page break before content).

```
I took a look through your website from the perspective of...
[Custom intro paragraph per business — 2-3 sentences]

1. Issue Title
What's the issue?
[Observation with exact URL and customer impact]

Why it matters
[Customer question/uncertainty/extra effort — cautious language]

What I recommend
[Specific fix: where, what content/links/actions, example wording]

Alternative
[Second valid approach, only if genuinely different]

2. Issue Title
...
```

### Issue Formatting Rules
- **Issue number**: "1." "2." "3." with period, bold, 15pt, accent color
- **Issue title**: h3, 11.5pt, #14213d
- **Subsection headers (h4)**: "What's the issue?" / "Why it matters" / "What I recommend" / "Alternative" — **sentence case, not uppercase!**, 10pt, accent color, bold
- **Problem card**: Border 0.6pt #ddd6c6, top border 1.8pt accent color, padding 3mm 3.5mm 2.6mm, `page-break-inside: avoid`

---

## Page 3 — Remaining Issues + Summary

```
3. Issue Title
What's the issue?
...
Alternative
...

Summary
Small changes, real impact
These three fixes address the moments where a ready-to-buy
customer hesitates, gets confused, or gives up. They're not
redesigns — they're friction removal. Implement them one at
a time, test each with a real visitor, and watch the enquiries convert.
```

### Summary Section
- **h2**: "Summary" (no kicker, sentence case)
- **Paragraph**: Standard text (same for all businesses)
- **No "Prepared by" in content** — only in footer

---

## Footer (All Pages Except Cover)

```
Left (bottom-left):  Prepared by Enzo | enzputim@gmail.com
Right (bottom-right): Business Name — Website Review Page X of 3
```

- Font: DejaVu Sans
- Left: 7pt, #6b7280
- Right: 7.5pt, #14213d, bold
- **Cover page has no footer** (`@page cover { @bottom-left { content: none; } }`)

---

## Left Accent Bar (Page 1 Only)

A vertical bar running the full height of page 1:
- Width: 4mm
- Position: Left edge (bleeds 15mm into margin: `left: -15mm`)
- Height: 100%
- Color: Business accent color
- Implemented via `.cover::before` pseudo-element

---

## Margins & Page Setup

```css
@page {
    size: A4;
    margin: 16mm 15mm 16mm 15mm;  /* top right bottom left */
}
```

---

## Screen Preview Styles (Optional)

For viewing in browser (not print):
- Centered A4 pages with shadow
- Responsive down to mobile
- Same typography, different container styling

---

## Quality Checklist Before Generating

- [ ] Exactly 3 pages
- [ ] Cover page has left accent bar (full height, accent color)
- [ ] Cover background `#0f1b2d`, text `#f4efe4`
- [ ] Eyebrow: "WEBSITE CUSTOMER-JOURNEY REVIEW" uppercase, accent color
- [ ] Business name h1: 30pt, bold, `#fbf8f0`
- [ ] Meta line: "Website reviewed: [url] | Focus: [3-issue summary]"
- [ ] Custom intro paragraph (not generic template)
- [ ] 3 issues, numbered "1." "2." "3."
- [ ] Subsection headers: "What's the issue?" / "Why it matters" / "What I recommend" / "Alternative" — **sentence case**
- [ ] h4 color = accent color, **not uppercase**
- [ ] Summary h2 = "Summary" (no kicker, sentence case)
- [ ] Summary paragraph text matches standard exactly
- [ ] No "Prepared by" in content body
- [ ] Footer left: "Prepared by Enzo | enzputim@gmail.com"
- [ ] Footer right: "Business Name — Website Review Page X of 3"
- [ ] Cover page has NO footer
- [ ] Left accent bar on page 1 only (4mm, full height, accent color)
- [ ] Issue cards: top border 1.8pt accent color, `page-break-inside: avoid`

---

## Generating the PDF

```bash
# Using WeasyPrint (Python)
from weasyprint import HTML
HTML(string=html_content).write_pdf("output.pdf")
```

The HTML template with embedded CSS (as shown in `scripts/generate_5_pdfs_final.py`) produces exact matches when rendered with WeasyPrint.

---

## Common Mistakes to Avoid

| Mistake | Correct |
|---------|---------|
| `h4 { text-transform: uppercase; }` | `h4 { text-transform: none; }` |
| "SUMMARY" heading | "Summary" heading |
| Generic intro: "Three specific issues found..." | Custom intro per business |
| "Prepared by" in content body | Only in footer |
| Footer on cover page | No footer on cover page |
| Missing left accent bar | 4mm full-height bar on page 1 |
| `page-break-before: always` on issues | `page-break-inside: avoid` on cards |
| Kicker on Summary h2 | No kicker on Summary h2 |