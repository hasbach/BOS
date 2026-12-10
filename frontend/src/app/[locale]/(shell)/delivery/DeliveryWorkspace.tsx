"use client";

import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AppBar } from "@/components/AppBar";
import { Banner } from "@/components/Banner";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Chip } from "@/components/Chip";
import { Empty } from "@/components/Empty";
import { Field } from "@/components/Field";
import { Loading } from "@/components/Loading";
import { Screen, ScreenBody } from "@/components/Screen";
import { errorMessage } from "@/lib/errors";
import {
  createCourier,
  dispatchShipment,
  getSettlementSummary,
  inspectReturn,
  listCouriers,
  listReturns,
  listSettlementEntries,
  listShipments,
  manifestDownloadUrl,
  recordRemittance,
  updateShipmentStatus,
} from "@/lib/fulfillment";
import type {
  Courier,
  CourierSettlementSummary,
  DeliveryShipmentsSeed,
  OrderReturn,
  SettlementEntry,
  Shipment,
} from "@/lib/fulfillment";
import { formatAmount } from "@/lib/money";
import { listOrders } from "@/lib/orders";
import type { DeliveryStatus, OrderSummary } from "@/lib/orders";
import { useSeed } from "@/lib/seed";
import type { Seed } from "@/lib/seed";
import { useMe } from "@/lib/session";
import type { Currency } from "@/lib/types";

import styles from "./delivery.module.css";

type Section = "shipments" | "settlements" | "couriers" | "returns";
const OUTCOMES: DeliveryStatus[] = ["delivered", "failed", "rescheduled", "returning", "returned", "lost"];

function isAbortError(err: unknown): boolean {
  return (err instanceof DOMException || err instanceof Error) && err.name === "AbortError";
}

