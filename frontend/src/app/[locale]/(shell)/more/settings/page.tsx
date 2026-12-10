import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { SyncServerMe } from "@/components/SessionGuard";
import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerBusiness, getServerMe, toSeed } from "@/lib/serverSession";

import { SettingsForm } from "./SettingsForm";

export const generateMetadata = titleFrom("settings.title");

export default async function SettingsPage({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  // The saved settings come in the HTML when the server can load them (SC-009); otherwise the screen
  // loads them in the browser as before.
  const sessionPromise = getServerMe();
  const [session, business] = await Promise.all([sessionPromise, getServerBusiness(locale, sessionPromise)]);
  return (
    <>
      <SyncServerMe seed={toSeed(session.k === "ready" ? session.me : null)} />
      <SettingsForm initial={toSeed(business)} />
    </>
  );
}
