import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DeliveryWorkspace } from "@/app/[locale]/(shell)/delivery/DeliveryWorkspace";
import { ReportsView } from "@/app/[locale]/(shell)/more/reports/ReportsView";
import { OrdersList } from "@/app/[locale]/(shell)/orders/OrdersList";
import { OrderDetail } from "@/app/[locale]/(shell)/orders/[orderId]/OrderDetail";
import { PackingWorkspace } from "@/app/[locale]/(shell)/packing/PackingWorkspace";
import { SalesWorkspace } from "@/app/[locale]/(shell)/sales/SalesWorkspace";
import { InboxWorkspace } from "@/app/[locale]/(shell)/sales/inbox/InboxWorkspace";
import type { WhatsAppConversationSummary } from "@/lib/chat";
import type {
  Courier,
  DeliveryShipmentsSeed,
  PackingQueueItem,
  ReportSummary,
  Shipment,
} from "@/lib/fulfillment";
import type { OrderDetail as OrderDetailType, OrderSummary } from "@/lib/orders";
import type { Seed } from "@/lib/seed";

import { ME, reply } from "../helpers/fetch";
import { resetNavigation } from "../helpers/navigation";
import { meWith, renderMe } from "../helpers/shell";

const cookieJar = vi.hoisted(() => ({ values: {} as Record<string, string> }));
vi.mock("next/headers", () => ({
  cookies: async () => ({
    get: (name: string) => (name in cookieJar.values ? { value: cookieJar.values[name] } : undefined),
  }),
}));
vi.mock("@/i18n/navigation", async () => (await import("../helpers/navigation")).navigationMock);

const {
  getServerDeliveryShipments,
  getServerInbox,
  getServerOrderDetail,
  getServerOrders,
  getServerPackingQueue,
  getServerReportSummary,
  getServerSalesDrafts,
} = await import("@/lib/serverOperationalScreens");

const ORDER_SUMMARY: OrderSummary = {
  id: "ord-100",
  order_number: "BOS-1001",
  customer_id: "cust-1",
  customer_name: "Nadia Haddad",
  customer_phone: "+96170123456",
  source_channel: "whatsapp",
  source_store_id: "st-1",
  source_store_name: "Hamra Store",
  sales_status: "confirmed",
  fulfillment_status: "packed",
  delivery_status: "not_assigned",
  payment_status: "not_collected",
  integration_sync_status: "synced",
  currency: "USD",
  subtotal: "45.00",
  delivery_fee: "4.00",
  discount_amount: "0.00",
  total_cod: "49.00",
  line_count: 1,
  store_count: 1,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
  confirmed_at: "2026-12-01T10:05:00Z",
};

const DRAFT_ORDER: OrderSummary = {
  ...ORDER_SUMMARY,
  id: "ord-draft-1",
  order_number: "BOS-DRF-1",
  sales_status: "draft",
  fulfillment_status: null,
  delivery_status: null,
  payment_status: null,
  confirmed_at: null,
};

const ORDER_DETAIL: OrderDetailType = {
  ...ORDER_SUMMARY,
  version: 2,
  delivery_address: "Hamra Main St",
  delivery_area: "Beirut",
  delivery_landmark: "Near AUB",
  delivery_notes: "Call on arrival",
  notes: null,
  cancel_reason: null,
  allocation_id: "alloc-1",
  lines: [
    {
      id: "line-1",
      position: 0,
      owning_store_id: "st-1",
      owning_store_name: "Hamra Store",
      is_custom: false,
      product_id: "prod-1",
      variant_id: "var-1",
      inventory_item_id: "inv-1",
      sku: "DNM-M",
      title_en: "Denim Jacket",
      title_ar: "جاكيت جينز",
      variant_label: "M",
      custom_description: null,
      photo_id: null,
      quantity: 1,
      unit_price: "45.00",
      line_total: "45.00",
      available_stock: 5,
      stock_warning: false,
    },
  ],
  amendments: [],
};

