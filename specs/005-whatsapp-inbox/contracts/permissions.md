# Contract: Roles and Permissions — M3.5 delta

M0, M1, M2, and M3's `permissions.md` remain the source for earlier permissions. This file
records what M3.5 changes.

## What changes

1. `chat.view` and `chat.send` move from "reserved" to **enforced**. **No role gains or loses
   a permission**: Owner, Manager, and Sales hold both, matching M0's reserved table.
2. `chat.view` and `chat.send` become **store-scoped**: store-limited sales agents only see and
   reply to conversations belonging to their permitted stores.
3. Configuring a store's WhatsApp Cloud API connection uses `store.manage` (Owner, Manager).

## M3.5 permissions (enforced now)

| Permission | Owner | Manager | Sales | Packing | Dispatch | Store-scoped |
|---|---|---|---|---|---|---|
| `chat.view` (view store WhatsApp conversations, messages and 24-hour window status) | ✓ | ✓ | ✓ | – | – | ✓ |
| `chat.send` (send replies, approved templates and order confirmations from the inbox) | ✓ | ✓ | ✓ | – | – | ✓ |
