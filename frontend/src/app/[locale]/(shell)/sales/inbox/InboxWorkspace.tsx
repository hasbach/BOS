"use client";

import { useCallback, useEffect, useEffectEvent, useRef, useState } from "react";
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
  retryMedia,
  saveWhatsAppConnection,
  sendChatMessage,
  simulateInboundMessage,
} from "@/lib/chat";
import type {
  CoexistenceStatus,
  WhatsAppConnection,
  WhatsAppConversationDetail,
  WhatsAppConversationSummary,
  WhatsAppMessage,
} from "@/lib/chat";
import { isApiError } from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { whatsAppUrl } from "@/lib/orders";
import { useSeed } from "@/lib/seed";
import type { Seed } from "@/lib/seed";
import { useMe } from "@/lib/session";

import styles from "./inbox.module.css";
import { MEDIA_KINDS, MessageMedia } from "./MessageMedia";

type Tab = "conversations" | "connections";
const STATUSES: CoexistenceStatus[] = ["pending", "eligible", "not_eligible", "connected"];

function isAbortError(err: unknown): boolean {
  return (err instanceof DOMException || err instanceof Error) && err.name === "AbortError";
}

/** A send that may still have reached the server: it must be repeated under the same key. */
function isNoAnswer(err: unknown): boolean {
  return !isApiError(err) || err.code === "network_error" || err.code === "unexpected_response" || err.status >= 500;
}

const LANGUAGES = [
  { code: "en_US", label: "languages.enUS" },
  { code: "en", label: "languages.en" },
  { code: "ar", label: "languages.ar" },
] as const;
const MAX_TEMPLATE_PARAMS = 10;
const MAX_PARAM_LENGTH = 1024;
const LIST_POLL_MS = 15_000;
const THREAD_POLL_MS = 5_000;

/**
 * Runs `poll` every `intervalMs` while `target` is set and the page is visible, and at once on becoming
 * visible again. Never two at a time. A failure is silent: what is on screen stays until the next try.
 */
