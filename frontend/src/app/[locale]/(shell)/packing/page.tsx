import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerPackingQueue } from "@/lib/serverOperationalScreens";
import { getServerMe, toSeed } from "@/lib/serverSession";

import { PackingWorkspace } from "./PackingWorkspace";
import { TabGuard } from "../TabGuard";

export const generateMetadata = titleFrom("tabs.packing");

export default async function Page({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  const sessionPromise = getServerMe();
  const [session, queue] = await Promise.all([sessionPromise, getServerPackingQueue(locale, sessionPromise)]);
  return (
    <TabGuard tab="packing" serverMe={toSeed(session.k === "ready" ? session.me : null)}>
      <PackingWorkspace seed={toSeed(queue)} />
    </TabGuard>
  );
}
