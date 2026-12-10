"use client";

import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AppBar } from "@/components/AppBar";
import { Card } from "@/components/Card";
import { Chip } from "@/components/Chip";
import { Empty } from "@/components/Empty";
import { ErrorState } from "@/components/ErrorState";
import { Field } from "@/components/Field";
import { Loading } from "@/components/Loading";
import { Screen, ScreenBody } from "@/components/Screen";
import { useMeStores } from "@/components/StoresProvider";
import { Link } from "@/i18n/navigation";
import { errorMessage } from "@/lib/errors";
import { formatAmount } from "@/lib/money";
import { listOrders } from "@/lib/orders";
import type { OrderSummary, SalesStatus } from "@/lib/orders";
import { useSeed } from "@/lib/seed";
import type { Seed } from "@/lib/seed";

import styles from "./orders.module.css";

const STATUS_FILTERS: Array<SalesStatus | "all"> = ["all", "draft", "confirmed", "cancelled"];
const SEARCH_DEBOUNCE_MS = 250;

function isAbortError(err: unknown): boolean {
  return (err instanceof DOMException || err instanceof Error) && err.name === "AbortError";
}

function toneForSales(status: SalesStatus): "ok" | "warn" | "bad" | "neutral" {
  if (status === "confirmed") return "ok";
  if (status === "cancelled") return "bad";
  return "warn";
}

export function OrdersList({ seed }: { seed?: Seed<OrderSummary[]> } = {}) {
  const t = useTranslations("orders");
  const tErrors = useTranslations();
  const locale = useLocale();
  const stores = useMeStores();
  const initialOrders = useSeed(seed);

  const [q, setQ] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [salesFilter, setSalesFilter] = useState<SalesStatus | "all">("all");
  const [storeFilter, setStoreFilter] = useState("");
  const [orders, setOrders] = useState<OrderSummary[]>(() => initialOrders ?? []);
  const [loading, setLoading] = useState(() => initialOrders === undefined);
  const [error, setError] = useState<string | null>(null);
  const hasInteractedRef = useRef(false);

  const [refreshTick, setRefreshTick] = useState(0);

  useEffect(() => {
    const trimmed = q.trim();
    if (trimmed === debouncedQ) return;
    hasInteractedRef.current = true;
    const timer = setTimeout(() => setDebouncedQ(trimmed), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [q, debouncedQ]);

  useEffect(() => {
    if (
      initialOrders !== undefined &&
      !hasInteractedRef.current &&
      debouncedQ === "" &&
      salesFilter === "all" &&
      storeFilter === "" &&
      refreshTick === 0
    ) {
      return;
    }
    const controller = new AbortController();
    listOrders(
      {
        q: debouncedQ || undefined,
        sales_status: salesFilter === "all" ? undefined : salesFilter,
        store_id: storeFilter || undefined,
        limit: 40,
      },
      controller.signal,
    )
      .then((list) => {
        if (controller.signal.aborted) return;
        setOrders(list);
        setError(null);
        setLoading(false);
      })
      .catch((err) => {
        if (controller.signal.aborted || isAbortError(err)) return;
        setError(errorMessage(tErrors, err));
        setLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [debouncedQ, salesFilter, storeFilter, refreshTick, tErrors, initialOrders]);

  const reload = () => {
    hasInteractedRef.current = true;
    setLoading(true);
    setError(null);
    setRefreshTick((n) => n + 1);
  };

  return (
    <Screen>
      <AppBar title={t("title")} />
      <ScreenBody>
        <div className={styles.stack}>
          <Field
            label={t("searchPlaceholder")}
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />

          <div className={styles.pillRow} role="group" aria-label={t("dimensions.sales")}>
            {STATUS_FILTERS.map((s) => (
              <button
                key={s}
                type="button"
                className={`${styles.pill} ${salesFilter === s ? styles.pillOn : ""}`}
                onClick={() => {
                  hasInteractedRef.current = true;
                  setSalesFilter(s);
                }}
              >
                {s === "all" ? t("allStatuses") : t(`salesStatus.${s}`)}
              </button>
            ))}
          </div>

          {stores.length > 1 ? (
            <select
              aria-label={t("allStores")}
              className={styles.select}
              value={storeFilter}
              onChange={(e) => {
                hasInteractedRef.current = true;
                setStoreFilter(e.target.value);
              }}
            >
              <option value="">{t("allStores")}</option>
              {stores.map((st) => (
                <option key={st.id} value={st.id}>
                  {st.name}
                </option>
              ))}
            </select>
          ) : null}

          {loading ? (
            <Loading />
          ) : error ? (
            <ErrorState message={error} onRetry={reload} />
          ) : orders.length === 0 ? (
            <Empty title={t("empty")} />
          ) : (
            <div className={styles.stack}>
              {orders.map((order) => (
                <Link key={order.id} href={`/orders/${order.id}`} className={styles.orderLink}>
                  <Card>
                    <div className={styles.row}>
                      <strong>{order.order_number}</strong>
                      <strong>{formatAmount(order.total_cod, order.currency, locale)}</strong>
                    </div>
                    <div className={styles.meta} style={{ marginTop: 4 }}>
                      {order.customer_name || order.customer_phone || order.source_store_name} ·{" "}
                      {t("linesCount", { count: order.line_count })} ·{" "}
                      {t("storesCount", { count: order.store_count })}
                    </div>
                    <div className={styles.chips} style={{ marginTop: 8 }}>
                      <Chip tone={toneForSales(order.sales_status)}>
                        {t(`salesStatus.${order.sales_status}`)}
                      </Chip>
                      {order.fulfillment_status ? (
                        <Chip tone="info">
                          {t(`fulfillmentStatus.${order.fulfillment_status}`)}
                        </Chip>
                      ) : null}
                      {order.delivery_status ? (
                        <Chip tone="neutral">
                          {t(`deliveryStatus.${order.delivery_status}`)}
                        </Chip>
                      ) : null}
                      {order.payment_status ? (
                        <Chip tone="neutral">
                          {t(`paymentStatus.${order.payment_status}`)}
                        </Chip>
                      ) : null}
                    </div>
                  </Card>
                </Link>
              ))}
            </div>
          )}
        </div>
      </ScreenBody>
    </Screen>
  );
}
