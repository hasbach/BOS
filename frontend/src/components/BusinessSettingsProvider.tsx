"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import { api } from "@/lib/api";
import type { Business } from "@/lib/business";

export interface BusinessSettings {
  /** LBP for 1 USD, or null until loaded (or when it could not be loaded: then nothing approximate is shown). */
  rate: string | null;
  lowDefault: number | null;
}

const EMPTY: BusinessSettings = { rate: null, lowDefault: null };

function toSettings(business: Business): BusinessSettings {
  return {
    rate: business.usd_lbp_rate ?? null,
    lowDefault: typeof business.low_stock_default === "number" ? business.low_stock_default : null,
  };
}

interface BusinessSettingsStore {
  settings: BusinessSettings;
  ensureLoaded: () => void;
  update: (business: Business) => void;
  invalidate: () => void;
}

const BusinessSettingsContext = createContext<BusinessSettingsStore | null>(null);

/**
 * Lazy shell-scoped cache and in-flight deduplication for GET /business (exchange rate and
 * low-stock default). Does not fetch until a screen reads `useBusinessSettings()`, keeps the
 * answer across soft navigations inside the shell, and is updated/invalidated on SettingsForm save.
 */
export function BusinessSettingsProvider({ children }: { children: ReactNode }) {
  const [settings, setSettings] = useState<BusinessSettings>(EMPTY);
  const loadedRef = useRef(false);
  const inFlightRef = useRef<Promise<void> | null>(null);
  const generationRef = useRef(0);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const ensureLoaded = useCallback(() => {
    if (loadedRef.current || inFlightRef.current) return;
    const gen = generationRef.current;
    const promise = api
      .get<Business>("/business")
      .then(
        (business) => {
          if (!mountedRef.current || generationRef.current !== gen) return;
          loadedRef.current = true;
          setSettings(toSettings(business));
        },
        () => undefined,
      )
      .finally(() => {
        if (inFlightRef.current === promise) inFlightRef.current = null;
      });
    inFlightRef.current = promise;
  }, []);

  const update = useCallback((business: Business) => {
    generationRef.current += 1;
    loadedRef.current = true;
    inFlightRef.current = null;
    setSettings(toSettings(business));
  }, []);

  const invalidate = useCallback(() => {
    generationRef.current += 1;
    loadedRef.current = false;
    inFlightRef.current = null;
  }, []);

  const store = useMemo<BusinessSettingsStore>(
    () => ({ settings, ensureLoaded, update, invalidate }),
    [settings, ensureLoaded, update, invalidate],
  );

  return <BusinessSettingsContext.Provider value={store}>{children}</BusinessSettingsContext.Provider>;
}

/**
 * The exchange rate and low-stock default from GET /business, for the "≈" amounts and the
 * "business default" wording. Inside the shell, the answer is cached and deduplicated across
 * screens; outside the shell (isolated tests), it falls back to a local fetch.
 */
export function useBusinessSettings(): BusinessSettings {
  const store = useContext(BusinessSettingsContext);
  const [local, setLocal] = useState<BusinessSettings>(EMPTY);

  useEffect(() => {
    if (store) {
      store.ensureLoaded();
      return;
    }
    const controller = new AbortController();
    api.get<Business>("/business", { signal: controller.signal }).then(
      (business) => setLocal(toSettings(business)),
      () => undefined,
    );
    return () => controller.abort();
  }, [store]);

  return store ? store.settings : local;
}

/** Updates or invalidates the shell's cached business settings after SettingsForm saves. */
export function useBusinessSettingsActions() {
  const store = useContext(BusinessSettingsContext);
  return {
    update: (business: Business) => store?.update(business),
    invalidate: () => store?.invalidate(),
  };
}
