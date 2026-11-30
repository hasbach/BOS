# Contract: Roles and Permissions — M3 delta

M0, M1, and M2's `permissions.md` remain the source for earlier permissions. This file records
what M3 changes.

## What changes

1. `packing.work`, `dispatch.work`, `settlement.manage` and `reports.view` move from "reserved"
   to **enforced**. **No role gains or loses a permission**, matching M0's reserved table.
2. `packing.work` and `dispatch.work` become **store-scoped**: store-limited packing and
   dispatch staff only see and act on orders/shipments touching their permitted stores.
3. `settlement.manage` and `reports.view` operate at business/courier level and are not
   store-scoped.
4. Restocking returned goods (`POST /returns/{returnId}/inspect`) requires `stock.adjust`
   (Owner, Manager), ensuring dispatch staff cannot silently alter inventory.

## M3 permissions (enforced now)

| Permission | Owner | Manager | Sales | Packing | Dispatch | Store-scoped |
|---|---|---|---|---|---|---|
| `packing.work` (packing queue, picklists, check off items, flag exceptions, mark packed) | ✓ | ✓ | – | ✓ | – | ✓ |
| `dispatch.work` (couriers, assign shipments, manifests, delivery outcomes, returns list) | ✓ | ✓ | – | – | ✓ | ✓ |
| `settlement.manage` (COD ledger, courier remittances, adjustments and disputes) | ✓ | ✓ | – | – | ✓ | – |
| `reports.view` (KPI summary, per-store attribution, CSV order export) | ✓ | ✓ | – | – | – | – |
