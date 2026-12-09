"use client";

import { NextIntlClientProvider, useLocale, useMessages } from "next-intl";
import type { AbstractIntlMessages } from "next-intl";
import { useMemo } from "react";
import type { ReactNode } from "react";

/**
 * Merges route-scoped translation namespaces into the parent `NextIntlClientProvider` messages
 * so nested route layouts do not re-serialize the globally shared namespaces.
 */
export function IntlNamespaceProvider({
  messages,
  children,
}: {
  messages: AbstractIntlMessages;
  children: ReactNode;
}) {
  const locale = useLocale();
  const parent = useMessages();
  const merged = useMemo(() => ({ ...parent, ...messages }), [parent, messages]);
  return (
    <NextIntlClientProvider locale={locale} messages={merged}>
      {children}
    </NextIntlClientProvider>
  );
}
