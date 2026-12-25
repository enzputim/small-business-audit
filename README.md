# Small-Business Website Audit Portfolio

A portfolio of **21 small-business website reviews**, covering **63 prioritised findings** and practical, owner-friendly fixes. Each review examines the customer journey on a real business website and explains what was observed, why it may create friction, and how the business could improve it using its existing site editor.

## View the work

- **[Live portfolio](https://enzputim.github.io/small-business-audit/)** — the GitHub Pages project page.
- **[Main report PDF](audit-report.pdf)** — project overview, methodology, recurring patterns and audited-business list.
- **[21 individual audit PDFs](audits/)** — the supporting business-by-business reviews.

## What the project demonstrates

- Website research and customer-journey analysis across 21 independent businesses.
- Identification of concrete usability, information-architecture, contact and conversion-path friction.
- Evidence-led recommendations with page references and practical implementation guidance.
- Consistent report production: three prioritised issues per business, impact explanation, recommended fix and summary.
- Portfolio documentation and publishing with GitHub Pages.

The audits cover a range of sectors, including retail, food, local services, education, creative studios and hospitality.

## Method

Each review follows a consistent process:

1. Understand the business's offer and the main action a visitor needs to complete.
2. Inspect relevant pages and follow the customer journey to the point of enquiry, booking, purchase or visit.
3. Record the page and observed issue, checking whether the information exists elsewhere on the site.
4. Prioritise three distinct, actionable findings.
5. Explain the customer friction and recommend a realistic fix that can usually be made in the existing website editor.

The recommendations are qualitative website reviews. They do **not** claim measured conversion lifts, revenue impact, or that a business implemented a suggested change unless that outcome has been independently verified. Website content can change after the review date.

See [AUDIT_PROCESS.md](AUDIT_PROCESS.md), [BUSINESS_FINDER.md](BUSINESS_FINDER.md) and [FIX_STANDARDS.md](FIX_STANDARDS.md) for the working standards.

## Repository structure

```text
.
├── README.md
├── index.html             # GitHub Pages portfolio page
├── audit-report.pdf       # Main portfolio report
├── src/audit-report.html  # Source document for the main report
├── AUDIT_PROCESS.md
├── BUSINESS_FINDER.md
├── FIX_STANDARDS.md
└── audits/                # 21 individual business audit PDFs
```

## Updating the published report

GitHub Pages uses `index.html` as the site entry point. It links to `audit-report.pdf` and the individual audit PDFs.

The main report source is `src/audit-report.html`. To rebuild it:

```bash
weasyprint src/audit-report.html audit-report.pdf
```

Then commit the updated PDF to `main` and wait for GitHub Pages to publish. **Do not generate the PDF from `index.html`:** that file is the portfolio page, not the report source. Keep the individual PDFs in `audits/` in sync with the count and list in the main report.

## Separate automation prototype

The `automation` branch contains a separate Python application exploring business discovery, website research, evidence-based AI quality control, outreach drafting, reply handling, PDF generation and a local dashboard. It is not the application deployed by the GitHub Pages site.

That branch's documentation reports extensive offline/mock testing, but also states that live AI, discovery and email integrations were not verified in that environment. The five additional reviews originally produced there were recovered and reformatted for this portfolio, bringing the main set to 21 businesses and 63 findings. Treat the underlying automation work as a prototype until its live integrations and outputs are independently verified.

## Project scope and limitations

These are practical website-improvement reviews, not formal legal, security, accessibility-conformance or SEO audits. Findings describe what was visible during research; business owners should confirm current details before acting on them.
