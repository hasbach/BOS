// Customers & Orders API client + WhatsApp click-to-chat confirmation builder (M2).

import { api } from "./api";
import { formatAmount } from "./money";
import type { Currency } from "./types";

export type SourceChannel = "whatsapp" | "instagram" | "facebook" | "phone" | "in_person" | "other";
export type SalesStatus = "draft" | "confirmed" | "cancelled";
export type FulfillmentStatus = "pending_pick" | "picking" | "packed" | "dispatched" | "exception";
export type DeliveryStatus =
  | "not_assigned"
  | "with_courier"
  | "delivered"
  | "failed"
  | "rescheduled"
  | "returning"
  | "returned"
  | "lost";
export type PaymentStatus = "not_collected" | "collected_by_courier" | "partially_remitted" | "settled";

export interface Customer {
  id: string;
  name: string;
  phone: string;
  address_line: string | null;
  area: string | null;
  landmark: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface CustomerInput {
  name: string;
  phone: string;
  address_line?: string | null;
  area?: string | null;
  landmark?: string | null;
  notes?: string | null;
}

export interface OrderLineInput {
  owning_store_id: string;
  is_custom?: boolean;
  variant_id?: string | null;
  custom_description?: string | null;
  unit_price?: string;
  quantity: number;
}

export interface OrderLine {
  id: string;
  position: number;
  owning_store_id: string;
  owning_store_name: string;
  is_custom: boolean;
  product_id: string | null;
  variant_id: string | null;
  inventory_item_id: string | null;
  sku: string | null;
  title_en: string | null;
  title_ar: string | null;
  variant_label: string | null;
  custom_description: string | null;
  photo_id: string | null;
  quantity: number;
  unit_price: string;
  line_total: string;
  available_stock: number | null;
  stock_warning: boolean;
}

export interface OrderAmendment {
  id: string;
  reason: string;
  changes: Record<string, unknown>;
  actor_user_id: string;
  actor_name: string;
  created_at: string;
}

export interface OrderSummary {
  id: string;
  order_number: string;
  customer_id: string | null;
  customer_name: string | null;
  customer_phone: string | null;
  source_channel: SourceChannel;
  source_store_id: string;
  source_store_name: string;
  sales_status: SalesStatus;
  fulfillment_status: FulfillmentStatus | null;
  delivery_status: DeliveryStatus | null;
  payment_status: PaymentStatus | null;
  integration_sync_status: string;
  currency: Currency;
  subtotal: string;
  delivery_fee: string;
  discount_amount: string;
  total_cod: string;
  line_count: number;
  store_count: number;
  created_at: string;
  updated_at: string;
  confirmed_at: string | null;
}

export interface OrderDetail extends OrderSummary {
  version: number;
  delivery_address: string | null;
  delivery_area: string | null;
  delivery_landmark: string | null;
  delivery_notes: string | null;
  notes: string | null;
  cancel_reason: string | null;
  allocation_id: string | null;
  lines: OrderLine[];
  amendments: OrderAmendment[];
}

export interface DraftInput {
  source_store_id: string;
  source_channel?: SourceChannel;
  customer_id?: string | null;
  customer_name?: string | null;
  customer_phone?: string | null;
  delivery_address?: string | null;
  delivery_area?: string | null;
  delivery_landmark?: string | null;
  delivery_notes?: string | null;
  currency?: Currency;
  delivery_fee?: string;
  discount_amount?: string;
  notes?: string | null;
  lines?: OrderLineInput[];
}

export async function listCustomers(q?: string, limit = 20, signal?: AbortSignal): Promise<Customer[]> {
  const res = await api.get<{ customers: Customer[] }>("/customers", {
    query: { q: q?.trim() || undefined, limit },
    signal,
  });
  return res.customers;
}

export async function createCustomer(body: CustomerInput, idempotencyKey?: string): Promise<Customer> {
  return api.post<Customer>("/customers", body, { idempotencyKey });
}

export async function listOrders(
  params?: {
    q?: string;
    sales_status?: SalesStatus;
    fulfillment_status?: FulfillmentStatus;
    delivery_status?: DeliveryStatus;
    payment_status?: PaymentStatus;
    store_id?: string;
    source_channel?: SourceChannel;
    limit?: number;
  },
  signal?: AbortSignal,
): Promise<OrderSummary[]> {
  const res = await api.get<{ orders?: OrderSummary[] }>("/orders", { query: params, signal });
  return Array.isArray(res.orders) ? res.orders : [];
}

export async function getOrder(orderId: string, signal?: AbortSignal): Promise<OrderDetail> {
  return api.get<OrderDetail>(`/orders/${orderId}`, { signal });
}

export async function createDraftOrder(body: DraftInput, idempotencyKey?: string): Promise<OrderDetail> {
  return api.post<OrderDetail>("/orders", body, { idempotencyKey });
}

export async function updateDraftOrder(
  orderId: string,
  body: Partial<DraftInput> & { version?: number },
): Promise<OrderDetail> {
  return api.patch<OrderDetail>(`/orders/${orderId}`, body);
}

export async function deleteDraftOrder(orderId: string): Promise<void> {
  await api.delete<void>(`/orders/${orderId}`);
}

export async function confirmOrder(orderId: string, idempotencyKey: string): Promise<OrderDetail> {
  return api.post<OrderDetail>(`/orders/${orderId}/confirm`, {}, { idempotencyKey });
}

export async function cancelOrder(orderId: string, reason: string): Promise<OrderDetail> {
  return api.post<OrderDetail>(`/orders/${orderId}/cancel`, { reason });
}

export async function amendOrder(
  orderId: string,
  body: {
    reason: string;
    delivery_address?: string | null;
    delivery_area?: string | null;
    delivery_landmark?: string | null;
    delivery_notes?: string | null;
    delivery_fee?: string;
    discount_amount?: string;
    notes?: string | null;
    lines?: OrderLineInput[];
  },
): Promise<OrderDetail> {
  return api.post<OrderDetail>(`/orders/${orderId}/amend`, body);
}

/** Formats a bilingual confirmation text for copying or opening in WhatsApp (never auto-sent). */
export function buildWhatsAppConfirmation(order: OrderDetail, locale: string): string {
  const isAr = locale === "ar";
  const cur = order.currency;
  const itemLines = order.lines.map((line) => {
    const label = line.is_custom
      ? (line.custom_description ?? "")
      : `${(isAr ? line.title_ar || line.title_en : line.title_en || line.title_ar) ?? line.sku ?? ""}${line.variant_label ? ` (${line.variant_label})` : ""}`;
    return `• ${line.quantity}× ${label} — ${formatAmount(line.line_total, cur, locale)}`;
  });

  if (isAr) {
    return [
      `تأكيد الطلبية ${order.order_number} (${order.source_store_name})`,
      ...itemLines,
      `المجموع الفرعي: ${formatAmount(order.subtotal, cur, locale)}`,
      `التوصيل: ${formatAmount(order.delivery_fee, cur, locale)}`,
      `الإجمالي عند الاستلام: ${formatAmount(order.total_cod, cur, locale)}`,
      order.delivery_address ? `العنوان: ${order.delivery_address}${order.delivery_area ? ` — ${order.delivery_area}` : ""}` : null,
    ]
      .filter(Boolean)
      .join("\n");
  }

  return [
    `Order confirmation ${order.order_number} (${order.source_store_name})`,
    ...itemLines,
    `Subtotal: ${formatAmount(order.subtotal, cur, locale)}`,
    `Delivery: ${formatAmount(order.delivery_fee, cur, locale)}`,
    `Total COD: ${formatAmount(order.total_cod, cur, locale)}`,
    order.delivery_address ? `Address: ${order.delivery_address}${order.delivery_area ? `, ${order.delivery_area}` : ""}` : null,
  ]
    .filter(Boolean)
    .join("\n");
}

/** Builds a click-to-chat wa.me URL for the customer phone and confirmation message. */
export function whatsAppUrl(phone: string | null, message: string): string {
  const digits = (phone ?? "").replace(/\D/g, "");
  const encoded = encodeURIComponent(message);
  return digits ? `https://wa.me/${digits}?text=${encoded}` : `https://wa.me/?text=${encoded}`;
}
