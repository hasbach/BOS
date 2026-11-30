import { expect, test, text } from "./fixtures";
import { catalogWorld } from "./m1-fixtures";

test("a sales draft goes through packing, dispatch, and courier remittance", async ({
  browser, baseURL, env, locale,
}) => {
  const world = await catalogWorld(browser, baseURL!, env, locale);
  try {
    const { page, context } = world.owner;
    const orders = "/api/v1/orders";
    const draft = await context.request.post(orders, {
      data: {
        source_store_id: world.storeA.id,
        customer_name: "Order workflow customer",
        customer_phone: "+96170123456",
        delivery_address: "Test address",
        lines: [world.storeA, world.storeB].map((store) => ({
          owning_store_id: store.id,
          is_custom: true,
          custom_description: `Item from ${store.name}`,
          unit_price: "10",
          quantity: 1,
        })),
      },
    });
    expect(draft.status()).toBe(201);
    const { id } = await draft.json() as { id: string };
    const courier = await context.request.post("/api/v1/couriers", {
      data: { name: "Test courier" },
    });
    expect(courier.status()).toBe(201);

    const button = (key: string) => page.getByRole("button", { name: text(locale, key), exact: true });
    await page.goto(`/${locale}/sales`);
    await button("sales.resume").click();
    await button("sales.confirmOrder").click();
    await expect(page.getByText(text(locale, "sales.orderConfirmed"), { exact: true })).toBeVisible();

    await page.goto(`/${locale}/packing`);
    await button("packing.openPicklist").click();
    for (const store of [world.storeA, world.storeB]) {
      await expect(page.getByText(`1× Item from ${store.name}`, { exact: true })).toBeVisible();
    }
    await button("packing.markVerified").first().click();
    await expect(button("packing.markVerified")).toHaveCount(1);
    await button("packing.markVerified").click();
    await expect(button("packing.markVerified")).toHaveCount(0);
    await button("packing.markPacked").click();
    await expect(page.getByText(text(locale, "packing.packedDone"), { exact: true })).toBeVisible();

    await page.goto(`/${locale}/delivery`);
    await button("delivery.dispatch").click();
    const outcome = page.getByLabel(text(locale, "delivery.updateStatus"), { exact: true });
    await outcome.selectOption("delivered");
    await expect(page.getByText(text(locale, "orders.paymentStatus.collected_by_courier"), {
      exact: true,
    })).toBeVisible();

    await page.getByRole("tab", { name: text(locale, "delivery.tabs.settlements"), exact: true }).click();
    await page.getByLabel(text(locale, "delivery.amount"), { exact: true }).fill("20");
    await button("delivery.saveEntry").click();
    await expect(page.getByText(text(locale, "delivery.entrySaved"), { exact: true })).toBeVisible();

    const report = await context.request.get("/api/v1/reports/summary");
    expect(report.status()).toBe(200);
    expect(await report.json()).toMatchObject({
      delivered_count: 1,
      courier_collected_amount: "20.00",
      merchant_remitted_amount: "20.00",
      outstanding_receivable: "0.00",
    });
    const order = await context.request.get(`${orders}/${id}`);
    expect(await order.json()).toMatchObject({ delivery_status: "delivered" });
  } finally {
    await world.close();
  }
});
