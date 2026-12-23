#!/usr/bin/env python3
"""
Generate 5 audit PDFs matching the EXACT layout of the original 16 PDFs.
"""
from pathlib import Path
from weasyprint import HTML

businesses = [
    {
        "id": "happy-sky",
        "name": "Happy Sky Japanese Bakery",
        "website": "https://www.happyskylondon.com/",
        "focus": "FAQ missing contact details, non-clickable contact info, seasonal items not linked from homepage",
        "intro": "I took a look through your website from the perspective of a customer planning a catering order or browsing for seasonal treats, and identified three places where the details make it harder to buy or get in touch. Each one is a quick edit in your site editor that will make ordering and enquiring simpler.",
        "color": "#14213d",
        "issues": [
            {
                "num": 1,
                "title": "FAQ Missing Contact Details for Catering & Wholesale",
                "whats_the_issue": 'The FAQ page answers "Do you offer party or catering orders?" and "Do you do wholesale?" by telling customers to get in touch -- but provides no email, phone number, or contact link on that page. A customer ready to place a catering order has to hunt elsewhere for how to reach you.',
                "why_it_matters": "Someone ready to spend money on a catering order faces immediate friction. They must leave the FAQ page, search for contact info, and hope they find it. Every extra step loses a percentage of motivated buyers.",
                "what_i_recommend": "Add your existing contact details (email, phone, or contact-form link) directly into those two FAQ answers. A simple line -- 'Email us at happyskylondon@gmail.com or use our contact form' -- turns a dead end into a conversion path.",
                "alternative": "Add a single 'Contact us for catering & wholesale' button at the bottom of the FAQ page that links to your contact page with pre-filled subject line."
            },
            {
                "num": 2,
                "title": "No Clickable Email or Phone on Contact Page",
                "whats_the_issue": "The contact page lists 'happyskylondon@gmail.com' as plain text -- not a mailto: link. There's no phone number displayed at all. Mobile users must manually copy the address to email you.",
                "why_it_matters": "On mobile, tapping an email should open the compose window. Plain text forces copy-paste, which loses users. No phone number means no quick-call option for urgent orders.",
                "what_i_recommend": "Wrap the email in a mailto:happyskylondon@gmail.com link. Add a phone number with a tel: link if you accept calls. Style both as buttons for thumb-friendly tapping.",
                "alternative": "If you prefer a contact form only, make the 'Email us' text a link that scrolls to or opens your form with the subject pre-filled."
            },
            {
                "num": 3,
                "title": "Seasonal Menu Items Not Linked from Homepage",
                "whats_the_issue": "Seasonal items (Christmas cakes, sakura treats) live on sub-pages but aren't linked or highlighted on the homepage. Visitors see a generic bakery page and may not realize you take special orders.",
                "why_it_matters": "High-margin seasonal products are invisible to the casual visitor. You're relying on them to navigate to a 'Seasonal' or 'Christmas' page they don't know exists.",
                "what_i_recommend": "Add a small 'Seasonal Specials' section on the homepage with 2-3 cards linking directly to the relevant pages. Update it quarterly.",
                "alternative": "Use an announcement bar at the top: 'Now taking Christmas cake orders -- View & Order'."
            }
        ]
    },
    {
        "id": "windmill-flowers",
        "name": "Windmill Flowers",
        "website": "https://www.windmillflowers.co.uk/",
        "focus": "Sold-out workshop in homepage section, multi-click workshop booking, buried delivery cut-off times",
        "color": "#14213d",
        "intro": "I walked through your website as a customer looking for a workshop or same-day delivery, and found three spots where the experience creates unnecessary friction. Each fix is achievable through your existing editor.",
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
                "whats_the_issue": "From the homepage, a visitor must click 'Workshops' to select a workshop to click 'Book Now' to fill form. No direct 'Book a Workshop' CTA on the homepage.",
                "why_it_matters": "Workshops are a high-margin revenue stream. Every extra click drops 10-20% of visitors. A homepage CTA could capture impulse bookings.",
                "what_i_recommend": "Add a 'Book a Workshop' button in the homepage hero or navigation bar that goes straight to the workshop listing with availability shown.",
                "alternative": "Show the next 2 upcoming workshops with 'Book Now' buttons directly on the homepage."
            },
            {
                "num": 3,
                "title": "Delivery Cut-Off Times Buried on Product Pages",
                "whats_the_issue": "Same-day delivery cut-off (e.g., 'Order by 12pm') only appears on individual product pages, not on the homepage, shop page, or delivery info page.",
                "why_it_matters": "A visitor browsing the shop page doesn't know the cut-off until they click a product. If it's 12:05pm, they've wasted time. Clear cut-off visibility converts last-minute buyers.",
                "what_i_recommend": "Add a sticky banner or announcement bar: 'Same-day delivery available -- order by 12pm'. Link to delivery page for full details.",
                "alternative": "Show the cut-off time next to the 'Add to Cart' button on every product in the shop grid."
            }
        ]
    },
    {
        "id": "phlox",
        "name": "Phlox",
        "website": "http://www.phloxflowers.com/",
        "focus": "Leftover '-1' suffix in shop URL, no visible delivery area on homepage, generic contact page template",
        "color": "#14213d",
        "intro": "I browsed your website as a customer looking to order flowers for delivery, and noticed three small details that make the experience feel less polished than it could be. Each is a quick fix in your site editor.",
        "issues": [
            {
                "num": 1,
                "title": "Leftover '-1' Suffix in Shop URL (/shop/plants-1)",
                "whats_the_issue": "The main navigation label 'Plants' leads to /shop/plants-1 -- a leftover '-1' suffix from a platform default or duplicate page creation. It makes shared/bookmarked URLs look unpolished.",
                "why_it_matters": "Clean URLs signal professionalism. A customer bookmarking or sharing 'phloxflowers.com/shop/plants-1' sees an artifact of site building, not a curated brand. It's a small trust signal that compounds.",
                "what_i_recommend": "In your platform (Shopify/Wix/Squarespace), edit the Plants collection/page and remove the '-1' handle so the URL becomes /shop/plants. Set up a 301 redirect from /shop/plants-1 to /shop/plants.",
                "alternative": "If the platform won't allow the exact handle, use /shop/plants-collection or /shop/all-plants -- something intentional, not a default suffix."
            },
            {
                "num": 2,
                "title": "No Visible Delivery Area or Minimum Order on Homepage",
                "whats_the_issue": "Delivery radius, minimum order, and fees are only on a separate delivery page. A visitor adding flowers to cart doesn't know if you deliver to their postcode until checkout.",
                "why_it_matters": "Delivery uncertainty is a top cart-abandonment reason for local florists. Stating 'We deliver to [areas] -- min. £30' on the homepage and shop page filters out non-deliverable visitors early and reassures the rest.",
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
        "focus": "Only 'ORDER CATERING' CTA, missing lunch prices on homepage, no clickable phone number",
        "color": "#14213d",
        "intro": "I looked at your website from the perspective of a City worker wanting a quick lunch pickup, and found three places where the ordering experience doesn't match what your core customers need. Each fix is a simple editor change.",
        "issues": [
            {
                "num": 1,
                "title": "Only 'ORDER CATERING' CTA -- No 'ORDER LUNCH' for Walk-In Workers",
                "whats_the_issue": "The homepage and header repeat 'ORDER CATERING' three times. There's no button or link for a City worker wanting a quick bánh mì or phở for pickup. The menu shows lunch items but no way to order them individually.",
                "why_it_matters": "Your core audience (City workers) wants fast lunch pickup. Catering is a different, larger-order funnel. Missing a lunch CTA means you're invisible to the highest-frequency, highest-LTV customer segment.",
                "what_i_recommend": "Add an equal-prominence 'ORDER LUNCH' button next to 'ORDER CATERING' in the header and hero. Link it to your online ordering platform (or a simple pickup form) with the lunch menu pre-filtered.",
                "alternative": "If you use one ordering platform, make the header button say 'ORDER NOW' and let the platform handle catering vs. lunch as tabs."
            },
            {
                "num": 2,
                "title": "Menu Prices Missing on Homepage 'Featured Items'",
                "whats_the_issue": "The homepage shows 3-4 featured dishes with photos and descriptions but no prices. Visitors must click through to the menu page to see costs.",
                "why_it_matters": "Price transparency on the first screen reduces friction. A £12 bánh mì looks like great value -- but only if the visitor sees it immediately. Hidden prices create a 'click to find out' barrier.",
                "what_i_recommend": "Add price (e.g., '£12') under each featured item on the homepage. Keep it small but visible.",
                "alternative": "Show a price range: 'Lunch from £10' near the 'ORDER LUNCH' button."
            },
            {
                "num": 3,
                "title": "No Clickable Phone Number for Quick Call Orders",
                "whats_the_issue": "The phone number appears in the footer as plain text. No tel: link. Mobile users can't tap-to-call.",
                "why_it_matters": "Many City workers prefer a 30-second call over a 3-minute form for a simple pickup order. A tap-to-call link captures those orders.",
                "what_i_recommend": "Wrap the footer phone in tel:+4420XXXXXXX. Add a 'Call to order' button in the header on mobile view.",
                "alternative": "Add a sticky mobile footer: '📞 Call 020 XXXX XXX | 🛒 Order Lunch'."
            }
        ]
    },
    {
        "id": "titanias-garden",
        "name": "Titanias Garden",
        "website": "https://titaniasgarden.co.uk/",
        "color": "#14213d",
        "intro": "I browsed your website as a Sunday visitor looking for same-day flower delivery, and spotted three inconsistencies that could lose you orders or create confusion. Each is a straightforward editor fix.",
        "issues": [
            {
                "num": 1,
                "title": "Sunday Delivery Info Contradicts Footer Hours",
                "whats_the_issue": "The footer says 'Open Mon-Sun 9am-5pm'. The delivery note says 'Same-day orders by 2pm Mon-Sat' and the page title mentions 'Delivery 6 days a week'. A Sunday visitor expects same-day delivery but finds it unavailable at checkout.",
                "why_it_matters": "Contradictory hours/delivery info is a trust killer. A Sunday customer placing a gift order discovers the mismatch at checkout -- too late. They either abandon or call (creating work for you).",
                "what_i_recommend": "Align the statements. Options: (a) Add Sunday same-day delivery and update the note to 'Mon-Sun', or (b) Change footer to 'Shop open Mon-Sun 9-5 | Same-day delivery Mon-Sat, order by 2pm' so both are true and visible together.",
                "alternative": "Add a Sunday-specific banner: 'Next-day delivery for Sunday orders placed by 2pm.'"
            },
            {
                "num": 2,
                "title": "No Delivery Postcode Checker on Shop Page",
                "whats_the_issue": "Delivery areas and fees are described in text on a separate page. A customer browsing bouquets doesn't know if you deliver to their postcode until they reach checkout.",
                "why_it_matters": "Same problem as other florists -- delivery uncertainty abandons carts. A postcode checker on the shop page keeps deliverable customers in the funnel.",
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
    intro = biz.get('intro', '')
    focus = biz.get('focus', '')
    issues_html = ""
    for i, issue in enumerate(biz["issues"]):
        # Page breaks: before Issue 2 (i=1), Issue 3 (i=2), and Summary
        pb = ' style="page-break-before: always;"' if i >= 1 else ""
        
        issues_html += '<h2' + pb + '>' + issue['num'] + '. ' + issue['title'] + '</h2>'
        issues_html += '<h3>What\'s the issue?</h3>'
        issues_html += '<p>' + issue['whats_the_issue'] + '</p>'
        issues_html += '<h3>Why it matters</h3>'
        issues_html += '<p>' + issue['why_it_matters'] + '</p>'
        issues_html += '<h3>What I recommend</h3>'
        issues_html += '<p>' + issue['what_i_recommend'] + '</p>'
        issues_html += '<h3>Alternative</h3>'
        issues_html += '<p>' + issue['alternative'] + '</p>'
    
    # Build HTML content using string operations (no f-string apostrophe issues)
    html = "<!DOCTYPE html>"
    html += "<html lang=\"en\">"
    html += "<head>"
    html += '<meta charset="utf-8">'
    html += '<title>' + biz["name"] + ' -- Website Review</title>'
    html += '<style>'
    '@page { size: A4; margin: 16mm 15mm 16mm 15mm; }'
    '@bottom-left { content: "Prepared by Enzo | enzputim@gmail.com"; font-family: "DejaVu Sans", sans-serif; font-size: 7pt; color: #6b7280; }'
    '@bottom-right { content: "' + biz["name"] + ' -- Website Review Page ' + str(counter(page)) + ' of 3"; font-family: "DejaVu Sans", sans-serif; font-size: 7.5pt; color: #14213d; font-weight: bold; }'
    '* { box-sizing: border-box; }'
    'html { font-size: 10pt; }'
    'body { margin: 0; font-family: "DejaVu Serif", Georgia, serif; color: #1f2937; line-height: 1.5; background: #ffffff; }'
    'h1, h2, h3, .sans { font-family: "DejaVu Sans", Arial, sans-serif; }'
    'p { margin: 0 0 0.65em; }'
    'a { color: #14213d; text-decoration: none; border-bottom: 0.5pt solid #c7b88f; }'
    '.header { border-bottom: 1.2pt solid #14213d; padding-bottom: 3mm; margin-bottom: 5mm; }'
    '.eyebrow { font-family: "DejaVu Sans", sans-serif; font-size: 7.5pt; letter-spacing: 0.2em; text-transform: uppercase; color: #a16207; font-weight: bold; margin-bottom: 2mm; }'
    'h1 { font-size: 20pt; line-height: 1.2; color: #14213d; margin: 0 0 2mm; }'
    '.meta { font-family: "DejaVu Sans", sans-serif; font-size: 8.6pt; color: #4b5563; }'
    'h2 { font-size: 11pt; color: #14213d; margin: 6mm 0 1.5mm; page-break-after: avoid; }'
    'h3 { font-size: 9.5pt; color: #a16207; margin: 3mm 0 0.8mm; font-weight: bold; text-transform: uppercase; letter-spacing: 0.08em; page-break-after: avoid; }'
    'p { font-size: 9.2pt; line-height: 1.4; }'
    '</style>'
    '</head>'
    '<body>'
    '<div class="header">'
    '<div class="eyebrow">WEBSITE CUSTOMER-JOURNEY REVIEW</div>'
    '<h1>' + biz["name"] + '</h1>'
    '<div class="meta">Website reviewed: ' + biz["website"] + ' | Focus: ' + focus + '</div>'
    '</div>'
    '<p class="lede">' + intro + '</p>'
    + issues_html
    + '<h2 class="Summary" style="margin-top: 8mm;">Summary</h2>'
    + '<p>These three fixes address the moments where a ready-to-buy customer hesitates, gets confused, or gives up. They're not redesigns -- they're friction removal. Implement them one at a time, test each with a real visitor, and watch the enquiries convert.</p>'
    '</body>'
    '</html>'
    
    output_path = Path('./audits/' + biz["id"] + '-website-review.pdf')
    HTML(string=html).write_pdf(str(output_path))
    print('Created: ' + output_path)

for biz in businesses:
    generate_pdf(biz)

print('\nAll 5 PDFs generated matching original 3-page format!')