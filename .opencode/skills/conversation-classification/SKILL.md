# Skill: conversation-classification

Classifies incoming replies and manages ongoing conversations.

## Purpose
Synchronise the inbox, link replies to the correct business/conversation, classify
by AI (with confidence), and draft context-aware responses for approval. Never
send automatically; never treat an automated reply as genuine interest.

## When to use
- `python -m src.app sync-inbox` — check the inbox
- Daily routine stage 1 (synchronise incoming messages)
- Daily routine stage 2 (process existing conversations)

## How it works
1. `sync_inbox()` fetches new messages via IMAP (read-only), deduplicated by
   provider message ID.
2. `ReplyClassifier.classify()` categorises each reply:
   interested, more_info, request_pdf, question, discuss_fix, not_interested,
   no_further_contact, out_of_office, automated, bounce, unclear.
3. Automated replies / bounces are detected by keyword and never classed as interest.
4. Low confidence flags manual review.
5. Refusals (`not_interested`, `no_further_contact`) create do-not-contact records.
6. Each inbound message is linked to a conversation; response drafts go to the
   approval queue (never auto-sent).

## Output
`inbound_messages`, `conversations`, `do_not_contact` records in SQLite.

## Safety
- Read-only IMAP access preferred; credentials from env/keyring, never logged.
- No automatic sending of replies.
- PDFs only sent when a business requests them or clearly agrees.
- Stops outreach when a business declines or requests no further contact.
