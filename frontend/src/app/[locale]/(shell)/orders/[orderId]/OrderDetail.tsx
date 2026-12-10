"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AppBar } from "@/components/AppBar";
import { Banner } from "@/components/Banner";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Chip } from "@/components/Chip";
import { ErrorState } from "@/components/ErrorState";
import { Field } from "@/components/Field";
import { Loading } from "@/components/Loading";
import { Screen, ScreenBody } from "@/components/Screen";
import { Link } from "@/i18n/navigation";
import { errorMessage } from "@/lib/errors";
import { formatAmount } from "@/lib/money";
import {
  amendOrder,
  buildWhatsAppConfirmation,
  cancelOrder,
  confirmOrder,
  getOrder,
  whatsAppUrl,
} from "@/lib/orders";
import type { OrderDetail as OrderDetailType } from "@/lib/orders";
import { useSeed } from "@/lib/seed";
import type { Seed } from "@/lib/seed";
import { useMe } from "@/lib/session";

import styles from "../orders.module.css";

export function OrderDetail({ orderId, seed }: { orderId: string; seed?: Seed<OrderDetailType> }) {
  const t = useTranslations("orders");
  const tSales = useTranslations("sales");
  const tErrors = useTranslations();
  const locale = useLocale();
  const me = useMe();
  const initial = useSeed(seed);
  const seededOrder = initial && initial.id.toLowerCase() === orderId.toLowerCase() ? initial : null;

  const [order, setOrder] = useState<OrderDetailType | null>(() => seededOrder);
  const [loading, setLoading] = useState(() => seededOrder === null);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ tone: "info" | "bad"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);

  // Cancel form
  const [showCancel, setShowCancel] = useState(false);
  const [cancelReason, setCancelReason] = useState("");

  // Amend form
  const [showAmend, setShowAmend] = useState(false);
  const [amendReason, setAmendReason] = useState("");
  const [amendAddress, setAmendAddress] = useState(() => seededOrder?.delivery_address ?? "");
  const [amendFee, setAmendFee] = useState(() => seededOrder?.delivery_fee ?? "");

  useEffect(() => {
    if (seededOrder !== null && refreshTick === 0) return;
    let active = true;
    getOrder(orderId)
      .then((detail) => {
        if (!active) return;
        setOrder(detail);
        setAmendAddress(detail.delivery_address ?? "");
        setAmendFee(detail.delivery_fee);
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
  }, [orderId, refreshTick, tErrors, seededOrder]);

  const reload = () => {
    setLoading(true);
    setError(null);
    setRefreshTick((n) => n + 1);
  };

  const canConfirm = me.permissions.includes("order.confirm");
  const canCancel = me.permissions.includes("order.cancel");
  const canAmend = me.permissions.includes("order.amend");

  const handleConfirm = async () => {
    if (!order) return;
    setBusy(true);
    setBanner(null);
    try {
      const confirmed = await confirmOrder(order.id, crypto.randomUUID());
      setOrder(confirmed);
      setBanner({ tone: "info", text: tSales("orderConfirmed") });
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async () => {
    if (!order || !cancelReason.trim()) return;
    setBusy(true);
    setBanner(null);
    try {
      const cancelled = await cancelOrder(order.id, cancelReason.trim());
      setOrder(cancelled);
      setShowCancel(false);
      setCancelReason("");
      setBanner({ tone: "info", text: t("cancelled") });
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  const handleAmend = async () => {
    if (!order || !amendReason.trim()) return;
    setBusy(true);
    setBanner(null);
    try {
      const amended = await amendOrder(order.id, {
        reason: amendReason.trim(),
        delivery_address: amendAddress,
        delivery_fee: amendFee,
      });
      setOrder(amended);
      setShowAmend(false);
      setAmendReason("");
      setBanner({ tone: "info", text: t("amended") });
    } catch (err) {
      setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <Screen>
        <AppBar title={t("title")} backHref="/orders" backLabel={t("backToOrders")} />
        <ScreenBody>
          <Loading />
        </ScreenBody>
      </Screen>
    );
  }

  if (error || !order) {
    return (
      <Screen>
        <AppBar title={t("title")} backHref="/orders" backLabel={t("backToOrders")} />
        <ScreenBody>
          <ErrorState message={error ?? tErrors("errors.not_found")} onRetry={reload} />
        </ScreenBody>
      </Screen>
    );
  }

  const confirmationText = buildWhatsAppConfirmation(order, locale);
  const amendable =
    order.sales_status === "confirmed" &&
    (order.fulfillment_status === "pending_pick" ||
      order.fulfillment_status === "picking" ||
      order.fulfillment_status === "exception");

  return (
    <Screen>
      <AppBar
        title={t("detailTitle", { number: order.order_number })}
        backHref="/orders"
        backLabel={t("backToOrders")}
      />
      <ScreenBody>
        <div className={styles.stack}>
          {banner ? <Banner tone={banner.tone}>{banner.text}</Banner> : null}

          <Card>
            <div className={styles.dims}>
              <div className={styles.dimBox}>
                <div className={styles.dimLabel}>{t("dimensions.sales")}</div>
                <div className={styles.dimValue}>{t(`salesStatus.${order.sales_status}`)}</div>
              </div>
              <div className={styles.dimBox}>
                <div className={styles.dimLabel}>{t("dimensions.fulfillment")}</div>
                <div className={styles.dimValue}>
                  {order.fulfillment_status ? t(`fulfillmentStatus.${order.fulfillment_status}`) : "—"}
                </div>
              </div>
              <div className={styles.dimBox}>
                <div className={styles.dimLabel}>{t("dimensions.delivery")}</div>
                <div className={styles.dimValue}>
                  {order.delivery_status ? t(`deliveryStatus.${order.delivery_status}`) : "—"}
                </div>
              </div>
              <div className={styles.dimBox}>
                <div className={styles.dimLabel}>{t("dimensions.payment")}</div>
                <div className={styles.dimValue}>
                  {order.payment_status ? t(`paymentStatus.${order.payment_status}`) : "—"}
                </div>
              </div>
            </div>
          </Card>

          <Card>
            <strong>{order.customer_name || "—"}</strong>
            <div className={styles.meta}>{order.customer_phone || "—"}</div>
            <div className={styles.meta} style={{ marginTop: 4 }}>
              {[order.delivery_address, order.delivery_area, order.delivery_landmark]
                .filter(Boolean)
                .join(" · ") || "—"}
            </div>
            {order.delivery_notes ? <div className={styles.meta}>{order.delivery_notes}</div> : null}
            <div className={styles.row} style={{ marginTop: 10 }}>
              <a
                href={whatsAppUrl(order.customer_phone, confirmationText)}
                target="_blank"
                rel="noreferrer"
                className={styles.pill}
                style={{ textDecoration: "none", display: "inline-flex", alignItems: "center" }}
              >
                {tSales("openWhatsApp")}
              </a>
            </div>
          </Card>

          <Card>
            {order.lines.map((line) => (
              <div key={line.id} className={styles.lineRow}>
                <div>
                  <strong>
                    {line.quantity}×{" "}
                    {line.is_custom
                      ? line.custom_description
                      : `${(locale === "ar" ? line.title_ar || line.title_en : line.title_en || line.title_ar) ?? line.sku}${line.variant_label ? ` (${line.variant_label})` : ""}`}
                  </strong>
                  <div className={styles.meta}>
                    {line.owning_store_name}
                    {line.sku ? ` · ${line.sku}` : ""}
                  </div>
                  {line.is_custom ? <Chip tone="neutral">{tSales("customBadge")}</Chip> : null}
                </div>
                <strong>{formatAmount(line.line_total, order.currency, locale)}</strong>
              </div>
            ))}
            <div className={styles.row} style={{ marginTop: 10 }}>
              <span>{tSales("deliveryFee")}</span>
              <span>{formatAmount(order.delivery_fee, order.currency, locale)}</span>
            </div>
            <div className={styles.row} style={{ marginTop: 6 }}>
              <strong>{tSales("totalCod")}</strong>
              <strong>{formatAmount(order.total_cod, order.currency, locale)}</strong>
            </div>
          </Card>

          {order.sales_status === "draft" ? (
            <div className={styles.stack}>
              {canConfirm ? (
                <Button onClick={() => void handleConfirm()} disabled={busy}>
                  {tSales("confirmOrder")}
                </Button>
              ) : null}
              <Link href="/sales" className={styles.pill} style={{ textAlign: "center", textDecoration: "none" }}>
                {t("resumeInSales")}
              </Link>
            </div>
          ) : null}

          {amendable && canAmend ? (
            <Card>
              {!showAmend ? (
                <Button variant="ghost" onClick={() => setShowAmend(true)}>
                  {t("amendOrder")}
                </Button>
              ) : (
                <div className={styles.stack}>
                  <Field
                    label={t("amendReason")}
                    value={amendReason}
                    onChange={(e) => setAmendReason(e.target.value)}
                  />
                  <Field
                    label={tSales("deliveryAddress")}
                    value={amendAddress}
                    onChange={(e) => setAmendAddress(e.target.value)}
                  />
                  <Field
                    label={tSales("deliveryFee")}
                    value={amendFee}
                    onChange={(e) => setAmendFee(e.target.value)}
                  />
                  <Button onClick={() => void handleAmend()} disabled={busy || !amendReason.trim()}>
                    {t("saveAmendment")}
                  </Button>
                </div>
              )}
            </Card>
          ) : null}

          {order.sales_status !== "cancelled" &&
          order.fulfillment_status !== "dispatched" &&
          canCancel ? (
            <Card>
              {!showCancel ? (
                <Button variant="danger" onClick={() => setShowCancel(true)}>
                  {t("cancelOrder")}
                </Button>
              ) : (
                <div className={styles.stack}>
                  <Field
                    label={t("cancelReason")}
                    value={cancelReason}
                    onChange={(e) => setCancelReason(e.target.value)}
                  />
                  <Button
                    variant="danger"
                    onClick={() => void handleCancel()}
                    disabled={busy || !cancelReason.trim()}
                  >
                    {t("confirmCancel")}
                  </Button>
                </div>
              )}
            </Card>
          ) : null}

          <Card>
            <strong>{t("amendmentsTitle")}</strong>
            {order.amendments.length === 0 ? (
              <p className={styles.meta}>{t("noAmendments")}</p>
            ) : (
              order.amendments.map((am) => (
                <div key={am.id} className={styles.lineRow}>
                  <div>
                    <div>{am.reason}</div>
                    <div className={styles.meta}>{am.actor_name}</div>
                  </div>
                </div>
              ))
            )}
          </Card>
        </div>
      </ScreenBody>
    </Screen>
  );
}
