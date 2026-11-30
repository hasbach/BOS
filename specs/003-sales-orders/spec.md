# Feature Specification: Sales & Orders (M2)

**Feature Branch**: `003-sales-orders`  
**Milestone**: M2 (`sales-orders`)  
**Status**: Approved for implementation  
**Source brief**: `social_commerce_saas_mvp_speckit.md` (US-03, US-04, US-07 core support)

## Summary

Enables sales staff, managers, and owners to manage customers, build persistent draft baskets on mobile while chatting in WhatsApp Business, combine items from multiple permitted stores plus untracked custom items in one master order, copy or open a prefilled WhatsApp confirmation message, confirm orders with an atomic all-or-nothing stock reservation and idempotency protection, cancel orders safely, and perform controlled post-confirmation amendments with immutable history.

## User Stories & Acceptance Criteria

### US-03 — Customers & Chat-Originated Draft Basket
- Create, search (by phone or name), view, and update tenant-scoped customers with Lebanese delivery address fields (`address_line`, `area`, `landmark`, `notes`).
- Create and edit server-persisted draft orders (`sales_status = draft`) so switching mobile apps (e.g. to WhatsApp Business) never loses line items.
- Record `source_channel` (`whatsapp`, `instagram`, `facebook`, `phone`, `in_person`, `other`) and `source_store_id` separately from each line item's `owning_store_id`.
- Add tracked catalog variants from any permitted store (with live available-stock warnings) and custom untracked items (`is_custom = true`, no stock deduction).
- Compute exact decimal `subtotal`, configurable `delivery_fee`, optional `discount_amount`, and `total_cod` in `USD` or `LBP` (whole numbers for LBP).
- Generate a bilingual (English / Arabic) confirmation message for copying or opening in WhatsApp (`wa.me`); never auto-send messages.

### US-04 — Atomic Confirmation, Cancellation & Controlled Amendments
- `POST /orders/{orderId}/confirm` validates all tracked lines and reserves inventory atomically in one transaction via `app.services.allocation.allocate`.
- Idempotent via `Idempotency-Key` and per-order allocation request key (`order:{orderId}:confirm`): double-taps and retries never create duplicate reservations.
- If any tracked line has insufficient stock or is archived, the entire confirmation fails cleanly (`409 insufficient_stock` or `409 variant_archived`) with zero partial reservations.
- Confirmed orders keep separate status dimensions: `sales_status` (`confirmed`), `fulfillment_status` (`pending_pick`), `delivery_status` (`not_assigned`), `payment_status` (`not_collected`), `integration_sync_status` (`not_required`).
- `POST /orders/{orderId}/cancel` requires a reason, refuses already-dispatched orders (`409 cannot_cancel_dispatched`), and releases active allocations on confirmed orders.
- `POST /orders/{orderId}/amend` allows controlled edits to confirmed pre-packed orders (`pending_pick`, `picking`, `exception`), atomically reallocating inventory when tracked quantities change and recording an append-only `order_amendments` entry.

### US-07 (Core Support) — Cross-Store Master Orders
- One master order can contain lines from multiple stores (`owning_store_id` per line) with one delivery fee and one `total_cod`, while preserving `source_store_id`.
- Store-limited staff only see and act on orders connected to their permitted stores; out-of-scope orders answer `404 not_found` and record `access.denied_store`.
