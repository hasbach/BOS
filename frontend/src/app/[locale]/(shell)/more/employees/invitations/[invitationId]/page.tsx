import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { SyncServerMe } from "@/components/SessionGuard";
import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerMe, getServerStaff, getServerStores, toSeed } from "@/lib/serverSession";

import { InvitationDetail } from "./InvitationDetail";

export const generateMetadata = titleFrom("staff.invitation.subtitle");

export default async function InvitationPage({ params }: { params: Promise<{ locale: string; invitationId: string }> }) {
  const { locale, invitationId } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  const sessionPromise = getServerMe();
  const [session, staff, stores] = await Promise.all([
    sessionPromise,
    getServerStaff(locale, sessionPromise),
    getServerStores(locale, sessionPromise),
  ]);
  return (
    <>
      <SyncServerMe seed={toSeed(session.k === "ready" ? session.me : null)} />
      <InvitationDetail invitationId={invitationId} initial={toSeed(staff)} initialStores={toSeed(stores)} />
    </>
  );
}
