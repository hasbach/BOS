import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerLowStockShortcut } from "@/lib/serverLowStock";
import { getServerMe, toSeed } from "@/lib/serverSession";

import { LowStockRow } from "./LowStockRow";
import { SalesWorkspace } from "./SalesWorkspace";
import { TabGuard } from "../TabGuard";

export const generateMetadata = titleFrom("tabs.sales");

export default async function Page({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  // Owners and managers start here; the low-stock row is theirs only (screen 157).
  const sessionPromise = getServerMe();
  const [session, seed] = await Promise.all([sessionPromise, getServerLowStockShortcut(locale, sessionPromise)]);
  return (
    <TabGuard tab="sales" serverMe={toSeed(session.k === "ready" ? session.me : null)}>
      <SalesWorkspace top={<LowStockRow key={seed?.id ?? crypto.randomUUID()} seed={seed} />} />
    </TabGuard>
  );
}
