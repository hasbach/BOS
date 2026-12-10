import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerInbox } from "@/lib/serverOperationalScreens";
import { getServerMe, toSeed } from "@/lib/serverSession";

import { InboxWorkspace } from "./InboxWorkspace";
import { TabGuard } from "../../TabGuard";

export const generateMetadata = titleFrom("chat.title");

export default async function Page({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  const sessionPromise = getServerMe();
  const [session, conversations] = await Promise.all([sessionPromise, getServerInbox(locale, sessionPromise)]);
  return (
    <TabGuard tab="sales" serverMe={toSeed(session.k === "ready" ? session.me : null)}>
      <InboxWorkspace seed={toSeed(conversations)} />
    </TabGuard>
  );
}
