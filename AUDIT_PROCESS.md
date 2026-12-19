# Audit Process — How We Build Each Website Review

This documents the end-to-end process for producing one audit PDF. It's a working reference, not a prompt.

---

## 1. Understand the Business

- Read the live website as a first-time visitor would.
- Identify what the business sells, who it serves, and the primary action a visitor wants to take (buy, book, visit, enquire).
- Use only the website itself as the source. Don't invent audience profiles.

## 2. Map the Customer Journey

Walk the main flow from entry to decision point:

- **Ecommerce / retail**: product discovery → product understanding → delivery/returns info → cart → checkout (only what's safely accessible)
- **Services**: service understanding → suitability → process → location/coverage → pricing (if published) → enquiry/booking route
- **Hospitality / experiences**: offer → dates/availability → practical details → location → requirements → booking route
- **Physical location**: what's offered → where → when open (if verifiable) → how to visit/contact

Follow internal links. Note pages that fail to load or return errors.

## 3. Inspect & Record Evidence

For every candidate issue, capture:

- Exact URL
- Page section / element
- Direct observation (what is visible)
- Customer question or task affected
- Whether the information exists elsewhere on the site
- Whether the feature was actually tested
- Confidence level and limitations

Label each observation: `confirmed`, `interpretation`, or `unverified`. Only `confirmed` observations anchor recommendations.

## 4. Search for Existing Solutions

Before calling something missing, search:

- Site navigation, footer, FAQ, policy pages
- Product/service detail pages
- Linked booking or purchasing systems

If the info exists but is hard to find, frame it as a **discoverability** issue, not an absence.

## 5. Select the Three Strongest Issues

Criteria:

- Distinct from each other (not variations of the same problem)
- Meaningful customer relevance
- Fix is manageable through the site's existing editor/tools
- Owner can realistically implement it without specialist development

Prefer fewer, stronger recommendations over a longer list of weak ones.

## 6. Write Each Recommendation (Fixed Structure)

Every issue in the PDF follows this exact structure:

### [Specific Title — outcome-focused, not problem-focused]

**What's the issue?**  
Verbatim observation with exact page URL. What a customer sees and where they get stuck.

**Why it matters**  
The customer question, uncertainty, or extra effort this creates. Cautious language — no promised revenue lifts.

**What I recommend**  
The finished customer-facing result: where it lives, what content/links/actions it includes.

**Alternative** *(only if genuinely different and useful)*  
A second valid approach the owner could take instead.

---

## 7. Optional Implementation Guide

Where the platform is verified and steps are reliable:

1. Page to edit
2. Section to locate
3. What to change
4. Example wording (clearly labelled as suggestion)
5. Preview/publish check
6. Visitor test: can a first-time customer now find the info or complete the action more easily?

If platform is uncertain: give platform-neutral guidance and say so. Never invent menu names, settings, or capabilities.

## 8. Final Evidence Review

Re-open every cited page. Confirm the report matches what's currently visible. Remove anything relying on outdated, inaccessible, or inferred information.

## 9. PDF Output Format

Standardised 3-page A4 layout (Georgia, per-business accent colour):

- **Eyebrow**: `WEBSITE CUSTOMER-JOURNEY REVIEW`
- **H1**: Business name
- **Meta line**: `Website reviewed: [url] | Focus: [3-issue summary]`
- **Intro**: 1 paragraph — perspective taken, what was found
- **Three numbered H2 issues**, each with H3 subsections: `What's the issue?` / `Why it matters` / `What I recommend` / `Alternative`
- **Callout boxes** (optional): suggested copy, tables, or bullet summaries
- **Summary H2**: 1 paragraph tying the three fixes together
- **Footer**: `Prepared by Enzo | enzputim@gmail.com` + page X of 3
- **Left accent bar** on page 1 running full height

---

## Quality Checks Before Finalising

- [ ] Issue directly supported by evidence?
- [ ] Relevant pages checked for existing solutions?
- [ ] Solution addresses the same issue?
- [ ] Realistic for this owner's skill level?
- [ ] Assumptions labelled?
- [ ] Owner couldn't reasonably say "we already have that"?
- [ ] No invented prices, hours, policies, metrics, or financial claims?
- [ ] Observed facts separated from interpretations?