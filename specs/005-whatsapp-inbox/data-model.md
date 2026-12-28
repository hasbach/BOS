# Data Model: WhatsApp Inbox (M3.5)

## Overview

Migration `0006_whatsapp_inbox` adds three tenant-isolated tables (`whatsapp_connections`, `whatsapp_conversations`, `whatsapp_messages`) with row-level security enabled and forced (`tenant_isolation` policy) and composite foreign keys `(tenant_id, id)`. Migration `0008_whatsapp_media` adds what customers send besides text (design: `media.md`).

## New tables

### whatsapp_connections
- `id` (`uuid`, PK), `tenant_id` (`uuid`), `store_id` (`uuid`, unique per tenant, FK `stores`)
- `phone_number_id` (`text`, nullable, unique across active connections)
- `waba_id` (`text`, nullable)
- `display_phone` (`text`, nullable)
- `access_token_encrypted` (`text`, nullable — encrypted at rest, never returned to clients)
- `webhook_verify_token` (`text`, nullable)
- `coexistence_status` (`text`: `pending`, `eligible`, `not_eligible`, `connected`)
- `is_active` (`boolean`, default `true`)
- `created_at`, `updated_at` (`timestamptz`)
- Saving an existing connection keeps `phone_number_id`, `waba_id` and `display_phone` when they are not sent (null or blank clears them; `display_phone` then falls back to the store's number), and keeps both tokens when they are not sent, null or blank.

### whatsapp_conversations
- `id` (`uuid`, PK), `tenant_id` (`uuid`), `store_id` (`uuid`, FK `stores`)
- `customer_id` (`uuid`, nullable, FK `customers`)
- `customer_phone` (`text`, E.164), `customer_name` (`text`, nullable)
- `status` (`text`: `open`, `closed`)
- `last_inbound_at` (`timestamptz`, nullable — governs 24-hour customer service window)
- `last_message_at` (`timestamptz`)
- `last_message_preview` (`text`, nullable, <= 200 chars; null when the newest message has no text)
- `last_message_type` (`text`, nullable: the `message_type` of the newest message; null for conversations last written before `0008`)
- `unread_count` (`integer`, default 0)
- Unique `(tenant_id, store_id, customer_phone)`

### whatsapp_messages
- `id` (`uuid`, PK), `tenant_id` (`uuid`), `conversation_id` (`uuid`, FK `whatsapp_conversations` ON DELETE CASCADE)
- `direction` (`text`: `inbound`, `outbound`)
- `message_type` (`text`: `text`, `template`, `order_confirmation`; inbound only: `image`, `sticker`, `audio`, `video`, `document`, `location`, `contacts`, `unsupported`)
- `body` (`text`, 1–4096 chars, and may be empty for the inbound-only types, where it holds the caption — for a template: its parameters joined with line breaks, or the template name when it has none)
- `template_name` (`text`, nullable)
- `external_message_id` (`text`, nullable, unique per tenant where not null — prevents webhook replay duplicates)
- `delivery_status` (`text`: `received`, `queued`, `sent`, `delivered`, `read`, `failed`)
- `error_message` (`text`, nullable — Meta's reason for a refused send or a `failed` status, at most 400 chars, never the access token; a later status without a reason keeps it. Exactly `no_confirmation` while a `queued` message has no confirmed outcome; any later status clears that)
- `order_id` (`uuid`, nullable, FK `orders`)
- `sent_by_user_id` (`uuid`, nullable, FK `users`)
- `created_at` (`timestamptz` — inbound rows use the clock, not the transaction time, so messages of one webhook keep their order)
- `media_id` (`text`, nullable, <= 160 — Meta's reference to the file, never returned to clients)
- `media_status` (`text`, nullable: `pending`, `ready`, `failed`, `expired`, `too_large`)
- `media_mime` (`text`, nullable, <= 120), `media_filename` (`text`, nullable, <= 255, printable characters only)
- `media_size`, `media_width`, `media_height` (`integer`, nullable — of the saved file)
- `media_path` (`text`, nullable — the path in `BOS_UPLOAD_DIR`, never returned to clients; not null if and only if `media_status` = `ready`)
- `media_attempts` (`integer`, default 0), `media_claimed_at` (`timestamptz`, nullable — when a download last started)
- `details` (`jsonb`, nullable — `{latitude, longitude, name, address}` or `{contacts: [{name, phones: []}]}`)

Rolling back `0008` turns the inbound-only types into `text` with their caption (`[media]` when empty). The saved files stay on disk without records.

### Receiving a message

| Webhook `type` | Stored as |
|---|---|
| `text` (or no type) | `text` |
| `button`, `interactive` | `text` with the button text or the reply's title |
| `reaction` | `text` with the emoji; a removed reaction stores nothing |
| `image`, `sticker`, `audio`, `video`, `document` | that type, `pending` (`failed` when the media id is missing or malformed) |
| `location` | `details`; `name` and `address` may be null (at most 500 chars each) |
| `contacts` | `details`: at most 10 contacts of 5 phones; a contact without a name gets its first phone as name |
| anything else, an empty text, a location or contacts without usable data | `unsupported`, empty body |

### Downloading a file

After the webhook's commit, a background pool (2 threads per server process):

1. Claims the row in a short transaction: only when `pending`, not claimed in the last 2 minutes and under 3 attempts.
2. Asks Meta for the file's url and downloads it, with no transaction open: 100 seconds and 25 MB at most, only from Meta's hosts, no redirects. Photos and stickers are saved again as WebP (fits 1600x1600), other files as they came (`.bin`).
3. Stores the outcome in a second short transaction, only if the claim still holds; otherwise the file is deleted.

| Outcome | `media_status` |
|---|---|
| Saved | `ready` |
| Over 25 MB | `too_large` |
| Meta answers 4xx (not 401, 403 or 429) for a message at least 7 days old | `expired` |
| Anything else, including a picture that cannot be decoded or is over 40 megapixels | `failed` |

Opening a conversation queues its `pending` files that have no claim in the last 2 minutes; after 3 attempts they become `failed`. Staff can retry a `failed` file, which starts again at 0 attempts.

### Sending a message

1. The request transaction stores the message as `queued` with `error_message` = `no_confirmation`, together with the idempotency key, the conversation preview and the audit entry. Nothing is sent yet.
2. After the commit, and only if that row exists and still awaits its first dispatch, Meta is called once, with no database transaction open.
3. A short transaction stores the outcome:

| Outcome | `delivery_status` | `external_message_id` | `error_message` |
|---|---|---|---|
| Meta accepted it and gave a message id | `sent` | Meta's id | null |
| Certainly not sent (HTTP 4xx, DNS failure, connection refused, certificate failure, request that could not be built) | `failed` | null | the reason |
| Unknown (timeout, dropped connection, HTTP 5xx, unreadable answer or no id, any other error, process stopped) | `queued` | null | `no_confirmation` |

A message is never resent automatically. The development sandbox makes no call and stores `sent` in step 1.

## History (audit) events

Events: added to M0/M1/M2/M3's fixed list.
- `whatsapp.connection_saved` — target `whatsapp_connection`
- `whatsapp.message_sent` — target `whatsapp_conversation`
- `whatsapp.conversation_closed` — target `whatsapp_conversation`
