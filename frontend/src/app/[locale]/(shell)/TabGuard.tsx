"use client";

import { useEffect } from "react";
import type { ReactNode } from "react";

import { Loading } from "@/components/Loading";
import { SyncServerMe } from "@/components/SessionGuard";
import { useRouter } from "@/i18n/navigation";
import type { Seed } from "@/lib/seed";
import { useMe } from "@/lib/session";
import { isTabKey, tabPath } from "@/lib/tabs";
import type { Me } from "@/lib/types";

type GuardedTab = "sales" | "packing" | "delivery" | "orders";

/**
 * Shows a tab's screen only to people who have that tab. Anyone else who opens its address
 * is sent to their own start tab (or More), the same as the tab bar would offer them.
 */
export function TabGuard({ tab, serverMe, children }: { tab: GuardedTab; serverMe?: Seed<Me>; children: ReactNode }) {
  const router = useRouter();
  const me = useMe();
  const allowed = me.tabs.includes(tab);

  useEffect(() => {
    if (!allowed) router.replace(isTabKey(me.start_tab) ? tabPath(me.start_tab) : "/more");
  }, [allowed, me.start_tab, router]);

  return (
    <>
      {serverMe ? <SyncServerMe seed={serverMe} /> : null}
      {allowed ? children : <Loading />}
    </>
  );
}
