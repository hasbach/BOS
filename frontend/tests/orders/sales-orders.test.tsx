import { describe, expect, it } from "vitest";

import { buildWhatsAppConfirmation, whatsAppUrl } from "@/lib/orders";
import type { OrderDetail } from "@/lib/orders";

const SAMPLE_ORDER: OrderDetail = {
  id: "00000000-0000-0000-0000-000000000010",
  order_number: "BOS-1001",
  version: 1,
  customer_id: "00000000-0000-0000-0000-000000000020",
  customer_name: "Nadia Haddad",
  customer_phone: "+96170123456",
  delivery_address: "Hamra Main St, Bldg 4",
  delivery_area: "Beirut",
  delivery_landmark: "Near bank",
  delivery_notes: null,
  source_channel: "whatsapp",
  source_store_id: "00000000-0000-0000-0000-000000000001",
  source_store_name: "Store A",
  sales_status: "confirmed",
  fulfillment_status: "pending_pick",
  delivery_status: "not_assigned",
  payment_status: "not_collected",
  integration_sync_status: "not_required",
  currency: "USD",
  subtotal: "45.00",
  delivery_fee: "4.00",
  discount_amount: "0.00",
  total_cod: "49.00",
  allocation_id: "00000000-0000-0000-0000-000000000030",
  notes: null,
  cancel_reason: null,
  line_count: 2,
  store_count: 2,
  created_at: "2026-11-30T00:00:00Z",
  updated_at: "2026-11-30T00:00:00Z",
  confirmed_at: "2026-11-30T00:05:00Z",
  lines: [
    {
      id: "00000000-0000-0000-0000-000000000101",
      position: 0,
      owning_store_id: "00000000-0000-0000-0000-000000000001",
      owning_store_name: "Store A",
      is_custom: false,
      product_id: "00000000-0000-0000-0000-000000000201",
      variant_id: "00000000-0000-0000-0000-000000000301",
      inventory_item_id: "00000000-0000-0000-0000-000000000401",
      sku: "DNM-M-BLK",
      title_en: "Denim Jacket",
      title_ar: "جاكيت جينز",
      variant_label: "M / Black",
      custom_description: null,
      photo_id: null,
      quantity: 1,
      unit_price: "40.00",
      line_total: "40.00",
      available_stock: 5,
      stock_warning: false,
    },
    {
      id: "00000000-0000-0000-0000-000000000102",
      position: 1,
      owning_store_id: "00000000-0000-0000-0000-000000000002",
      owning_store_name: "Store B",
      is_custom: true,
      product_id: null,
      variant_id: null,
      inventory_item_id: null,
      sku: null,
      title_en: null,
      title_ar: null,
      variant_label: null,
      custom_description: "Gift box",
      photo_id: null,
      quantity: 1,
      unit_price: "5.00",
      line_total: "5.00",
      available_stock: null,
      stock_warning: false,
    },
  ],
  amendments: [],
};

describe("M2 WhatsApp confirmation builder", () => {
  it("builds English confirmation text with tracked and custom items", () => {
    const text = buildWhatsAppConfirmation(SAMPLE_ORDER, "en");
    expect(text).toContain("BOS-1001");
    expect(text).toContain("Store A");
    expect(text).toContain("Denim Jacket (M / Black)");
    expect(text).toContain("Gift box");
    expect(text).toContain("Total COD");
    expect(text).toContain("Hamra Main St, Bldg 4, Beirut");
  });

  it("builds Arabic confirmation text using Arabic product titles", () => {
    const text = buildWhatsAppConfirmation(SAMPLE_ORDER, "ar");
    expect(text).toContain("تأكيد الطلبية BOS-1001");
    expect(text).toContain("جاكيت جينز (M / Black)");
    expect(text).toContain("Gift box");
    expect(text).toContain("الإجمالي عند الاستلام");
  });

  it("builds click-to-chat wa.me URL with normalized digits", () => {
    const url = whatsAppUrl("+961 70 123 456", "Hello");
    expect(url).toBe("https://wa.me/96170123456?text=Hello");
  });
});
