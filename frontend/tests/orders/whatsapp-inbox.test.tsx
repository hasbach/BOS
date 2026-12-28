import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { InboxWorkspace } from "@/app/[locale]/(shell)/sales/inbox/InboxWorkspace";
import type {
  WhatsAppConnection,
  WhatsAppConversationDetail,
  WhatsAppConversationSummary,
  WhatsAppMedia,
  WhatsAppMessage,
} from "@/lib/chat";

import { apiError, mockApi, networkFailure, reply } from "../helpers/fetch";
import type { Call } from "../helpers/fetch";
import { meWith, renderMe } from "../helpers/shell";

vi.mock("@/i18n/navigation", async () => (await import("../helpers/navigation")).navigationMock);

const SUMMARY: WhatsAppConversationSummary = {
  id: "conv-1",
  store_id: "st-a",
  store_name: "Store A",
  customer_id: null,
  customer_phone: "+96170123456",
  customer_name: "Nadia Haddad",
  status: "open",
  window_open: true,
  window_expires_at: null,
  last_inbound_at: null,
  last_message_at: "2026-12-01T10:01:00Z",
  last_message_preview: "Is size M available?",
  unread_count: 0,
  store_connected: true,
};

const OTHER: WhatsAppConversationSummary = {
  ...SUMMARY,
  id: "conv-2",
  customer_name: "Karim Saad",
  customer_phone: "+96170999999",
  last_message_preview: "Hello",
};

function message(id: string, body: string, over: Partial<WhatsAppMessage> = {}): WhatsAppMessage {
  return {
    id,
    direction: "inbound",
    message_type: "text",
    body,
    template_name: null,
    external_message_id: null,
    delivery_status: "received",
    error_message: null,
    order_id: null,
    created_at: "2026-12-01T10:00:00Z",
    ...over,
  };
}

function detail(over: Partial<WhatsAppConversationDetail> = {}): WhatsAppConversationDetail {
  return { ...SUMMARY, has_older_messages: false, messages: [message("m1", "First question")], ...over };
}

const CONNECTION = (over: Partial<WhatsAppConnection> = {}): WhatsAppConnection => ({
  id: "wc-1",
  store_id: "st-a",
  store_name: "Store A",
  display_phone: "+9611000000",
  phone_number_id: "111",
  waba_id: "222",
  coexistence_status: "connected",
  is_active: true,
  has_token: true,
  has_verify_token: true,
  updated_at: null,
  ...over,
});

interface World {
  conversations: WhatsAppConversationSummary[];
  threads: Record<string, WhatsAppConversationDetail>;
  connections: WhatsAppConnection[];
  sent: WhatsAppMessage;
}

function world(over: Partial<World> = {}): World {
  return {
    conversations: [SUMMARY, OTHER],
    threads: {
      "conv-1": detail(),
      "conv-2": detail({ ...OTHER, messages: [message("o1", "Other thread")] }),
    },
    connections: [CONNECTION()],
    sent: message("s1", "x", { direction: "outbound", delivery_status: "sent" }),
    ...over,
  };
}

function serve(state: World, override?: (call: Call) => Response | Promise<Response> | undefined) {
  return mockApi((call) => {
    const special = override?.(call);
    if (special) return special;
    const path = call.url.replace("/api/v1", "");
    if (path === "/chat/connections") {
      return call.method === "GET" ? reply(200, { connections: state.connections }) : reply(200, CONNECTION());
    }
    if (path === "/chat/conversations") return reply(200, { conversations: state.conversations });
    if (path.endsWith("/messages")) return reply(201, state.sent);
    const id = path.split("/")[3] ?? "";
    const thread = state.threads[id];
    return thread ? reply(200, thread) : reply(404, {});
  });
}

const flush = (ms = 0) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

let visibility: DocumentVisibilityState = "visible";

async function setVisibility(next: DocumentVisibilityState) {
  visibility = next;
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(0);
  });
}

const listCalls = (calls: Call[]) => calls.filter((c) => c.method === "GET" && c.url === "/api/v1/chat/conversations");
const threadCalls = (calls: Call[], id = "conv-1") =>
  calls.filter((c) => c.method === "GET" && c.url === `/api/v1/chat/conversations/${id}`);

const seed = (value: WhatsAppConversationSummary[]) => ({ id: crypto.randomUUID(), value });

function show(conversations = [SUMMARY, OTHER], locale: "en" | "ar" = "en") {
  return renderMe(<InboxWorkspace seed={seed(conversations)} />, meWith(), locale);
}

async function click(el: HTMLElement) {
  fireEvent.click(el);
  await flush();
}

