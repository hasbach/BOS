# Data Model: WhatsApp Inbox (M3.5)

## Overview

Migration `0006_whatsapp_inbox` adds three tenant-isolated tables (`whatsapp_connections`, `whatsapp_conversations`, `whatsapp_messages`) with row-level security enabled and forced (`tenant_isolation` policy) and composite foreign keys `(tenant_id, id)`.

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

### whatsapp_conversations
- `id` (`uuid`, PK), `tenant_id` (`uuid`), `store_id` (`uuid`, FK `stores`)
- `customer_id` (`uuid`, nullable, FK `customers`)
- `customer_phone` (`text`, E.164), `customer_name` (`text`, nullable)
- `status` (`text`: `open`, `closed`)
- `last_inbound_at` (`timestamptz`, nullable — governs 24-hour customer service window)
- `last_message_at` (`timestamptz`)
- `last_message_preview` (`text`, nullable, <= 200 chars)
- `unread_count` (`integer`, default 0)
- Unique `(tenant_id, store_id, customer_phone)`

### whatsapp_messages
- `id` (`uuid`, PK), `tenant_id` (`uuid`), `conversation_id` (`uuid`, FK `whatsapp_conversations` ON DELETE CASCADE)
- `direction` (`text`: `inbound`, `outbound`)
- `message_type` (`text`: `text`, `template`, `order_confirmation`)
- `body` (`text`, 1–4096 chars)
- `template_name` (`text`, nullable)
- `external_message_id` (`text`, nullable, unique per tenant where not null — prevents webhook replay duplicates)
- `delivery_status` (`text`: `received`, `queued`, `sent`, `delivered`, `read`, `failed`)
- `error_message` (`text`, nullable)
- `order_id` (`uuid`, nullable, FK `orders`)
- `sent_by_user_id` (`uuid`, nullable, FK `users`)
- `created_at` (`timestamptz`)

## History (audit) events

Events: added to M0/M1/M2/M3's fixed list.
- `whatsapp.connection_saved` — target `whatsapp_connection`
- `whatsapp.message_sent` — target `whatsapp_conversation`
- `whatsapp.conversation_closed` — target `whatsapp_conversation`
