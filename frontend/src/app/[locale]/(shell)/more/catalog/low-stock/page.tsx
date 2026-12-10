import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { SyncServerMe } from "@/components/SessionGuard";
import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerLowStock } from "@/lib/serverLowStock";
import { getServerMe, toSeed } from "@/lib/serverSession";

import { LowStockList } from "./LowStockList";

export const generateMetadata = titleFrom("catalog.lowStock.title");

export default async function LowStockPage({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  const sessionPromise = getServerMe();
  const [session, seed] = await Promise.all([sessionPromise, getServerLowStock(locale, sessionPromise)]);
  return (
    <>
      <SyncServerMe seed={toSeed(session.k === "ready" ? session.me : null)} />
      <LowStockList seed={seed ?? { id: crypto.randomUUID(), value: null }} />
    </>
  );
}