const open = (name = /Nadia Haddad/) => click(screen.getByRole("button", { name }));
const back = () => click(screen.getByRole("button", { name: "Inbox" }));
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const valueOf = (label: string | RegExp) => (screen.getByLabelText(label) as HTMLInputElement).value;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  delete (document as { visibilityState?: unknown }).visibilityState;
  delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
});

describe("thread", () => {
  it("says when only the latest 200 messages are shown", async () => {
    serve(world({ threads: { "conv-1": detail({ has_older_messages: true }) } }));
    show();
    await open();
    expect(screen.getByText("Only the latest 200 messages are shown.")).toBeTruthy();
  });

  it("brings the newest message into view, unless the reader scrolled up", async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    const state = world();
    serve(state);
    show();
    await open();
    expect(scroll).toHaveBeenCalledTimes(1);

    await flush(5000);
    expect(scroll).toHaveBeenCalledTimes(1);

    state.threads["conv-1"] = detail({ messages: [message("m1", "First question"), message("m2", "Second")] });
    await flush(5000);
    expect(scroll).toHaveBeenCalledTimes(2);

    // Scrolled up: what was the newest message is now far below the viewport.
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ bottom: 5000 } as DOMRect);
    state.threads["conv-1"] = detail({
      messages: [message("m1", "First question"), message("m2", "Second"), message("m3", "Third")],
    });
    await flush(5000);
    expect(screen.getByText("Third")).toBeTruthy();
    expect(scroll).toHaveBeenCalledTimes(2);
  });

  it("shows localized delivery statuses and why a message was not delivered", async () => {
    serve(
      world({
        threads: {
          "conv-1": detail({
            messages: [
              message("a", "Arrived", { direction: "outbound", delivery_status: "delivered" }),
              message("b", "Lost", { direction: "outbound", delivery_status: "failed", error_message: "Number blocked" }),
            ],
          }),
        },
      }),
    );
    show();
    await open();
    expect(screen.getByText("Delivered")).toBeTruthy();
    expect(screen.getByText("Not delivered")).toBeTruthy();
    expect(screen.getByText("Number blocked")).toBeTruthy();
    expect(screen.queryByText("failed")).toBeNull();
  });

  it("badges unread conversations with words", () => {
    serve(world());
    show([{ ...SUMMARY, unread_count: 3 }, OTHER]);
    expect(screen.getByText("3 unread messages")).toBeTruthy();
    expect(screen.queryByText(/^0 unread/)).toBeNull();
  });
});

describe("replying", () => {
  const closed = () => world({ threads: { "conv-1": detail({ window_open: false }), "conv-2": detail({ ...OTHER, window_open: false }) } });
  const sendButton = () => screen.getByRole("button", { name: "Send approved template" }) as HTMLButtonElement;
  const posts = (calls: Call[]) => calls.filter((c) => c.method === "POST");

  it("sends a template with name, language and values, and no body", async () => {
    const calls = serve(closed());
    show();
    await open();
    expect(screen.queryByLabelText("Type a reply…")).toBeNull();
    expect(valueOf("Approved template name")).toBe("");
    expect(sendButton().disabled).toBe(true);
    expect(screen.getByText(/\{\{1\}\}, \{\{2\}\}/)).toBeTruthy();

    type("Approved template name", " order_ready ");
    expect(sendButton().disabled).toBe(false);
    type("Template language", "ar");
    type(/Template values/, " Nadia \n\n  BOS-7  \n");
    await click(sendButton());

    expect(posts(calls)[0]!.body).toEqual({
      message_type: "template",
      template_name: "order_ready",
      template_language: "ar",
      template_params: ["Nadia", "BOS-7"],
    });
    expect(valueOf(/Template values/)).toBe("");
  });

  it("blocks more than 10 values or a value over 1024 characters", async () => {
    serve(closed());
    show();
    await open();
    type("Approved template name", "order_ready");

    type(/Template values/, Array.from({ length: 11 }, (_, i) => `v${i}`).join("\n"));
    expect(screen.getByText("Use at most 10 values.")).toBeTruthy();
    expect(sendButton().disabled).toBe(true);

    type(/Template values/, "a".repeat(1025));
    expect(screen.getByText("Each value can be at most 1024 characters.")).toBeTruthy();
    expect(sendButton().disabled).toBe(true);

    type(/Template values/, "a".repeat(1024));
    expect(sendButton().disabled).toBe(false);
  });

  it("keeps the typed text when the send comes back failed", async () => {
    const state = world();
    state.sent = message("s1", "Yes", { direction: "outbound", delivery_status: "failed" });
    state.threads["conv-1"] = detail({ messages: [message("m1", "First question"), state.sent] });
    serve(state);
    show();
    await open();
    type("Type a reply…", "Yes");
    await click(screen.getByRole("button", { name: "Send" }));
    expect(valueOf("Type a reply…")).toBe("Yes");
  });

  it("keeps drafts for the same conversation and clears them for a different one", async () => {
    serve(world());
    show();
    await open();
    type("Type a reply…", "half written");
    await back();
    await open();
    expect(valueOf("Type a reply…")).toBe("half written");
    await back();
    await open(/Karim Saad/);
    expect(valueOf("Type a reply…")).toBe("");
  });

  it("does not reopen a thread the person left while the send was in flight", async () => {
    let release!: (r: Response) => void;
    serve(world(), (call) =>
      call.method === "POST" ? new Promise<Response>((resolve) => (release = resolve)) : undefined,
    );
    show();
    await open();
    type("Type a reply…", "Yes");
    await click(screen.getByRole("button", { name: "Send" }));
    await back();
    release(reply(201, message("s1", "Yes")));
    await flush();
    expect(screen.getByRole("button", { name: /Karim Saad/ })).toBeTruthy();
  });
});

