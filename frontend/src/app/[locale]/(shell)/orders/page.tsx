import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerOrders } from "@/lib/serverOperationalScreens";
import { getServerMe, toSeed } from "@/lib/serverSession";

import { OrdersList } from "./OrdersList";
import { TabGuard } from "../TabGuard";

export const generateMetadata = titleFrom("tabs.orders");

export default async function Page({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  const sessionPromise = getServerMe();
  const [session, orders] = await Promise.all([sessionPromise, getServerOrders(locale, sessionPromise)]);
  return (
    <TabGuard tab="orders" serverMe={toSeed(session.k === "ready" ? session.me : null)}>
      <OrdersList seed={toSeed(orders)} />
    </TabGuard>
  );
}
