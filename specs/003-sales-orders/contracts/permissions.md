# Contract: Roles and Permissions — M2 delta

M0's [permissions.md](../../001-platform-foundation/contracts/permissions.md) and M1's
[permissions.md](../../002-native-catalog-inventory/contracts/permissions.md) remain the
source for M0 and M1 permissions. This file records what M2 changes.

## What changes

1. `order.create`, `order.confirm`, `order.cancel` and `order.amend` move from "reserved" to
   **enforced**. **No role gains or loses a permission**: Owner, Manager and Sales hold all
   four, matching M0's reserved table.
2. `order.create`, `order.confirm`, `order.cancel` and `order.amend` become **store-scoped**:
   store-limited sales staff can only create, edit, confirm, cancel or amend orders whose
   `source_store_id` and every line item's `owning_store_id` are within their permitted stores.
3. Reading orders (`GET /orders`, `GET /orders/{orderId}`) uses `store.view` with
   `store_filtered=True`, so every business role can view orders in the Orders tab scoped to
   their permitted stores (an order is visible if its `source_store_id` or any line's
   `owning_store_id` is in the caller's permitted stores).

## M2 permissions (enforced now)

| Permission | Owner | Manager | Sales | Packing | Dispatch | Store-scoped |
|---|---|---|---|---|---|---|
| `order.create` (create and edit customers and draft orders) | ✓ | ✓ | ✓ | – | – | ✓ |
| `order.confirm` (confirm a draft order and reserve stock atomically) | ✓ | ✓ | ✓ | – | – | ✓ |
| `order.cancel` (cancel a draft or pre-dispatched confirmed order) | ✓ | ✓ | ✓ | – | – | ✓ |
| `order.amend` (amend a confirmed pre-packed order with reason and audit trail) | ✓ | ✓ | ✓ | – | – | ✓ |
