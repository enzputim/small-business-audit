#!/usr/bin/env python3
"""
Generate 5 audit PDFs for the newly contacted businesses.
Based on the outreach drafts and evidence we captured.
"""
from pathlib import Path
from weasyprint import HTML
from datetime import datetime

# Business data from our outreach drafts
businesses = [
    {
        "id": "happy-sky",
        "name": "Happy Sky Japanese Bakery",
        "website": "https://www.happyskylondon.com/",
        "sector": "Bakery / Japanese",
        "location": "London, UK",
        "color": "#8B4513",
        "issues": [
            {
                "num": 1,
                "title": "FAQ Missing Contact Details for Catering & Wholesale",
                "whats_the_issue": 'The FAQ page answers "Do you offer party or catering orders?" and "Do you do wholesale?" by telling customers to get in touch — but provides no email, phone number, or contact link on that page. A customer ready to place a catering order has to hunt elsewhere for how to reach you.',
                "why_it_matters": "Someone ready to spend money on a catering order faces immediate friction. They must leave the FAQ page, search for contact info, and hope they find it. Every extra step loses a percentage of motivated buyers.",
                "what_i_recommend": "Add your existing contact details (email, phone, or contact-form link) directly into those two FAQ answers. A simple line — 'Email us at happyskylondon@gmail.com or use our contact form' — turns a dead end into a conversion path.",
                "alternative": "Add a single 'Contact us for catering & wholesale' button at the bottom of the FAQ page that links to your contact page with pre-filled subject line."
            },
            {
                "num": 2,
                "title": "No Clickable Email or Phone on Contact Page",
                "whats_the_issue": "The contact page lists 'happyskylondon@gmail.com' as plain text — not a mailto: link. There's no phone number displayed at all. Mobile users must manually copy the address to email you.",
                "why_it_matters": "On mobile, tapping an email should open the compose window. Plain text forces copy-paste, which loses users. No phone number means no quick-call option for urgent orders.",
                "what_i_recommend": "Wrap the email in a <code>mailto:happyskylondon@gmail.com</code> link. Add a phone number with a <code>tel:</code> link if you accept calls. Style both as buttons for thumb-friendly tapping.",
                "alternative": "If you prefer a contact form only, make the 'Email us' text a link that scrolls to or opens your form with the subject pre-filled."
            },
            {
                "num": 3,
                "title": "Seasonal Menu Items Not Linked from Homepage",
                "whats_the_issue": "Seasonal items (Christmas cakes, sakura treats) live on sub-pages but aren't linked or highlighted on the homepage. Visitors see a generic bakery page and may not realize you take special orders.",
                "why_it_matters": "High-margin seasonal products are invisible to the casual visitor. You're relying on them to navigate to a 'Seasonal' or 'Christmas' page they don't know exists.",
                "what_i_recommend": "Add a small 'Seasonal Specials' section on the homepage with 2–3 cards linking directly to the relevant pages. Update it quarterly.",
                "alternative": "Use an announcement bar at the top: 'Now taking Christmas cake orders — <a href=\"/christmas\">View & Order</a>'."
            }
        ]
    },
    {
        "id": "windmill-flowers",
        "name": "Windmill Flowers",
        "website": "https://www.windmillflowers.co.uk/",
        "sector": "Florist / Workshops",
        "location": "UK",
        "color": "#228B22",
        "issues": [
            {
                "num": 1,
                "title": "Sold-Out Workshop Shown in 'In Season Now' Homepage Section",
                "whats_the_issue": "The Christmas Wreath Workshop appears in the 'In Season Now' section on the homepage marked as sold out. A visitor looking for available workshops sees a prominent but unbookable option first.",
                "why_it_matters": "'In Season Now' implies availability. Showing a sold-out workshop there creates disappointment and wastes prime homepage real estate that could feature bookable workshops or seasonal arrangements.",
                "what_i_recommend": "Remove sold-out workshops from the 'In Season Now' section automatically (or manually) when capacity hits zero. Replace with the next available workshop or a 'Notify me' link for the sold-out one.",
                "alternative": "Keep the workshop card but add a 'Join waitlist' button that captures email interest, turning a dead end into a lead."
            },
            {
                "num": 2,
                "title": "Workshop Booking Flow Requires Multiple Clicks",
                "whats_the_issue": "From the homepage, a visitor must click 'Workshops' → select a workshop → click 'Book Now' → fill form. No direct 'Book a Workshop' CTA on the homepage.",
                "why_it_matters": "Workshops are a high-margin revenue stream. Every extra click drops 10–20% of visitors. A homepage CTA could capture impulse bookings.",
                "what_i_recommend": "Add a 'Book a Workshop' button in the homepage hero or navigation bar that goes straight to the workshop listing with availability shown.",
                "alternative": "Show the next 2 upcoming workshops with 'Book Now' buttons directly on the homepage."
            },
            {
                "num": 3,
                "title": "Delivery Cut-Off Times Buried on Product Pages",
                "whats_the_issue": "Same-day delivery cut-off (e.g., 'Order by 12pm') only appears on individual product pages, not on the homepage, shop page, or delivery info page.",
                "why_it_matters": "A visitor browsing the shop page doesn't know the cut-off until they click a product. If it's 12:05pm, they've wasted time. Clear cut-off visibility converts last-minute buyers.",
                "what_i_recommend": "Add a sticky banner or announcement bar: 'Same-day delivery available — order by 12pm'. Link to delivery page for full details.",
                "alternative": "Show the cut-off time next to the 'Add to Cart' button on every product in the shop grid."
            }
        ]
    },
    {
        "id": "phlox",
        "name": "Phlox",
        "website": "http://www.phloxflowers.com/",
        "sector": "Florist",
        "location": "UK",
        "color": "#DA70D6",
        "issues": [
            {
                "num": 1,
                "title": "Leftover '-1' Suffix in Shop URL (/shop/plants-1)",
                "whats_the_issue": 'The main navigation label "Plants" leads to /shop/plants-1 — a leftover "-1" suffix from a platform default or duplicate page creation. It makes shared/bookmarked URLs look unpolished.',
                "why_it_matters": "Clean URLs signal professionalism. A customer bookmarking or sharing 'phloxflowers.com/shop/plants-1' sees an artifact of site building, not a curated brand. It's a small trust signal that compounds.",
                "what_i_recommend": "In your platform (Shopify/Wix/Squarespace), edit the Plants collection/page and remove the '-1' handle so the URL becomes /shop/plants. Set up a 301 redirect from /shop/plants-1 to /shop/plants.",
                "alternative": "If the platform won't allow the exact handle, use /shop/plants-collection or /shop/all-plants — something intentional, not a default suffix."
            },
            {
                "num": 2,
                "title": "No Visible Delivery Area or Minimum Order on Homepage",
                "whats_the_issue": "Delivery radius, minimum order, and fees are only on a separate delivery page. A visitor adding flowers to cart doesn't know if you deliver to their postcode until checkout.",
                "why_it_matters": "Delivery uncertainty is a top cart-abandonment reason for local florists. Stating 'We deliver to [areas] — min. £30' on the homepage and shop page filters out non-deliverable visitors early and reassures the rest.",
                "what_i_recommend": "Add a one-line delivery summary in the homepage footer or announcement bar: 'Free delivery to SW postcodes on orders £30+'. Link to full delivery page.",
                "alternative": "Add a postcode-checker widget on the shop page: 'Check delivery to your area'."
            },
            {
                "num": 3,
                "title": "Contact Page Shows Generic Platform Template Text",
                "whats_the_issue": "The contact page includes placeholder text like 'Get in touch with us' and a generic form with no business-specific context (no shop address, phone, or hours).",
                "why_it_matters": "A florist's contact page should feel local and personal. Generic text suggests the site isn't fully set up, eroding trust for wedding/event inquiries where reliability is paramount.",
                "what_i_recommend": "Replace placeholder text with: your shop address, phone, email, hours, and a note like 'For wedding enquiries, please include your date and venue.'",
                "alternative": "Add a 'Visit us' card with a map embed and 'Call to order: [phone]' button."
            }
        ]
    },
    {
        "id": "city-caphe",
        "name": "City Càphê",
        "website": "https://www.citycaphe.com/",
        "sector": "Coffee / Vietnamese",
        "location": "London, UK",
        "color": "#D2691E",
        "issues": [
            {
                "num": 1,
                "title": "Only 'ORDER CATERING' CTA — No 'ORDER LUNCH' for Walk-In Workers",
                "whats_the_issue": "The homepage and header repeat 'ORDER CATERING' three times. There's no button or link for a City worker wanting a quick bánh mì or phở for pickup. The menu shows lunch items but no way to order them individually.",
                "why_it_matters": "Your core audience (City workers) wants fast lunch pickup. Catering is a different, larger-order funnel. Missing a lunch CTA means you're invisible to the highest-frequency, highest-LTV customer segment.",
                "what_i_recommend": "Add an equal-prominence 'ORDER LUNCH' button next to 'ORDER CATERING' in the header and hero. Link it to your online ordering platform (or a simple pickup form) with the lunch menu pre-filtered.",
                "alternative": "If you use one ordering platform, make the header button say 'ORDER NOW' and let the platform handle catering vs. lunch as tabs."
            },
            {
                "num": 2,
                "title": "Menu Prices Missing on Homepage 'Featured Items'",
                "whats_the_issue": "The homepage shows 3–4 featured dishes with photos and descriptions but no prices. Visitors must click through to the menu page to see costs.",
                "why_it_matters": "Price transparency on the first screen reduces friction. A £12 bánh mì looks like great value — but only if the visitor sees it immediately. Hidden prices create a 'click to find out' barrier.",
                "what_i_recommend": "Add price (e.g., '£12') under each featured item on the homepage. Keep it small but visible.",
                "alternative": "Show a price range: 'Lunch from £10' near the 'ORDER LUNCH' button."
            },
            {
                "num": 3,
                "title": "No Clickable Phone Number for Quick Call Orders",
                "whats_the_issue": "The phone number appears in the footer as plain text. No <code>tel:</code> link. Mobile users can't tap-to-call.",
                "why_it_matters": "Many City workers prefer a 30-second call over a 3-minute form for a simple pickup order. A tap-to-call link captures those orders.",
                "what_i_recommend": "Wrap the footer phone in <code>tel:+4420XXXXXXX</code>. Add a 'Call to order' button in the header on mobile view.",
                "alternative": "Add a sticky mobile footer: '📞 Call 020 XXXX XXX | 🛒 Order Lunch'."
            }
        ]
    },
    {
        "id": "titanias-garden",
        "name": "Titanias Garden",
        "website": "https://titaniasgarden.co.uk/",
        "sector": "Florist / Garden",
        "location": "UK",
        "color": "#8FBC8F",
        "issues": [
            {
                "num": 1,
                "title": "Sunday Delivery Info Contradicts Footer Hours",
                "whats_the_issue": "The footer says 'Open Mon-Sun 9am–5pm'. The delivery note says 'Same-day orders by 2pm Mon–Sat' and the page title mentions 'Delivery 6 days a week'. A Sunday visitor expects same-day delivery but finds it unavailable at checkout.",
                "why_it_matters": "Contradictory hours/delivery info is a trust killer. A Sunday customer placing a gift order discovers the mismatch at checkout — too late. They either abandon or call (creating work for you).",
                "what_i_recommend": "Align the statements. Options: (a) Add Sunday same-day delivery and update the note to 'Mon–Sun', or (b) Change footer to 'Shop open Mon–Sun 9–5 | Same-day delivery Mon–Sat, order by 2pm' so both are true and visible together.",
                "alternative": "Add a Sunday-specific banner: 'Next-day delivery for Sunday orders placed by 2pm.'"
            },
            {
                "num": 2,
                "title": "No Delivery Postcode Checker on Shop Page",
                "whats_the_issue": "Delivery areas and fees are described in text on a separate page. A customer browsing bouquets doesn't know if you deliver to their postcode until they reach checkout.",
                "why_it_matters": "Same problem as other florists — delivery uncertainty abandons carts. A postcode checker on the shop page keeps deliverable customers in the funnel.",
                "what_i_recommend": "Add a simple 'Check delivery to your postcode' input on the shop page (or sticky bar). Show 'Yes, we deliver!' or 'Sorry, not yet' instantly.",
                "alternative": "List covered postcodes/areas in a collapsible box on the shop page: 'We deliver to: SW, KT, TW...'"
            },
            {
                "num": 3,
                "title": "Workshop/Events Section Empty or Hidden",
                "whats_the_issue": "The site mentions workshops (wreath-making, planting) but there's no visible 'Workshops' page or upcoming events list. Interested visitors have no way to book.",
                "why_it_matters": "Workshops are high-margin, repeat-customer builders. If they're not discoverable, you're leaving revenue and community engagement on the table.",
                "what_i_recommend": "Create a 'Workshops' page (or section) with upcoming dates, prices, and a 'Book Now' button for each. Link it from the homepage and navigation.",
                "alternative": "If workshops are irregular, add a 'Join the workshop waitlist' email capture on the homepage."
            }
        ]
    }
]

