import { describe, expect, it } from "vitest";

import { manifestDownloadUrl, ordersReportCsvUrl } from "@/lib/fulfillment";

describe("M3 fulfillment helpers", () => {
  it("builds manifest CSV download URLs with optional courier filter", () => {
    expect(manifestDownloadUrl()).toBe("/api/v1/delivery/manifest?status=with_courier");
    expect(manifestDownloadUrl("c-1", "delivered")).toBe(
      "/api/v1/delivery/manifest?status=delivered&courier_id=c-1",
    );
  });

  it("builds orders report CSV URL", () => {
    expect(ordersReportCsvUrl()).toBe("/api/v1/reports/orders.csv");
  });
});
