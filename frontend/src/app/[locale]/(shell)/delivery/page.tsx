import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerDeliveryShipments } from "@/lib/serverOperationalScreens";
import { getServerMe, toSeed } from "@/lib/serverSession";

import { DeliveryWorkspace } from "./DeliveryWorkspace";
import { TabGuard } from "../TabGuard";

export const generateMetadata = titleFrom("tabs.delivery");

export default async function Page({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  const sessionPromise = getServerMe();
  const [session, shipmentsSeed] = await Promise.all([
    sessionPromise,
    getServerDeliveryShipments(locale, sessionPromise),
  ]);
  return (
    <TabGuard tab="delivery" serverMe={toSeed(session.k === "ready" ? session.me : null)}>
      <DeliveryWorkspace seed={toSeed(shipmentsSeed)} />
    </TabGuard>
  );
}
