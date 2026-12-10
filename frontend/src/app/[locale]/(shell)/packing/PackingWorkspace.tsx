"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AppBar } from "@/components/AppBar";
import { Banner } from "@/components/Banner";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Chip } from "@/components/Chip";
import { Empty } from "@/components/Empty";
import { ErrorState } from "@/components/ErrorState";
import { Field } from "@/components/Field";
import { Loading } from "@/components/Loading";
import { Screen, ScreenBody } from "@/components/Screen";
import { errorMessage } from "@/lib/errors";
import {
  checkPickLine,
  flagPackingException,
  getPicklist,
  listPackingQueue,
  markOrderPacked,
  startPicking,
} from "@/lib/fulfillment";
import type { PackingQueueItem, Picklist } from "@/lib/fulfillment";
import { useSeed } from "@/lib/seed";
import type { Seed } from "@/lib/seed";

import styles from "./packing.module.css";

export function PackingWorkspace({ seed }: { seed?: Seed<PackingQueueItem[]> } = {}) {
  const t = useTranslations("packing");
  const tOrders = useTranslations("orders");
  const tErrors = useTranslations();
  const locale = useLocale();
  const initialQueue = useSeed(seed);

  const [queue, setQueue] = useState<PackingQueueItem[]>(() => initialQueue ?? []);
  const [loading, setLoading] = useState(() => initialQueue === undefined);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  const [active, setActive] = useState<Picklist | null>(null);
  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState<{ tone: "info" | "bad"; text: string } | null>(null);
  const [exceptionNote, setExceptionNote] = useState("");
  const [showException, setShowException] = useState(false);
  const [overrideReason, setOverrideReason] = useState("");

  useEffect(() => {
    if (initialQueue !== undefined && tick === 0) return;
    let mounted = true;
    listPackingQueue()
      .then((items) => {
        if (!mounted) return;
        setQueue(items);
        setError(null);
        setLoading(false);
      })
      .catch((err) => {
        if (!mounted) return;
        setError(errorMessage(tErrors, err));
        setLoading(false);
      });
    return () => {
      mounted = false;
    };
  }, [tick, tErrors, initialQueue]);

  const reloadQueue = () => {
    setLoading(true);
    setTick((n) => n + 1);
  };

  const openOrder = async (orderId: string) => {
    setBusy(true);
    setBanner(null);
    try {
      const pl = await getPicklist(orderId);
      setActive(pl);
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const handleStart = async () => {
    if (!active) return;
    setBusy(true);
    setBanner(null);
    try {
      setActive(await startPicking(active.order_id));
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const handleToggleLine = async (orderLineId: string, requiredQty: number, verified: boolean) => {
    if (!active) return;
    setBusy(true);
    setBanner(null);
    try {
      setActive(await checkPickLine(active.order_id, orderLineId, verified ? 0 : requiredQty));
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const handleException = async () => {
    if (!active || !exceptionNote.trim()) return;
    setBusy(true);
    setBanner(null);
    try {
      setActive(await flagPackingException(active.order_id, exceptionNote.trim()));
      setShowException(false);
      setExceptionNote("");
      setBanner({ tone: "info", text: t("exceptionSaved") });
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const handleMarkPacked = async () => {
    if (!active) return;
    setBusy(true);
    setBanner(null);
    try {
      await markOrderPacked(active.order_id, overrideReason.trim() || undefined);
      setActive(null);
      setOverrideReason("");
      setBanner({ tone: "info", text: t("packedDone") });
      reloadQueue();
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  if (active) {
    return (
      <Screen>
        <AppBar title={active.order_number} />
        <ScreenBody>
          <div className={styles.stack}>
            <Button variant="ghost" onClick={() => setActive(null)}>
              {t("backToQueue")}
            </Button>

            {banner ? <Banner tone={banner.tone}>{banner.text}</Banner> : null}

            <Card>
              <div className={styles.row}>
                <strong>{active.customer_name || "—"}</strong>
                <Chip tone={active.fulfillment_status === "exception" ? "bad" : "info"}>
                  {tOrders(`fulfillmentStatus.${active.fulfillment_status}`)}
                </Chip>
              </div>
              <div className={styles.meta}>
                {active.source_store_name} · {active.delivery_area || active.delivery_address || "—"}
              </div>
              {active.exception_note ? (
                <div style={{ marginTop: 8 }}>
                  <Banner tone="warn">{active.exception_note}</Banner>
                </div>
              ) : null}
              {active.fulfillment_status === "pending_pick" ? (
                <div style={{ marginTop: 10 }}>
                  <Button onClick={() => void handleStart()} disabled={busy}>
                    {t("startPicking")}
                  </Button>
                </div>
              ) : null}
            </Card>

            <Card>
              {active.lines.map((line) => {
                const title = line.is_custom
                  ? line.custom_description
                  : `${(locale === "ar" ? line.title_ar || line.title_en : line.title_en || line.title_ar) ?? line.sku}${line.variant_label ? ` (${line.variant_label})` : ""}`;
                return (
                  <div key={line.order_line_id} className={styles.pickLine}>
                    <div>
                      <strong>
                        {line.required_quantity}× {title}
                      </strong>
                      <div className={styles.meta}>
                        {line.owning_store_name}
                        {line.sku ? ` · ${line.sku}` : ""}
                      </div>
                    </div>
                    <button
                      type="button"
                      className={`${styles.checkBtn} ${line.verified ? styles.checkBtnOn : ""}`}
                      onClick={() =>
                        void handleToggleLine(line.order_line_id, line.required_quantity, line.verified)
                      }
                      disabled={busy}
                    >
                      {line.verified ? `✓ ${t("verified")}` : t("markVerified")}
                    </button>
                  </div>
                );
              })}
            </Card>

            <Card>
              <div className={styles.stack}>
                {!active.all_verified ? (
                  <Field
                    label={t("overrideReason")}
                    value={overrideReason}
                    onChange={(e) => setOverrideReason(e.target.value)}
                  />
                ) : null}
                <Button onClick={() => void handleMarkPacked()} disabled={busy}>
                  {t("markPacked")}
                </Button>
                {!showException ? (
                  <Button variant="danger" onClick={() => setShowException(true)} disabled={busy}>
                    {t("flagException")}
                  </Button>
                ) : (
                  <>
                    <Field
                      label={t("exceptionPlaceholder")}
                      value={exceptionNote}
                      onChange={(e) => setExceptionNote(e.target.value)}
                    />
                    <Button
                      variant="danger"
                      onClick={() => void handleException()}
                      disabled={busy || !exceptionNote.trim()}
                    >
                      {t("sendException")}
                    </Button>
                  </>
                )}
              </div>
            </Card>
          </div>
        </ScreenBody>
      </Screen>
    );
  }

  return (
    <Screen>
      <AppBar title={t("title")} />
      <ScreenBody>
        <div className={styles.stack}>
          {banner ? <Banner tone={banner.tone}>{banner.text}</Banner> : null}
          {loading ? (
            <Loading />
          ) : error ? (
            <ErrorState message={error} onRetry={reloadQueue} />
          ) : queue.length === 0 ? (
            <Empty title={t("queueEmpty")} />
          ) : (
            queue.map((item) => (
              <Card key={item.order_id}>
                <div className={styles.row}>
                  <div>
                    <strong>{item.order_number}</strong>
                    <div className={styles.meta}>
                      {item.customer_name || item.source_store_name} ·{" "}
                      {t("unitsCount", { count: item.total_units })} ·{" "}
                      {tOrders("storesCount", { count: item.store_count })}
                    </div>
                  </div>
                  <Button size="small" onClick={() => void openOrder(item.order_id)} disabled={busy}>
                    {t("openPicklist")}
                  </Button>
                </div>
                <div style={{ marginTop: 8 }}>
                  <Chip tone={item.fulfillment_status === "exception" ? "bad" : "info"}>
                    {tOrders(`fulfillmentStatus.${item.fulfillment_status}`)}
                  </Chip>
                </div>
              </Card>
            ))
          )}
        </div>
      </ScreenBody>
    </Screen>
  );
}
