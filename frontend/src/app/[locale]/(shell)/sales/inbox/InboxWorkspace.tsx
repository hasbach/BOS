"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { AppBar } from "@/components/AppBar";
import { Banner } from "@/components/Banner";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Chip } from "@/components/Chip";
import { Empty } from "@/components/Empty";
import { Field } from "@/components/Field";
import { Loading } from "@/components/Loading";
import { Screen, ScreenBody } from "@/components/Screen";
import { useMeStores } from "@/components/StoresProvider";
import { Link } from "@/i18n/navigation";
import {
  getConversation,
  listConversations,
  listWhatsAppConnections,
  openConversation,
  saveWhatsAppConnection,
  sendChatMessage,
  simulateInboundMessage,
} from "@/lib/chat";
import type {
  CoexistenceStatus,
  WhatsAppConnection,
  WhatsAppConversationDetail,
  WhatsAppConversationSummary,
} from "@/lib/chat";
import { errorMessage } from "@/lib/errors";
import { whatsAppUrl } from "@/lib/orders";
import { useSeed } from "@/lib/seed";
import type { Seed } from "@/lib/seed";
import { useMe } from "@/lib/session";

import styles from "./inbox.module.css";

type Tab = "conversations" | "connections";
const STATUSES: CoexistenceStatus[] = ["pending", "eligible", "not_eligible", "connected"];

function isAbortError(err: unknown): boolean {
  return (err instanceof DOMException || err instanceof Error) && err.name === "AbortError";
}

