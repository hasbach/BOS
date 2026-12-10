import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { SyncServerMe } from "@/components/SessionGuard";
import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";
import { getServerReportSummary } from "@/lib/serverOperationalScreens";
import { getServerMe, toSeed } from "@/lib/serverSession";

import { ReportsView } from "./ReportsView";

export const generateMetadata = titleFrom("reports.title");

export default async function Page({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  const sessionPromise = getServerMe();
  const [session, report] = await Promise.all([sessionPromise, getServerReportSummary(locale, sessionPromise)]);
  return (
    <>
      <SyncServerMe seed={toSeed(session.k === "ready" ? session.me : null)} />
      <ReportsView seed={toSeed(report)} />
    </>
  );
}
