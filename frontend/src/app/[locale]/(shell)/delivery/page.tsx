import { hasLocale } from "next-intl";
import { setRequestLocale } from "next-intl/server";
import { notFound } from "next/navigation";

import { routing } from "@/i18n/routing";
import { titleFrom } from "@/lib/metadata";

import { DeliveryWorkspace } from "./DeliveryWorkspace";
import { TabGuard } from "../TabGuard";

export const generateMetadata = titleFrom("tabs.delivery");

export default async function Page({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);

  return <TabGuard tab="delivery"><DeliveryWorkspace /></TabGuard>;
}
