# Audit Process — How We Build Each Website Review

Personal working reference. Not a prompt.

---

## 1. Understand the Business

Read the live site as a first-time visitor. What do they sell? Who's it for? What's the main thing someone wants to do — buy, book, visit, enquire? Use only the website itself. Don't invent personas.

## 2. Map the Customer Journey

Walk the main flow from entry to decision point:

- **Ecommerce/retail**: product discovery → understanding → delivery/returns → cart → checkout (only what's safely accessible)
- **Services**: understanding → suitability → process → location/coverage → pricing (if published) → enquiry/booking
- **Hospitality/experiences**: offer → dates/availability → practical details → location → requirements → booking
- **Physical location**: what's offered → where → when open (if verifiable) → how to visit/contact

Follow internal links. Note broken pages.

## 3. Inspect & Record Evidence

For every candidate issue, capture:

- Exact URL
- Page section/element
- Direct observation (what's visible)
- Customer question or task affected
- Whether the info exists elsewhere on the site
- Whether the feature was actually tested
- Confidence level and limitations

Label each: `confirmed`, `interpretation`, or `unverified`. Only `confirmed` anchors recommendations.

## 4. Search for Existing Solutions

Before calling something missing, check:

- Site navigation, footer, FAQ, policy pages
- Product/service detail pages
- Linked booking/purchasing systems

If the info exists but is hard to find, it's a **discoverability** issue, not an absence.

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
Verbatim observation with exact page URL. What the customer sees and where they get stuck.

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
- **Snapshot identity**: PDFs are generated from the immutable audit snapshot
  and include the reviewed date and snapshot ID; rejected findings are never
  included
- **Intro**: 1 paragraph — perspective taken, what was found
- **Three numbered H2 issues**, each with H3 subsections: `What's the issue?` / `Why it matters` / `What I recommend` / `Alternative`
- **Callout boxes** (optional): suggested copy, tables, or bullet summaries
- **Summary H2**: 1 paragraph tying the three fixes together
- **Footer**: page X of 3 (no personal name or email)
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

---

## 10. Discovery and Outreach Review

- Discovery is not restricted by place or industry when `AUDIT_COUNTRIES`,
  `AUDIT_CITIES`, and `AUDIT_INDUSTRIES` are unset. Candidate websites are still
  gated by deterministic qualification/preflight: plausible small/independent
  business, real website, and a usable public email (no placeholders/chain/spam).
- Request caps are enforced by the governor (`AUDIT_AI_DAILY_REQUEST_LIMIT`
  default 50, `AUDIT_AI_MAX_REQUESTS_PER_BUSINESS` default 7). Dollar cost caps
  are optional and may be set to 0 for free models.

## 11. Dashboard Review and Outreach

- The local dashboard (`http://127.0.0.1:5000`) opens without a login on
  loopback; POST actions remain CSRF-protected. LAN access requires the
  configured/generated access token.
- Each business has a dossier page showing profile/contact source, immutable
  snapshot date when available, evidence links/quotes, up to three verified
  fixes with review/recheck, drafts, actual sent email, PDFs, replies, and
  conservative impact events.
- The AI request panel shows today's request count against the cap, tokens/cost,
  stage/status breakdown, last 429, circuit state/blocked-until, and sanitized
  recent attempts. The queue panel shows deferred/blocked jobs with reasons and
  next retry.
- New outreach drafts are created ready for one-click sending. The daily
  preparation mirrors reply drafts first (separate reply safety cap) and up to
  the remaining daily cold allowance (default 3) of eligible initial drafts
  into Gmail Drafts; skipped cold backlog waits for the next day. Mirrored
  drafts and SMTP sends share a persisted stable Message-ID so Gmail edits and
  Sent items match reliably.
- A ready outreach draft is sent by one human click (**Send**) or **Send All
  Ready**, subject to the daily cap and cold/reply caps. Nothing sends
  automatically. Provider/SMTP acceptance is recorded as `accepted` and is never
  claimed as delivery. One-click Send refreshes Gmail-edited content when
  feasible and removes the Gmail mirror after acceptance (retrying cleanup on
  sync if deletion fails).
- **Sync Gmail (Inbox + Sent)** reads Sent first, records actual Gmail-sent
  subject/body/recipient as `accepted` with source `gmail_sent_sync` (deduped by
  Message-ID/custom header), and prevents a duplicate dashboard send. A mirror
  deleted without sending is marked `missing` for manual decision and is not
  recreated endlessly. Replies, do-not-contact, or bounces cancel unsent cold
  mirrors.
- Reply classification is rule-first: obvious request-PDF, unsubscribe/refusal,
  out-of-office/auto-reply/bounce, and clear interest/decline replies use zero
  AI. Only genuinely ambiguous replies make at most one counted AI request
  within the daily cap; failures go to manual review instead of guessing.
- A request-PDF reply reuses or generates a QA-passed snapshot PDF (zero AI,
  zero live website recrawl), creates a threaded reply draft with the
  attachment, and mirrors it into Gmail Drafts for one-click Send. Nothing
  sends automatically. Any inbound reply stops future cold outreach and cancels
  unsent cold drafts/mirrors for that business.
- Observed replies and bounces create conservative impact events; manual tags
  are labelled `source=manual`; "implemented" is never inferred from an email
  without clear evidence. Dossiers can be exported as JSON or Markdown under
  `private/dossiers/` only.
- Reject/skip remains available for drafts the reviewer does not want to send.
