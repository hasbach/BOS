import { getMessages } from "next-intl/server";
import type { ReactNode } from "react";

import { IntlNamespaceProvider } from "@/components/IntlNamespaceProvider";
import { pickMessages } from "@/i18n/messages";

/** Server wrapper that serializes only the requested message namespaces for a route subtree. */
export async function ScopedMessages({
  locale,
  namespaces,
  children,
}: {
  locale?: string;
  namespaces: readonly string[];
  children: ReactNode;
}) {
  const messages = await getMessages(locale ? { locale } : undefined);
  return (
    <IntlNamespaceProvider messages={pickMessages(messages, namespaces)}>
      {children}
    </IntlNamespaceProvider>
  );
}