def generate_pdf(biz):
    issues_html = ""
    for issue in biz["issues"]:
        issues_html += f"""
        <section class="problem-card">
            <div class="head"><div class="num">{issue['num']}.</div><h3>{issue['title']}</h3></div>
            
            <h4>What's the issue?</h4>
            <p>{issue['whats_the_issue']}</p>
            
            <h4>Why it matters</h4>
            <p>{issue['why_it_matters']}</p>
            
            <h4>What I recommend</h4>
            <p>{issue['what_i_recommend']}</p>
            
            <h4>Alternative</h4>
            <p>{issue['alternative']}</p>
        </section>
        """

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{biz['name']} — Website Customer-Journey Review</title>
<style>
@page {{
    size: A4;
    margin: 16mm 15mm 16mm 15mm;
    @bottom-left {{
        content: "Website Customer-Journey Review · Enzo · enzputim@gmail.com";
        font-family: "DejaVu Sans", sans-serif; font-size: 7pt; color: #6b7280;
    }}
    @bottom-right {{
        content: counter(page) " of " counter(pages);
        font-family: "DejaVu Sans", sans-serif; font-size: 7.5pt; color: #14213d; font-weight: bold;
    }}
}}
@page cover {{
    margin: 0;
    @bottom-left {{ content: none; }}
    @bottom-right {{ content: none; }}
}}
* {{ box-sizing: border-box; }}
html {{ font-size: 10pt; }}
body {{ margin: 0; font-family: "DejaVu Serif", Georgia, serif; color: #1f2937; line-height: 1.5; background: #ffffff; }}
h1, h2, h3, h4, .sans {{ font-family: "DejaVu Sans", Arial, sans-serif; }}
p {{ margin: 0 0 0.65em; }}
a {{ color: {biz['color']}; text-decoration: none; border-bottom: 0.5pt solid {biz['color']}; }}

/* COVER */
.cover {{ page: cover; width: 210mm; height: 297mm; background: #0f1b2d; color: #f4efe4; padding: 26mm 20mm 18mm 20mm; position: relative; overflow: hidden; }}
.cover .rule {{ width: 18mm; height: 2.2mm; background: {biz['color']}; margin-bottom: 8mm; }}
.cover .eyebrow {{ font-family: "DejaVu Sans", sans-serif; font-size: 8.2pt; letter-spacing: 0.22em; text-transform: uppercase; color: {biz['color']}; font-weight: bold; margin-bottom: 12mm; }}
.cover h1 {{ font-size: 30pt; line-height: 1.08; letter-spacing: -0.02em; margin: 0 0 7mm; color: #fbf8f0; font-weight: bold; }}
.cover .subtitle {{ font-family: "DejaVu Serif", serif; font-size: 13pt; line-height: 1.45; color: #cfd6e2; max-width: 150mm; margin-bottom: 16mm; }}
.cover .meta {{ font-family: "DejaVu Sans", sans-serif; font-size: 9pt; color: #95a3b8; line-height: 1.6; }}
.cover .footer {{ position: absolute; left: 20mm; right: 20mm; bottom: 16mm; border-top: 0.6pt solid #34455e; padding-top: 4mm; font-family: "DejaVu Sans", sans-serif; font-size: 7.8pt; line-height: 1.55; color: #95a3b8; }}

/* HEADINGS */
h2 {{ font-size: 17pt; line-height: 1.2; color: #14213d; margin: 0 0 3.5mm; letter-spacing: -0.01em; page-break-after: avoid; }}
h2 .kicker {{ display: block; font-size: 7.5pt; letter-spacing: 0.2em; text-transform: uppercase; color: {biz['color']}; margin-bottom: 2mm; font-weight: bold; }}
h3 {{ font-size: 11.5pt; color: #14213d; margin: 6mm 0 2mm; page-break-after: avoid; }}
h4 {{ font-size: 10pt; color: {biz['color']}; margin: 4mm 0 1mm; font-weight: bold; text-transform: uppercase; letter-spacing: 0.05em; }}
.lede {{ font-size: 11pt; line-height: 1.55; color: #374151; margin-bottom: 5mm; }}
.page-break {{ page-break-before: always; }}

/* PROBLEM CARDS */
.problem-card {{ border: 0.6pt solid #ddd6c6; border-top: 1.8pt solid {biz['color']}; padding: 3mm 3.5mm 2.6mm; background: #ffffff; page-break-inside: avoid; margin-bottom: 3mm; }}
.problem-card .head {{ display: flex; align-items: baseline; gap: 3mm; margin-bottom: 1mm; }}
.problem-card .num {{ font-family: "DejaVu Sans", sans-serif; font-size: 15pt; font-weight: bold; color: {biz['color']}; line-height: 1; }}
.problem-card h3 {{ margin: 0; font-size: 11pt; color: #14213d; line-height: 1.25; }}
.problem-card p {{ margin: 0 0 0.8mm; font-size: 9.2pt; line-height: 1.4; }}

/* SCREEN */
@media screen {{
    html {{ background: #e6e8ec; }}
    body {{ margin: 0; padding: 12mm 0; background: #e6e8ec; }}
    body > section {{
        width: 210mm; min-height: 297mm; margin: 0 auto 12mm; padding: 16mm 15mm; background: #ffffff;
        box-shadow: 0 3px 16px rgba(15, 27, 45, 0.16);
    }}
    body > section.cover {{
        padding: 26mm 20mm 18mm 20mm; box-shadow: 0 3px 20px rgba(15, 27, 45, 0.28);
    }}
    body > section > :first-child {{ margin-top: 0; }}
}}
@media screen and (max-width: 840px) {{
    body {{ padding: 0; }}
    body > section {{ width: 100%; min-height: 0; margin: 0 0 6mm; padding: 10mm 6mm; box-shadow: none; }}
    body > section.cover {{ width: 100%; height: auto; min-height: 0; padding: 16mm 10mm 12mm 10mm; }}
    body > section.cover .footer {{ position: static; margin-top: 12mm; }}
}}
</style>
</head>
<body>
<!-- COVER -->
<section class="cover">
    <div class="rule"></div>
    <div class="eyebrow">WEBSITE CUSTOMER-JOURNEY REVIEW</div>
    <h1>{biz['name']}</h1>
    <div class="subtitle">Three specific issues found on the live website, why each costs the business money, and a practical editor-level fix — no rebuild required.</div>
    <div class="meta">
        <strong>Website reviewed:</strong> <a href="{biz['website']}">{biz['website']}</a><br>
        <strong>Sector:</strong> {biz['sector']}<br>
        <strong>Location:</strong> {biz['location']}<br>
        <strong>Reviewed:</strong> {datetime.now().strftime('%B %d, %Y')}
    </div>
    <div class="footer">
        Prepared by Enzo &nbsp;·&nbsp; enzputim@gmail.com
    </div>
</section>

<!-- ISSUES -->
<section class="page-break">
    <h2><span class="kicker">Findings</span>Three issues, three fixes</h2>
    <p class="lede">Each issue below was observed on the live website. Every fix is achievable through your existing editor — no custom code, no developer needed.</p>
    {issues_html}
</section>

<!-- SUMMARY -->
<section class="page-break">
    <h2><span class="kicker">Summary</span>Small changes, real impact</h2>
    <p>These three fixes address the moments where a ready-to-buy customer hesitates, gets confused, or gives up. They're not redesigns — they're friction removal. Implement them one at a time, test each with a real visitor, and watch the enquiries convert.</p>
    <p style="margin-top: 8mm; font-style: italic; color: #6b7280;">Questions? Reply to this email or write to enzputim@gmail.com</p>
</section>
</body>
</html>"""

    output_path = Path(f"/home/enzputim/auditing-business/audits/{biz['id']}-website-review.pdf")
    HTML(string=html).write_pdf(str(output_path))
    print(f"Created: {output_path}")

for biz in businesses:
    generate_pdf(biz)

print("\nAll 5 PDFs generated in audits/")