# Data Model: Sales & Orders (M2)

## Overview

Migration `0004_sales_orders` adds five tenant-isolated tables (`customers`, `tenant_order_counters`, `orders`, `order_lines`, `order_amendments`), all with row-level security enabled and forced (`tenant_isolation` policy) and composite foreign keys `(tenant_id, id)`.

## New tables

### customers
- `id` (`uuid`, PK)
- `tenant_id` (`uuid`, FK `tenants.id`)
- `name` (`text`, 1–120 chars)
- `phone` (`text`, 1–32 chars, E.164 normalized)
- `phone_key` (`text`, generated `lower(btrim(phone))`, unique per tenant)
- `address_line` (`text`, optional, <= 300 chars)
- `area` (`text`, optional, <= 120 chars)
- `landmark` (`text`, optional, <= 200 chars)
- `notes` (`text`, optional, <= 500 chars)
- `created_by_user_id` (`uuid`, FK `users`)
- `created_at`, `updated_at` (`timestamptz`)

### tenant_order_counters
- `tenant_id` (`uuid`, PK, FK `tenants.id`)
- `last_number` (`integer`, default 1000, >= 0)

### orders
- `id` (`uuid`, PK)
- `tenant_id` (`uuid`, FK `tenants.id`)
- `order_number` (`text`, unique per tenant, e.g. `BOS-1001`)
- `customer_id` (`uuid`, optional while draft, FK `customers`)
- `customer_name`, `customer_phone`, `delivery_address`, `delivery_area`, `delivery_landmark`, `delivery_notes` (order-time snapshots)
- `source_channel` (`text`: `whatsapp`, `instagram`, `facebook`, `phone`, `in_person`, `other`)
- `source_store_id` (`uuid`, FK `stores`)
- `sales_status` (`text`: `draft`, `confirmed`, `cancelled`)
- `fulfillment_status` (`text`, nullable: `pending_pick`, `picking`, `packed`, `dispatched`, `exception`)
- `delivery_status` (`text`, nullable: `not_assigned`, `with_courier`, `delivered`, `failed`, `rescheduled`, `returning`, `returned`, `lost`)
- `payment_status` (`text`, nullable: `not_collected`, `collected_by_courier`, `partially_remitted`, `settled`)
- `integration_sync_status` (`text`: `not_required`, `pending`, `synced`, `retrying`, `recovery_required`)
- `currency` (`text`: `USD`, `LBP`)
- `subtotal`, `delivery_fee`, `discount_amount`, `total_cod` (`numeric(14, 2)`)
- `allocation_id` (`uuid`, nullable, FK `allocations`)
- `notes`, `cancel_reason` (`text`, optional)
- `version` (`integer`, default 1)
- `created_by_user_id`, `confirmed_by_user_id`, `cancelled_by_user_id` (`uuid`)
- `created_at`, `updated_at`, `confirmed_at`, `cancelled_at` (`timestamptz`)

### order_lines
- `id` (`uuid`, PK)
- `tenant_id` (`uuid`)
- `order_id` (`uuid`, FK `orders` ON DELETE CASCADE)
- `position` (`integer`, >= 0)
- `owning_store_id` (`uuid`, FK `stores`)
- `is_custom` (`boolean`)
- `product_id`, `variant_id`, `inventory_item_id`, `photo_id` (`uuid`, nullable)
- `sku`, `title_en`, `title_ar`, `variant_label`, `custom_description` (`text`, nullable)
- `quantity` (`integer`, 1–1,000,000)
- `unit_price`, `line_total` (`numeric(14, 2)`)

### order_amendments (append-only)
- `id` (`uuid`, PK)
- `tenant_id` (`uuid`)
- `order_id` (`uuid`, FK `orders`)
- `reason` (`text`, 1–500 chars)
- `changes` (`jsonb`)
- `previous_allocation_id`, `new_allocation_id` (`uuid`, nullable, FK `allocations`)
- `actor_user_id` (`uuid`, FK `users`)
- `created_at` (`timestamptz`)
- Trigger `order_amendments_no_change` forbids UPDATE/DELETE for every role.

## History (audit) events

Events: added to M0/M1's fixed list.
- `customer.created` — target `customer`
- `customer.updated` — target `customer`
- `order.draft_created` — target `order`
- `order.draft_updated` — target `order`
- `order.draft_deleted` — target `order`
- `order.confirmed` — target `order`
- `order.cancelled` — target `order`
- `order.amended` — target `order`