function usePolling(
  target: string | null,
  intervalMs: number,
  poll: (target: string, signal: AbortSignal) => Promise<void>,
  dueNow?: () => boolean,
) {
  const runPoll = useEffectEvent(poll);
  const isDueNow = useEffectEvent(() => dueNow?.() ?? false);

  useEffect(() => {
    if (target === null) return;
    const controller = new AbortController();
    let inFlight = false;
    const tick = async () => {
      if (inFlight || document.visibilityState !== "visible") return;
      inFlight = true;
      try {
        await runPoll(target, controller.signal);
      } catch {
        // Background refresh only; the person did not ask for it.
      } finally {
        inFlight = false;
      }
    };
    const timer = setInterval(() => void tick(), intervalMs);
    const onVisibility = () => void tick();
    document.addEventListener("visibilitychange", onVisibility);
    if (isDueNow()) void tick();
    return () => {
      controller.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [target, intervalMs]);
}

const TEXT_TYPES = new Set<string>(["text", "template", "order_confirmation"]);

function MessageBubble({
  conversationId,
  message,
  onRetry,
}: {
  conversationId: string;
  message: WhatsAppMessage;
  onRetry: () => Promise<void>;
}) {
  const t = useTranslations("chat");
  const failed = message.delivery_status === "failed";
  // WhatsApp gave no clear answer: the message may or may not have arrived.
  const unconfirmed = message.delivery_status === "queued" && message.error_message === "no_confirmation";
  return (
    <div
      data-message-id={message.id}
      className={`${styles.bubble} ${message.direction === "inbound" ? styles.bubbleIn : styles.bubbleOut}`}
    >
      {TEXT_TYPES.has(message.message_type) ? (
        <div dir="auto">{message.body}</div>
      ) : (
        <>
          <MessageMedia conversationId={conversationId} message={message} onRetry={onRetry} />
          {message.body ? <div dir="auto">{message.body}</div> : null}
        </>
      )}
      <div className={styles.meta} style={{ marginTop: 4 }}>
        {message.template_name ? <bdi>[{message.template_name}] · </bdi> : null}
        <span className={failed ? styles.failed : unconfirmed ? styles.unconfirmed : undefined}>
          {unconfirmed ? t("notConfirmed") : t(`delivery.${message.delivery_status}`)}
        </span>
      </div>
      {unconfirmed ? <div className={`${styles.meta} ${styles.unconfirmed}`}>{t("notConfirmedHint")}</div> : null}
      {failed && message.error_message && message.error_message !== "no_confirmation" ? (
        <div className={`${styles.meta} ${styles.failed}`} dir="auto">
          {message.error_message}
        </div>
      ) : null}
    </div>
  );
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
  const [templateName, setTemplateName] = useState("");
  const [templateLanguage, setTemplateLanguage] = useState<string>(LANGUAGES[0].code);
  const [templateValues, setTemplateValues] = useState("");
  const [simText, setSimText] = useState("");

  // Connection editor state
  const [editStoreId, setEditStoreId] = useState(stores[0]?.id ?? "");
  const [phoneNumberId, setPhoneNumberId] = useState("");
  const [wabaId, setWabaId] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const [verifyToken, setVerifyToken] = useState("");
  const [coexStatus, setCoexStatus] = useState<CoexistenceStatus>("pending");
  const [connectionsReady, setConnectionsReady] = useState(false);

  const effectiveNewStoreId = newStoreId || stores[0]?.id || "";
  const effectiveEditStoreId = editStoreId || stores[0]?.id || "";

  const templateParams = templateValues
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  const templateError =
    templateParams.length > MAX_TEMPLATE_PARAMS
      ? t("tooManyValues", { max: MAX_TEMPLATE_PARAMS })
      : templateParams.some((value) => value.length > MAX_PARAM_LENGTH)
        ? t("valueTooLong", { max: MAX_PARAM_LENGTH })
        : undefined;

  // Answers can arrive late: these say what they may still be applied to.
  const openRequestRef = useRef(0);
  const activeIdRef = useRef<string | null>(null);
  const draftsForRef = useRef<string | null>(null);
  const threadVersionRef = useRef(0);
  const listVersionRef = useRef(0);
  const listStaleRef = useRef(false);
  // Per conversation: the send that got no definite answer, so that repeating it cannot deliver twice.
  const attemptsRef = useRef(new Map<string, { key: string; body: string }>());

  const showThread = (detail: WhatsAppConversationDetail) => {
    openRequestRef.current += 1;
    threadVersionRef.current += 1;
    activeIdRef.current = detail.id;
    if (draftsForRef.current !== detail.id) {
      draftsForRef.current = detail.id;
      setReplyText("");
      setTemplateName("");
      setTemplateLanguage(LANGUAGES[0].code);
      setTemplateValues("");
      setSimText("");
    }
    setActive(detail);
  };

  const closeThread = () => {
    openRequestRef.current += 1;
    activeIdRef.current = null;
    listStaleRef.current = true;
    setActive(null);
  };

  const applyConversations = (convs: WhatsAppConversationSummary[]) => {
    listVersionRef.current += 1;
    setConversations(convs);
  };

  /** Fetches the thread and the list again after something was added to a conversation. */
  const refreshAfterChange = async (convId: string, signal: AbortSignal | undefined) => {
    const [detail, convs] = await Promise.all([getConversation(convId, signal), listConversations(undefined, signal)]);
    if (signal?.aborted) return;
    applyConversations(convs);
    if (activeIdRef.current === convId) {
      threadVersionRef.current += 1;
      setActive(detail);
    }
    return detail;
  };

  usePolling(
    !active && tab === "conversations" && !loading ? "list" : null,
    LIST_POLL_MS,
    async (_, signal) => {
      const version = listVersionRef.current;
      const convs = await listConversations(undefined, signal);
      if (signal.aborted || version !== listVersionRef.current) return;
      listStaleRef.current = false;
      setConversations(convs);
    },
    () => listStaleRef.current,
  );

  usePolling(active?.id ?? null, THREAD_POLL_MS, async (convId, signal) => {
    const version = threadVersionRef.current;
    const detail = await getConversation(convId, signal);
    if (signal.aborted || version !== threadVersionRef.current) return;
    setActive(detail);
  });

  const activeId = active?.id ?? null;
  const newestMessage = active?.messages[active.messages.length - 1];
  const newestMessageId = newestMessage?.id;
  const newestMediaStatus = newestMessage?.media?.status;
  const threadRef = useRef<HTMLDivElement>(null);
  const seenRef = useRef<{ thread: string; message: string | undefined; media: string | undefined } | null>(null);

  useEffect(() => {
    if (activeId === null) {
      seenRef.current = null;
      return;
    }
    const seen = seenRef.current;
    seenRef.current = { thread: activeId, message: newestMessageId, media: newestMediaStatus };
    const sameNewest = seen?.thread === activeId && seen.message === newestMessageId;
    if (sameNewest && seen.media === newestMediaStatus) return;
    const bubbles = Array.from(threadRef.current?.querySelectorAll<HTMLElement>("[data-message-id]") ?? []);
    const newest = bubbles[bubbles.length - 1];
    if (!newest) return;
    if (sameNewest) {
      // Its file arrived and made it taller: follow only a reader who is still at it.
      if (newest.getBoundingClientRect().top >= window.innerHeight) return;
    } else if (seen?.thread === activeId) {
      // What was newest is below the screen: the person scrolled up to read, so leave them there.
      const previous = bubbles.find((bubble) => bubble.dataset.messageId === seen.message);
      if (previous && previous.getBoundingClientRect().bottom > window.innerHeight) return;
    }
    newest.scrollIntoView?.({ block: "nearest" });
  }, [activeId, newestMessageId, newestMediaStatus]);

  const hydrateForm = useCallback((storeId: string, conns: WhatsAppConnection[]) => {
    const saved = conns.find((c) => c.store_id === storeId);
    setPhoneNumberId(saved?.phone_number_id ?? "");
    setWabaId(saved?.waba_id ?? "");
    setCoexStatus(saved?.coexistence_status ?? "pending");
    setAccessToken("");
    setVerifyToken("");
  }, []);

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
        hydrateForm(effectiveEditStoreId, conns);
        connectionsLoadedRef.current = true;
        setConnectionsReady(true);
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
  }, [canManage, tab, tErrors, effectiveEditStoreId, hydrateForm]);

  const openThread = async (convId: string) => {
    setBusy(true);
    setBanner(null);
    const request = ++openRequestRef.current;
    const signal = unmountAbortRef.current?.signal;
    try {
      const detail = await getConversation(convId, signal);
      if (!signal?.aborted && request === openRequestRef.current) showThread(detail);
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
    const request = ++openRequestRef.current;
    const signal = unmountAbortRef.current?.signal;
    try {
      const conv = await openConversation({
        store_id: effectiveNewStoreId,
        customer_phone: newPhone.trim(),
        customer_name: newName.trim() || null,
      });
      setNewPhone("");
      setNewName("");
      if (request === openRequestRef.current) showThread(conv);
      const convs = await listConversations(undefined, signal);
      if (!signal?.aborted) applyConversations(convs);
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleSend = async (asTemplate: boolean) => {
    if (!active) return;
    if (asTemplate ? !templateName.trim() || templateError : !replyText.trim()) return;
    const convId = active.id;
    setBusy(true);
    setBanner(null);
    threadVersionRef.current += 1;
    const signal = unmountAbortRef.current?.signal;
    const payload: Parameters<typeof sendChatMessage>[1] = asTemplate
      ? {
          message_type: "template",
          template_name: templateName.trim(),
          template_language: templateLanguage,
          template_params: templateParams,
        }
      : { message_type: "text", body: replyText.trim() };
    const serialised = JSON.stringify(payload);
    let attempt = attemptsRef.current.get(convId);
    if (attempt?.body !== serialised) {
      attempt = { key: crypto.randomUUID(), body: serialised };
      attemptsRef.current.set(convId, attempt);
    }
    // Text changed while the send was in flight is not what was sent, so it stays.
    const clearDraft = () => {
      if (draftsForRef.current !== convId) return;
      if (asTemplate) setTemplateValues((now) => (now === templateValues ? "" : now));
      else setReplyText((now) => (now === replyText ? "" : now));
    };
    const showError = (err: unknown) => {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    };
    try {
      let sentId: string;
      try {
        sentId = (await sendChatMessage(convId, payload, attempt.key)).id;
        attemptsRef.current.delete(convId);
      } catch (err) {
        showError(err);
        if (!isNoAnswer(err)) attemptsRef.current.delete(convId);
        // It may have gone through: show it if so, without replacing the banner.
        else if (!signal?.aborted) await refreshAfterChange(convId, signal).catch(() => undefined);
        return;
      }
      try {
        const detail = await refreshAfterChange(convId, signal);
        // A failed send keeps what was typed so it can be tried again.
        if (detail?.messages.find((m) => m.id === sentId)?.delivery_status !== "failed") clearDraft();
      } catch (err) {
        // The message is saved, so sending the draft again would repeat it.
        clearDraft();
        showError(err);
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleRetryMedia = async (convId: string, messageId: string) => {
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    // The answer may come after the person has moved to another chat.
    const gone = () => signal?.aborted || activeIdRef.current !== convId;
    try {
      const { status } = await retryMedia(convId, messageId);
      if (gone()) return;
      // A poll already on its way still says "failed".
      threadVersionRef.current += 1;
      setActive(
        (now) =>
          now && {
            ...now,
            messages: now.messages.map((m) =>
              m.id === messageId && m.media ? { ...m, media: { ...m.media, status } } : m,
            ),
          },
      );
    } catch (err) {
      if (!gone() && !isAbortError(err)) setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
    }
  };

  const handleSimulateInbound = async () => {
    if (!active || !simText.trim()) return;
    const convId = active.id;
    setBusy(true);
    setBanner(null);
    threadVersionRef.current += 1;
    const signal = unmountAbortRef.current?.signal;
    try {
      await simulateInboundMessage(convId, simText.trim());
      if (draftsForRef.current === convId) setSimText("");
      await refreshAfterChange(convId, signal);
    } catch (err) {
      if (!signal?.aborted && !isAbortError(err)) {
        setBanner({ tone: "bad", text: errorMessage(tErrors, err) });
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  };

  const handleSaveConnection = async (sandbox = false) => {
    if (!effectiveEditStoreId || !connectionsReady) return;
    setBusy(true);
    setBanner(null);
    const signal = unmountAbortRef.current?.signal;
    try {
      const sandboxId = `sandbox-${effectiveEditStoreId.slice(0, 8)}`;
      // A blank token is left out so the saved one stays.
      const token = accessToken.trim();
      const verify = verifyToken.trim() || (sandbox ? "bos-dev-verify" : "");
      await saveWhatsAppConnection({
        store_id: effectiveEditStoreId,
        phone_number_id: sandbox ? sandboxId : phoneNumberId.trim() || null,
        waba_id: sandbox ? "sandbox-waba" : wabaId.trim() || null,
        ...(token && !sandbox ? { access_token: token } : {}),
        ...(verify ? { webhook_verify_token: verify } : {}),
        coexistence_status: sandbox ? "connected" : coexStatus,
        is_active: true,
      });
      if (sandbox) {
        setPhoneNumberId(sandboxId);
        setWabaId("sandbox-waba");
        setCoexStatus("connected");
      }
      setAccessToken("");
      setVerifyToken("");
      setBanner({ tone: "info", text: t("connectionSaved") });
      // Refreshes the cards only; the form keeps what the person has in it.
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
              <Button variant="ghost" size="small" onClick={closeThread}>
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
                <a
                  className={styles.fallbackLink}
                  href={whatsAppUrl(active.customer_phone, "")}
                  target="_blank"
                  rel="noreferrer"
                >
                  {tSales("openWhatsApp")}
                </a>
              </Banner>
            ) : null}

            <Card>
              <div className={styles.thread} ref={threadRef}>
                {active.has_older_messages ? <p className={styles.olderNote}>{t("olderHidden")}</p> : null}
                {active.messages.length === 0 ? (
                  <Empty title={t("noMessages")} />
                ) : (
                  active.messages.map((m) => (
                    <MessageBubble
                      key={m.id}
                      conversationId={active.id}
                      message={m}
                      onRetry={() => handleRetryMedia(active.id, m.id)}
                    />
                  ))
                )}
              </div>
            </Card>

            <Card>
              <div className={styles.stack}>
                {active.window_open ? (
                  <>
                    <Field
                      label={t("messagePlaceholder")}
                      value={replyText}
                      onChange={(e) => setReplyText(e.target.value)}
                    />
                    <Button
                      onClick={() => void handleSend(false)}
                      disabled={busy || !replyText.trim() || !active.store_connected}
                    >
                      {t("send")}
                    </Button>
                  </>
                ) : (
                  <>
                    <Field
                      label={t("templateName")}
                      value={templateName}
                      onChange={(e) => setTemplateName(e.target.value)}
                    />
                    <div className={styles.labelled}>
                      <label htmlFor="template-language" className={styles.label}>
                        {t("templateLanguage")}
                      </label>
                      <select
                        id="template-language"
                        className={styles.select}
                        value={templateLanguage}
                        onChange={(e) => setTemplateLanguage(e.target.value)}
                      >
                        {LANGUAGES.map((language) => (
                          <option key={language.code} value={language.code}>
                            {t(language.label)}
                          </option>
                        ))}
                      </select>
                    </div>
                    <Field
                      multiline
                      rows={3}
                      dir="auto"
                      label={t("templateValues")}
                      helper={t("templateValuesHint")}
                      error={templateError}
                      value={templateValues}
                      onChange={(e) => setTemplateValues(e.target.value)}
                    />
                    <Button
                      onClick={() => void handleSend(true)}
                      disabled={busy || !templateName.trim() || !!templateError || !active.store_connected}
                    >
                      {t("sendTemplate")}
                    </Button>
                  </>
                )}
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
                conversations.map((c) => {
                  const kind = MEDIA_KINDS.find((k) => k === c.last_message_type);
                  return (
                    <Card key={c.id}>
                      <button
                        type="button"
                        className={styles.convBtn}
                        onClick={() => void openThread(c.id)}
                      >
                        <div className={styles.row}>
                          <strong>{c.customer_name || c.customer_phone}</strong>
                          {c.unread_count > 0 ? <Chip tone="info">{t("unread", { count: c.unread_count })}</Chip> : null}
                          <Chip tone={c.window_open ? "ok" : "warn"}>
                            {c.window_open ? t("windowOpen") : t("windowExpired")}
                          </Chip>
                        </div>
                        <div className={styles.meta} style={{ marginTop: 4 }}>
                          {c.store_name} · {c.customer_phone}
                        </div>
                        {kind || c.last_message_preview ? (
                          <div className={styles.meta} style={{ marginTop: 4 }}>
                            {kind ? t(`media.kinds.${kind}`) : null}
                            {kind && c.last_message_preview ? " · " : null}
                            {c.last_message_preview ? <bdi>{c.last_message_preview}</bdi> : null}
                          </div>
                        ) : null}
                      </button>
                    </Card>
                  );
                })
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
                <fieldset className={`${styles.stack} ${styles.fieldset}`} disabled={!connectionsReady || busy}>
                  <select
                    aria-label={tSales("sourceStore")}
                    className={styles.select}
                    value={effectiveEditStoreId}
                    onChange={(e) => {
                      setEditStoreId(e.target.value);
                      hydrateForm(e.target.value, connections);
                    }}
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
                  <Button onClick={() => void handleSaveConnection(false)}>
                    {t("saveConnection")}
                  </Button>
                  {process.env.NODE_ENV === "development" && (
                    <Button variant="ghost" onClick={() => void handleSaveConnection(true)}>
                      {t("enableSandbox")}
                    </Button>
                  )}
                </fieldset>
              </Card>
            </>
          ) : null}
        </div>
      </ScreenBody>
    </Screen>
  );
}
