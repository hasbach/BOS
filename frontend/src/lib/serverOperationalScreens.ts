// Request-scoped server-side initial reads for operational workspaces (M2/M3/M3.5).
// Follows the same parallel Promise.all + React.cache pattern as serverSession.ts and
// serverCatalogScreens.ts: /me and resource endpoints run concurrently when a valid session
// cookie is present, and any auth, permission, locale, or shape mismatch falls back to null
// so the client workspace loads in the browser identically to before.

import { cookies } from "next/headers";
import { cache } from "react";

import type { WhatsAppConversationSummary } from "./chat";
import type { Courier, DeliveryShipmentsSeed, PackingQueueItem, ReportSummary, Shipment } from "./fulfillment";
import type { OrderAmendment, OrderDetail, OrderLine, OrderSummary } from "./orders";
import { fetchServerData } from "./serverData";
import type { ServerMe } from "./serverMe";
import { getServerMe } from "./serverSession";
import type { Me } from "./types";

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const isString = (value: unknown): value is string => typeof value === "string";
const isNullableString = (value: unknown): value is string | null => value === null || typeof value === "string";
const isNullableInt = (value: unknown): value is number | null => value === null || Number.isSafeInteger(value);

const CURRENCIES = new Set<unknown>(["USD", "LBP"]);
const SOURCE_CHANNELS = new Set<unknown>(["whatsapp", "instagram", "facebook", "phone", "in_person", "other"]);
const SALES_STATUSES = new Set<unknown>(["draft", "confirmed", "cancelled"]);
const FULFILLMENT_STATUSES = new Set<unknown>(["pending_pick", "picking", "packed", "dispatched", "exception"]);
const DELIVERY_STATUSES = new Set<unknown>([
  "not_assigned",
  "with_courier",
  "delivered",
  "failed",
  "rescheduled",
  "returning",
  "returned",
  "lost",
]);
const PAYMENT_STATUSES = new Set<unknown>(["not_collected", "collected_by_courier", "partially_remitted", "settled"]);

// Route IDs go into an internal API path, never into a query, fragment or another path segment.
const safeId = (id: string) => /^[a-z0-9-]+$/i.test(id);

function isOrderSummary(value: unknown): value is OrderSummary {
  return (
    isRecord(value) &&
    isString(value.id) &&
    isString(value.order_number) &&
    isNullableString(value.customer_id) &&
    isNullableString(value.customer_name) &&
    isNullableString(value.customer_phone) &&
    SOURCE_CHANNELS.has(value.source_channel) &&
    isString(value.source_store_id) &&
    isString(value.source_store_name) &&
    SALES_STATUSES.has(value.sales_status) &&
    (value.fulfillment_status === null || FULFILLMENT_STATUSES.has(value.fulfillment_status)) &&
    (value.delivery_status === null || DELIVERY_STATUSES.has(value.delivery_status)) &&
    (value.payment_status === null || PAYMENT_STATUSES.has(value.payment_status)) &&
    isString(value.integration_sync_status) &&
    CURRENCIES.has(value.currency) &&
    isString(value.subtotal) &&
    isString(value.delivery_fee) &&
    isString(value.discount_amount) &&
    isString(value.total_cod) &&
    Number.isSafeInteger(value.line_count) &&
    Number.isSafeInteger(value.store_count) &&
    isString(value.created_at) &&
    isString(value.updated_at) &&
    isNullableString(value.confirmed_at)
  );
}

function isOrdersListBody(body: unknown): body is { orders: OrderSummary[] } {
  return isRecord(body) && Array.isArray(body.orders) && body.orders.every(isOrderSummary);
}

function isOrderLine(value: unknown): value is OrderLine {
  return (
    isRecord(value) &&
    isString(value.id) &&
    Number.isSafeInteger(value.position) &&
    isString(value.owning_store_id) &&
    isString(value.owning_store_name) &&
    typeof value.is_custom === "boolean" &&
    [
      value.product_id,
      value.variant_id,
      value.inventory_item_id,
      value.sku,
      value.title_en,
      value.title_ar,
      value.variant_label,
      value.custom_description,
      value.photo_id,
    ].every(isNullableString) &&
    Number.isSafeInteger(value.quantity) &&
    isString(value.unit_price) &&
    isString(value.line_total) &&
    isNullableInt(value.available_stock) &&
    typeof value.stock_warning === "boolean"
  );
}

function isOrderAmendment(value: unknown): value is OrderAmendment {
  return (
    isRecord(value) &&
    isString(value.id) &&
    isString(value.reason) &&
    isRecord(value.changes) &&
    isString(value.actor_user_id) &&
    isString(value.actor_name) &&
    isString(value.created_at)
  );
}

