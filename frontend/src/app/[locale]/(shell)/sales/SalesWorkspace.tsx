"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AppBar } from "@/components/AppBar";
import { Banner } from "@/components/Banner";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Chip } from "@/components/Chip";
import { Empty } from "@/components/Empty";
import { Field } from "@/components/Field";
import { Screen, ScreenBody } from "@/components/Screen";
import { useMeStores } from "@/components/StoresProvider";
import { Link } from "@/i18n/navigation";
import { listProducts, getProduct } from "@/lib/catalog";
import type { ProductSummary, Variant } from "@/lib/catalog";
import { errorMessage } from "@/lib/errors";
import { formatAmount } from "@/lib/money";
import {
  buildWhatsAppConfirmation,
  confirmOrder,
  createCustomer,
  createDraftOrder,
  deleteDraftOrder,
  getOrder,
  listCustomers,
  listOrders,
  updateDraftOrder,
  whatsAppUrl,
} from "@/lib/orders";
import type {
  Customer,
  OrderDetail,
  OrderLineInput,
  OrderSummary,
  SourceChannel,
} from "@/lib/orders";
import { useSeed } from "@/lib/seed";
import type { Seed } from "@/lib/seed";
import type { Currency } from "@/lib/types";

import styles from "./sales.module.css";

interface DraftLineLocal {
  key: string;
  owning_store_id: string;
  owning_store_name: string;
  is_custom: boolean;
  variant_id: string | null;
  label: string;
  sku: string | null;
  custom_description: string | null;
  unit_price: string;
  quantity: number;
  available_stock: number | null;
}

const CHANNELS: SourceChannel[] = ["whatsapp", "instagram", "facebook", "phone", "in_person", "other"];
const SEARCH_DEBOUNCE_MS = 250;

function isAbortError(err: unknown): boolean {
  return (err instanceof DOMException || err instanceof Error) && err.name === "AbortError";
}