const PACKING_ITEM: PackingQueueItem = {
  order_id: "ord-100",
  order_number: "BOS-PACK-1",
  customer_name: "Nadia Haddad",
  customer_phone: "+96170123456",
  source_store_id: "st-1",
  source_store_name: "Hamra Store",
  fulfillment_status: "pending_pick",
  exception_note: null,
  line_count: 2,
  total_units: 3,
  store_count: 1,
  confirmed_at: "2026-12-01T10:05:00Z",
};

const COURIER: Courier = {
  id: "cour-1",
  name: "Fast Rider",
  phone: "+96170111111",
  default_fee: "4.00",
  currency: "USD",
  is_active: true,
  notes: null,
};

const SHIPMENT: Shipment = {
  id: "sh-1",
  order_id: "ord-100",
  order_number: "BOS-SH-1",
  courier_id: "cour-1",
  courier_name: "Fast Rider",
  customer_name: "Nadia Haddad",
  customer_phone: "+96170123456",
  delivery_address: "Hamra Main St",
  delivery_area: "Beirut",
  tracking_ref: null,
  cod_amount: "49.00",
  courier_fee: "4.00",
  currency: "USD",
  status: "with_courier",
  payment_status: "not_collected",
  notes: null,
  dispatched_at: "2026-12-01T10:00:00Z",
  delivered_at: null,
};

const CONVERSATION: WhatsAppConversationSummary = {
  id: "conv-1",
  store_id: "st-1",
  store_name: "Hamra Store",
  customer_id: "cust-1",
  customer_phone: "+96170123456",
  customer_name: "Nadia Haddad",
  status: "open",
  window_open: true,
  window_expires_at: "2026-12-02T10:00:00Z",
  last_inbound_at: "2026-12-01T10:00:00Z",
  last_message_at: "2026-12-01T10:01:00Z",
  last_message_preview: "Is size M available?",
  unread_count: 1,
  store_connected: true,
};

const REPORT_SUMMARY: ReportSummary = {
  currency: "USD",
  ordered_count: 12,
  ordered_amount: "540.00",
  dispatched_count: 10,
  dispatched_amount: "450.00",
  delivered_count: 8,
  delivered_amount: "360.00",
  courier_collected_amount: "360.00",
  courier_fees_amount: "32.00",
  merchant_remitted_amount: "200.00",
  outstanding_receivable: "128.00",
  cancelled_count: 1,
  returned_count: 0,
  by_store: [
    {
      store_id: "st-1",
      store_name: "Hamra Store",
      order_count: 12,
      merchandise_total: "540.00",
    },
  ],
};

function makeSeed<T>(value: T): Seed<T> {
  return { id: crypto.randomUUID(), value };
}

