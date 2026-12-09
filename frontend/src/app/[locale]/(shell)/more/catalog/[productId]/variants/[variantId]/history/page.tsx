import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { SyncServerMe } from "@/components/SessionGuard";
import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerStockHistory } from "@/lib/serverCatalogScreens";
import { getServerMe, toSeed } from "@/lib/serverSession";

import { StockHistory } from "./StockHistory";

export const generateMetadata = titleFrom("catalog.history.title");

export default async function StockHistoryPage({ params }: { params: Promise<{ locale: string; productId: string; variantId: string }> }) {
  const { locale, productId, variantId } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);
  const sessionPromise = getServerMe();
  const [session, seed] = await Promise.all([sessionPromise, getServerStockHistory(locale, productId, variantId, sessionPromise)]);
  return (
    <>
      <SyncServerMe seed={toSeed(session.k === "ready" ? session.me : null)} />
      <StockHistory key={seed?.id ?? crypto.randomUUID()} productId={productId} variantId={variantId} seed={seed} />
    </>
  );
}
