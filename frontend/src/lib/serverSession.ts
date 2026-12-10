// The request-scoped server-side /me and screen data (see serverMe.ts, serverData.ts). React's cache()
// makes the layout and the page share one API call per request; nothing is kept between requests or
// between people.

import { cookies } from "next/headers";
import { cache } from "react";

import type { Business } from "./business";
import type { ProductFilters, ProductPage } from "./catalog";
import { fetchServerData, isBusiness, isProductPage, isStaffList, isStoreList } from "./serverData";
import { fetchServerMe } from "./serverMe";
import type { ServerMe } from "./serverMe";
import type { Seed } from "./seed";
import type { StaffList } from "./staff";
import type { Store } from "./stores";
import type { Me } from "./types";

export const getServerMe = cache(async (): Promise<ServerMe> => {
  // Reading cookies() also makes every signed-in page dynamic: never prerendered, never shared.
  const jar = await cookies();
  return fetchServerMe(jar, { baseUrl: process.env.BOS_API_INTERNAL_URL });
});

/**
 * Checks whether the server-loaded session is ready, matches the route's language (otherwise the
 * guard moves the page first), and carries the permission the screen checks.
 */
function screenMe(session: ServerMe, locale: string, permission: string): Me | null {
  if (session.k !== "ready" || session.me.user.locale !== locale || !session.me.permissions.includes(permission)) return null;
  return session.me;
}

async function loadScreenData<T>(path: `/${string}`, valid: (body: unknown) => body is T): Promise<T | null> {
  return fetchServerData(await cookies(), path, valid, { baseUrl: process.env.BOS_API_INTERNAL_URL });
}

/**
 * Loads `/me` and the screen's first data concurrently whenever a valid session cookie exists
 * (`fetchServerData` skips the request without one). Discards the resource data if `/me` is not
 * ready, the locale mismatches, or the permission is missing.
 */
async function loadFor<T>(
  locale: string,
  permission: string,
  path: `/${string}`,
  valid: (body: unknown) => body is T,
  sessionPromise: Promise<ServerMe> = getServerMe(),
): Promise<T | null> {
  const [session, data] = await Promise.all([sessionPromise, loadScreenData(path, valid)]);
  return screenMe(session, locale, permission) ? data : null;
}

/** Wraps data loaded for this render as a seed for the screen (lib/seed.ts); null gives no seed. */
export function toSeed<T>(value: T | null): Seed<T> | undefined {
  return value === null ? undefined : { id: crypto.randomUUID(), value };
}

export const getServerStaff = cache(
  (locale: string, sessionPromise?: Promise<ServerMe>): Promise<StaffList | null> =>
    loadFor(locale, "staff.view", "/staff", isStaffList, sessionPromise),
);
export const getServerStores = cache(
  (locale: string, sessionPromise?: Promise<ServerMe>): Promise<Store[] | null> =>
    loadFor(locale, "store.view", "/stores", isStoreList, sessionPromise),
);
export const getServerBusiness = cache(
  (locale: string, sessionPromise?: Promise<ServerMe>): Promise<Business | null> =>
    loadFor(locale, "settings.manage", "/business", isBusiness, sessionPromise),
);

export type CatalogSeedPage = { filters: Omit<ProductFilters, "cursor">; page: ProductPage };

export const getServerCatalog = cache(
  async (locale: string, noPhoto: boolean, sessionPromise: Promise<ServerMe> = getServerMe()): Promise<CatalogSeedPage | null> => {
    if (!noPhoto) {
      const [session, page] = await Promise.all([sessionPromise, loadScreenData("/catalog/products", isProductPage)]);
      if (!screenMe(session, locale, "catalog.view")) return null;
      return page ? { filters: {}, page } : null;
    }
    const me = screenMe(await sessionPromise, locale, "catalog.view");
    if (!me) return null;
    const filters = me.permissions.includes("catalog.manage") ? { no_photo: true } : {};
    const page = await loadScreenData(filters.no_photo ? "/catalog/products?no_photo=true" : "/catalog/products", isProductPage);
    return page ? { filters, page } : null;
  },
);