export function SalesWorkspace({ top, seed }: { top?: ReactNode; seed?: Seed<OrderSummary[]> } = {}) {
  const t = useTranslations("sales");
  const tChat = useTranslations("chat");
  const tErrors = useTranslations();
  const locale = useLocale();
  const stores = useMeStores();
  const initialDrafts = useSeed(seed);

  const defaultStoreId = stores[0]?.id ?? "";
  const defaultCurrency: Currency = "USD";

  const [drafts, setDrafts] = useState<OrderSummary[]>(() => initialDrafts ?? []);
  const [activeOrder, setActiveOrder] = useState<OrderDetail | null>(null);
  const [sourceStoreId, setSourceStoreId] = useState(() =>
    typeof window !== "undefined"
      ? new URLSearchParams(window.location.search).get("source_store_id") || defaultStoreId
      : defaultStoreId,
  );
  const [sourceChannel, setSourceChannel] = useState<SourceChannel>("whatsapp");
  const [currency, setCurrency] = useState<Currency>(defaultCurrency);

  // Customer state
  const [customerId, setCustomerId] = useState<string | null>(null);
  const [customerName, setCustomerName] = useState(() =>
    typeof window !== "undefined"
      ? new URLSearchParams(window.location.search).get("customer_name") ?? ""
      : "",
  );
  const [customerPhone, setCustomerPhone] = useState(() =>
    typeof window !== "undefined"
      ? new URLSearchParams(window.location.search).get("customer_phone") ?? ""
      : "",
  );
  const [deliveryAddress, setDeliveryAddress] = useState("");
  const [deliveryArea, setDeliveryArea] = useState("");
  const [deliveryLandmark, setDeliveryLandmark] = useState("");
  const [deliveryNotes, setDeliveryNotes] = useState("");

  const [customerQuery, setCustomerQuery] = useState("");
  const [customerResults, setCustomerResults] = useState<Customer[]>([]);
  const [showNewCustomer, setShowNewCustomer] = useState(false);

  // Lines & catalog search
  const [lines, setLines] = useState<DraftLineLocal[]>([]);
  const [productQuery, setProductQuery] = useState("");
  const [productResults, setProductResults] = useState<ProductSummary[]>([]);
  const [expandedVariants, setExpandedVariants] = useState<Record<string, Variant[]>>({});
  const [lineOwningStoreId, setLineOwningStoreId] = useState(defaultStoreId);

  // Custom item
  const [showCustomForm, setShowCustomForm] = useState(false);
  const [customDesc, setCustomDesc] = useState("");
  const [customPrice, setCustomPrice] = useState("");
  const [customQty, setCustomQty] = useState("1");

  // Totals & notes
  const [deliveryFee, setDeliveryFee] = useState("0");
  const [discountAmount, setDiscountAmount] = useState("0");
  const [notes, setNotes] = useState("");

  // UI feedback
  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState<{ tone: "info" | "bad" | "warn"; text: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [draftsTick, setDraftsTick] = useState(0);

  const effectiveSourceStoreId = sourceStoreId || defaultStoreId;
  const effectiveLineStoreId = lineOwningStoreId || defaultStoreId;

  const storeName = useCallback(
    (id: string) => stores.find((s) => s.id === id)?.name ?? "",
    [stores],
  );

  const customerSearchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const customerSearchAbort = useRef<AbortController | null>(null);
  const productSearchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const productSearchAbort = useRef<AbortController | null>(null);

  const cancelCustomerSearch = useCallback(() => {
    if (customerSearchTimer.current !== null) {
      clearTimeout(customerSearchTimer.current);
      customerSearchTimer.current = null;
    }
    customerSearchAbort.current?.abort();
    customerSearchAbort.current = null;
  }, []);

  const cancelProductSearch = useCallback(() => {
    if (productSearchTimer.current !== null) {
      clearTimeout(productSearchTimer.current);
      productSearchTimer.current = null;
    }
    productSearchAbort.current?.abort();
    productSearchAbort.current = null;
  }, []);

  useEffect(() => {
    return () => {
      cancelCustomerSearch();
      cancelProductSearch();
    };
  }, [cancelCustomerSearch, cancelProductSearch]);

  useEffect(() => {
    if (initialDrafts !== undefined && draftsTick === 0) return;
    const controller = new AbortController();
    listOrders({ sales_status: "draft", limit: 20 }, controller.signal)
      .then((list) => {
        if (!controller.signal.aborted) setDrafts(list);
      })
      .catch(() => {
        // Ignore background list errors; actions surface errors directly.
      });
    return () => {
      controller.abort();
    };
  }, [draftsTick, initialDrafts]);

  const reloadDrafts = () => setDraftsTick((n) => n + 1);

  const hydrateFromOrder = useCallback(
    (order: OrderDetail) => {
      setActiveOrder(order);
      setSourceStoreId(order.source_store_id);
      setSourceChannel(order.source_channel);
      setCurrency(order.currency);
      setCustomerId(order.customer_id);
      setCustomerName(order.customer_name ?? "");
      setCustomerPhone(order.customer_phone ?? "");
      setDeliveryAddress(order.delivery_address ?? "");
      setDeliveryArea(order.delivery_area ?? "");
      setDeliveryLandmark(order.delivery_landmark ?? "");
      setDeliveryNotes(order.delivery_notes ?? "");
      setDeliveryFee(order.delivery_fee);
      setDiscountAmount(order.discount_amount);
      setNotes(order.notes ?? "");
      setLines(
        order.lines.map((l) => ({
          key: l.id,
          owning_store_id: l.owning_store_id,
          owning_store_name: l.owning_store_name,
          is_custom: l.is_custom,
          variant_id: l.variant_id,
          label: l.is_custom
            ? (l.custom_description ?? "")
            : `${(locale === "ar" ? l.title_ar || l.title_en : l.title_en || l.title_ar) ?? l.sku ?? ""}${l.variant_label ? ` (${l.variant_label})` : ""}`,
          sku: l.sku,
          custom_description: l.custom_description,
          unit_price: l.unit_price,
          quantity: l.quantity,
          available_stock: l.available_stock,
        })),
      );
    },
    [locale],
  );

  const resetBuilder = () => {
    setActiveOrder(null);
    setCustomerId(null);
    setCustomerName("");
    setCustomerPhone("");
    setDeliveryAddress("");
    setDeliveryArea("");
    setDeliveryLandmark("");
    setDeliveryNotes("");
    setLines([]);
    setDeliveryFee("0");
    setDiscountAmount("0");
    setNotes("");
    setBanner(null);
  };

  const handleResume = async (orderId: string) => {
    setBusy(true);
    setBanner(null);
    try {
      const detail = await getOrder(orderId);
      hydrateFromOrder(detail);
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const handleCustomerSearch = (query: string) => {
    setCustomerQuery(query);
    cancelCustomerSearch();
    const trimmed = query.trim();
    if (!trimmed) {
      setCustomerResults([]);
      return;
    }
    customerSearchTimer.current = setTimeout(() => {
      customerSearchTimer.current = null;
      const controller = new AbortController();
      customerSearchAbort.current = controller;
      listCustomers(trimmed, 8, controller.signal)
        .then((results) => {
          if (controller.signal.aborted) return;
          setCustomerResults(results);
        })
        .catch((err) => {
          if (controller.signal.aborted || isAbortError(err)) return;
          setCustomerResults([]);
        });
    }, SEARCH_DEBOUNCE_MS);
  };

  const selectCustomer = (c: Customer) => {
    cancelCustomerSearch();
    setCustomerId(c.id);
    setCustomerName(c.name);
    setCustomerPhone(c.phone);
    setDeliveryAddress(c.address_line ?? "");
    setDeliveryArea(c.area ?? "");
    setDeliveryLandmark(c.landmark ?? "");
    setDeliveryNotes(c.notes ?? "");
    setCustomerResults([]);
    setCustomerQuery("");
    setShowNewCustomer(false);
  };

  const handleCreateCustomer = async () => {
    setBusy(true);
    setBanner(null);
    try {
      const created = await createCustomer(
        {
          name: customerName,
          phone: customerPhone,
          address_line: deliveryAddress || null,
          area: deliveryArea || null,
          landmark: deliveryLandmark || null,
          notes: deliveryNotes || null,
        },
        crypto.randomUUID(),
      );
      selectCustomer(created);
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const handleProductSearch = (query: string) => {
    setProductQuery(query);
    cancelProductSearch();
    const trimmed = query.trim();
    if (!trimmed) {
      setProductResults([]);
      return;
    }
    productSearchTimer.current = setTimeout(() => {
      productSearchTimer.current = null;
      const controller = new AbortController();
      productSearchAbort.current = controller;
      listProducts({ q: trimmed }, controller.signal)
        .then((page) => {
          if (controller.signal.aborted) return;
          setProductResults(page.items.slice(0, 8));
        })
        .catch((err) => {
          if (controller.signal.aborted || isAbortError(err)) return;
          setProductResults([]);
        });
    }, SEARCH_DEBOUNCE_MS);
  };

  const loadProductVariants = async (productId: string) => {
    if (expandedVariants[productId]) return;
    try {
      const detail = await getProduct(productId);
      setExpandedVariants((prev) => ({ ...prev, [productId]: detail.variants }));
    } catch {
      // ignore
    }
  };

  const addVariantLine = (product: ProductSummary, variant: Variant) => {
    const storeId = lineOwningStoreId || sourceStoreId || defaultStoreId;
    const title = locale === "ar" ? product.name_ar || product.name_en : product.name_en || product.name_ar;
    const optText = variant.option_values.length ? ` (${variant.option_values.join(" / ")})` : "";
    setLines((prev) => [
      ...prev,
      {
        key: `${variant.id}-${Date.now()}`,
        owning_store_id: storeId,
        owning_store_name: storeName(storeId),
        is_custom: false,
        variant_id: variant.id,
        label: `${title ?? variant.sku}${optText}`,
        sku: variant.sku,
        custom_description: null,
        unit_price: variant.price,
        quantity: 1,
        available_stock: variant.stock.available,
      },
    ]);
    cancelProductSearch();
    setProductQuery("");
    setProductResults([]);
  };

  const addCustomLine = () => {
    const desc = customDesc.trim();
    const qty = Math.max(1, Number.parseInt(customQty, 10) || 1);
    const price = customPrice.trim() || "0";
    if (!desc) return;
    const storeId = lineOwningStoreId || sourceStoreId || defaultStoreId;
    setLines((prev) => [
      ...prev,
      {
        key: `custom-${Date.now()}`,
        owning_store_id: storeId,
        owning_store_name: storeName(storeId),
        is_custom: true,
        variant_id: null,
        label: desc,
        sku: null,
        custom_description: desc,
        unit_price: price,
        quantity: qty,
        available_stock: null,
      },
    ]);
    setCustomDesc("");
    setCustomPrice("");
    setCustomQty("1");
    setShowCustomForm(false);
  };

  const updateLineQty = (key: string, delta: number) => {
    setLines((prev) =>
      prev
        .map((l) => (l.key === key ? { ...l, quantity: l.quantity + delta } : l))
        .filter((l) => l.quantity > 0),
    );
  };

  const subtotalNum = useMemo(
    () => lines.reduce((sum, l) => sum + (Number.parseFloat(l.unit_price) || 0) * l.quantity, 0),
    [lines],
  );
  const feeNum = Number.parseFloat(deliveryFee) || 0;
  const discNum = Number.parseFloat(discountAmount) || 0;
  const totalCodNum = Math.max(0, subtotalNum + feeNum - discNum);

  const buildPayload = () => {
    const lineInputs: OrderLineInput[] = lines.map((l) => ({
      owning_store_id: l.owning_store_id,
      is_custom: l.is_custom,
      variant_id: l.is_custom ? null : l.variant_id,
      custom_description: l.is_custom ? l.custom_description : null,
      unit_price: l.unit_price,
      quantity: l.quantity,
    }));
    return {
      source_store_id: sourceStoreId || defaultStoreId,
      source_channel: sourceChannel,
      customer_id: customerId,
      customer_name: customerName || null,
      customer_phone: customerPhone || null,
      delivery_address: deliveryAddress || null,
      delivery_area: deliveryArea || null,
      delivery_landmark: deliveryLandmark || null,
      delivery_notes: deliveryNotes || null,
      currency,
      delivery_fee: deliveryFee || "0",
      discount_amount: discountAmount || "0",
      notes: notes || null,
      lines: lineInputs,
    };
  };

  const persistDraft = async (): Promise<OrderDetail> => {
    const payload = buildPayload();
    if (activeOrder && activeOrder.sales_status === "draft") {
      const updated = await updateDraftOrder(activeOrder.id, {
        ...payload,
        version: activeOrder.version,
      });
      hydrateFromOrder(updated);
      return updated;
    }
    const created = await createDraftOrder(payload, crypto.randomUUID());
    hydrateFromOrder(created);
    return created;
  };

  const handleSaveDraft = async () => {
    setBusy(true);
    setBanner(null);
    try {
      await persistDraft();
      setBanner({ tone: "info", text: t("draftSaved") });
      reloadDrafts();
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const handleConfirm = async () => {
    setBusy(true);
    setBanner(null);
    try {
      const saved = await persistDraft();
      const confirmed = await confirmOrder(saved.id, crypto.randomUUID());
      hydrateFromOrder(confirmed);
      setBanner({ tone: "info", text: t("orderConfirmed") });
      reloadDrafts();
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteDraft = async () => {
    if (!activeOrder) return;
    setBusy(true);
    setBanner(null);
    try {
      await deleteDraftOrder(activeOrder.id);
      resetBuilder();
      reloadDrafts();
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const confirmationText = useMemo(
    () => (activeOrder ? buildWhatsAppConfirmation(activeOrder, locale) : ""),
    [activeOrder, locale],
  );
  const confirmationHref = useMemo(
    () => (activeOrder ? whatsAppUrl(activeOrder.customer_phone, confirmationText) : ""),
    [activeOrder, confirmationText],
  );

  const handleCopyWhatsApp = async () => {
    if (!confirmationText) return;
    await navigator.clipboard?.writeText(confirmationText);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <Screen>
      <AppBar title={t("title")} />
      <ScreenBody>
        <div className={styles.stack}>
          {top}

          <Card>
            <div className={styles.row}>
              <strong>{tChat("title")}</strong>
              <Link
                href="/sales/inbox"
                className={styles.smallBtn}
                style={{ display: "inline-flex", alignItems: "center", textDecoration: "none" }}
              >
                {tChat("openInbox")}
              </Link>
            </div>
          </Card>

          {banner ? <Banner tone={banner.tone}>{banner.text}</Banner> : null}

          <Card>
            <div className={styles.row}>
              <h2 className={styles.sectionTitle}>{t("openDrafts")}</h2>
              <button type="button" className={styles.smallBtn} onClick={resetBuilder} disabled={busy}>
                {t("newDraft")}
              </button>
            </div>
            {drafts.length === 0 ? (
              <Empty title={t("noDrafts")} />
            ) : (
              <div className={styles.resultList}>
                {drafts.map((d) => (
                  <div key={d.id} className={styles.resultItem}>
                    <div>
                      <strong>{d.order_number}</strong>
                      <div className={styles.meta}>
                        {d.customer_name || d.customer_phone || d.source_store_name} ·{" "}
                        {formatAmount(d.total_cod, d.currency, locale)}
                      </div>
                    </div>
                    <button
                      type="button"
                      className={styles.smallBtn}
                      onClick={() => void handleResume(d.id)}
                      disabled={busy}
                    >
                      {t("resume")}
                    </button>
                  </div>
                ))}
              </div>
            )}
          </Card>

          <Card>
            <h2 className={styles.sectionTitle}>{t("sourceSection")}</h2>
            <div className={styles.grid2}>
              <div>
                <label htmlFor="sales-source-store" className={styles.meta}>
                  {t("sourceStore")}
                </label>
                <select
                  id="sales-source-store"
                  className={styles.select}
                  value={effectiveSourceStoreId}
                  onChange={(e) => setSourceStoreId(e.target.value)}
                >
                  {stores.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="sales-source-channel" className={styles.meta}>
                  {t("sourceChannel")}
                </label>
                <select
                  id="sales-source-channel"
                  className={styles.select}
                  value={sourceChannel}
                  onChange={(e) => setSourceChannel(e.target.value as SourceChannel)}
                >
                  {CHANNELS.map((ch) => (
                    <option key={ch} value={ch}>
                      {t(`channels.${ch}`)}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </Card>

          <Card>
            <div className={styles.row}>
              <h2 className={styles.sectionTitle}>{t("customerSection")}</h2>
              <button
                type="button"
                className={styles.smallBtn}
                onClick={() => setShowNewCustomer((v) => !v)}
              >
                {t("newCustomer")}
              </button>
            </div>
            <Field
              label={t("searchCustomer")}
              value={customerQuery}
              onChange={(e) => void handleCustomerSearch(e.target.value)}
            />
            {customerResults.length > 0 ? (
              <div className={styles.resultList}>
                {customerResults.map((c) => (
                  <div key={c.id} className={styles.resultItem}>
                    <div>
                      <strong>{c.name}</strong>
                      <div className={styles.meta}>
                        {c.phone} {c.area ? `· ${c.area}` : ""}
                      </div>
                    </div>
                    <button type="button" className={styles.smallBtn} onClick={() => selectCustomer(c)}>
                      {t("addVariant")}
                    </button>
                  </div>
                ))}
              </div>
            ) : null}

            <div className={styles.stack} style={{ marginTop: 10 }}>
              <div className={styles.grid2}>
                <Field
                  label={t("customerName")}
                  value={customerName}
                  onChange={(e) => setCustomerName(e.target.value)}
                />
                <Field
                  label={t("customerPhone")}
                  value={customerPhone}
                  onChange={(e) => setCustomerPhone(e.target.value)}
                />
              </div>
              <Field
                label={t("deliveryAddress")}
                value={deliveryAddress}
                onChange={(e) => setDeliveryAddress(e.target.value)}
              />
              <div className={styles.grid2}>
                <Field
                  label={t("deliveryArea")}
                  value={deliveryArea}
                  onChange={(e) => setDeliveryArea(e.target.value)}
                />
                <Field
                  label={t("deliveryLandmark")}
                  value={deliveryLandmark}
                  onChange={(e) => setDeliveryLandmark(e.target.value)}
                />
              </div>
              <Field
                label={t("deliveryNotes")}
                value={deliveryNotes}
                onChange={(e) => setDeliveryNotes(e.target.value)}
              />
              {showNewCustomer ? (
                <Button variant="ghost" onClick={() => void handleCreateCustomer()} disabled={busy}>
                  {t("saveCustomer")}
                </Button>
              ) : null}
            </div>
          </Card>

          <Card>
            <div className={styles.row}>
              <h2 className={styles.sectionTitle}>{t("itemsSection")}</h2>
              <button
                type="button"
                className={styles.smallBtn}
                onClick={() => setShowCustomForm((v) => !v)}
              >
                {t("addCustomItem")}
              </button>
            </div>

            <div style={{ marginBottom: 8 }}>
              <label htmlFor="sales-owning-store" className={styles.meta}>
                {t("owningStore")}
              </label>
              <select
                id="sales-owning-store"
                className={styles.select}
                value={effectiveLineStoreId}
                onChange={(e) => setLineOwningStoreId(e.target.value)}
              >
                {stores.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
            </div>

            <Field
              label={t("searchProducts")}
              value={productQuery}
              onChange={(e) => void handleProductSearch(e.target.value)}
            />

            {productResults.length > 0 ? (
              <div className={styles.resultList}>
                {productResults.map((p) => {
                  const pName = locale === "ar" ? p.name_ar || p.name_en : p.name_en || p.name_ar;
                  const variants = expandedVariants[p.id];
                  return (
                    <div key={p.id} className={styles.lineCard}>
                      <div className={styles.row}>
                        <div>
                          <strong>{pName}</strong>
                          <div className={styles.meta}>{p.code}</div>
                        </div>
                        <button
                          type="button"
                          className={styles.smallBtn}
                          onClick={() => void loadProductVariants(p.id)}
                        >
                          {t("addVariant")}
                        </button>
                      </div>
                      {variants ? (
                        <div className={styles.resultList}>
                          {variants.map((v) => (
                            <div key={v.id} className={styles.resultItem}>
                              <div>
                                <div>
                                  {v.sku} {v.option_values.length ? `· ${v.option_values.join(" / ")}` : ""}
                                </div>
                                <div className={styles.meta}>
                                  {formatAmount(v.price, v.currency, locale)} ·{" "}
                                  {t("available", { count: v.stock.available })}
                                </div>
                              </div>
                              <button
                                type="button"
                                className={styles.smallBtn}
                                onClick={() => addVariantLine(p, v)}
                              >
                                +
                              </button>
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            ) : null}

            {showCustomForm ? (
              <div className={styles.stack} style={{ marginTop: 10 }}>
                <Field
                  label={t("customDescription")}
                  value={customDesc}
                  onChange={(e) => setCustomDesc(e.target.value)}
                />
                <div className={styles.grid2}>
                  <Field
                    label={t("unitPrice")}
                    value={customPrice}
                    onChange={(e) => setCustomPrice(e.target.value)}
                  />
                  <Field
                    label={t("quantity")}
                    value={customQty}
                    onChange={(e) => setCustomQty(e.target.value)}
                  />
                </div>
                <Button variant="ghost" onClick={addCustomLine}>
                  {t("addCustomItem")}
                </Button>
              </div>
            ) : null}

            <div style={{ marginTop: 12 }}>
              {lines.length === 0 ? (
                <p className={styles.meta}>{t("noItems")}</p>
              ) : (
                lines.map((line) => (
                  <div key={line.key} className={styles.lineCard}>
                    <div className={styles.row}>
                      <div>
                        <strong>{line.label}</strong>
                        <div className={styles.meta}>
                          {line.owning_store_name}
                          {line.sku ? ` · ${line.sku}` : ""}
                          {" · "}
                          {formatAmount(line.unit_price, currency, locale)}
                        </div>
                      </div>
                      <div className={styles.qtyCtrl}>
                        <button
                          type="button"
                          className={styles.smallBtn}
                          aria-label="-"
                          onClick={() => updateLineQty(line.key, -1)}
                        >
                          −
                        </button>
                        <span>{line.quantity}</span>
                        <button
                          type="button"
                          className={styles.smallBtn}
                          aria-label="+"
                          onClick={() => updateLineQty(line.key, 1)}
                        >
                          +
                        </button>
                      </div>
                    </div>
                    <div className={styles.row}>
                      {line.is_custom ? <Chip tone="neutral">{t("customBadge")}</Chip> : null}
                      {!line.is_custom &&
                      line.available_stock !== null &&
                      line.quantity > line.available_stock ? (
                        <Chip tone="warn">{t("stockWarning", { available: line.available_stock })}</Chip>
                      ) : null}
                    </div>
                  </div>
                ))
              )}
            </div>
          </Card>

          <Card>
            <h2 className={styles.sectionTitle}>{t("totalsSection")}</h2>
            <div className={styles.grid2}>
              <div>
                <label htmlFor="sales-currency" className={styles.meta}>
                  {t("currency")}
                </label>
                <select
                  id="sales-currency"
                  className={styles.select}
                  value={currency}
                  onChange={(e) => setCurrency(e.target.value as Currency)}
                >
                  <option value="USD">USD</option>
                  <option value="LBP">LBP</option>
                </select>
              </div>
              <Field
                label={t("deliveryFee")}
                value={deliveryFee}
                onChange={(e) => setDeliveryFee(e.target.value)}
              />
            </div>
            <div className={styles.grid2} style={{ marginTop: 8 }}>
              <Field
                label={t("discount")}
                value={discountAmount}
                onChange={(e) => setDiscountAmount(e.target.value)}
              />
              <Field
                label={t("orderNotes")}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            </div>

            <div style={{ marginTop: 12 }}>
              <div className={styles.totalRow}>
                <span>{t("subtotal")}</span>
                <span>{formatAmount(subtotalNum.toFixed(2), currency, locale)}</span>
              </div>
              <div className={styles.grandTotal}>
                <span>{t("totalCod")}</span>
                <span>{formatAmount(totalCodNum.toFixed(2), currency, locale)}</span>
              </div>
            </div>
          </Card>

          <div className={styles.actions}>
            {activeOrder?.sales_status !== "confirmed" ? (
              <>
                <div className={styles.actionRow}>
                  <Button variant="ghost" onClick={() => void handleSaveDraft()} disabled={busy}>
                    {busy ? t("saving") : t("saveDraft")}
                  </Button>
                  <Button onClick={() => void handleConfirm()} disabled={busy}>
                    {busy ? t("confirming") : t("confirmOrder")}
                  </Button>
                </div>
                {activeOrder ? (
                  <Button variant="danger" onClick={() => void handleDeleteDraft()} disabled={busy}>
                    {t("deleteDraft")}
                  </Button>
                ) : null}
              </>
            ) : null}

            {activeOrder ? (
              <Card>
                <div className={styles.actionRow}>
                  <Button variant="ghost" onClick={() => void handleCopyWhatsApp()}>
                    {copied ? t("copied") : t("copyWhatsApp")}
                  </Button>
                  <a
                    href={confirmationHref}
                    target="_blank"
                    rel="noreferrer"
                    className={styles.smallBtn}
                    style={{ display: "grid", placeItems: "center", textDecoration: "none" }}
                  >
                    {t("openWhatsApp")}
                  </a>
                </div>
                <p className={styles.meta} style={{ marginTop: 8 }}>
                  {t("whatsAppNote")}
                </p>
              </Card>
            ) : null}
          </div>
        </div>
      </ScreenBody>
    </Screen>
  );
}