describe("sending again", () => {
  const BANNER = "Can't reach the server. Check your connection and try again.";
  const sends = (calls: Call[]) => calls.filter((c) => c.method === "POST");
  const keys = (calls: Call[]) => sends(calls).map((c) => c.headers["Idempotency-Key"]);
  const send = () => click(screen.getByRole("button", { name: "Send" }));
  const draft = () => valueOf("Type a reply…");

  /** Each POST takes the next outcome; once they run out the server answers normally. */
  function sending(outcomes: (() => Response | Promise<Response>)[], state = world()) {
    return serve(state, (call) => (call.method === "POST" ? outcomes.shift()?.() : undefined));
  }

  async function compose(text = "Yes") {
    show();
    await open();
    type("Type a reply…", text);
  }

  it.each([
    ["a network error", networkFailure],
    ["a server error", () => apiError(500, "internal_error")],
    ["a gateway page", () => new Response("<html>", { status: 502 })],
    ["an unreadable answer", () => new Response("<html>", { status: 201 })],
  ])("reuses the key after %s, keeps the draft and refreshes quietly", async (_, outcome) => {
    const calls = sending([outcome]);
    await compose();
    await send();
    expect(draft()).toBe("Yes");
    expect(threadCalls(calls)).toHaveLength(2);
    expect(listCalls(calls)).toHaveLength(1);
    await send();
    expect(keys(calls)).toHaveLength(2);
    expect(keys(calls)[1]).toBe(keys(calls)[0]);
  });

  it("keeps the send's banner when the quiet refresh fails too", async () => {
    let down = false;
    serve(world(), (call) => {
      if (call.method === "POST") {
        down = true;
        return networkFailure();
      }
      return down ? apiError(500, "internal_error") : undefined;
    });
    await compose();
    await send();
    expect(screen.getByText(BANNER)).toBeTruthy();
  });

  it("shows a message that did go through although the answer was lost", async () => {
    const state = world();
    serve(state, (call) => {
      if (call.method !== "POST") return undefined;
      state.threads["conv-1"] = detail({ messages: [message("s1", "It arrived", { direction: "outbound" })] });
      return networkFailure();
    });
    await compose();
    await send();
    expect(screen.getByText("It arrived")).toBeTruthy();
  });

  it("makes a new key when the text changes", async () => {
    const calls = sending([networkFailure]);
    await compose();
    await send();
    type("Type a reply…", "Yes please");
    await send();
    expect(keys(calls)[1]).not.toBe(keys(calls)[0]);
  });

  it("makes a new key for another conversation and remembers the first one", async () => {
    const calls = sending([networkFailure]);
    await compose();
    await send();
    await back();
    await open(/Karim Saad/);
    type("Type a reply…", "Yes");
    await send();
    await back();
    await open();
    type("Type a reply…", "Yes");
    await send();
    expect(keys(calls)[1]).not.toBe(keys(calls)[0]);
    expect(keys(calls)[2]).toBe(keys(calls)[0]);
  });

  it.each([
    ["a refusal", () => apiError(409, "window_expired")],
    ["a success", () => reply(201, message("s1", "Yes"))],
  ])("makes a new key after %s", async (_, outcome) => {
    const calls = sending([outcome]);
    await compose();
    await send();
    type("Type a reply…", "Yes");
    await send();
    expect(keys(calls)).toHaveLength(2);
    expect(keys(calls)[1]).not.toBe(keys(calls)[0]);
  });

  it("clears the draft on a replayed answer", async () => {
    sending([() => reply(201, { id: "s1", replayed: true })]);
    await compose();
    await send();
    expect(draft()).toBe("");
  });

  it("keeps the draft when a replayed message had failed", async () => {
    const state = world();
    state.threads["conv-1"] = detail({
      messages: [message("s1", "Yes", { direction: "outbound", delivery_status: "failed" })],
    });
    sending([() => reply(201, { id: "s1", replayed: true })], state);
    await compose();
    await send();
    expect(draft()).toBe("Yes");
  });

  it("clears the draft when WhatsApp did not confirm", async () => {
    const state = world();
    state.sent = message("s1", "Yes", { direction: "outbound", delivery_status: "queued" });
    state.threads["conv-1"] = detail({ messages: [{ ...state.sent, error_message: "no_confirmation" }] });
    serve(state);
    await compose();
    await send();
    expect(draft()).toBe("");
  });

  it("clears the draft when the message is saved but the refresh fails", async () => {
    let saved = false;
    serve(world(), (call) => {
      if (call.method === "POST") {
        saved = true;
        return undefined;
      }
      return saved ? apiError(500, "internal_error") : undefined;
    });
    await compose();
    await send();
    expect(draft()).toBe("");
    expect(screen.getByText("Something went wrong on our side. Please try again.")).toBeTruthy();
  });

  it.each([
    ["succeeds", false],
    ["cannot be refreshed", true],
  ])("keeps text edited while a send that %s was in flight", async (_, refreshFails) => {
    let release!: (r: Response) => void;
    let saved = false;
    serve(world(), (call) => {
      if (call.method === "POST") return new Promise<Response>((resolve) => (release = resolve));
      return saved && refreshFails ? apiError(500, "internal_error") : undefined;
    });
    await compose();
    await send();
    type("Type a reply…", "And one more thing");
    saved = true;
    release(reply(201, message("s1", "Yes")));
    await flush();
    expect(draft()).toBe("And one more thing");
  });
});