beforeEach(() => {
  resetNavigation("/orders");
  cookieJar.values = { bos_session: "AbC-123_xyzTOKENvalue" };
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("operational workspaces SSR seeds", () => {
  it("OrdersList renders seeded orders immediately with 0 fetches and still fetches on filter change", async () => {
    const fetchMock = vi.fn(async () => reply(200, { orders: [] }));
    vi.stubGlobal("fetch", fetchMock);

    renderMe(<OrdersList seed={makeSeed([ORDER_SUMMARY])} />, meWith());

    expect(screen.getByText("BOS-1001")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /^draft$/i }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
  });

  it("OrderDetail renders seeded order immediately with 0 fetches", () => {
    const fetchMock = vi.fn(async () => reply(200, ORDER_DETAIL));
    vi.stubGlobal("fetch", fetchMock);

    renderMe(<OrderDetail orderId="ord-100" seed={makeSeed(ORDER_DETAIL)} />, meWith());

    expect(screen.getByText(/BOS-1001/)).toBeTruthy();
    expect(screen.getByText(/Denim Jacket/)).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("PackingWorkspace renders seeded queue immediately with 0 fetches", () => {
    const fetchMock = vi.fn(async () => reply(200, { queue: [] }));
    vi.stubGlobal("fetch", fetchMock);

    renderMe(<PackingWorkspace seed={makeSeed([PACKING_ITEM])} />, meWith());

    expect(screen.getByText("BOS-PACK-1")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("DeliveryWorkspace renders seeded shipments tab immediately with 0 fetches", () => {
    const fetchMock = vi.fn(async () => reply(200, {}));
    vi.stubGlobal("fetch", fetchMock);

    const seed: DeliveryShipmentsSeed = {
      readyOrders: [ORDER_SUMMARY],
      shipments: [SHIPMENT],
      couriers: [COURIER],
    };
    renderMe(<DeliveryWorkspace seed={makeSeed(seed)} />, meWith());

    expect(screen.getByText("BOS-1001")).toBeTruthy();
    expect(screen.getByText(/BOS-SH-1 · Fast Rider/)).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("InboxWorkspace renders seeded conversations immediately with 0 fetches", () => {
    const fetchMock = vi.fn(async () => reply(200, { conversations: [] }));
    vi.stubGlobal("fetch", fetchMock);

    renderMe(<InboxWorkspace seed={makeSeed([CONVERSATION])} />, meWith());

    expect(screen.getByText("Is size M available?")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("ReportsView renders seeded USD report immediately with 0 fetches and fetches on currency change", async () => {
    const fetchMock = vi.fn(async () => reply(200, { ...REPORT_SUMMARY, currency: "LBP" }));
    vi.stubGlobal("fetch", fetchMock);

    renderMe(<ReportsView seed={makeSeed(REPORT_SUMMARY)} />, meWith());

    expect(screen.getByText("Hamra Store")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Currency"), { target: { value: "LBP" } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
  });

  it("SalesWorkspace renders seeded drafts immediately with 0 fetches", () => {
    const fetchMock = vi.fn(async () => reply(200, { orders: [] }));
    vi.stubGlobal("fetch", fetchMock);

    renderMe(<SalesWorkspace seed={makeSeed([DRAFT_ORDER])} />, meWith());

    expect(screen.getByText("BOS-DRF-1")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("serverOperationalScreens loaders", () => {
  const fullMe = {
    ...ME("en"),
    tabs: ["sales", "packing", "delivery", "orders", "more"],
    permissions: ["store.view", "packing.work", "dispatch.work", "chat.view", "reports.view"],
  };

  it("loads /me and /orders?limit=40 concurrently via Promise.all", async () => {
    const urls: string[] = [];
    let releaseMe!: (r: Response) => void;
    let releaseOrders!: (r: Response) => void;

    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        urls.push(url.replace(/^https?:\/\/[^/]+/, ""));
        if (url.endsWith("/api/v1/me")) return new Promise<Response>((resolve) => { releaseMe = resolve; });
        if (url.endsWith("/api/v1/orders?limit=40")) return new Promise<Response>((resolve) => { releaseOrders = resolve; });
        return Promise.resolve(new Response("{}", { status: 404 }));
      }),
    );

    const pending = getServerOrders("en");
    await vi.waitFor(() => expect(urls).toEqual(["/api/v1/me", "/api/v1/orders?limit=40"]));
    releaseMe(new Response(JSON.stringify(fullMe), { status: 200 }));
    releaseOrders(new Response(JSON.stringify({ orders: [ORDER_SUMMARY] }), { status: 200 }));
    expect(await pending).toEqual([ORDER_SUMMARY]);
  });

  it("loads delivery shipments endpoints concurrently with /me", async () => {
    const urls: string[] = [];
    const resolvers: Record<string, (r: Response) => void> = {};

    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        const path = url.replace(/^https?:\/\/[^/]+/, "");
        urls.push(path);
        return new Promise<Response>((resolve) => {
          resolvers[path] = resolve;
        });
      }),
    );

    const pending = getServerDeliveryShipments("en");
    await vi.waitFor(() =>
      expect(urls).toEqual([
        "/api/v1/me",
        "/api/v1/orders?sales_status=confirmed&fulfillment_status=packed&limit=30",
        "/api/v1/delivery/shipments",
        "/api/v1/couriers",
      ]),
    );
    resolvers["/api/v1/me"]!(new Response(JSON.stringify(fullMe), { status: 200 }));
    resolvers["/api/v1/orders?sales_status=confirmed&fulfillment_status=packed&limit=30"]!(
      new Response(JSON.stringify({ orders: [ORDER_SUMMARY] }), { status: 200 }),
    );
    resolvers["/api/v1/delivery/shipments"]!(new Response(JSON.stringify({ shipments: [SHIPMENT] }), { status: 200 }));
    resolvers["/api/v1/couriers"]!(new Response(JSON.stringify({ couriers: [COURIER] }), { status: 200 }));

    expect(await pending).toEqual({
      readyOrders: [ORDER_SUMMARY],
      shipments: [SHIPMENT],
      couriers: [COURIER],
    });
  });

  it("returns data for detail, packing, inbox, reports, and sales drafts when authorized", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url.endsWith("/api/v1/me")) return new Response(JSON.stringify(fullMe), { status: 200 });
        if (url.endsWith("/api/v1/orders/ord-100")) return new Response(JSON.stringify(ORDER_DETAIL), { status: 200 });
        if (url.endsWith("/api/v1/packing/queue")) return new Response(JSON.stringify({ queue: [PACKING_ITEM] }), { status: 200 });
        if (url.endsWith("/api/v1/chat/conversations")) return new Response(JSON.stringify({ conversations: [CONVERSATION] }), { status: 200 });
        if (url.endsWith("/api/v1/reports/summary?currency=USD")) return new Response(JSON.stringify(REPORT_SUMMARY), { status: 200 });
        if (url.endsWith("/api/v1/orders?sales_status=draft&limit=20")) return new Response(JSON.stringify({ orders: [DRAFT_ORDER] }), { status: 200 });
        return new Response("{}", { status: 404 });
      }),
    );

    expect(await getServerOrderDetail("en", "ord-100")).toEqual(ORDER_DETAIL);
    expect(await getServerPackingQueue("en")).toEqual([PACKING_ITEM]);
    expect(await getServerInbox("en")).toEqual([CONVERSATION]);
    expect(await getServerReportSummary("en")).toEqual(REPORT_SUMMARY);
    expect(await getServerSalesDrafts("en")).toEqual([DRAFT_ORDER]);
  });

  it.each([
    [undefined, true],
    [null, true],
    ["image", true],
    [5, false],
  ])("seeds the inbox when last_message_type is %s: %s", async (lastType, accepted) => {
    const conversation = { ...CONVERSATION, last_message_type: lastType };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url.endsWith("/api/v1/me")
          ? new Response(JSON.stringify(fullMe), { status: 200 })
          : new Response(JSON.stringify({ conversations: [conversation] }), { status: 200 }),
      ),
    );
    expect((await getServerInbox("en")) !== null).toBe(accepted);
  });

  it("returns null when /me lacks permission, mismatches locale, or has no session", async () => {
    const limitedMe = { ...ME("en"), tabs: ["orders"], permissions: ["store.view"] };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url.endsWith("/api/v1/me")) return new Response(JSON.stringify(limitedMe), { status: 200 });
        if (url.endsWith("/api/v1/reports/summary?currency=USD")) return new Response(JSON.stringify(REPORT_SUMMARY), { status: 200 });
        if (url.endsWith("/api/v1/orders?limit=40")) return new Response(JSON.stringify({ orders: [ORDER_SUMMARY] }), { status: 200 });
        return new Response("{}", { status: 404 });
      }),
    );

    // Missing permission
    expect(await getServerReportSummary("en")).toBeNull();
    // Locale mismatch
    expect(await getServerOrders("ar")).toBeNull();

    // No session cookie
    cookieJar.values = {};
    expect(await getServerOrders("en")).toBeNull();
  });
});
