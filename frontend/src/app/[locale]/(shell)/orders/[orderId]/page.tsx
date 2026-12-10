import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { SyncServerMe } from "@/components/SessionGuard";
import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerOrderDetail } from "@/lib/serverOperationalScreens";
import { getServerMe, toSeed } from "@/lib/serverSession";

import { OrderDetail } from "./OrderDetail";

export const generateMetadata = titleFrom("tabs.orders");

export default async function Page({
  params,
}: {
  params: Promise<{ locale: string; orderId: string }>;
}) {
  const { locale, orderId } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  const sessionPromise = getServerMe();
  const [session, order] = await Promise.all([sessionPromise, getServerOrderDetail(locale, orderId, sessionPromise)]);
  return (
    <>
      <SyncServerMe seed={toSeed(session.k === "ready" ? session.me : null)} />
      <OrderDetail orderId={orderId} seed={toSeed(order)} />
    </>
  );
}
