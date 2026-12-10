"use client";

import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AppBar } from "@/components/AppBar";
import { Card } from "@/components/Card";
import { Empty } from "@/components/Empty";
import { ErrorState } from "@/components/ErrorState";
import { Loading } from "@/components/Loading";
import { Screen, ScreenBody } from "@/components/Screen";
import { errorMessage } from "@/lib/errors";
import { getReportSummary, ordersReportCsvUrl } from "@/lib/fulfillment";
import type { ReportSummary } from "@/lib/fulfillment";
import { formatAmount } from "@/lib/money";
import { useSeed } from "@/lib/seed";
import type { Seed } from "@/lib/seed";
import type { Currency } from "@/lib/types";

import styles from "../../delivery/delivery.module.css";

export function ReportsView({ seed }: { seed?: Seed<ReportSummary> } = {}) {
  const t = useTranslations("reports");
  const tErrors = useTranslations();
  const locale = useLocale();
  const initialReport = useSeed(seed);

  const [currency, setCurrency] = useState<Currency>(() => initialReport?.currency ?? "USD");
  const [data, setData] = useState<ReportSummary | null>(() => initialReport ?? null);
  const [loading, setLoading] = useState(() => initialReport === undefined);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const hasChangedCurrencyRef = useRef(false);

  useEffect(() => {
    if (
      initialReport !== undefined &&
      !hasChangedCurrencyRef.current &&
      currency === initialReport.currency &&
      tick === 0
    ) {
      return;
    }
    let active = true;
    getReportSummary({ currency })
      .then((res) => {
        if (!active) return;
        setData(res);
        setError(null);
        setLoading(false);
      })
      .catch((err) => {
        if (!active) return;
        setError(errorMessage(tErrors, err));
        setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [currency, tick, tErrors, initialReport]);

  return (
    <Screen>
      <AppBar title={t("title")} backHref="/more" backLabel={t("title")} />
      <ScreenBody>
        <div className={styles.stack}>
          <div className={styles.row}>
            <select
              aria-label="Currency"
              className={styles.select}
              style={{ width: "auto" }}
              value={currency}
              onChange={(e) => {
                hasChangedCurrencyRef.current = true;
                setLoading(true);
                setCurrency(e.target.value as Currency);
              }}
            >
              <option value="USD">USD</option>
              <option value="LBP">LBP</option>
            </select>
            <a href={ordersReportCsvUrl()} className={styles.linkBtn}>
              {t("downloadCsv")}
            </a>
          </div>

          {loading ? (
            <Loading />
          ) : error || !data ? (
            <ErrorState message={error ?? tErrors("errors.internal_error")} onRetry={() => setTick((n) => n + 1)} />
          ) : (
            <>
              <Card>
                <div className={styles.grid2}>
                  <div className={styles.kpi}>
                    <div className={styles.kpiLabel}>
                      {t("ordered")} ({data.ordered_count})
                    </div>
                    <div className={styles.kpiVal}>
                      {formatAmount(data.ordered_amount, data.currency, locale)}
                    </div>
                  </div>
                  <div className={styles.kpi}>
                    <div className={styles.kpiLabel}>
                      {t("dispatched")} ({data.dispatched_count})
                    </div>
                    <div className={styles.kpiVal}>
                      {formatAmount(data.dispatched_amount, data.currency, locale)}
                    </div>
                  </div>
                  <div className={styles.kpi}>
                    <div className={styles.kpiLabel}>
                      {t("delivered")} ({data.delivered_count})
                    </div>
                    <div className={styles.kpiVal}>
                      {formatAmount(data.delivered_amount, data.currency, locale)}
                    </div>
                  </div>
                  <div className={styles.kpi}>
                    <div className={styles.kpiLabel}>{t("courierCollected")}</div>
                    <div className={styles.kpiVal}>
                      {formatAmount(data.courier_collected_amount, data.currency, locale)}
                    </div>
                  </div>
                  <div className={styles.kpi}>
                    <div className={styles.kpiLabel}>{t("merchantRemitted")}</div>
                    <div className={styles.kpiVal}>
                      {formatAmount(data.merchant_remitted_amount, data.currency, locale)}
                    </div>
                  </div>
                  <div className={styles.kpi}>
                    <div className={styles.kpiLabel}>{t("outstanding")}</div>
                    <div className={styles.kpiVal}>
                      {formatAmount(data.outstanding_receivable, data.currency, locale)}
                    </div>
                  </div>
                </div>
                <p className={styles.meta} style={{ marginTop: 10 }}>
                  {t("cancelled")}: {data.cancelled_count} · {t("returned")}: {data.returned_count}
                </p>
                <p className={styles.meta}>{t("masterCountNote")}</p>
              </Card>

              <Card>
                <strong>{t("byStore")}</strong>
                {data.by_store.length === 0 ? (
                  <Empty title={t("noStoreData")} />
                ) : (
                  data.by_store.map((s) => (
                    <div key={s.store_id} className={styles.itemRow}>
                      <div className={styles.row}>
                        <strong>{s.store_name}</strong>
                        <strong>{formatAmount(s.merchandise_total, data.currency, locale)}</strong>
                      </div>
                      <div className={styles.meta}>
                        {s.order_count} {t("ordered")}
                      </div>
                    </div>
                  ))
                )}
              </Card>
            </>
          )}
        </div>
      </ScreenBody>
    </Screen>
  );
}
