import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DeliveryWorkspace } from "@/app/[locale]/(shell)/delivery/DeliveryWorkspace";

import { reply } from "../helpers/fetch";
import { resetNavigation } from "../helpers/navigation";
import { meWith, renderMe } from "../helpers/shell";

vi.mock("@/i18n/navigation", async () => (await import("../helpers/navigation")).navigationMock);

beforeEach(() => resetNavigation("/delivery"));
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const COURIER = {
  id: "cour-1",
  name: "Fast Rider",
  phone: "+96170111111",
  default_fee: "4.00",
  currency: "USD",
  is_active: true,
  notes: null,
};

const SHIPMENT = {
  id: "sh-1",
  order_id: "ord-1",
  order_number: "BOS-1001",
  courier_id: "cour-1",
  courier_name: "Fast Rider",
  customer_name: "Nadia",
  customer_phone: "+96170123456",
  delivery_address: "Hamra",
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

const RETURN_ITEM = {
  id: "ret-1",
  order_id: "ord-1",
  order_number: "BOS-1001",
  shipment_id: "sh-1",
  customer_name: "Nadia",
  courier_name: "Fast Rider",
  status: "quarantine",
  inspection_notes: null,
  inspected_at: null,
  created_at: "2026-12-01T12:00:00Z",
};

describe("DeliveryWorkspace lazy tab loading & scoped mutation refreshes", () => {
  it("loads only shipments tab endpoints on mount and lazy-loads settlements/returns on tab switch", async () => {
    const calls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push(`${method} ${url}`);

      if (url.startsWith("/api/v1/orders")) return reply(200, { orders: [] });
      if (url === "/api/v1/delivery/shipments" && method === "GET") return reply(200, { shipments: [SHIPMENT] });
      if (url === "/api/v1/couriers" && method === "GET") return reply(200, { couriers: [COURIER] });
      if (url.startsWith("/api/v1/settlements/summary")) return reply(200, { couriers: [] });
      if (url.startsWith("/api/v1/settlements/entries")) return reply(200, { entries: [] });
      if (url.startsWith("/api/v1/returns") && method === "GET") return reply(200, { returns: [RETURN_ITEM] });
      return reply(200, {});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderMe(<DeliveryWorkspace />, meWith({ permissions: ["stock.adjust"] }));

    await screen.findByText(/BOS-1001 · Fast Rider/);

    // Initial shipments tab: only 3 requests (readyOrders, shipments, couriers).
    expect(calls).toHaveLength(3);
    expect(calls.some((c) => c.includes("/settlements/"))).toBe(false);
    expect(calls.some((c) => c.includes("/returns"))).toBe(false);

    // Switch to Settlements tab: fetches summary + entries (couriers already loaded).
    fireEvent.click(screen.getByRole("tab", { name: /cod ledger/i }));
    await waitFor(() => {
      expect(calls.filter((c) => c.includes("/settlements/summary"))).toHaveLength(1);
      expect(calls.filter((c) => c.includes("/settlements/entries"))).toHaveLength(1);
    });
    expect(calls.filter((c) => c.includes("/couriers"))).toHaveLength(1);
    expect(calls.some((c) => c.includes("/returns"))).toBe(false);

    // Switch to Returns tab: fetches returns only.
    fireEvent.click(screen.getByRole("tab", { name: /returns/i }));
    await screen.findByText("BOS-1001");
    expect(calls.filter((c) => c.includes("/returns"))).toHaveLength(1);

    // Switching back to already-loaded tabs makes zero additional requests.
    const countBefore = calls.length;
    fireEvent.click(screen.getByRole("tab", { name: /shipments/i }));
    await screen.findByText(/BOS-1001 · Fast Rider/);
    expect(calls).toHaveLength(countBefore);
  });

  it("scopes post-mutation refreshes and marks returns/settlements stale on returned status", async () => {
    const calls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push(`${method} ${url}`);

      if (url.startsWith("/api/v1/orders")) return reply(200, { orders: [] });
      if (url === "/api/v1/delivery/shipments" && method === "GET") return reply(200, { shipments: [SHIPMENT] });
      if (url === "/api/v1/delivery/shipments/sh-1/status" && method === "POST") {
        return reply(200, { ...SHIPMENT, status: "returned" });
      }
      if (url === "/api/v1/couriers" && method === "GET") return reply(200, { couriers: [COURIER] });
      if (url === "/api/v1/couriers" && method === "POST") return reply(200, { ...COURIER, id: "cour-2", name: "New Rider" });
      if (url.startsWith("/api/v1/returns") && method === "GET") return reply(200, { returns: [RETURN_ITEM] });
      return reply(200, {});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderMe(<DeliveryWorkspace />, meWith({ permissions: ["stock.adjust"] }));
    await screen.findByText(/BOS-1001 · Fast Rider/);

    // Load returns tab once so it is cached.
    fireEvent.click(screen.getByRole("tab", { name: /returns/i }));
    await screen.findByText("BOS-1001");
    expect(calls.filter((c) => c === "GET /api/v1/returns")).toHaveLength(1);

    // Switch to Shipments and update status to "returned" -> refreshes shipments only (not couriers/orders/returns eagerly).
    fireEvent.click(screen.getByRole("tab", { name: /shipments/i }));
    const statusSelect = await screen.findByLabelText(/update outcome/i);
    const beforeStatus = calls.length;
    fireEvent.change(statusSelect, { target: { value: "returned" } });

    await waitFor(() => {
      expect(calls.slice(beforeStatus)).toEqual([
        "POST /api/v1/delivery/shipments/sh-1/status",
        "GET /api/v1/delivery/shipments",
      ]);
    });

    // Switching back to Returns now re-fetches returns because status="returned" marked it stale.
    fireEvent.click(screen.getByRole("tab", { name: /returns/i }));
    await waitFor(() => {
      expect(calls.filter((c) => c === "GET /api/v1/returns")).toHaveLength(2);
    });

    // Creating a courier on Couriers tab refreshes ONLY couriers.
    fireEvent.click(screen.getByRole("tab", { name: /couriers/i }));
    const nameInput = await screen.findByLabelText(/courier name/i);
    fireEvent.change(nameInput, { target: { value: "New Rider" } });
    const beforeCourier = calls.length;
    fireEvent.click(screen.getByRole("button", { name: /save courier/i }));

    await waitFor(() => {
      expect(calls.slice(beforeCourier)).toEqual([
        "POST /api/v1/couriers",
        "GET /api/v1/couriers",
      ]);
    });
  });

  it("aborts in-flight requests on unmount", () => {
    const signals: Array<AbortSignal | undefined> = [];
    const fetchMock = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      signals.push(init?.signal ?? undefined);
      return new Promise<Response>(() => {});
    });
    vi.stubGlobal("fetch", fetchMock);

    const { unmount } = renderMe(<DeliveryWorkspace />, meWith());
    expect(signals.length).toBeGreaterThanOrEqual(3);
    expect(signals.every((s) => s && !s.aborted)).toBe(true);

    unmount();
    expect(signals.every((s) => s?.aborted)).toBe(true);
  });
});
