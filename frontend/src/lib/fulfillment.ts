// Packing, Delivery, Couriers, COD Settlements, Returns & Reports API client (M3).

import { API_BASE, api } from "./api";
import type { DeliveryStatus, FulfillmentStatus, OrderSummary, PaymentStatus } from "./orders";
import type { Currency } from "./types";

export interface DeliveryShipmentsSeed {
  readyOrders: OrderSummary[];
  shipments: Shipment[];
  couriers: Courier[];
}

export interface PackingQueueItem {
  order_id: string;
  order_number: string;
  customer_name: string | null;
  customer_phone: string | null;
  source_store_id: string;
  source_store_name: string;
  fulfillment_status: FulfillmentStatus;
  exception_note: string | null;
  line_count: number;
  total_units: number;
  store_count: number;
  confirmed_at: string | null;
}

export interface PicklistLine {
  order_line_id: string;
  owning_store_id: string;
  owning_store_name: string;
  is_custom: boolean;
  sku: string | null;
  title_en: string | null;
  title_ar: string | null;
  variant_label: string | null;
  custom_description: string | null;
  photo_id: string | null;
  required_quantity: number;
  picked_quantity: number;
  verified: boolean;
  checked_at: string | null;
}

export interface Picklist {
  order_id: string;
  order_number: string;
  customer_name: string | null;
  customer_phone: string | null;
  delivery_address: string | null;
  delivery_area: string | null;
  source_store_name: string;
  sales_status: string;
  fulfillment_status: FulfillmentStatus;
  exception_note: string | null;
  override_reason: string | null;
  packed_at: string | null;
  all_verified: boolean;
  lines: PicklistLine[];
}

export interface Courier {
  id: string;
  name: string;
  phone: string | null;
  default_fee: string;
  currency: Currency;
  is_active: boolean;
  notes: string | null;
}

export interface Shipment {
  id: string;
  order_id: string;
  order_number: string;
  courier_id: string;
  courier_name: string;
  customer_name: string | null;
  customer_phone: string | null;
  delivery_address: string | null;
  delivery_area: string | null;
  tracking_ref: string | null;
  cod_amount: string;
  courier_fee: string;
  currency: Currency;
  status: DeliveryStatus;
  payment_status: PaymentStatus | null;
  notes: string | null;
  dispatched_at: string;
  delivered_at: string | null;
}

export interface CourierSettlementSummary {
  courier_id: string;
  courier_name: string;
  currency: Currency;
  total_cod_collected: string;
  total_courier_fees: string;
  total_remitted: string;
  total_adjustments: string;
  outstanding_receivable: string;
}

export interface SettlementEntry {
  id: string;
  courier_id: string;
  courier_name: string;
  order_id: string | null;
  kind: string;
  amount: string;
  currency: Currency;
  reference: string | null;
  note: string | null;
  actor_name?: string;
  created_at: string;
}

export interface OrderReturn {
  id: string;
  order_id: string;
  order_number: string;
  shipment_id: string;
  customer_name: string | null;
  courier_name: string;
  status: "quarantine" | "inspected_restocked" | "inspected_damaged" | "closed";
  inspection_notes: string | null;
  inspected_at: string | null;
  created_at: string;
}

export interface ReportSummary {
  currency: Currency;
  ordered_count: number;
  ordered_amount: string;
  dispatched_count: number;
  dispatched_amount: string;
  delivered_count: number;
  delivered_amount: string;
  courier_collected_amount: string;
  courier_fees_amount: string;
  merchant_remitted_amount: string;
  outstanding_receivable: string;
  cancelled_count: number;
  returned_count: number;
  by_store: Array<{
    store_id: string;
    store_name: string;
    order_count: number;
    merchandise_total: string;
  }>;
}

// Packing
export async function listPackingQueue(signal?: AbortSignal): Promise<PackingQueueItem[]> {
  const res = await api.get<{ queue: PackingQueueItem[] }>("/packing/queue", { signal });
  return res.queue;
}

export async function getPicklist(orderId: string, signal?: AbortSignal): Promise<Picklist> {
  return api.get<Picklist>(`/packing/orders/${orderId}`, { signal });
}

export async function startPicking(orderId: string): Promise<Picklist> {
  return api.post<Picklist>(`/packing/orders/${orderId}/start`, {});
}

