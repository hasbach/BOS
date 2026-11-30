import { expect, test, text } from "./fixtures";
import { catalogWorld } from "./m1-fixtures";

test("the development inbox receives a customer message and sends a sandbox reply", async ({
  browser, baseURL, env, locale,
}) => {
  const world = await catalogWorld(browser, baseURL!, env, locale);
  try {
    const { page, context } = world.owner;
    const connections = await context.request.put("/api/v1/chat/connections", {
      data: {
        store_id: world.storeA.id,
        phone_number_id: `sandbox-${world.storeA.id}`,
        coexistence_status: "connected",
      },
    });
    expect(connections.status()).toBe(200);
    const chat = await context.request.post("/api/v1/chat/conversations", {
      data: {
        store_id: world.storeA.id,
        customer_phone: "+96170123456",
        customer_name: "Inbox workflow customer",
      },
    });
    expect(chat.status()).toBe(201);
    const { id } = await chat.json() as { id: string };
    const conversation = `/api/v1/chat/conversations/${id}`;

    await page.goto(`/${locale}/sales/inbox`);
    await page.getByRole("button", { name: /Inbox workflow customer/ }).click();
    await expect(page.getByText(text(locale, "chat.windowExpired"), { exact: true })).toBeVisible();

    const received = await context.request.post(`${conversation}/simulate-inbound`, {
      data: { body: "Is this item available?" },
    });
    expect(received.status()).toBe(201);
    await page.reload();
    await page.getByRole("button", { name: /Inbox workflow customer/ }).click();
    await expect(page.getByText("Is this item available?", { exact: true })).toBeVisible();
    await page.getByLabel(text(locale, "chat.messagePlaceholder"), { exact: true }).fill("Yes, it is.");
    await page.getByRole("button", { name: text(locale, "chat.send"), exact: true }).click();
    await expect(page.getByText("Yes, it is.", { exact: true })).toBeVisible();

    const thread = await context.request.get(conversation);
    expect(thread.status()).toBe(200);
    expect(await thread.json()).toMatchObject({
      messages: [
        { direction: "inbound", body: "Is this item available?" },
        { direction: "outbound", body: "Yes, it is.", delivery_status: "sent" },
      ],
    });
  } finally {
    await world.close();
  }
});
