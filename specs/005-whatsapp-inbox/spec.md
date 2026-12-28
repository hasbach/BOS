# Feature Specification: WhatsApp Cloud API Inbox (M3.5)

**Feature Branch**: `005-whatsapp-inbox`  
**Milestone**: M3.5 (`whatsapp-inbox`)  
**Status**: Approved for implementation  
**Source brief**: `social_commerce_saas_mvp_speckit.md` (Section 4, Section 9.2, Constitution Principle VII)

## Summary

Adds an official **WhatsApp Cloud API** two-way inbox per store (designed for coexistence so the store's WhatsApp Business app keeps working on the same number), with strict fallback to the MVP copy/open-in-WhatsApp workflow for stores not yet connected:
- Per-store Cloud API connection settings (`phone_number_id`, `waba_id`, encrypted access token never returned after creation, `coexistence_status`: `pending` / `eligible` / `not_eligible` / `connected`). Saving again keeps the identifiers and tokens that are not sent.
- Store-scoped conversation list and two-way chat thread for Owner, Manager, and Sales (`chat.view`, `chat.send`). A thread shows its newest 200 messages and says when older ones exist.
- Strict **24-hour customer service window** enforcement: free-form text and order confirmations are permitted inside 24 hours of the customer's last inbound message; outside 24 hours, approved template messages are required (`409 window_expired`).
- Template messages carry a language (default `en_US`) and up to 10 body parameters; the thread shows what was sent to the customer (the parameters, or the template name), never text that was not delivered.
- One send reaches Meta at most once: the message is saved first and sent only after that save is committed, so a failed save, a repeated request or two simultaneous ones never send twice. When it is unknown whether Meta took a message, it stays `queued` with `no_confirmation` and is never resent automatically; `failed` means it was certainly not sent, or Meta reported the failure.
- A failed message shows Meta's own reason, whether Meta refused the send or reported the failure later by webhook.
- Official Meta Cloud API webhook receiver (`GET/POST /api/v1/webhooks/whatsapp`) with idempotent replay protection on `external_message_id`.
- One-tap **"Create order from this chat"** prefilling customer phone, name, and source store into the existing M2 Sales draft-basket flow.
- Official API only — zero WhatsApp Web scraping or unofficial automation.
