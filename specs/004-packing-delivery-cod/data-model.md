# Data Model: Packing, Delivery, COD & Reports (M3)

## Overview

Migration `0005_packing_delivery_cod` adds seven tenant-isolated tables (`pick_tasks`, `pick_task_lines`, `couriers`, `shipments`, `shipment_events`, `settlement_entries`, `order_returns`), all with row-level security enabled and forced (`tenant_isolation` policy) and composite foreign keys `(tenant_id, id)`.

## New tables

### pick_tasks
- `id` (`uuid`, PK), `tenant_id` (`uuid`), `order_id` (`uuid`, unique per tenant, FK `orders`)
- `status` (`text`: `picking`, `packed`, `exception`)
- `assigned_user_id` (`uuid`, nullable, FK `users`)
- `exception_note` (`text`, nullable)
- `override_reason` (`text`, nullable)
- `started_at`, `packed_at` (`timestamptz`)
- `packed_by_user_id` (`uuid`, nullable, FK `users`)

### pick_task_lines
- `id` (`uuid`, PK), `tenant_id` (`uuid`), `pick_task_id` (`uuid`, FK `pick_tasks` ON DELETE CASCADE)
- `order_line_id` (`uuid`, unique per `pick_task_id`, FK `order_lines`)
- `required_quantity` (`integer`, >= 1)
- `picked_quantity` (`integer`, >= 0)
- `checked_by_user_id` (`uuid`, nullable, FK `users`)
- `checked_at` (`timestamptz`, nullable)

### couriers
- `id` (`uuid`, PK), `tenant_id` (`uuid`)
- `name` (`text`, 1–120 chars), `name_key` (`text`, generated `lower(btrim(name))`, unique per tenant)
- `phone` (`text`, nullable), `default_fee` (`numeric(14, 2)`), `currency` (`text`: `USD`/`LBP`)
- `is_active` (`boolean`, default `true`), `notes` (`text`, nullable)
- `created_at`, `updated_at` (`timestamptz`)

### shipments
- `id` (`uuid`, PK), `tenant_id` (`uuid`)
- `order_id` (`uuid`, unique per tenant, FK `orders`)
- `courier_id` (`uuid`, FK `couriers`)
- `tracking_ref` (`text`, nullable, <= 80 chars)
- `cod_amount`, `courier_fee` (`numeric(14, 2)`), `currency` (`text`: `USD`/`LBP`)
- `status` (`text`: `with_courier`, `delivered`, `failed`, `rescheduled`, `returning`, `returned`, `lost`)
- `notes` (`text`, nullable)
- `created_by_user_id` (`uuid`, FK `users`)
- `dispatched_at`, `delivered_at`, `updated_at` (`timestamptz`)

### shipment_events (append-only)
- `id` (`uuid`, PK), `tenant_id` (`uuid`), `shipment_id` (`uuid`, FK `shipments`)
- `status` (`text`), `note` (`text`, nullable), `actor_user_id` (`uuid`, FK `users`), `created_at` (`timestamptz`)
- Append-only trigger `shipment_events_no_change`.

### settlement_entries (append-only)
- `id` (`uuid`, PK), `tenant_id` (`uuid`), `courier_id` (`uuid`, FK `couriers`)
- `order_id` (`uuid`, nullable, FK `orders`), `shipment_id` (`uuid`, nullable, FK `shipments`)
- `kind` (`text`: `cod_collected`, `courier_fee`, `remittance`, `adjustment`, `dispute`)
- `amount` (`numeric(14, 2)`), `currency` (`text`: `USD`/`LBP`)
- `reference` (`text`, nullable, <= 120 chars), `note` (`text`, nullable, <= 500 chars)
- `actor_user_id` (`uuid`, FK `users`), `created_at` (`timestamptz`)
- Append-only trigger `settlement_entries_no_change`.

### order_returns
- `id` (`uuid`, PK), `tenant_id` (`uuid`), `order_id` (`uuid`, FK `orders`), `shipment_id` (`uuid`, FK `shipments`)
- `status` (`text`: `quarantine`, `inspected_restocked`, `inspected_damaged`, `closed`)
- `inspection_notes` (`text`, nullable, <= 500 chars)
- `inspected_by_user_id` (`uuid`, nullable, FK `users`), `inspected_at` (`timestamptz`, nullable)
- `created_at` (`timestamptz`)

## History (audit) events

Events: added to M0/M1/M2's fixed list.
- `packing.started` — target `order`
- `packing.exception_flagged` — target `order`
- `packing.packed` — target `order`
- `courier.created` — target `courier`
- `courier.updated` — target `courier`
- `shipment.dispatched` — target `shipment`
- `shipment.status_updated` — target `shipment`
- `settlement.recorded` — target `settlement`
- `return.quarantined` — target `order_return`
- `return.inspected` — target `order_return`
