import type { ReactNode } from "react";

import { ScopedMessages } from "@/components/ScopedMessages";

const NAMESPACES = ["delivery", "orders"] as const;

export default async function DeliveryLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  return (
    <ScopedMessages locale={locale} namespaces={NAMESPACES}>
      {children}
    </ScopedMessages>
  );
}