function isOrderDetail(body: unknown): body is OrderDetail {
  return (
    isOrderSummary(body) &&
    isRecord(body) &&
    Number.isSafeInteger(body.version) &&
    [
      body.delivery_address,
      body.delivery_area,
      body.delivery_landmark,
      body.delivery_notes,
      body.notes,
      body.cancel_reason,
      body.allocation_id,
    ].every(isNullableString) &&
    Array.isArray(body.lines) &&
    body.lines.every(isOrderLine) &&
    Array.isArray(body.amendments) &&
    body.amendments.every(isOrderAmendment)
  );
}

function isPackingQueueItem(value: unknown): value is PackingQueueItem {
  return (
    isRecord(value) &&
    isString(value.order_id) &&
    isString(value.order_number) &&
    isNullableString(value.customer_name) &&
    isNullableString(value.customer_phone) &&
    isString(value.source_store_id) &&
    isString(value.source_store_name) &&
    FULFILLMENT_STATUSES.has(value.fulfillment_status) &&
    isNullableString(value.exception_note) &&
    Number.isSafeInteger(value.line_count) &&
    Number.isSafeInteger(value.total_units) &&
    Number.isSafeInteger(value.store_count) &&
    isNullableString(value.confirmed_at)
  );
}

function isPackingQueueBody(body: unknown): body is { queue: PackingQueueItem[] } {
  return isRecord(body) && Array.isArray(body.queue) && body.queue.every(isPackingQueueItem);
}

function isShipment(value: unknown): value is Shipment {
  return (
    isRecord(value) &&
    isString(value.id) &&
    isString(value.order_id) &&
    isString(value.order_number) &&
    isString(value.courier_id) &&
    isString(value.courier_name) &&
    [
      value.customer_name,
      value.customer_phone,
      value.delivery_address,
      value.delivery_area,
      value.tracking_ref,
      value.notes,
      value.delivered_at,
    ].every(isNullableString) &&
    isString(value.cod_amount) &&
    isString(value.courier_fee) &&
    CURRENCIES.has(value.currency) &&
    DELIVERY_STATUSES.has(value.status) &&
    (value.payment_status === null || PAYMENT_STATUSES.has(value.payment_status)) &&
    isString(value.dispatched_at)
  );
}

function isShipmentsBody(body: unknown): body is { shipments: Shipment[] } {
  return isRecord(body) && Array.isArray(body.shipments) && body.shipments.every(isShipment);
}

function isCourier(value: unknown): value is Courier {
  return (
    isRecord(value) &&
    isString(value.id) &&
    isString(value.name) &&
    isNullableString(value.phone) &&
    isString(value.default_fee) &&
    CURRENCIES.has(value.currency) &&
    typeof value.is_active === "boolean" &&
    isNullableString(value.notes)
  );
}

function isCouriersBody(body: unknown): body is { couriers: Courier[] } {
  return isRecord(body) && Array.isArray(body.couriers) && body.couriers.every(isCourier);
}

function isConversationSummary(value: unknown): value is WhatsAppConversationSummary {
  return (
    isRecord(value) &&
    isString(value.id) &&
    isString(value.store_id) &&
    isString(value.store_name) &&
    isNullableString(value.customer_id) &&
    isString(value.customer_phone) &&
    isNullableString(value.customer_name) &&
    (value.status === "open" || value.status === "closed") &&
    typeof value.window_open === "boolean" &&
    [value.window_expires_at, value.last_inbound_at, value.last_message_preview].every(isNullableString) &&
    isString(value.last_message_at) &&
    (value.last_message_type === undefined || isNullableString(value.last_message_type)) &&
    Number.isSafeInteger(value.unread_count) &&
    typeof value.store_connected === "boolean"
  );
}

function isConversationsBody(body: unknown): body is { conversations: WhatsAppConversationSummary[] } {
  return isRecord(body) && Array.isArray(body.conversations) && body.conversations.every(isConversationSummary);
}

function isReportSummary(body: unknown): body is ReportSummary {
  return (
    isRecord(body) &&
    CURRENCIES.has(body.currency) &&
    [
      body.ordered_count,
      body.dispatched_count,
      body.delivered_count,
      body.cancelled_count,
      body.returned_count,
    ].every(Number.isSafeInteger) &&
    [
      body.ordered_amount,
      body.dispatched_amount,
      body.delivered_amount,
      body.courier_collected_amount,
      body.courier_fees_amount,
      body.merchant_remitted_amount,
      body.outstanding_receivable,
    ].every(isString) &&
    Array.isArray(body.by_store) &&
    body.by_store.every(
      (entry) =>
        isRecord(entry) &&
        isString(entry.store_id) &&
        isString(entry.store_name) &&
        Number.isSafeInteger(entry.order_count) &&
        isString(entry.merchandise_total),
    )
  );
}

