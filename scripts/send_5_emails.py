#!/usr/bin/env python3
"""Send all 5 outreach emails directly via SMTP."""
import uuid
from src.email_provider import get_email_provider

provider = get_email_provider()
print(f"Provider: {provider}")
print(f"Configured: {provider.configured}")
print(f"Send enabled: {provider.send_enabled}")

emails = [
    {
        "to": "happyskylondon@gmail.com",
        "subject": "Happy Sky Japanese Bakery: FAQ missing contact details",
        "body": "Hi there,\n\nI was looking through https://www.happyskylondon.com/ and spent some time on your FAQ page. The answers to \"Do you offer party or catering orders?\" and \"Do you do wholesale?\" both tell customers to get in touch, but there's no email, phone number, or contact link on that page. Someone ready to place a catering order would have to hunt around for how to reach you.\n\nAdding your existing contact details directly into those two answers would be a quick fix. Happy to share a short detailed audit for Happy Sky Japanese Bakery if useful \u2014 no obligation.\n\nBest regards",
        "message_id": f"<{uuid.uuid4().int}@gmail.com>"
    },
    {
        "to": "https://windmillflowers.co.uk/pages/contact",
        "subject": "Windmill Flowers - sold-out workshop in your homepage In Season Now section",
        "body": "Hi there,\n\nI was looking at https://www.windmillflowers.co.uk/ and noticed that the Christmas Wreath Workshop appears in the \"In Season Now\" section on the Windmill Flowers homepage marked as sold out. It's a small thing, but visitors looking for available workshops might find it confusing to see a sold-out option featured so prominently.\n\nIf it's helpful, I'd be glad to send over a short audit describing exactly where this shows up and how it could be tidied up. No pressure at all \u2014 just let me know.\n\nBest regards",
        "message_id": f"<{uuid.uuid4().int}@gmail.com>"
    },
    {
        "to": "phlox@phloxflowers.com",
        "subject": "Small URL detail on the Phlox site",
        "body": "Hi there,\n\nI was browsing Phlox at http://www.phloxflowers.com/ and noticed something small while clicking through the shop. The menu label \"Plants\" leads to /shop/plants-1, so the URL carries a leftover \"-1\" suffix that doesn't match the menu name. It's a minor thing, but it can make links look a little unpolished when customers bookmark or share them.\n\nIf it's helpful, I'd be glad to send over a short audit describing exactly where this shows up and how it could be tidied up. No pressure at all \u2014 just let me know.\n\nBest regards",
        "message_id": f"<{uuid.uuid4().int}@gmail.com>"
    },
    {
        "to": "orders@citycaphe.com",
        "subject": "Quick note on City C\u00e0ph\u00ea's lunch ordering",
        "body": "Hi there,\n\nI was browsing https://www.citycaphe.com/ recently and noticed that the only ordering call-to-action is \"ORDER CATERING\", repeated three times. Since City C\u00e0ph\u00ea clearly targets busy City workers looking for lunch, a visitor wanting to grab a banh mi or a soup for quick pickup has no obvious way to order one online.\n\nAdding an equal \"ORDER LUNCH\" button next to catering might help. If useful, I can send over a short detailed audit \u2014 no pressure at all.\n\nBest regards",
        "message_id": f"<{uuid.uuid4().int}@gmail.com>"
    },
    {
        "to": "https://www.titaniasgarden.co.uk/contact.htm",
        "subject": "Titanias Garden: Sunday delivery info looks inconsistent",
        "body": "Hi there,\n\nI was looking at Titanias Garden online and spotted a small inconsistency on https://titaniasgarden.co.uk/. The footer says the shop is open Mon-Sun 9am-5pm, but the delivery note says same-day orders must be placed by 2pm Monday to Saturday, and the page title mentions delivery 6 days a week. A Sunday visitor could reasonably expect same-day delivery and be caught out at checkout.\n\nIf useful, I've written a short audit with the exact spots and a simple fix. Happy to share it, no pressure.\n\nBest regards",
        "message_id": f"<{uuid.uuid4().int}@gmail.com>"
    }
]

for i, email in enumerate(emails):
    print(f"Sending email {i+1}/5 to {email['to']}...")
    try:
        result = provider.send(
            to=email["to"],
            subject=email["subject"],
            body=email["body"],
            message_id=email["message_id"]
        )
        print(f"  Result: {result}")
    except Exception as e:
        print(f"  Error: {e}")

print("\nDone.")