export async function checkPickLine(
  orderId: string,
  orderLineId: string,
  pickedQuantity: number,
): Promise<Picklist> {
  return api.post<Picklist>(`/packing/orders/${orderId}/check-line`, {
    order_line_id: orderLineId,
    picked_quantity: pickedQuantity,
  });
}

export async function flagPackingException(orderId: string, note: string): Promise<Picklist> {
  return api.post<Picklist>(`/packing/orders/${orderId}/exception`, { note });
}

export async function markOrderPacked(orderId: string, overrideReason?: string): Promise<Picklist> {
  return api.post<Picklist>(
    `/packing/orders/${orderId}/pack`,
    overrideReason ? { override_reason: overrideReason } : {},
  );
}

// Couriers & Shipments
export async function listCouriers(signal?: AbortSignal): Promise<Courier[]> {
  const res = await api.get<{ couriers: Courier[] }>("/couriers", { signal });
  return res.couriers;
}

export async function createCourier(
  body: { name: string; phone?: string | null; default_fee?: string; currency?: Currency; notes?: string | null },
  idempotencyKey?: string,
): Promise<Courier> {
  return api.post<Courier>("/couriers", body, { idempotencyKey });
}

export async function listShipments(
  params?: {
    courier_id?: string;
    status?: DeliveryStatus;
  },
  signal?: AbortSignal,
): Promise<Shipment[]> {
  const res = await api.get<{ shipments: Shipment[] }>("/delivery/shipments", { query: params, signal });
  return res.shipments;
}

export async function dispatchShipment(
  body: {
    order_id: string;
    courier_id: string;
    tracking_ref?: string | null;
    courier_fee?: string;
    notes?: string | null;
  },
  idempotencyKey: string,
): Promise<Shipment> {
  return api.post<Shipment>("/delivery/shipments", body, { idempotencyKey });
}

export async function updateShipmentStatus(
  shipmentId: string,
  status: DeliveryStatus,
  note?: string,
): Promise<Shipment> {
  return api.post<Shipment>(`/delivery/shipments/${shipmentId}/status`, { status, note });
}

export function manifestDownloadUrl(courierId?: string, status = "with_courier"): string {
  const params = new URLSearchParams({ status });
  if (courierId) params.set("courier_id", courierId);
  return `${API_BASE}/delivery/manifest?${params.toString()}`;
}

// Settlements
export async function getSettlementSummary(
  currency: Currency = "USD",
  signal?: AbortSignal,
): Promise<CourierSettlementSummary[]> {
  const res = await api.get<{ couriers: CourierSettlementSummary[] }>("/settlements/summary", {
    query: { currency },
    signal,
  });
  return res.couriers;
}

export async function listSettlementEntries(
  courierId?: string,
  signal?: AbortSignal,
): Promise<SettlementEntry[]> {
  const res = await api.get<{ entries: SettlementEntry[] }>("/settlements/entries", {
    query: { courier_id: courierId },
    signal,
  });
  return res.entries;
}

export async function recordRemittance(
  body: {
    courier_id: string;
    kind: "remittance" | "adjustment" | "dispute" | "courier_fee";
    amount: string;
    currency: Currency;
    order_id?: string | null;
    reference?: string | null;
    note?: string | null;
    mark_settled?: boolean;
  },
  idempotencyKey: string,
): Promise<SettlementEntry> {
  return api.post<SettlementEntry>("/settlements/remittances", body, { idempotencyKey });
}

// Returns
export async function listReturns(status?: string, signal?: AbortSignal): Promise<OrderReturn[]> {
  const res = await api.get<{ returns: OrderReturn[] }>("/returns", { query: { status }, signal });
  return res.returns;
}

export async function inspectReturn(
  returnId: string,
  action: "restock" | "damaged",
  notes?: string,
): Promise<{ id: string; status: string }> {
  return api.post<{ id: string; status: string }>(`/returns/${returnId}/inspect`, { action, notes });
}

// Reports
export async function getReportSummary(
  params?: {
    currency?: Currency;
    store_id?: string;
    courier_id?: string;
    source_channel?: string;
  },
  signal?: AbortSignal,
): Promise<ReportSummary> {
  return api.get<ReportSummary>("/reports/summary", { query: params, signal });
}

export function ordersReportCsvUrl(): string {
  return `${API_BASE}/reports/orders.csv`;
}