export function DeliveryWorkspace({ seed }: { seed?: Seed<DeliveryShipmentsSeed> } = {}) {
  const t = useTranslations("delivery");
  const tOrders = useTranslations("orders");
  const tErrors = useTranslations();
  const locale = useLocale();
  const me = useMe();
  const initialShipments = useSeed(seed);

  const [section, setSection] = useState<Section>("shipments");
  const [loading, setLoading] = useState(() => initialShipments === undefined);
  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState<{ tone: "info" | "bad"; text: string } | null>(null);

  const loadedRef = useRef({
    shipments: initialShipments !== undefined,
    couriers: initialShipments !== undefined,
    settlements: false,
    returns: false,
  });
  const unmountAbortRef = useRef<AbortController | null>(null);

  // Data
  const [readyOrders, setReadyOrders] = useState<OrderSummary[]>(() => initialShipments?.readyOrders ?? []);
  const [shipments, setShipments] = useState<Shipment[]>(() => initialShipments?.shipments ?? []);
  const [couriers, setCouriers] = useState<Courier[]>(() => initialShipments?.couriers ?? []);
  const [summaries, setSummaries] = useState<CourierSettlementSummary[]>([]);
  const [entries, setEntries] = useState<SettlementEntry[]>([]);
  const [returnsList, setReturnsList] = useState<OrderReturn[]>([]);

  // Dispatch form state
  const [selectedCourier, setSelectedCourier] = useState("");
  const [trackingRef, setTrackingRef] = useState("");

  // New courier form
  const [courierName, setCourierName] = useState("");
  const [courierPhone, setCourierPhone] = useState("");
  const [courierFee, setCourierFee] = useState("4");
  const [courierCurrency, setCourierCurrency] = useState<Currency>("USD");

  // Remittance form
  const [remCourierId, setRemCourierId] = useState("");
  const [remKind, setRemKind] = useState<"remittance" | "adjustment" | "dispute" | "courier_fee">("remittance");
  const [remAmount, setRemAmount] = useState("");
  const [remCurrency, setRemCurrency] = useState<Currency>("USD");
  const [remRef, setRemRef] = useState("");
  const [remNote, setRemNote] = useState("");

  const canRestock = me.permissions.includes("stock.adjust");

  useEffect(() => {
    const controller = new AbortController();
    unmountAbortRef.current = controller;
    return () => {
      controller.abort();
      unmountAbortRef.current = null;
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;

    const loadSection = async () => {
      const tasks: Promise<void>[] = [];

      if (section === "shipments") {
        if (!loadedRef.current.shipments) {
          tasks.push(
            Promise.all([
              listOrders({ sales_status: "confirmed", fulfillment_status: "packed", limit: 30 }, signal),
              listShipments(undefined, signal),
            ]).then(([packed, sh]) => {
              if (signal.aborted) return;
              setReadyOrders(packed);
              setShipments(sh);
              loadedRef.current.shipments = true;
            }),
          );
        }
        if (!loadedRef.current.couriers) {
          tasks.push(
            listCouriers(signal).then((crs) => {
              if (signal.aborted) return;
              setCouriers(crs);
              loadedRef.current.couriers = true;
            }),
          );
        }
      } else if (section === "settlements") {
        if (!loadedRef.current.settlements) {
          tasks.push(
            Promise.all([
              getSettlementSummary("USD", signal),
              listSettlementEntries(undefined, signal),
            ]).then(([sums, ents]) => {
              if (signal.aborted) return;
              setSummaries(sums);
              setEntries(ents);
              loadedRef.current.settlements = true;
            }),
          );
        }
        if (!loadedRef.current.couriers) {
          tasks.push(
            listCouriers(signal).then((crs) => {
              if (signal.aborted) return;
              setCouriers(crs);
              loadedRef.current.couriers = true;
            }),
          );
        }
      } else if (section === "couriers") {
        if (!loadedRef.current.couriers) {
          tasks.push(
            listCouriers(signal).then((crs) => {
              if (signal.aborted) return;
              setCouriers(crs);
              loadedRef.current.couriers = true;
            }),
          );
        }
      } else if (section === "returns") {
        if (!loadedRef.current.returns) {
          tasks.push(
            listReturns(undefined, signal).then((rets) => {
              if (signal.aborted) return;
              setReturnsList(rets);
              loadedRef.current.returns = true;
            }),
          );
        }
      }

      if (tasks.length === 0) {
        setLoading(false);
        return;
      }

      setLoading(true);
      try {
        await Promise.all(tasks);
        if (!signal.aborted) setLoading(false);
      } catch (err) {
        if (signal.aborted || isAbortError(err)) return;
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
        setLoading(false);
      }
    };

    void loadSection();
    return () => {
      controller.abort();
    };
  }, [section, tErrors]);

  const effectiveCourierId = selectedCourier || couriers[0]?.id || "";
  const effectiveRemCourierId = remCourierId || couriers[0]?.id || "";

  const handleDispatch = async (orderId: string) => {
    if (!effectiveCourierId) return;
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      await dispatchShipment(
        { order_id: orderId, courier_id: effectiveCourierId, tracking_ref: trackingRef || null },
        crypto.randomUUID(),
      );
      setTrackingRef("");
      setBanner({ tone: "info", text: t("dispatched") });
      const [packed, sh] = await Promise.all([
        listOrders({ sales_status: "confirmed", fulfillment_status: "packed", limit: 30 }, signal),
        listShipments(undefined, signal),
      ]);
      if (!signal?.aborted) {
        setReadyOrders(packed);
        setShipments(sh);
        loadedRef.current.shipments = true;
        loadedRef.current.settlements = false;
      }
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleStatusUpdate = async (shipmentId: string, status: DeliveryStatus) => {
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      await updateShipmentStatus(shipmentId, status);
      setBanner({ tone: "info", text: t("statusUpdated") });
      const sh = await listShipments(undefined, signal);
      if (!signal?.aborted) {
        setShipments(sh);
        if (status === "delivered" || status === "returned") {
          loadedRef.current.settlements = false;
          loadedRef.current.returns = false;
        }
      }
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleCreateCourier = async () => {
    if (!courierName.trim()) return;
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      await createCourier(
        {
          name: courierName.trim(),
          phone: courierPhone.trim() || null,
          default_fee: courierFee || "0",
          currency: courierCurrency,
        },
        crypto.randomUUID(),
      );
      setCourierName("");
      setCourierPhone("");
      setBanner({ tone: "info", text: t("courierSaved") });
      const crs = await listCouriers(signal);
      if (!signal?.aborted) {
        setCouriers(crs);
        loadedRef.current.couriers = true;
      }
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleRecordRemittance = async () => {
    if (!effectiveRemCourierId || !remAmount.trim()) return;
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      await recordRemittance(
        {
          courier_id: effectiveRemCourierId,
          kind: remKind,
          amount: remAmount.trim(),
          currency: remCurrency,
          reference: remRef.trim() || null,
          note: remNote.trim() || null,
        },
        crypto.randomUUID(),
      );
      setRemAmount("");
      setRemRef("");
      setRemNote("");
      setBanner({ tone: "info", text: t("entrySaved") });
      const [sums, ents] = await Promise.all([
        getSettlementSummary("USD", signal),
        listSettlementEntries(undefined, signal),
      ]);
      if (!signal?.aborted) {
        setSummaries(sums);
        setEntries(ents);
        loadedRef.current.settlements = true;
      }
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleInspect = async (returnId: string, action: "restock" | "damaged") => {
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      await inspectReturn(returnId, action);
      setBanner({ tone: "info", text: t("returnInspected") });
      const rets = await listReturns(undefined, signal);
      if (!signal?.aborted) {
        setReturnsList(rets);
        loadedRef.current.returns = true;
      }
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  return (
    <Screen>
      <AppBar title={t("title")} />
      <ScreenBody>
        <div className={styles.stack}>
          <div className={styles.tabs} role="tablist">
            {(["shipments", "settlements", "couriers", "returns"] as Section[]).map((s) => (
              <button
                key={s}
                type="button"
                role="tab"
                aria-selected={section === s}
                className={`${styles.tabBtn} ${section === s ? styles.tabBtnOn : ""}`}
                onClick={() => setSection(s)}
              >
                {t(`tabs.${s}`)}
              </button>
            ))}
          </div>

          {banner ? <Banner tone={banner.tone}>{banner.text}</Banner> : null}
          {loading ? <Loading /> : null}

          {!loading && section === "shipments" ? (
            <>
              <Card>
                <div className={styles.row} style={{ marginBottom: 8 }}>
                  <strong>{t("readyToDispatch")}</strong>
                  <a href={manifestDownloadUrl(effectiveCourierId || undefined)} className={styles.linkBtn}>
                    {t("exportManifest")}
                  </a>
                </div>
                {couriers.length > 0 ? (
                  <div className={styles.grid2} style={{ marginBottom: 10 }}>
                    <select
                      aria-label={t("selectCourier")}
                      className={styles.select}
                      value={effectiveCourierId}
                      onChange={(e) => setSelectedCourier(e.target.value)}
                    >
                      {couriers.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                    <Field
                      label={t("trackingRef")}
                      value={trackingRef}
                      onChange={(e) => setTrackingRef(e.target.value)}
                    />
                  </div>
                ) : null}

                {readyOrders.length === 0 ? (
                  <Empty title={t("noReadyOrders")} />
                ) : (
                  readyOrders.map((o) => (
                    <div key={o.id} className={styles.itemRow}>
                      <div className={styles.row}>
                        <div>
                          <strong>{o.order_number}</strong>
                          <div className={styles.meta}>
                            {o.customer_name || o.customer_phone} ·{" "}
                            {formatAmount(o.total_cod, o.currency, locale)}
                          </div>
                        </div>
                        <Button
                          size="small"
                          onClick={() => void handleDispatch(o.id)}
                          disabled={busy || !effectiveCourierId}
                        >
                          {t("dispatch")}
                        </Button>
                      </div>
                    </div>
                  ))
                )}
              </Card>

              <Card>
                <strong>{t("activeShipments")}</strong>
                {shipments.length === 0 ? (
                  <Empty title={t("noShipments")} />
                ) : (
                  shipments.map((sh) => (
                    <div key={sh.id} className={styles.itemRow}>
                      <div className={styles.row}>
                        <strong>
                          {sh.order_number} · {sh.courier_name}
                        </strong>
                        <strong>{formatAmount(sh.cod_amount, sh.currency, locale)}</strong>
                      </div>
                      <div className={styles.meta}>
                        {sh.customer_name} · {sh.delivery_area || sh.delivery_address || "—"}
                      </div>
                      <div className={styles.row} style={{ marginTop: 6 }}>
                        <Chip tone={sh.status === "delivered" ? "ok" : sh.status === "returned" ? "bad" : "info"}>
                          {tOrders(`deliveryStatus.${sh.status}`)}
                        </Chip>
                        {sh.payment_status ? (
                          <Chip tone="neutral">{tOrders(`paymentStatus.${sh.payment_status}`)}</Chip>
                        ) : null}
                      </div>
                      <div style={{ marginTop: 8 }}>
                        <select
                          aria-label={t("updateStatus")}
                          className={styles.select}
                          value={sh.status}
                          onChange={(e) => void handleStatusUpdate(sh.id, e.target.value as DeliveryStatus)}
                          disabled={busy}
                        >
                          <option value="with_courier">{tOrders("deliveryStatus.with_courier")}</option>
                          {OUTCOMES.map((st) => (
                            <option key={st} value={st}>
                              {tOrders(`deliveryStatus.${st}`)}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>
                  ))
                )}
              </Card>
            </>
          ) : null}

          {!loading && section === "settlements" ? (
            <>
              {summaries.map((s) => (
                <Card key={s.courier_id}>
                  <strong>{s.courier_name}</strong>
                  <div className={styles.grid2} style={{ marginTop: 8 }}>
                    <div className={styles.kpi}>
                      <div className={styles.kpiLabel}>{t("collected")}</div>
                      <div className={styles.kpiVal}>{formatAmount(s.total_cod_collected, s.currency, locale)}</div>
                    </div>
                    <div className={styles.kpi}>
                      <div className={styles.kpiLabel}>{t("fees")}</div>
                      <div className={styles.kpiVal}>{formatAmount(s.total_courier_fees, s.currency, locale)}</div>
                    </div>
                    <div className={styles.kpi}>
                      <div className={styles.kpiLabel}>{t("remitted")}</div>
                      <div className={styles.kpiVal}>{formatAmount(s.total_remitted, s.currency, locale)}</div>
                    </div>
                    <div className={styles.kpi}>
                      <div className={styles.kpiLabel}>{t("outstanding")}</div>
                      <div className={styles.kpiVal}>{formatAmount(s.outstanding_receivable, s.currency, locale)}</div>
                    </div>
                  </div>
                </Card>
              ))}

              <Card>
                <strong>{t("recordRemittance")}</strong>
                <div className={styles.stack} style={{ marginTop: 8 }}>
                  <select
                    aria-label={t("selectCourier")}
                    className={styles.select}
                    value={effectiveRemCourierId}
                    onChange={(e) => setRemCourierId(e.target.value)}
                  >
                    {couriers.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                  <div className={styles.grid2}>
                    <select
                      aria-label={t("kind")}
                      className={styles.select}
                      value={remKind}
                      onChange={(e) =>
                        setRemKind(e.target.value as "remittance" | "adjustment" | "dispute" | "courier_fee")
                      }
                    >
                      <option value="remittance">{t("kinds.remittance")}</option>
                      <option value="adjustment">{t("kinds.adjustment")}</option>
                      <option value="dispute">{t("kinds.dispute")}</option>
                      <option value="courier_fee">{t("kinds.courier_fee")}</option>
                    </select>
                    <select
                      aria-label="Currency"
                      className={styles.select}
                      value={remCurrency}
                      onChange={(e) => setRemCurrency(e.target.value as Currency)}
                    >
                      <option value="USD">USD</option>
                      <option value="LBP">LBP</option>
                    </select>
                  </div>
                  <div className={styles.grid2}>
                    <Field label={t("amount")} value={remAmount} onChange={(e) => setRemAmount(e.target.value)} />
                    <Field label={t("reference")} value={remRef} onChange={(e) => setRemRef(e.target.value)} />
                  </div>
                  <Field label={t("note")} value={remNote} onChange={(e) => setRemNote(e.target.value)} />
                  <Button onClick={() => void handleRecordRemittance()} disabled={busy || !effectiveRemCourierId}>
                    {t("saveEntry")}
                  </Button>
                </div>
              </Card>

              <Card>
                <strong>{t("ledgerHistory")}</strong>
                {entries.length === 0 ? (
                  <Empty title={t("noEntries")} />
                ) : (
                  entries.map((e) => (
                    <div key={e.id} className={styles.itemRow}>
                      <div className={styles.row}>
                        <strong>
                          {e.courier_name} · {e.kind}
                        </strong>
                        <strong>{formatAmount(e.amount, e.currency, locale)}</strong>
                      </div>
                      <div className={styles.meta}>
                        {e.reference || "—"} {e.note ? `· ${e.note}` : ""}
                      </div>
                    </div>
                  ))
                )}
              </Card>
            </>
          ) : null}

          {!loading && section === "couriers" ? (
            <>
              <Card>
                <strong>{t("addCourier")}</strong>
                <div className={styles.stack} style={{ marginTop: 8 }}>
                  <Field label={t("courierName")} value={courierName} onChange={(e) => setCourierName(e.target.value)} />
                  <div className={styles.grid2}>
                    <Field label={t("courierPhone")} value={courierPhone} onChange={(e) => setCourierPhone(e.target.value)} />
                    <Field label={t("defaultFee")} value={courierFee} onChange={(e) => setCourierFee(e.target.value)} />
                  </div>
                  <select
                    aria-label="Currency"
                    className={styles.select}
                    value={courierCurrency}
                    onChange={(e) => setCourierCurrency(e.target.value as Currency)}
                  >
                    <option value="USD">USD</option>
                    <option value="LBP">LBP</option>
                  </select>
                  <Button onClick={() => void handleCreateCourier()} disabled={busy || !courierName.trim()}>
                    {t("saveCourier")}
                  </Button>
                </div>
              </Card>

              <Card>
                {couriers.length === 0 ? (
                  <Empty title={t("noCouriers")} />
                ) : (
                  couriers.map((c) => (
                    <div key={c.id} className={styles.itemRow}>
                      <div className={styles.row}>
                        <strong>{c.name}</strong>
                        <span>{formatAmount(c.default_fee, c.currency, locale)}</span>
                      </div>
                      <div className={styles.meta}>{c.phone || "—"}</div>
                    </div>
                  ))
                )}
              </Card>
            </>
          ) : null}

          {!loading && section === "returns" ? (
            <Card>
              {returnsList.length === 0 ? (
                <Empty title={t("noReturns")} />
              ) : (
                returnsList.map((r) => (
                  <div key={r.id} className={styles.itemRow}>
                    <div className={styles.row}>
                      <strong>{r.order_number}</strong>
                      <Chip tone={r.status === "quarantine" ? "warn" : "ok"}>
                        {t(`returnStatus.${r.status}`)}
                      </Chip>
                    </div>
                    <div className={styles.meta}>
                      {r.customer_name || "—"} · {r.courier_name}
                    </div>
                    {r.status === "quarantine" && canRestock ? (
                      <div className={styles.grid2} style={{ marginTop: 8 }}>
                        <Button size="small" onClick={() => void handleInspect(r.id, "restock")} disabled={busy}>
                          {t("restock")}
                        </Button>
                        <Button
                          size="small"
                          variant="danger"
                          onClick={() => void handleInspect(r.id, "damaged")}
                          disabled={busy}
                        >
                          {t("markDamaged")}
                        </Button>
                      </div>
                    ) : null}
                  </div>
                ))
              )}
            </Card>
          ) : null}
        </div>
      </ScreenBody>
    </Screen>
  );
}