describe("unconfirmed messages", () => {
  const unconfirmed = () =>
    world({
      threads: {
        "conv-1": detail({
          messages: [
            message("a", "Maybe", {
              direction: "outbound",
              delivery_status: "queued",
              error_message: "no_confirmation",
            }),
          ],
        }),
      },
    });

  it("warns that WhatsApp did not confirm, without the raw code", async () => {
    serve(unconfirmed());
    show();
    await open();
    expect(screen.getByText("Not confirmed")).toBeTruthy();
    expect(
      screen.getByText(
        "WhatsApp did not confirm this message. Check with the customer or in WhatsApp before sending it again.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("Not delivered")).toBeNull();
    expect(document.body.textContent).not.toContain("no_confirmation");
  });

  it("says it in Arabic", async () => {
    serve(unconfirmed());
    show([SUMMARY], "ar");
    await open();
    expect(screen.getByText("غير مؤكدة")).toBeTruthy();
    expect(document.body.textContent).not.toContain("no_confirmation");
  });

  it("gives an empty chat its own text", async () => {
    serve(world({ threads: { "conv-1": detail({ messages: [] }) } }));
    show();
    await open();
    expect(screen.getByText("No messages in this chat yet.")).toBeTruthy();
    expect(screen.queryByText("No WhatsApp conversations yet.")).toBeNull();
  });
});

describe("live updates", () => {
  it("polls the list every 15 s, only while visible, and refreshes on return", async () => {
    const calls = serve(world());
    const view = show();
    expect(calls).toHaveLength(0);
    await flush(15000);
    expect(listCalls(calls)).toHaveLength(1);
    await setVisibility("hidden");
    await flush(60000);
    expect(listCalls(calls)).toHaveLength(1);
    await setVisibility("visible");
    expect(listCalls(calls)).toHaveLength(2);
    view.unmount();
    await flush(60000);
    expect(listCalls(calls)).toHaveLength(2);
  });

  it("never overlaps requests", async () => {
    const calls = serve(world(), () => new Promise<Response>(() => undefined));
    show();
    await flush(60000);
    await setVisibility("visible");
    expect(calls).toHaveLength(1);
  });

  it("polls the open thread every 5 s and refreshes the list after going back", async () => {
    const state = world();
    const calls = serve(state);
    show([{ ...SUMMARY, unread_count: 2 }, OTHER]);
    await open();
    state.threads["conv-1"] = detail({ messages: [message("m1", "First question"), message("m2", "Fresh reply")] });
    await flush(5000);
    expect(screen.getByText("Fresh reply")).toBeTruthy();
    expect(threadCalls(calls)).toHaveLength(2);
    await flush(30000);
    expect(listCalls(calls)).toHaveLength(0);

    await back();
    expect(listCalls(calls)).toHaveLength(1);
    expect(screen.queryByText("2 unread messages")).toBeNull();
    const after = threadCalls(calls).length;
    await flush(10000);
    expect(threadCalls(calls)).toHaveLength(after);
  });

  it("ignores a poll answer for a thread that is no longer open", async () => {
    let release: ((r: Response) => void) | undefined;
    let hold = false;
    serve(world(), (call) =>
      hold && call.url.endsWith("/conv-1") ? new Promise<Response>((resolve) => (release = resolve)) : undefined,
    );
    show();
    await open();
    hold = true;
    await flush(5000);
    await back();
    await open(/Karim Saad/);
    release!(reply(200, detail({ messages: [message("z", "Stale answer")] })));
    await flush();
    expect(screen.queryByText("Stale answer")).toBeNull();
    expect(screen.getByText("Other thread")).toBeTruthy();
  });

  it("ignores an older poll that lands after a send", async () => {
    let release: ((r: Response) => void) | undefined;
    let hold = false;
    const state = world();
    serve(state, (call) => {
      if (!hold || call.method !== "GET" || !call.url.endsWith("/conv-1")) return undefined;
      hold = false;
      return new Promise<Response>((resolve) => (release = resolve));
    });
    show();
    await open();
    hold = true;
    await flush(5000);
    state.threads["conv-1"] = detail({ messages: [message("m1", "First question"), message("s1", "My answer")] });
    type("Type a reply…", "My answer");
    await click(screen.getByRole("button", { name: "Send" }));
    release!(reply(200, detail()));
    await flush();
    expect(screen.getByText("My answer")).toBeTruthy();
  });

  it("stays silent on a failed background refresh and keeps an existing banner", async () => {
    let fail = false;
    serve(world(), (call) => {
      if (call.method === "POST") return apiError(409, "window_expired");
      return fail ? apiError(500, "internal_error") : undefined;
    });
    show();
    await open();
    type("Type a reply…", "Yes");
    await click(screen.getByRole("button", { name: "Send" }));
    const before = document.body.textContent;
    fail = true;
    await flush(10000);
    expect(document.body.textContent).toBe(before);
    fail = false;
    await flush(5000);
    expect(document.body.textContent).toBe(before);
  });

  it("does not poll on the connections tab", async () => {
    const calls = serve(world());
    show();
    await click(screen.getByRole("tab", { name: "Cloud API Setup" }));
    const count = calls.length;
    await flush(60000);
    expect(calls).toHaveLength(count);
  });
});

describe("connection form", () => {
  const openSetup = () => click(screen.getByRole("tab", { name: "Cloud API Setup" }));
  const save = () => click(screen.getByRole("button", { name: "Save connection" }));
  const put = (calls: Call[]) => calls.find((c) => c.method === "PUT")!.body as Record<string, unknown>;
  const VERIFY = "Webhook verify token (leave blank to keep existing)";
  const TOKEN = "Access token (leave blank to keep existing)";

  it("loads the selected store's saved values and omits blank tokens", async () => {
    const calls = serve(
      world({ connections: [CONNECTION(), CONNECTION({ store_id: "st-b", phone_number_id: "999", waba_id: null, coexistence_status: "eligible" })] }),
    );
    show();
    await openSetup();
    expect(valueOf("Meta Phone Number ID")).toBe("111");
    expect(valueOf("WABA ID")).toBe("222");
    expect(valueOf("Coexistence status")).toBe("connected");

    type(TOKEN, "typed-token");
    type(VERIFY, "typed-verify");
    type("Source store", "st-b");
    expect(valueOf("Meta Phone Number ID")).toBe("999");
    expect(valueOf("WABA ID")).toBe("");
    expect(valueOf("Coexistence status")).toBe("eligible");
    expect(valueOf(TOKEN)).toBe("");
    expect(valueOf(VERIFY)).toBe("");

    await save();
    expect(put(calls)).toEqual({
      store_id: "st-b",
      phone_number_id: "999",
      waba_id: null,
      coexistence_status: "eligible",
      is_active: true,
    });
  });

  it("sends typed tokens and clears them after saving", async () => {
    const calls = serve(world());
    show();
    await openSetup();
    type(TOKEN, "typed-token");
    type(VERIFY, "typed-verify");
    await save();
    expect(put(calls)).toMatchObject({ access_token: "typed-token", webhook_verify_token: "typed-verify" });
    expect(valueOf(TOKEN)).toBe("");
    expect(valueOf(VERIFY)).toBe("");
  });

  it("stays disabled when the connections could not be loaded", async () => {
    serve(world(), (call) => (call.url.endsWith("/connections") ? apiError(500, "internal_error") : undefined));
    show();
    await openSetup();
    expect(screen.getByRole("button", { name: "Save connection" })).toBeDisabled();
    expect(screen.getByLabelText("WABA ID")).toBeDisabled();
  });
});

describe("Arabic", () => {
  it("renders the template hint with literal braces", async () => {
    serve(world({ threads: { "conv-1": detail({ window_open: false, has_older_messages: true }) } }));
    show([{ ...SUMMARY, unread_count: 2 }], "ar");
    expect(screen.getByText("رسالتان غير مقروءتين")).toBeTruthy();
    await open();
    expect(screen.getByText(/\{\{1\}\}/)).toBeTruthy();
  });
});

const ready = (over: Partial<WhatsAppMedia> = {}): WhatsAppMedia => ({
  status: "ready",
  mime: null,
  filename: null,
  size: null,
  width: null,
  height: null,
  ...over,
});

const attachment = (
  id: string,
  message_type: WhatsAppMessage["message_type"],
  over: Partial<WhatsAppMessage> = {},
) => message(id, "", { message_type, media: ready(), details: null, ...over });

const fileUrl = (id: string) => `/api/v1/chat/conversations/conv-1/messages/${id}/media`;
const bubble = (id: string) => document.querySelector<HTMLElement>(`[data-message-id="${id}"]`)!;
const inBubble = (id: string) => within(bubble(id));

async function openWith(messages: WhatsAppMessage[], locale: "en" | "ar" = "en") {
  const state = world({ threads: { "conv-1": detail({ messages }), "conv-2": detail({ ...OTHER }) } });
  const calls = serve(state);
  show([SUMMARY, OTHER], locale);
  await open();
  return { state, calls };
}

describe("media messages", () => {
  it("shows a photo and a sticker with their space reserved, opening full size in a new tab", async () => {
    await openWith([
      attachment("p1", "image", { body: "Blue one?", media: ready({ width: 1200, height: 1600 }) }),
      attachment("p2", "sticker"),
    ]);
    const photo = inBubble("p1").getByRole("img", { name: "Blue one?" });
    expect(photo.getAttribute("src")).toBe(fileUrl("p1"));
    expect(photo.getAttribute("loading")).toBe("lazy");
    expect(photo.getAttribute("width")).toBe("1200");
    expect(photo.getAttribute("height")).toBe("1600");
    const link = photo.closest("a")!;
    expect(link.getAttribute("href")).toBe(fileUrl("p1"));
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(link.style.getPropertyValue("--ratio")).toBe("0.75");
    expect(inBubble("p1").getByText("Blue one?").getAttribute("dir")).toBe("auto");
    expect(inBubble("p2").getByRole("img", { name: "Sticker" })).toBeTruthy();
  });

  it("plays audio and video without fetching them up front, and offers a download", async () => {
    await openWith([attachment("a1", "audio"), attachment("v1", "video", { body: "Look" })]);
    const audio = bubble("a1").querySelector("audio")!;
    expect(audio.getAttribute("src")).toBe(fileUrl("a1"));
    expect(audio.getAttribute("preload")).toBe("none");
    expect(audio.getAttribute("aria-label")).toBe("Audio");
    expect(audio.controls).toBe(true);
    const video = bubble("v1").querySelector("video")!;
    expect(video.getAttribute("src")).toBe(fileUrl("v1"));
    expect(video.getAttribute("preload")).toBe("metadata");
    expect(video.getAttribute("aria-label")).toBe("Video");
    expect(inBubble("a1").getByRole("link", { name: "Download" }).getAttribute("href")).toBe(`${fileUrl("a1")}?download=1`);
    expect(inBubble("v1").getByRole("link", { name: "Download" }).getAttribute("href")).toBe(`${fileUrl("v1")}?download=1`);
    expect(inBubble("v1").getByText("Look")).toBeTruthy();
  });

  it("shows a document's name and size", async () => {
    await openWith([
      attachment("d1", "document", { media: ready({ filename: "invoice.pdf", size: 1572864 }) }),
      attachment("d2", "document", { media: ready({ size: 245760 }) }),
      attachment("d3", "document", { media: ready({ filename: "tiny.txt", size: 37 }) }),
    ]);
    expect(inBubble("d1").getByText("invoice.pdf").getAttribute("dir")).toBe("auto");
    expect(inBubble("d1").getByText(/1\.5\sMB/)).toBeTruthy();
    expect(inBubble("d1").getByRole("link", { name: "Download" }).getAttribute("href")).toBe(`${fileUrl("d1")}?download=1`);
    expect(inBubble("d2").getByText("Document")).toBeTruthy();
    expect(inBubble("d2").getByText(/240\skB/)).toBeTruthy();
    expect(inBubble("d3").getByText(/^1\skB/)).toBeTruthy();
  });

  it("shows a location with a map link and contacts with phone links", async () => {
    await openWith([
      attachment("l1", "location", {
        media: null,
        details: { latitude: 33.89, longitude: 35.5, name: "Hamra shop", address: "Main St" },
      }),
      attachment("c1", "contacts", {
        media: null,
        details: { contacts: [{ name: "Rami", phones: ["+961 (70) 123-456", "ext. 12"] }] },
      }),
    ]);
    expect(inBubble("l1").getByText("Hamra shop")).toBeTruthy();
    expect(inBubble("l1").getByText("Main St")).toBeTruthy();
    const map = inBubble("l1").getByRole("link", { name: "Open map" });
    expect(map.getAttribute("href")).toBe("https://www.google.com/maps?q=33.89,35.5");
    expect(map.getAttribute("rel")).toBe("noopener noreferrer");
    expect(inBubble("c1").getByText("Rami")).toBeTruthy();
    expect(inBubble("c1").getByRole("link", { name: "+961 (70) 123-456" }).getAttribute("href")).toBe("tel:+96170123456");
    expect(inBubble("c1").getByText("ext. 12").closest("a")).toBeNull();
  });

  it.each([
    ["pending", "Downloading…"],
    ["failed", "Could not download this file."],
    ["expired", "WhatsApp no longer has this file."],
    ["too_large", "This file is over 25 MB. Open it in WhatsApp."],
  ] as const)("says what happened to a %s file and keeps its caption", async (status, text) => {
    await openWith([attachment("p1", "image", { body: "Caption", media: ready({ status }) })]);
    expect(inBubble("p1").getByText(text)).toBeTruthy();
    expect(inBubble("p1").getByText("Caption")).toBeTruthy();
    expect(bubble("p1").querySelector("img")).toBeNull();
    expect(inBubble("p1").queryByRole("button", { name: "Try again" }) !== null).toBe(status === "failed");
  });

  it("says a message cannot be shown when it is unsupported or its data is missing or odd", async () => {
    const odd = [
      attachment("u1", "unsupported", { media: null }),
      attachment("u2", "image", { media: null }),
      message("u3", "", { message_type: "audio" }),
      attachment("u4", "video", { media: ready({ status: "gone" as WhatsAppMedia["status"] }) }),
      attachment("u5", "location", { media: null, details: null }),
      attachment("u6", "location", { media: null, details: { latitude: "33", longitude: 35 } }),
      attachment("u7", "location", { media: null, details: { latitude: 99, longitude: 35 } }),
      attachment("u8", "contacts", { media: null, details: { contacts: "Rami" } }),
      attachment("u9", "contacts", { media: null, details: { contacts: [null, { name: 3, phones: "1" }] } }),
      message("u10", "", { message_type: "order" as WhatsAppMessage["message_type"] }),
    ];
    await openWith(odd);
    for (const { id } of odd) {
      expect(inBubble(id).getByText("This message type can't be shown here. Open it in WhatsApp.")).toBeTruthy();
    }
  });

  it("leaves an old [media] text message as it is", async () => {
    await openWith([message("m1", "[media]")]);
    expect(inBubble("m1").getByText("[media]")).toBeTruthy();
  });

  it("keeps the same picture and players across a poll", async () => {
    const messages = () => [
      attachment("p1", "image", { media: ready({ width: 10, height: 10 }) }),
      attachment("a1", "audio"),
      attachment("v1", "video"),
    ];
    const { state, calls } = await openWith(messages());
    const before = ["img", "audio", "video"].map((tag) => document.querySelector(tag));

    state.threads["conv-1"] = detail({ messages: [...messages(), message("m2", "New")] });
    await flush(5000);
    expect(threadCalls(calls)).toHaveLength(2);
    expect(screen.getByText("New")).toBeTruthy();
    ["img", "audio", "video"].forEach((tag, i) => expect(document.querySelector(tag)).toBe(before[i]));
  });

  it.each([
    ["scrolls to the newest photo when its download finishes", 300, 2],
    ["stays put when the reader is above the newest photo", 5000, 1],
  ])("%s", async (_, top, scrolls) => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    const photo = (status: WhatsAppMedia["status"]) => [attachment("p1", "image", { media: ready({ status }) })];
    const { state } = await openWith(photo("pending"));
    expect(scroll).toHaveBeenCalledTimes(1);
    // Grown, its bottom is below the window either way; its top says whether the reader is still at it.
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ top, bottom: top + 320 } as DOMRect);

    await flush(5000);
    expect(scroll).toHaveBeenCalledTimes(1);

    state.threads["conv-1"] = detail({ messages: photo("ready") });
    await flush(5000);
    expect(bubble("p1").querySelector("img")).toBeTruthy();
    expect(scroll).toHaveBeenCalledTimes(scrolls);

    await flush(5000);
    expect(scroll).toHaveBeenCalledTimes(scrolls);
  });

  it("offers to load a picture again when its file fails to load", async () => {
    await openWith([attachment("p1", "image")]);
    fireEvent.error(bubble("p1").querySelector("img")!);
    expect(inBubble("p1").getByText("Could not download this file.")).toBeTruthy();
    expect(bubble("p1").querySelector("img")).toBeNull();
    await click(inBubble("p1").getByRole("button", { name: "Try again" }));
    expect(bubble("p1").querySelector("img")!.getAttribute("src")).toBe(fileUrl("p1"));
  });
});

