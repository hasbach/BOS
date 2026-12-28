// Official WhatsApp Cloud API Inbox client (M3.5).

import { api } from "./api";

export type CoexistenceStatus = "pending" | "eligible" | "not_eligible" | "connected";

export interface WhatsAppConnection {
  id: string | null;
  store_id: string;
  store_name: string;
  display_phone: string | null;
  phone_number_id: string | null;
  waba_id: string | null;
  coexistence_status: CoexistenceStatus;
  is_active: boolean;
  has_token: boolean;
  has_verify_token: boolean;
  updated_at: string | null;
}

export interface WhatsAppConversationSummary {
  id: string;
  store_id: string;
  store_name: string;
  customer_id: string | null;
  customer_phone: string;
  customer_name: string | null;
  status: "open" | "closed";
  window_open: boolean;
  window_expires_at: string | null;
  last_inbound_at: string | null;
  last_message_at: string;
  last_message_preview: string | null;
  /** Missing from an older server, null for a conversation not written to since. */
  last_message_type?: string | null;
  unread_count: number;
  store_connected: boolean;
}

export type MediaStatus = "pending" | "ready" | "failed" | "expired" | "too_large";

export interface WhatsAppMedia {
  status: MediaStatus;
  mime: string | null;
  filename: string | null;
  size: number | null;
  width: number | null;
  height: number | null;
}

export interface WhatsAppMessage {
  id: string;
  direction: "inbound" | "outbound";
  message_type:
    | "text"
    | "template"
    | "order_confirmation"
    | "image"
    | "sticker"
    | "audio"
    | "video"
    | "document"
    | "location"
    | "contacts"
    | "unsupported";
  /** The caption for the media types, and possibly empty for them. */
  body: string;
  media?: WhatsAppMedia | null;
  /** A location or contact cards; shaped by the sender's phone, so read it with care. */
  details?: object | null;
  template_name: string | null;
  external_message_id: string | null;
  delivery_status: "received" | "queued" | "sent" | "delivered" | "read" | "failed";
  error_message: string | null;
  order_id: string | null;
  sender_name?: string | null;
  created_at: string;
}

export interface WhatsAppConversationDetail extends WhatsAppConversationSummary {
  /** The newest 200, oldest first. */
  messages: WhatsAppMessage[];
  has_older_messages: boolean;
}

export async function listWhatsAppConnections(signal?: AbortSignal): Promise<WhatsAppConnection[]> {
  const res = await api.get<{ connections: WhatsAppConnection[] }>("/chat/connections", { signal });
  return res.connections;
}

export async function saveWhatsAppConnection(body: {
  store_id: string;
  phone_number_id?: string | null;
  waba_id?: string | null;
  display_phone?: string | null;
  access_token?: string | null;
  webhook_verify_token?: string | null;
  coexistence_status: CoexistenceStatus;
  is_active: boolean;
}): Promise<WhatsAppConnection> {
  return api.put<WhatsAppConnection>("/chat/connections", body);
}

export async function listConversations(
  storeId?: string,
  signal?: AbortSignal,
): Promise<WhatsAppConversationSummary[]> {
  const res = await api.get<{ conversations: WhatsAppConversationSummary[] }>("/chat/conversations", {
    query: { store_id: storeId || undefined },
    signal,
  });
  return res.conversations;
}

export async function openConversation(body: {
  store_id: string;
  customer_phone: string;
  customer_name?: string | null;
}): Promise<WhatsAppConversationDetail> {
  return api.post<WhatsAppConversationDetail>("/chat/conversations", body);
}

export async function getConversation(
  conversationId: string,
  signal?: AbortSignal,
): Promise<WhatsAppConversationDetail> {
  return api.get<WhatsAppConversationDetail>(`/chat/conversations/${conversationId}`, { signal });
}

export async function sendChatMessage(
  conversationId: string,
  body:
    | { message_type: "text" | "order_confirmation"; body: string; order_id?: string | null }
    | { message_type: "template"; template_name: string; template_language: string; template_params: string[] },
  idempotencyKey: string,
): Promise<WhatsAppMessage | { id: string; replayed: true }> {
  return api.post<WhatsAppMessage | { id: string; replayed: true }>(`/chat/conversations/${conversationId}/messages`, body, {
    idempotencyKey,
  });
}

export const mediaUrl = (conversationId: string, messageId: string, download = false) =>
  `/api/v1/chat/conversations/${conversationId}/messages/${messageId}/media${download ? "?download=1" : ""}`;

export async function retryMedia(conversationId: string, messageId: string): Promise<{ status: MediaStatus }> {
  return api.post<{ status: MediaStatus }>(`/chat/conversations/${conversationId}/messages/${messageId}/media/retry`);
}

export async function simulateInboundMessage(conversationId: string, body: string): Promise<void> {
  await api.post(`/chat/conversations/${conversationId}/simulate-inbound`, { body });
}
