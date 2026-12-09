import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { SyncServerMe } from "@/components/SessionGuard";
import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerMe, getServerStores, toSeed } from "@/lib/serverSession";

import { StoresList } from "./StoresList";

export const generateMetadata = titleFrom("stores.title");

export default async function StoresPage({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  // The first list comes in the HTML when the server can load it (SC-009); otherwise the screen
  // loads it in the browser as before.
  const sessionPromise = getServerMe();
  const [session, stores] = await Promise.all([sessionPromise, getServerStores(locale, sessionPromise)]);
  return (
    <>
      <SyncServerMe seed={toSeed(session.k === "ready" ? session.me : null)} />
      <StoresList initial={toSeed(stores)} />
    </>
  );
}
