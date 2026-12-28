"use client";

import { useState } from "react";
import type { CSSProperties } from "react";
import { useFormatter, useTranslations } from "next-intl";

import { Button } from "@/components/Button";
import { mediaUrl } from "@/lib/chat";
import type { WhatsAppMessage } from "@/lib/chat";

import styles from "./inbox.module.css";

/** The message types that are more than their text. */
export const MEDIA_KINDS = [
  "image",
  "sticker",
  "audio",
  "video",
  "document",
  "location",
  "contacts",
  "unsupported",
] as const;

type Retry = () => Promise<void>;

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null;
const text = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value : null);
const within = (value: unknown, limit: number): value is number =>
  typeof value === "number" && Math.abs(value) <= limit;

/** A tel: link gets digits and a leading plus only; anything else is shown as plain text. */
function telHref(phone: string): string | null {
  if (!/^\+?[\d\s().-]*\d[\d\s().-]*$/.test(phone.trim())) return null;
  return `tel:${phone.trim().startsWith("+") ? "+" : ""}${phone.replace(/\D/g, "")}`;
}

function Note({ children }: { children: string }) {
  return <div className={styles.meta}>{children}</div>;
}

function Unsupported() {
  const t = useTranslations("chat.media");
  return <Note>{t("unsupported")}</Note>;
}

function FailedDownload({ onRetry }: { onRetry: Retry }) {
  const t = useTranslations("chat.media");
  const [retrying, setRetrying] = useState(false);
  const retry = async () => {
    setRetrying(true);
    await onRetry();
    setRetrying(false);
  };
  return (
    <div className={styles.media}>
      <Note>{t("failed")}</Note>
      <Button variant="ghost" size="small" loading={retrying} onClick={() => void retry()}>
        {t("tryAgain")}
      </Button>
    </div>
  );
}

/** Width over height, so the space is held before the file arrives. */
function ratioStyle(width: number | null, height: number | null, fallback: number): CSSProperties {
  return { "--ratio": width && height && width > 0 && height > 0 ? width / height : fallback } as CSSProperties;
}

function Picture({ url, alt, message }: { url: string; alt: string; message: WhatsAppMessage }) {
  const t = useTranslations("chat.media");
  const [broken, setBroken] = useState(false);
  const { width = null, height = null } = message.media ?? {};
  if (broken) {
    return (
      <div className={styles.media}>
        <Note>{t("failed")}</Note>
        <Button variant="ghost" size="small" onClick={() => setBroken(false)}>
          {t("tryAgain")}
        </Button>
      </div>
    );
  }
  return (
    <a
      className={`${styles.picture} ${message.message_type === "sticker" ? styles.sticker : ""}`}
      style={ratioStyle(width, height, 1)}
      href={url}
      target="_blank"
      rel="noopener noreferrer"
    >
      {/* eslint-disable-next-line @next/next/no-img-element -- a private file behind the session, already resized */}
      <img
        src={url}
        alt={alt}
        width={width ?? undefined}
        height={height ?? undefined}
        loading="lazy"
        onError={() => setBroken(true)}
      />
    </a>
  );
}

function FileMessage({
  conversationId,
  message,
  onRetry,
}: {
  conversationId: string;
  message: WhatsAppMessage;
  onRetry: Retry;
}) {
  const t = useTranslations("chat.media");
  const format = useFormatter();
  const { media, message_type: kind } = message;

  switch (media?.status) {
    case "pending":
      return <Note>{t("downloading")}</Note>;
    case "failed":
      return <FailedDownload onRetry={onRetry} />;
    case "expired":
      return <Note>{t("expired")}</Note>;
    case "too_large":
      return <Note>{t("tooLarge")}</Note>;
    case "ready":
      break;
    default:
      return <Unsupported />;
  }

  const url = mediaUrl(conversationId, message.id);
  if (kind === "image" || kind === "sticker") {
    return <Picture url={url} alt={message.body || t(`kinds.${kind}`)} message={message} />;
  }
  const download = (
    <a className={styles.linkBtn} href={mediaUrl(conversationId, message.id, true)} download>
      {t("download")}
    </a>
  );
  if (kind === "audio") {
    return (
      <div className={styles.media}>
        <audio className={styles.audio} controls preload="none" src={url} aria-label={t("kinds.audio")} />
        {download}
      </div>
    );
  }
  if (kind === "video") {
    return (
      <div className={styles.media}>
        <video
          className={styles.video}
          style={ratioStyle(media.width, media.height, 16 / 9)}
          controls
          playsInline
          preload="metadata"
          src={url}
          aria-label={t("kinds.video")}
        />
        {download}
      </div>
    );
  }
  const { size } = media;
  const large = size !== null && size >= 1024 * 1024;
  return (
    <div className={styles.media}>
      <strong dir="auto">{media.filename || t("kinds.document")}</strong>
      {size !== null ? (
        <Note>
          {format.number(large ? size / (1024 * 1024) : Math.max(1, size / 1024), {
            style: "unit",
            unit: large ? "megabyte" : "kilobyte",
            maximumFractionDigits: large ? 1 : 0,
          })}
        </Note>
      ) : null}
      {download}
    </div>
  );
}

function Location({ details }: { details: unknown }) {
  const t = useTranslations("chat.media");
  if (!isRecord(details) || !within(details.latitude, 90) || !within(details.longitude, 180)) return <Unsupported />;
  const name = text(details.name);
  const address = text(details.address);
  return (
    <div className={styles.media}>
      <strong dir="auto">{name ?? t("kinds.location")}</strong>
      {address ? <div dir="auto">{address}</div> : null}
      <a
        className={styles.linkBtn}
        href={`https://www.google.com/maps?q=${details.latitude},${details.longitude}`}
        target="_blank"
        rel="noopener noreferrer"
      >
        {t("openMap")}
      </a>
    </div>
  );
}

function Contacts({ details }: { details: unknown }) {
  const list = isRecord(details) && Array.isArray(details.contacts) ? details.contacts : [];
  const contacts = list.filter(isRecord).flatMap((contact) => {
    const name = text(contact.name);
    const phones = Array.isArray(contact.phones) ? contact.phones.map(text).filter((p) => p !== null) : [];
    return name || phones.length ? [{ name, phones }] : [];
  });
  if (contacts.length === 0) return <Unsupported />;
  return (
    <div className={styles.media}>
      {contacts.map((contact, i) => (
        <div key={i}>
          {contact.name ? <strong dir="auto">{contact.name}</strong> : null}
          {contact.phones.map((phone, j) => {
            const href = telHref(phone);
            return (
              <div key={j}>
                {href ? (
                  <a className={styles.fallbackLink} href={href}>
                    <bdi dir="ltr">{phone}</bdi>
                  </a>
                ) : (
                  <bdi dir="ltr">{phone}</bdi>
                )}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

/** What a message holds besides its text. */
export function MessageMedia(props: { conversationId: string; message: WhatsAppMessage; onRetry: Retry }) {
  switch (props.message.message_type) {
    case "image":
    case "sticker":
    case "audio":
    case "video":
    case "document":
      return <FileMessage {...props} />;
    case "location":
      return <Location details={props.message.details} />;
    case "contacts":
      return <Contacts details={props.message.details} />;
    default:
      return <Unsupported />;
  }
}
