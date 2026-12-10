import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { SyncServerMe } from "@/components/SessionGuard";
import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerMe, getServerStaff, getServerStores, toSeed } from "@/lib/serverSession";

import { EmployeeDetail } from "./EmployeeDetail";

export const generateMetadata = titleFrom("staff.detail.subtitle");

export default async function EmployeePage({ params }: { params: Promise<{ locale: string; userId: string }> }) {
  const { locale, userId } = await params;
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
      <EmployeeDetail userId={userId} initial={toSeed(staff)} initialStores={toSeed(stores)} />
    </>
  );
}