describe("retrying a download", () => {
  const failed = () => attachment("p1", "image", { media: ready({ status: "failed" }) });
  const retryButton = () => inBubble("p1").getByRole("button", { name: "Try again" }) as HTMLButtonElement;

  async function openFailed(answer: () => Response | Promise<Response>) {
    const state = world({ threads: { "conv-1": detail({ messages: [failed()] }), "conv-2": detail({ ...OTHER }) } });
    const calls = serve(state, (call) => (call.url.endsWith("/media/retry") ? answer() : undefined));
    show();
    await open();
    return calls;
  }

  it("is disabled while it runs, then says it is downloading and keeps the draft", async () => {
    let release!: (response: Response) => void;
    const calls = await openFailed(() => new Promise<Response>((resolve) => (release = resolve)));
    type("Type a reply…", "half written");
    await click(retryButton());
    expect(retryButton().disabled).toBe(true);
    expect(calls.find((c) => c.method === "POST")!.url).toBe(`${fileUrl("p1")}/retry`);

    await act(async () => release(reply(202, { status: "pending" })));
    await flush();
    expect(inBubble("p1").getByText("Downloading…")).toBeTruthy();
    expect(valueOf("Type a reply…")).toBe("half written");
  });

  it("shows the error and can be tried again when it fails", async () => {
    await openFailed(() => apiError(500, "internal_error"));
    await click(retryButton());
    expect(screen.getByText("Something went wrong on our side. Please try again.")).toBeTruthy();
    expect(retryButton().disabled).toBe(false);
  });

  it("does not report into another chat when the answer is late", async () => {
    let release!: (response: Response) => void;
    await openFailed(() => new Promise<Response>((resolve) => (release = resolve)));
    await click(retryButton());
    await back();
    await open(/Karim Saad/);
    await act(async () => release(apiError(500, "internal_error")));
    await flush();
    expect(screen.queryByText("Something went wrong on our side. Please try again.")).toBeNull();
    expect(screen.getByText("First question")).toBeTruthy();
  });
});

