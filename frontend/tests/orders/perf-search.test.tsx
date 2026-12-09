import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { OrdersList } from "@/app/[locale]/(shell)/orders/OrdersList";
import { InboxWorkspace } from "@/app/[locale]/(shell)/sales/inbox/InboxWorkspace";
import { SalesWorkspace } from "@/app/[locale]/(shell)/sales/SalesWorkspace";

import { reply } from "../helpers/fetch";
import { resetNavigation } from "../helpers/navigation";
import { meWith, renderMe } from "../helpers/shell";

vi.mock("@/i18n/navigation", async () => (await import("../helpers/navigation")).navigationMock);

beforeEach(() => resetNavigation("/orders"));
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("OrdersList search debounce & abort", () => {
  it("debounces typing by 250ms, aborts superseded requests, and applies status filter immediately", async () => {
    vi.useFakeTimers();

    const signals: Array<AbortSignal | undefined> = [];
    const urls: string[] = [];
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      urls.push(url);
      signals.push(init?.signal ?? undefined);
      return Promise.resolve(reply(200, { orders: [] }));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderMe(<OrdersList />, meWith());

    // Initial mount fetches immediately without waiting 250ms.
    expect(urls).toHaveLength(1);
    expect(urls[0]).toContain("/api/v1/orders");

    // Rapid typing should not fire immediately.
    const searchInput = screen.getByLabelText(/search order #/i);
    fireEvent.change(searchInput, { target: { value: "B" } });
    await act(async () => {
      vi.advanceTimersByTime(100);
    });
    fireEvent.change(searchInput, { target: { value: "BOS" } });
    await act(async () => {
      vi.advanceTimersByTime(150);
    });
    expect(urls).toHaveLength(1);

    // After 250ms from last keystroke, fires once with q=BOS.
    await act(async () => {
      vi.advanceTimersByTime(100);
    });
    expect(urls).toHaveLength(2);
    expect(urls[1]).toContain("q=BOS");
    expect(signals[0]?.aborted).toBe(true);

    // Status filter change fires immediately (no 250ms debounce) and aborts prior request.
    const confirmedBtn = screen.getByRole("button", { name: /^confirmed$/i });
    fireEvent.click(confirmedBtn);
    expect(urls).toHaveLength(3);
    expect(urls[2]).toContain("sales_status=confirmed");
    expect(signals[1]?.aborted).toBe(true);
  });
});

describe("SalesWorkspace search debounce & abort", () => {
  it("debounces customer and product searches and cancels stale/cleared requests", async () => {
    vi.useFakeTimers();

    const pendingCustomer = Promise.withResolvers<Response>();
    const urls: string[] = [];
    const signals: Array<AbortSignal | undefined> = [];

    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      urls.push(url);
      signals.push(init?.signal ?? undefined);
      if (url.includes("/api/v1/customers?q=Nad")) {
        return pendingCustomer.promise;
      }
      if (url.includes("/api/v1/customers")) {
        return Promise.resolve(
          reply(200, {
            customers: [{ id: "c-2", name: "Nadia Final", phone: "+96170111222", address_line: null, area: null, landmark: null, notes: null, created_at: "", updated_at: "" }],
          }),
        );
      }
      if (url.includes("/api/v1/catalog/products")) {
        return Promise.resolve(
          reply(200, {
            items: [{ id: "p-1", code: "DNM-1", name_en: "Denim Jacket", name_ar: null, status: "active", main_photo_id: null, store_ids: ["st-a"], variant_count: 1, available_total: 5, stock_state: "ok", prices: [] }],
            next_cursor: null,
            counts: null,
          }),
        );
      }
      return Promise.resolve(reply(200, { orders: [] }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const { unmount } = renderMe(<SalesWorkspace />, meWith());

    const customerInput = screen.getByLabelText(/search customer/i);
    fireEvent.change(customerInput, { target: { value: "N" } });
    await act(async () => {
      vi.advanceTimersByTime(100);
    });
    fireEvent.change(customerInput, { target: { value: "Nad" } });
    await act(async () => {
      vi.advanceTimersByTime(250);
    });

    const customerCallIdx = urls.findIndex((u) => u.includes("/api/v1/customers?q=Nad"));
    expect(customerCallIdx).toBeGreaterThan(-1);
    expect(signals[customerCallIdx]?.aborted).toBe(false);

    // Clearing input aborts the in-flight customer request and prevents stale results from rendering.
    fireEvent.change(customerInput, { target: { value: "" } });
    expect(signals[customerCallIdx]?.aborted).toBe(true);

    await act(async () => {
      pendingCustomer.resolve(
        reply(200, {
          customers: [{ id: "c-1", name: "Stale Customer", phone: "+96170000000", address_line: null, area: null, landmark: null, notes: null, created_at: "", updated_at: "" }],
        }),
      );
      await Promise.resolve();
    });
    expect(screen.queryByText("Stale Customer")).not.toBeInTheDocument();

    // Product search is also debounced by 250ms.
    const productInput = screen.getByLabelText(/search catalog/i);
    fireEvent.change(productInput, { target: { value: "Den" } });
    await act(async () => {
      vi.advanceTimersByTime(200);
    });
    expect(urls.some((u) => u.includes("/api/v1/catalog/products"))).toBe(false);

    await act(async () => {
      vi.advanceTimersByTime(60);
    });
    expect(urls.some((u) => u.includes("/api/v1/catalog/products?q=Den"))).toBe(true);

    unmount();
  });
});

describe("InboxWorkspace lazy connections & parallel message refresh", () => {
  it("defers connections fetch until connections tab is opened and runs post-send refreshes in parallel", async () => {
    const urls: string[] = [];
    let getConvInFlight = false;
    let sawParallelRefresh = false;

    const convSummary = {
      id: "conv-1",
      store_id: "st-a",
      store_name: "Store A",
      customer_id: null,
      customer_phone: "+96170123456",
      customer_name: "Nadia",
      status: "open",
      window_open: true,
      window_expires_at: null,
      last_inbound_at: null,
      last_message_at: "2026-12-01T10:00:00Z",
      last_message_preview: "Hi",
      unread_count: 0,
      store_connected: true,
    };

    const convDetail = {
      ...convSummary,
      messages: [
        {
          id: "m-1",
          direction: "inbound",
          message_type: "text",
          body: "Hi",
          template_name: null,
          external_message_id: null,
          delivery_status: "received",
          error_message: null,
          order_id: null,
          created_at: "2026-12-01T10:00:00Z",
        },
      ],
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      urls.push(`${method} ${url}`);

      if (url === "/api/v1/chat/conversations" && method === "GET") {
        if (getConvInFlight) sawParallelRefresh = true;
        return reply(200, { conversations: [convSummary] });
      }
      if (url === "/api/v1/chat/conversations/conv-1" && method === "GET") {
        getConvInFlight = true;
        await Promise.resolve();
        getConvInFlight = false;
        return reply(200, convDetail);
      }
      if (url === "/api/v1/chat/conversations/conv-1/messages" && method === "POST") {
        return reply(200, convDetail.messages[0]);
      }
      if (url === "/api/v1/chat/connections" && method === "GET") {
        return reply(200, { connections: [] });
      }
      return reply(200, {});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderMe(<InboxWorkspace />, meWith());

    await screen.findByText("Nadia");
    // Initial load fetches conversations only — NOT connections.
    expect(urls).toEqual(["GET /api/v1/chat/conversations"]);

    // Open thread and send a message — refreshes detail & list in parallel without fetching connections.
    fireEvent.click(screen.getByText("Nadia"));
    await screen.findByText("Hi");

    const msgInput = screen.getByLabelText(/type a reply/i);
    fireEvent.change(msgInput, { target: { value: "Hello back" } });
    fireEvent.click(screen.getByRole("button", { name: /^send$/i }));

    await waitFor(() => {
      expect(urls.filter((u) => u === "POST /api/v1/chat/conversations/conv-1/messages")).toHaveLength(1);
    });
    await waitFor(() => {
      expect(urls.filter((u) => u === "GET /api/v1/chat/conversations")).toHaveLength(2);
    });
    expect(sawParallelRefresh).toBe(true);
    expect(urls.some((u) => u.includes("/api/v1/chat/connections"))).toBe(false);

    // Go back to inbox and switch to Connections tab — now connections fetch runs once.
    fireEvent.click(screen.getByRole("button", { name: /^inbox$/i }));
    const connTab = await screen.findByRole("tab", { name: /cloud api setup/i });
    fireEvent.click(connTab);

    await waitFor(() => {
      expect(urls.filter((u) => u === "GET /api/v1/chat/connections")).toHaveLength(1);
    });
  });
});
