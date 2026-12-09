import type { AbstractIntlMessages } from "next-intl";

/**
 * Top-level namespaces shared across the app shell, guards, forms, and common UI primitives.
 * Provided once at `[locale]/layout.tsx`; route-section layouts add only their own namespaces
 * via `<ScopedMessages>` so the root HTML payload does not serialize route-specific catalogs
 * (such as `catalog`, `staff`, `stores`, `history`, `ops`, `auth`, `dev`) on every screen.
 */
export const GLOBAL_NAMESPACES = [
  "common",
  "ui",
  "errors",
  "fieldErrors",
  "shell",
  "support",
  "tabs",
  "install",
] as const;

/**
 * Picks only the requested namespaces from `messages`.
 * Supports top-level keys (e.g. `"orders"`) and dot-separated sub-paths
 * (e.g. `"catalog.lowStock.row"`) when a route only needs a small slice of a large namespace.
 */
export function pickMessages(
  messages: AbstractIntlMessages,
  namespaces: readonly string[],
): AbstractIntlMessages {
  const picked: AbstractIntlMessages = {};
  for (const ns of namespaces) {
    if (!ns.includes(".")) {
      const value = messages[ns];
      if (value !== undefined) picked[ns] = value;
      continue;
    }
    const parts = ns.split(".");
    let src: unknown = messages;
    for (const part of parts) {
      if (src && typeof src === "object" && part in src) {
        src = (src as Record<string, unknown>)[part];
      } else {
        src = undefined;
        break;
      }
    }
    if (src === undefined) continue;
    let dst = picked as Record<string, unknown>;
    for (let i = 0; i < parts.length - 1; i += 1) {
      const part = parts[i]!;
      if (!dst[part] || typeof dst[part] !== "object") dst[part] = {};
      dst = dst[part] as Record<string, unknown>;
    }
    dst[parts[parts.length - 1]!] = src;
  }
  return picked;
}