describe("media in the chat list and in Arabic", () => {
  it("names the kind of the last message, with its caption when there is one", () => {
    serve(world());
    show([
      { ...SUMMARY, last_message_type: "image", last_message_preview: "blue one?" },
      { ...OTHER, last_message_type: "audio", last_message_preview: "" },
    ]);
    expect(screen.getByRole("button", { name: /Nadia Haddad/ }).textContent).toContain("Photo · blue one?");
    expect(screen.getByRole("button", { name: /Karim Saad/ }).textContent).toContain("Audio");
    expect(screen.getByRole("button", { name: /Karim Saad/ }).textContent).not.toContain("Audio ·");
  });

  it("adds no label for a text message or an older server", () => {
    serve(world());
    show([{ ...SUMMARY, last_message_type: "text" }, { ...OTHER, last_message_type: null }]);
    expect(screen.getByText("Is size M available?")).toBeTruthy();
    expect(screen.getByText("Hello")).toBeTruthy();
  });

  it("speaks Arabic", async () => {
    const state = world({
      threads: {
        "conv-1": detail({
          messages: [
            attachment("p1", "image", { media: ready({ status: "failed" }) }),
            attachment("u1", "unsupported", { media: null }),
          ],
        }),
      },
    });
    serve(state);
    show([{ ...SUMMARY, last_message_type: "image", last_message_preview: null }], "ar");
    expect(screen.getByRole("button", { name: /Nadia Haddad/ }).textContent).toContain("صورة");
    await open();
    expect(screen.getByText("تعذّر تنزيل هذا الملف.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "حاول مرة أخرى" })).toBeTruthy();
    expect(screen.getByText("لا يمكن عرض هذا النوع من الرسائل هنا. افتحه في واتساب.")).toBeTruthy();
  });
});