function screenMe(session: ServerMe, locale: string, permissions: readonly string[], tab?: string): Me | null {
  if (session.k !== "ready" || session.me.user.locale !== locale) return null;
  if (tab !== undefined && !session.me.tabs.includes(tab)) return null;
  if (!permissions.every((perm) => session.me.permissions.includes(perm))) return null;
  return session.me;
}

async function loadScreenData<T>(path: `/${string}`, valid: (body: unknown) => body is T): Promise<T | null> {
  return fetchServerData(await cookies(), path, valid, { baseUrl: process.env.BOS_API_INTERNAL_URL });
}

export type { DeliveryShipmentsSeed } from "./fulfillment";

export const getServerOrders = cache(
  async (locale: string, sessionPromise: Promise<ServerMe> = getServerMe()): Promise<OrderSummary[] | null> => {
    const [session, body] = await Promise.all([sessionPromise, loadScreenData("/orders?limit=40", isOrdersListBody)]);
    if (!screenMe(session, locale, ["store.view"], "orders")) return null;
    return body ? body.orders : null;
  },
);

export const getServerOrderDetail = cache(
  async (
    locale: string,
    orderId: string,
    sessionPromise: Promise<ServerMe> = getServerMe(),
  ): Promise<OrderDetail | null> => {
    if (!safeId(orderId)) return null;
    const [session, detail] = await Promise.all([
      sessionPromise,
      loadScreenData(`/orders/${encodeURIComponent(orderId)}`, isOrderDetail),
    ]);
    if (!screenMe(session, locale, ["store.view"])) return null;
    return detail && detail.id.toLowerCase() === orderId.toLowerCase() ? detail : null;
  },
);

export const getServerPackingQueue = cache(
  async (locale: string, sessionPromise: Promise<ServerMe> = getServerMe()): Promise<PackingQueueItem[] | null> => {
    const [session, body] = await Promise.all([sessionPromise, loadScreenData("/packing/queue", isPackingQueueBody)]);
    if (!screenMe(session, locale, ["packing.work"], "packing")) return null;
    return body ? body.queue : null;
  },
);

export const getServerDeliveryShipments = cache(
  async (
    locale: string,
    sessionPromise: Promise<ServerMe> = getServerMe(),
  ): Promise<DeliveryShipmentsSeed | null> => {
    const [session, readyBody, shipmentsBody, couriersBody] = await Promise.all([
      sessionPromise,
      loadScreenData("/orders?sales_status=confirmed&fulfillment_status=packed&limit=30", isOrdersListBody),
      loadScreenData("/delivery/shipments", isShipmentsBody),
      loadScreenData("/couriers", isCouriersBody),
    ]);
    if (!screenMe(session, locale, ["dispatch.work", "store.view"], "delivery")) return null;
    if (!readyBody || !shipmentsBody || !couriersBody) return null;
    return {
      readyOrders: readyBody.orders,
      shipments: shipmentsBody.shipments,
      couriers: couriersBody.couriers,
    };
  },
);

export const getServerInbox = cache(
  async (
    locale: string,
    sessionPromise: Promise<ServerMe> = getServerMe(),
  ): Promise<WhatsAppConversationSummary[] | null> => {
    const [session, body] = await Promise.all([
      sessionPromise,
      loadScreenData("/chat/conversations", isConversationsBody),
    ]);
    if (!screenMe(session, locale, ["chat.view"], "sales")) return null;
    return body ? body.conversations : null;
  },
);

export const getServerReportSummary = cache(
  async (locale: string, sessionPromise: Promise<ServerMe> = getServerMe()): Promise<ReportSummary | null> => {
    const [session, report] = await Promise.all([
      sessionPromise,
      loadScreenData("/reports/summary?currency=USD", isReportSummary),
    ]);
    if (!screenMe(session, locale, ["reports.view"])) return null;
    return report;
  },
);

export const getServerSalesDrafts = cache(
  async (locale: string, sessionPromise: Promise<ServerMe> = getServerMe()): Promise<OrderSummary[] | null> => {
    const [session, body] = await Promise.all([
      sessionPromise,
      loadScreenData("/orders?sales_status=draft&limit=20", isOrdersListBody),
    ]);
    if (!screenMe(session, locale, ["store.view"], "sales")) return null;
    return body ? body.orders : null;
  },
);