export function InboxWorkspace({ seed }: { seed?: Seed<WhatsAppConversationSummary[]> } = {}) {
  const t = useTranslations("chat");
  const tSales = useTranslations("sales");
  const tErrors = useTranslations();
  const me = useMe();
  const stores = useMeStores();
  const initialConversations = useSeed(seed);

  const canManage = me.permissions.includes("store.manage");
  const [tab, setTab] = useState<Tab>("conversations");
  const [loading, setLoading] = useState(() => initialConversations === undefined);
  const [connectionsLoading, setConnectionsLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState<{ tone: "info" | "bad" | "warn"; text: string } | null>(null);

  const connectionsLoadedRef = useRef(false);
  const unmountAbortRef = useRef<AbortController | null>(null);

  const [conversations, setConversations] = useState<WhatsAppConversationSummary[]>(() => initialConversations ?? []);
  const [connections, setConnections] = useState<WhatsAppConnection[]>([]);
  const [active, setActive] = useState<WhatsAppConversationDetail | null>(null);

  // New chat form
  const [newStoreId, setNewStoreId] = useState(stores[0]?.id ?? "");
  const [newPhone, setNewPhone] = useState("");
  const [newName, setNewName] = useState("");

  // Composer state
  const [replyText, setReplyText] = useState("");
  const [templateName, setTemplateName] = useState("order_update");
  const [simText, setSimText] = useState("");

  // Connection editor state
  const [editStoreId, setEditStoreId] = useState(stores[0]?.id ?? "");
  const [phoneNumberId, setPhoneNumberId] = useState("");
  const [wabaId, setWabaId] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const [verifyToken, setVerifyToken] = useState("");
  const [coexStatus, setCoexStatus] = useState<CoexistenceStatus>("pending");

  const effectiveNewStoreId = newStoreId || stores[0]?.id || "";
  const effectiveEditStoreId = editStoreId || stores[0]?.id || "";

  useEffect(() => {
    const controller = new AbortController();
    unmountAbortRef.current = controller;
    return () => {
      controller.abort();
      unmountAbortRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (initialConversations !== undefined) return;
    const controller = new AbortController();
    listConversations(undefined, controller.signal)
      .then((convs) => {
        if (controller.signal.aborted) return;
        setConversations(convs);
        setLoading(false);
      })
      .catch((err) => {
        if (controller.signal.aborted || isAbortError(err)) return;
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
        setLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [tErrors, initialConversations]);

  useEffect(() => {
    if (!canManage || tab !== "connections" || connectionsLoadedRef.current) return;
    const controller = new AbortController();
    const loadConnections = async () => {
      setConnectionsLoading(true);
      try {
        const conns = await listWhatsAppConnections(controller.signal);
        if (controller.signal.aborted) return;
        setConnections(conns);
        connectionsLoadedRef.current = true;
        setConnectionsLoading(false);
      } catch (err) {
        if (controller.signal.aborted || isAbortError(err)) return;
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
        setConnectionsLoading(false);
      }
    };
    void loadConnections();
    return () => {
      controller.abort();
    };
  }, [canManage, tab, tErrors]);

  const openThread = async (convId: string) => {
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      const detail = await getConversation(convId, signal);
      if (!signal?.aborted) setActive(detail);
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleNewChat = async () => {
    if (!effectiveNewStoreId || !newPhone.trim()) return;
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      const conv = await openConversation({
        store_id: effectiveNewStoreId,
        customer_phone: newPhone.trim(),
        customer_name: newName.trim() || null,
      });
      setNewPhone("");
      setNewName("");
      setActive(conv);
      const convs = await listConversations(undefined, signal);
      if (!signal?.aborted) setConversations(convs);
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleSend = async (asTemplate: boolean) => {
    if (!active || !replyText.trim()) return;
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      await sendChatMessage(
        active.id,
        {
          message_type: asTemplate ? "template" : "text",
          body: replyText.trim(),
          template_name: asTemplate ? templateName.trim() : null,
        },
        crypto.randomUUID(),
      );
      setReplyText("");
      const [detail, convs] = await Promise.all([
        getConversation(active.id, signal),
        listConversations(undefined, signal),
      ]);
      if (!signal?.aborted) {
        setActive(detail);
        setConversations(convs);
      }
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleSimulateInbound = async () => {
    if (!active || !simText.trim()) return;
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      await simulateInboundMessage(active.id, simText.trim());
      setSimText("");
      const [detail, convs] = await Promise.all([
        getConversation(active.id, signal),
        listConversations(undefined, signal),
      ]);
      if (!signal?.aborted) {
        setActive(detail);
        setConversations(convs);
      }
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleSaveConnection = async (sandbox = false) => {
    if (!effectiveEditStoreId) return;
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      await saveWhatsAppConnection({
        store_id: effectiveEditStoreId,
        phone_number_id: sandbox ? `sandbox-${effectiveEditStoreId.slice(0, 8)}` : phoneNumberId.trim() || null,
        waba_id: sandbox ? "sandbox-waba" : wabaId.trim() || null,
        access_token: sandbox ? null : accessToken.trim() || null,
        webhook_verify_token: verifyToken.trim() || "bos-dev-verify",
        coexistence_status: sandbox ? "connected" : coexStatus,
        is_active: true,
      });
      setAccessToken("");
      setBanner({ tone: "info", text: t("connectionSaved") });
      const conns = await listWhatsAppConnections(signal);
      if (!signal?.aborted) {
        setConnections(conns);
        connectionsLoadedRef.current = true;
      }
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  if (active) {
    const orderParams = new URLSearchParams({
      source_store_id: active.store_id,
      customer_phone: active.customer_phone,
      ...(active.customer_name ? { customer_name: active.customer_name } : {}),
    }).toString();

    return (
      <Screen>
        <AppBar title={active.customer_name || active.customer_phone} />
        <ScreenBody>
          <div className={styles.stack}>
            <div className={styles.row}>
              <Button variant="ghost" size="small" onClick={() => setActive(null)}>
                {t("backToInbox")}
              </Button>
              <Link href={`/sales?${orderParams}`} className={styles.linkBtn}>
                {t("createOrder")}
              </Link>
            </div>

            <div className={styles.row}>
              <span className={styles.meta}>
                {active.store_name} · {active.customer_phone}
              </span>
              <Chip tone={active.window_open ? "ok" : "warn"}>
                {active.window_open ? t("windowOpen") : t("windowExpired")}
              </Chip>
            </div>

            {banner ? <Banner tone={banner.tone}>{banner.text}</Banner> : null}

            {!active.store_connected ? (
              <Banner tone="warn">
                {t("notConnected")}{" "}
                <a href={whatsAppUrl(active.customer_phone, "")} target="_blank" rel="noreferrer">
                  {tSales("openWhatsApp")}
                </a>
              </Banner>
            ) : null}

            <Card>
              <div className={styles.thread}>
                {active.messages.length === 0 ? (
                  <Empty title={t("noConversations")} />
                ) : (
                  active.messages.map((m) => (
                    <div
                      key={m.id}
                      className={`${styles.bubble} ${m.direction === "inbound" ? styles.bubbleIn : styles.bubbleOut}`}
                    >
                      <div>{m.body}</div>
                      <div className={styles.meta} style={{ marginTop: 4 }}>
                        {m.template_name ? `[${m.template_name}] · ` : ""}
                        {m.delivery_status}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </Card>

            <Card>
              <div className={styles.stack}>
                {!active.window_open ? (
                  <Field
                    label={t("templateName")}
                    value={templateName}
                    onChange={(e) => setTemplateName(e.target.value)}
                  />
                ) : null}
                <Field
                  label={t("messagePlaceholder")}
                  value={replyText}
                  onChange={(e) => setReplyText(e.target.value)}
                />
                <Button
                  onClick={() => void handleSend(!active.window_open)}
                  disabled={busy || !replyText.trim() || !active.store_connected}
                >
                  {active.window_open ? t("send") : t("sendTemplate")}
                </Button>
              </div>
            </Card>

            {process.env.NODE_ENV === "development" && (
              <Card>
                <strong className={styles.meta}>{t("simulateInbound")}</strong>
                <div className={styles.stack} style={{ marginTop: 6 }}>
                  <Field
                    label={t("simulatePlaceholder")}
                    value={simText}
                    onChange={(e) => setSimText(e.target.value)}
                  />
                  <Button
                    variant="ghost"
                    size="small"
                    onClick={() => void handleSimulateInbound()}
                    disabled={busy || !simText.trim()}
                  >
                    {t("simulateSend")}
                  </Button>
                </div>
              </Card>
            )}
          </div>
        </ScreenBody>
      </Screen>
    );
  }

  return (
    <Screen>
      <AppBar title={t("title")} backHref="/sales" backLabel={tSales("title")} />
      <ScreenBody>
        <div className={styles.stack}>
          {canManage ? (
            <div className={styles.tabs} role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={tab === "conversations"}
                className={`${styles.tabBtn} ${tab === "conversations" ? styles.tabBtnOn : ""}`}
                onClick={() => setTab("conversations")}
              >
                {t("tabs.conversations")}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === "connections"}
                className={`${styles.tabBtn} ${tab === "connections" ? styles.tabBtnOn : ""}`}
                onClick={() => setTab("connections")}
              >
                {t("tabs.connections")}
              </button>
            </div>
          ) : null}

          {banner ? <Banner tone={banner.tone}>{banner.text}</Banner> : null}
          {loading || (tab === "connections" && connectionsLoading) ? <Loading /> : null}

          {!loading && tab === "conversations" ? (
            <>
              <Card>
                <strong>{t("newChat")}</strong>
                <div className={styles.stack} style={{ marginTop: 8 }}>
                  <select
                    aria-label={tSales("sourceStore")}
                    className={styles.select}
                    value={effectiveNewStoreId}
                    onChange={(e) => setNewStoreId(e.target.value)}
                  >
                    {stores.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                  <Field
                    label={tSales("customerPhone")}
                    value={newPhone}
                    onChange={(e) => setNewPhone(e.target.value)}
                  />
                  <Field
                    label={tSales("customerName")}
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                  />
                  <Button onClick={() => void handleNewChat()} disabled={busy || !newPhone.trim()}>
                    {t("startChat")}
                  </Button>
                </div>
              </Card>

              {conversations.length === 0 ? (
                <Empty title={t("noConversations")} />
              ) : (
                conversations.map((c) => (
                  <Card key={c.id}>
                    <button
                      type="button"
                      className={styles.convBtn}
                      onClick={() => void openThread(c.id)}
                    >
                      <div className={styles.row}>
                        <strong>{c.customer_name || c.customer_phone}</strong>
                        <Chip tone={c.window_open ? "ok" : "warn"}>
                          {c.window_open ? t("windowOpen") : t("windowExpired")}
                        </Chip>
                      </div>
                      <div className={styles.meta} style={{ marginTop: 4 }}>
                        {c.store_name} · {c.customer_phone}
                      </div>
                      {c.last_message_preview ? (
                        <div className={styles.meta} style={{ marginTop: 4 }}>
                          {c.last_message_preview}
                        </div>
                      ) : null}
                    </button>
                  </Card>
                ))
              )}
            </>
          ) : null}

          {!loading && !connectionsLoading && tab === "connections" && canManage ? (
            <>
              {connections.map((c) => (
                <Card key={c.store_id}>
                  <div className={styles.row}>
                    <strong>{c.store_name}</strong>
                    <Chip tone={c.coexistence_status === "connected" ? "ok" : "neutral"}>
                      {t(`statuses.${c.coexistence_status}`)}
                    </Chip>
                  </div>
                  <div className={styles.meta} style={{ marginTop: 4 }}>
                    {c.display_phone || "—"} {c.phone_number_id ? `· ID: ${c.phone_number_id}` : ""}
                    {c.has_token ? ` · ${t("tokenSaved")}` : ""}
                  </div>
                </Card>
              ))}

              <Card>
                <div className={styles.stack}>
                  <select
                    aria-label={tSales("sourceStore")}
                    className={styles.select}
                    value={effectiveEditStoreId}
                    onChange={(e) => setEditStoreId(e.target.value)}
                  >
                    {stores.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label={t("coexistenceStatus")}
                    className={styles.select}
                    value={coexStatus}
                    onChange={(e) => setCoexStatus(e.target.value as CoexistenceStatus)}
                  >
                    {STATUSES.map((st) => (
                      <option key={st} value={st}>
                        {t(`statuses.${st}`)}
                      </option>
                    ))}
                  </select>
                  <Field
                    label={t("phoneNumberId")}
                    value={phoneNumberId}
                    onChange={(e) => setPhoneNumberId(e.target.value)}
                  />
                  <Field label={t("wabaId")} value={wabaId} onChange={(e) => setWabaId(e.target.value)} />
                  <Field
                    label={t("accessToken")}
                    type="password"
                    value={accessToken}
                    onChange={(e) => setAccessToken(e.target.value)}
                  />
                  <Field
                    label={t("verifyToken")}
                    value={verifyToken}
                    onChange={(e) => setVerifyToken(e.target.value)}
                  />
                  <Button onClick={() => void handleSaveConnection(false)} disabled={busy}>
                    {t("saveConnection")}
                  </Button>
                  {process.env.NODE_ENV === "development" && (
                    <Button variant="ghost" onClick={() => void handleSaveConnection(true)} disabled={busy}>
                      {t("enableSandbox")}
                    </Button>
                  )}
                </div>
              </Card>
            </>
          ) : null}
        </div>
      </ScreenBody>
    </Screen>
  );
}
