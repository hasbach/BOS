# Feature Specification: Packing, Delivery, COD Settlement & Reports (M3)

**Feature Branch**: `004-packing-delivery-cod`  
**Milestone**: M3 (`packing-delivery-cod`)  
**Status**: Approved for implementation  
**Source brief**: `social_commerce_saas_mvp_speckit.md` (US-05, US-06, US-09)

## Summary

Completes the native BOS Social MVP from confirmed order to final courier cash remittance:
- **Packing (US-05)**: mobile packing queue, combined-store picklist per master order, line verification, exception flagging to managers, guarded transition to `packed` (with documented override option).
- **Courier Dispatch & Delivery (US-06)**: external courier directory, one consolidated master shipment per order, atomic stock consumption on dispatch, downloadable CSV handoff manifest, and delivery outcome tracking (`with_courier`, `delivered`, `failed`, `rescheduled`, `returning`, `returned`, `lost`).
- **COD Settlement Ledger (US-06)**: `delivered` records COD collected by courier (`payment_status = collected_by_courier`), never auto-settling merchant receivable; append-only `settlement_entries` ledger supports courier fees, partial remittances, adjustments, and disputes.
- **Returns Quarantine & Inspection (US-06)**: returned shipments create a `quarantine` return record; stock only returns to sellable inventory after explicit authorized inspection (`stock.adjust`) writing an immutable `received` stock movement.
- **Reports (US-09)**: KPI summary distinguishing ordered, dispatched, delivered, courier collected, and merchant remitted amounts, counting cross-store master orders once while showing per-store line attribution, plus CSV export.
