import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { SyncServerMe } from "@/components/SessionGuard";
import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerCatalog, getServerMe, toSeed } from "@/lib/serverSession";

import { CatalogList } from "./CatalogList";

export const generateMetadata = titleFrom("catalog.title");

export default async function CatalogPage({ params, searchParams }: { params: Promise<{ locale: string }>; searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const { locale } = await params;

  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  // `?no_photo=1` opens the list with the no-photo filter on (the import result's Add photos).
  const initialNoPhoto = (await searchParams).no_photo === "1";
  const sessionPromise = getServerMe();
  const [session, initial] = await Promise.all([sessionPromise, getServerCatalog(locale, initialNoPhoto, sessionPromise)]);
  // Identify this render even when the list needs to fall back to a browser fetch.
  return (
    <>
      <SyncServerMe seed={toSeed(session.k === "ready" ? session.me : null)} />
      <CatalogList initialNoPhoto={initialNoPhoto} initial={{ id: crypto.randomUUID(), value: initial }} />
    </>
  );
}
