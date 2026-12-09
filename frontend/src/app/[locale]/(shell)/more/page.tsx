import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { ScopedMessages } from "@/components/ScopedMessages";
import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";

import { MoreMenu } from "./MoreMenu";

export const generateMetadata = titleFrom("more.title");

export default async function MorePage({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  return (
    <ScopedMessages locale={locale} namespaces={["more", "staff.role", "reports.title"]}>
      <MoreMenu />
    </ScopedMessages>
  );
}
