"""Official WhatsApp Cloud API inbox: connections, conversations, messages, webhooks (M3.5).

Follows Constitution Principle VII (official Cloud API only; no scraping or unofficial access)
and Principle VIII (access tokens encrypted at rest, never returned to clients after save).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import logging
import secrets
import socket
import ssl
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core import audit
from app.core.identifiers import InvalidIdentifier, normalize_phone
from app.core.permissions import Access
from app.core.tenancy import tenant_transaction
from app.services import whatsapp_media
from app.services.common import NotFound
from app.services.orders import OrderConflict, OutOfScope
from app.services.whatsapp_media import Inbound, QueueMedia, clean, objects

WINDOW_HOURS = 24
COEXISTENCE_STATUSES = frozenset({"pending", "eligible", "not_eligible", "connected"})
MESSAGE_TYPES = frozenset({"text", "template", "order_confirmation"})
DEFAULT_TEMPLATE_LANGUAGE = "en_US"
MESSAGE_PAGE_SIZE = 200
MAX_REASON_LENGTH = 400
# The error_message of a queued message: Meta may or may not have it, so it is never resent.
NO_CONFIRMATION = "no_confirmation"

log = logging.getLogger("bos.whatsapp")

# Sends a committed message; the argument is the engine for its own short transactions.
Deliver = Callable[[Engine], None]


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    ip: str | None


# ---- Token encryption at rest (Principle VIII) --------------------------------------------------


def encrypt_token(plaintext: str, secret_key: str) -> str:
    """Encrypt a Cloud API token with a per-token nonce and HMAC-SHA256 authentication tag."""
    nonce = secrets.token_bytes(16)
    data = plaintext.encode("utf-8")
    key = hashlib.sha256(secret_key.encode("utf-8")).digest()
    stream = bytearray()
    counter = 0
    while len(stream) < len(data):
        stream.extend(hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest())
        counter += 1
    cipher = bytes(a ^ b for a, b in zip(data, stream, strict=False))
    tag = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + cipher).decode("ascii")


def decrypt_token(sealed: str, secret_key: str) -> str:
    raw = base64.urlsafe_b64decode(sealed.encode("ascii"))
    if len(raw) < 48:
        raise ValueError("invalid sealed token")
    nonce, tag, cipher = raw[:16], raw[16:48], raw[48:]
    key = hashlib.sha256(secret_key.encode("utf-8")).digest()
    expected = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("token integrity check failed")
    stream = bytearray()
    counter = 0
    while len(stream) < len(cipher):
        stream.extend(hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest())
        counter += 1
    return bytes(a ^ b for a, b in zip(cipher, stream, strict=False)).decode("utf-8")


def is_window_open(last_inbound_at: datetime | None, *, now: datetime | None = None) -> bool:
    """True when the customer sent an inbound message within the last 24 hours."""
    if last_inbound_at is None:
        return False
    ref = now or datetime.now(UTC)
    return (ref - last_inbound_at) < timedelta(hours=WINDOW_HOURS)


# ---- Connections --------------------------------------------------------------------------------


def list_connections(db: Session, access: Access) -> list[dict[str, Any]]:
    where = ["s.status = 'active'"]
    params: dict[str, Any] = {}
    if not access.sees_all_stores:
        allowed = list(access.store_ids)
        if not allowed:
            return []
        where.append("s.id = ANY(:allowed)")
        params["allowed"] = allowed

    rows = db.execute(
        text(
            "SELECT s.id AS store_id, s.name AS store_name, s.whatsapp_e164 AS whatsapp_number, "  # noqa: S608
            "wc.id AS conn_id, wc.phone_number_id, wc.waba_id, wc.display_phone, "
            "wc.coexistence_status, wc.is_active, "
            "(wc.access_token_encrypted IS NOT NULL) AS has_token, "
            "(wc.webhook_verify_token IS NOT NULL) AS has_verify_token, "
            "wc.updated_at "
            "FROM stores s "
            "LEFT JOIN whatsapp_connections wc ON wc.store_id = s.id "
            f"WHERE {' AND '.join(where)} ORDER BY s.name ASC"
        ),
        params,
    )
    return [
        {
            "id": str(r.conn_id) if r.conn_id else None,
            "store_id": str(r.store_id),
            "store_name": r.store_name,
            "display_phone": r.display_phone or r.whatsapp_number,
            "phone_number_id": r.phone_number_id,
            "waba_id": r.waba_id,
            "coexistence_status": r.coexistence_status or "pending",
            "is_active": bool(r.is_active) if r.conn_id else False,
            "has_token": bool(r.has_token),
            "has_verify_token": bool(r.has_verify_token),
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in rows
    ]


def upsert_connection(
    db: Session,
    actor: Actor,
    *,
    store_id: uuid.UUID,
    identifiers: Mapping[str, str | None],
    access_token: str | None,
    webhook_verify_token: str | None,
    coexistence_status: str,
    is_active: bool,
    secret_key: str,
) -> dict[str, Any]:
    """Create or update a store's connection; what the caller leaves out keeps its value.

    ``identifiers`` holds only the sent ones of ``phone_number_id``, ``waba_id`` and
    ``display_phone``; None clears the value. A token that is None is kept.
    """
    store = db.execute(
        text("SELECT id, name, whatsapp_e164 AS whatsapp_number FROM stores WHERE id = :id"),
        {"id": store_id},
    ).one_or_none()
    if store is None:
        raise NotFound("store", store_id)

    existing = db.execute(
        text(
            "SELECT id, phone_number_id, waba_id, display_phone, access_token_encrypted, "
            "webhook_verify_token FROM whatsapp_connections WHERE store_id = :sid FOR UPDATE"
        ),
        {"sid": store_id},
    ).one_or_none()

    def _sent_or_stored(name: str) -> str | None:
        value: str | None = (
            identifiers[name] if name in identifiers else getattr(existing, name, None)
        )
        return value

    phone_number_id = _sent_or_stored("phone_number_id")
    waba_id = _sent_or_stored("waba_id")
    display_phone = _sent_or_stored("display_phone") or store.whatsapp_number
    sealed = (
        encrypt_token(access_token, secret_key)
        if access_token
        else (existing.access_token_encrypted if existing else None)
    )
    verify = (
        webhook_verify_token
        if webhook_verify_token
        else (existing.webhook_verify_token if existing else None)
    )
    conn_id = existing.id if existing else uuid.uuid4()

    if existing:
        db.execute(
            text(
                "UPDATE whatsapp_connections SET phone_number_id = :pnid, waba_id = :waba, "
                "display_phone = :dphone, access_token_encrypted = :tok, "
                "webhook_verify_token = :vtok, coexistence_status = :status, "
                "is_active = :active, updated_at = now() WHERE id = :id"
            ),
            {
                "id": conn_id,
                "pnid": phone_number_id,
                "waba": waba_id,
                "dphone": display_phone,
                "tok": sealed,
                "vtok": verify,
                "status": coexistence_status,
                "active": is_active,
            },
        )
    else:
        db.execute(
            text(
                "INSERT INTO whatsapp_connections "
                "(id, tenant_id, store_id, phone_number_id, waba_id, display_phone, "
                "access_token_encrypted, webhook_verify_token, coexistence_status, is_active) "
                "VALUES (:id, :tid, :sid, :pnid, :waba, :dphone, :tok, :vtok, :status, :active)"
            ),
            {
                "id": conn_id,
                "tid": actor.tenant_id,
                "sid": store_id,
                "pnid": phone_number_id,
                "waba": waba_id,
                "dphone": display_phone,
                "tok": sealed,
                "vtok": verify,
                "status": coexistence_status,
                "active": is_active,
            },
        )

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="whatsapp.connection_saved",
        target_type="whatsapp_connection",
        target_id=conn_id,
        data={
            "store": store.name,
            "coexistence_status": coexistence_status,
            "is_active": is_active,
        },
        ip=actor.ip,
    )
    return {
        "id": str(conn_id),
        "store_id": str(store_id),
        "store_name": store.name,
        "display_phone": display_phone,
        "phone_number_id": phone_number_id,
        "waba_id": waba_id,
        "coexistence_status": coexistence_status,
        "is_active": is_active,
        "has_token": sealed is not None,
        "has_verify_token": verify is not None,
    }


# ---- Conversations & Messages -------------------------------------------------------------------


def _conv_summary(r: Any) -> dict[str, Any]:
    last_in: datetime | None = r.last_inbound_at
    win_open = is_window_open(last_in)
    win_exp = (last_in + timedelta(hours=WINDOW_HOURS)).isoformat() if last_in else None
    return {
        "id": str(r.id),
        "store_id": str(r.store_id),
        "store_name": r.store_name,
        "customer_id": str(r.customer_id) if r.customer_id else None,
        "customer_phone": r.customer_phone,
        "customer_name": r.customer_name,
        "status": r.status,
        "window_open": win_open,
        "window_expires_at": win_exp,
        "last_inbound_at": last_in.isoformat() if last_in else None,
        "last_message_at": r.last_message_at.isoformat(),
        "last_message_preview": r.last_message_preview,
        "last_message_type": r.last_message_type,
        "unread_count": int(r.unread_count),
        "store_connected": bool(r.store_connected),
    }


def list_conversations(
    db: Session, access: Access, *, store_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    where = ["true"]
    params: dict[str, Any] = {}
    if not access.sees_all_stores:
        allowed = list(access.store_ids)
        if not allowed:
            return []
        where.append("c.store_id = ANY(:allowed)")
        params["allowed"] = allowed
    if store_id is not None:
        if not access.can_see_store(store_id):
            raise OutOfScope("store", store_id, "chat.view")
        where.append("c.store_id = :sid")
        params["sid"] = store_id

    rows = db.execute(
        text(
            "SELECT c.*, s.name AS store_name, "  # noqa: S608
            "(wc.id IS NOT NULL AND wc.is_active AND wc.coexistence_status = 'connected') "
            "AS store_connected "
            "FROM whatsapp_conversations c "
            "JOIN stores s ON s.id = c.store_id "
            "LEFT JOIN whatsapp_connections wc ON wc.store_id = c.store_id "
            f"WHERE {' AND '.join(where)} "
            "ORDER BY c.last_message_at DESC LIMIT 50"
        ),
        params,
    )
    return [_conv_summary(r) for r in rows]


def open_conversation(
    db: Session,
    access: Access,
    actor: Actor,
    *,
    store_id: uuid.UUID,
    customer_phone: str,
    customer_name: str | None = None,
    queue: QueueMedia | None = None,
) -> dict[str, Any]:
    store = db.execute(text("SELECT id FROM stores WHERE id = :id"), {"id": store_id}).one_or_none()
    if store is None:
        raise NotFound("store", store_id)
    if not access.can_see_store(store_id):
        raise OutOfScope("store", store_id, "chat.send")

    existing = db.execute(
        text(
            "SELECT id FROM whatsapp_conversations "
            "WHERE store_id = :sid AND customer_phone = :phone"
        ),
        {"sid": store_id, "phone": customer_phone},
    ).one_or_none()
    if existing is not None:
        return get_conversation(db, access, existing.id, queue=queue)

    cust = db.execute(
        text("SELECT id, name FROM customers WHERE phone_key = lower(btrim(:phone))"),
        {"phone": customer_phone},
    ).one_or_none()
    cid = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO whatsapp_conversations "
            "(id, tenant_id, store_id, customer_id, customer_phone, customer_name, status) "
            "VALUES (:id, :tid, :sid, :cust_id, :phone, :name, 'open')"
        ),
        {
            "id": cid,
            "tid": actor.tenant_id,
            "sid": store_id,
            "cust_id": cust.id if cust else None,
            "phone": customer_phone,
            "name": customer_name or (cust.name if cust else None),
        },
    )
    return get_conversation(db, access, cid)


def get_conversation(
    db: Session, access: Access, conversation_id: uuid.UUID, *, queue: QueueMedia | None = None
) -> dict[str, Any]:
    """The conversation, marked as read; ``queue`` receives its files that nobody is loading."""
    row = db.execute(
        text(
            "SELECT c.*, s.name AS store_name, "
            "(wc.id IS NOT NULL AND wc.is_active AND wc.coexistence_status = 'connected') "
            "AS store_connected "
            "FROM whatsapp_conversations c "
            "JOIN stores s ON s.id = c.store_id "
            "LEFT JOIN whatsapp_connections wc ON wc.store_id = c.store_id "
            "WHERE c.id = :id"
        ),
        {"id": conversation_id},
    ).one_or_none()
    if row is None:
        raise NotFound("whatsapp_conversation", conversation_id)
    if not access.can_see_store(row.store_id):
        raise OutOfScope("whatsapp_conversation", conversation_id, "chat.view")

    if row.unread_count > 0:
        db.execute(
            text(
                "UPDATE whatsapp_conversations SET unread_count = 0 "
                "WHERE id = :id AND unread_count > 0"
            ),
            {"id": conversation_id},
        )
    if queue is not None:
        whatsapp_media.resume(db, conversation_id, row.tenant_id, queue)
    # The newest page, plus one row that only tells whether there are older messages.
    msgs = db.execute(
        text(
            "SELECT m.*, u.name AS sender_name "
            "FROM whatsapp_messages m "
            "LEFT JOIN users u ON u.id = m.sent_by_user_id "
            "WHERE m.conversation_id = :cid ORDER BY m.created_at DESC, m.id DESC LIMIT :limit"
        ),
        {"cid": conversation_id, "limit": MESSAGE_PAGE_SIZE + 1},
    ).all()
    summary = _conv_summary(row)
    summary["unread_count"] = 0
    summary["has_older_messages"] = len(msgs) > MESSAGE_PAGE_SIZE
    summary["messages"] = [
        {
            "id": str(m.id),
            "direction": m.direction,
            "message_type": m.message_type,
            "body": m.body,
            "template_name": m.template_name,
            "external_message_id": m.external_message_id,
            "delivery_status": m.delivery_status,
            "error_message": m.error_message,
            "order_id": str(m.order_id) if m.order_id else None,
            "media": whatsapp_media.summary(m),
            "details": m.details,
            "sender_name": m.sender_name,
            "created_at": m.created_at.isoformat(),
        }
        for m in reversed(msgs[:MESSAGE_PAGE_SIZE])
    ]
    return summary


def _error_details(error: dict[str, Any]) -> str:
    data = error.get("error_data")
    return clean(data.get("details")) if isinstance(data, dict) else ""


def _refusal_reason(exc: Exception) -> str:
    """Meta's own reason for refusing a send, or the text of the exception itself."""
    if isinstance(exc, urllib.error.HTTPError):
        try:
            answer = json.loads(exc.read(65536))
        except (OSError, ValueError, http.client.HTTPException):
            answer = None
        error = answer.get("error") if isinstance(answer, dict) else None
        if isinstance(error, dict):
            reason = ": ".join(filter(None, (clean(error.get("message")), _error_details(error))))
            if reason:
                return reason
    return str(exc)


def _never_sent(exc: Exception) -> bool:
    """True only when Meta certainly did not take the message, so sending again is safe."""
    if isinstance(exc, urllib.error.HTTPError):
        return 400 <= exc.code < 500
    if isinstance(exc, urllib.error.URLError):
        return isinstance(
            exc.reason, socket.gaierror | ConnectionRefusedError | ssl.SSLCertVerificationError
        )
    # http.client refuses a bad header or URL before it connects.
    return isinstance(exc, ValueError | http.client.InvalidURL)


def _dispatch_to_meta_cloud_api(
    *,
    phone_number_id: str,
    access_token: str,
    to_phone: str,
    message_type: str,
    body: str,
    template_name: str | None,
    template_language: str = DEFAULT_TEMPLATE_LANGUAGE,
    template_params: Sequence[str] = (),
) -> tuple[str | None, str, str | None]:
    """Send via official Meta Graph API. Returns (external_id, delivery_status, error_message).

    ``sent`` needs Meta's message id and ``failed`` needs certainty that nothing was sent;
    everything else (a timeout, a dropped connection, a server error) stays ``queued``.
    """
    digits = "".join(ch for ch in to_phone if ch.isdigit())
    url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"
    payload: dict[str, Any]
    if message_type == "template" and template_name:
        template: dict[str, Any] = {
            "name": template_name,
            "language": {"code": template_language},
        }
        if template_params:
            template["components"] = [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": param} for param in template_params],
                }
            ]
        payload = {
            "messaging_product": "whatsapp",
            "to": digits,
            "type": "template",
            "template": template,
        }
    else:
        payload = {
            "messaging_product": "whatsapp",
            "to": digits,
            "type": "text",
            "text": {"body": body},
        }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        resp = urllib.request.urlopen(req, timeout=8)  # noqa: S310
    except Exception as exc:
        if not _never_sent(exc):
            # Only the type: the text of an exception can quote the request.
            log.warning("no confirmation from Meta for a message (%s)", type(exc).__name__)
            return None, "queued", NO_CONFIRMATION
        reason = _refusal_reason(exc)
        # Piece by piece: http.client quotes a refused header with its line breaks escaped.
        for piece in access_token.split():
            reason = reason.replace(piece, "[redacted]")
        return None, "failed", reason[:MAX_REASON_LENGTH]
    ext_id = ""
    with suppress(Exception), resp:
        ext_id = clean(json.loads(resp.read())["messages"][0]["id"])
    if not ext_id:
        log.warning("Meta accepted a message without a readable message id")
        return None, "queued", NO_CONFIRMATION
    return ext_id, "sent", None


def deliver_message(
    engine: Engine, *, tenant_id: uuid.UUID, message_id: uuid.UUID, **call: Any
) -> None:
    """Send a committed message to Meta and store the outcome. Never raises, never retries.

    A request that lost a race on its idempotency key also gets here, but its message was
    rolled back: only a message that exists and awaits its first dispatch is sent. No
    transaction is open during the call.
    """
    awaiting = (
        "id = :id AND delivery_status = 'queued' AND error_message = :unconfirmed "
        "AND external_message_id IS NULL"
    )
    params = {"id": message_id, "unconfirmed": NO_CONFIRMATION}
    try:
        with tenant_transaction(engine, tenant_id) as db:
            found = db.execute(
                text(f"SELECT 1 FROM whatsapp_messages WHERE {awaiting}"),  # noqa: S608
                params,
            ).one_or_none()
        if found is None:
            return
        ext_id, delivery_status, err_msg = _dispatch_to_meta_cloud_api(**call)
        if delivery_status == "queued":
            return
        with tenant_transaction(engine, tenant_id) as db:
            db.execute(
                text(
                    "UPDATE whatsapp_messages SET external_message_id = :ext, "  # noqa: S608
                    f"delivery_status = :st, error_message = :err WHERE {awaiting}"
                ),
                {**params, "ext": ext_id, "st": delivery_status, "err": err_msg},
            )
    except Exception as exc:
        # Only the type: the text of an exception can quote the token or the message.
        log.error("message %s stays unconfirmed (%s)", message_id, type(exc).__name__)


def send_message(
    db: Session,
    access: Access,
    actor: Actor,
    *,
    conversation_id: uuid.UUID,
    message_type: str,
    body: str,
    template_name: str | None = None,
    template_language: str = DEFAULT_TEMPLATE_LANGUAGE,
    template_params: Sequence[str] = (),
    order_id: uuid.UUID | None = None,
    secret_key: str,
    allow_sandbox: bool = False,
) -> tuple[uuid.UUID, dict[str, Any], Deliver | None]:
    """Store an outbound message, without any network call.

    The last value sends it; the caller must run it only once this work is committed. It is
    None when there is nothing to send (the development sandbox).
    """
    conv = db.execute(
        text(
            "SELECT c.*, wc.phone_number_id, wc.access_token_encrypted, "
            "wc.coexistence_status, wc.is_active AS conn_active "
            "FROM whatsapp_conversations c "
            "LEFT JOIN whatsapp_connections wc ON wc.store_id = c.store_id "
            "WHERE c.id = :id"
        ),
        {"id": conversation_id},
    ).one_or_none()
    if conv is None:
        raise NotFound("whatsapp_conversation", conversation_id)
    if not access.can_see_store(conv.store_id):
        raise OutOfScope("whatsapp_conversation", conversation_id, "chat.send")

    if not conv.conn_active or conv.coexistence_status != "connected":
        raise OrderConflict(
            "whatsapp_not_connected",
            "This store is not connected to WhatsApp Cloud API; "
            "use Copy / Open in WhatsApp instead",
        )

    if message_type != "template" and not is_window_open(conv.last_inbound_at):
        raise OrderConflict(
            "window_expired",
            "The 24-hour customer service window has expired; send an approved template instead",
        )

    ext_id: str | None = None
    delivery_status = "sent"
    err_msg: str | None = None
    deliver: Deliver | None = None
    mid = uuid.uuid4()

    sandbox = str(conv.phone_number_id or "").startswith("sandbox")
    if sandbox and allow_sandbox:
        ext_id = f"sandbox-{uuid.uuid4().hex[:16]}"
    elif conv.phone_number_id and conv.access_token_encrypted and not sandbox:
        delivery_status, err_msg = "queued", NO_CONFIRMATION
        deliver = partial(
            deliver_message,
            tenant_id=actor.tenant_id,
            message_id=mid,
            phone_number_id=str(conv.phone_number_id),
            access_token=decrypt_token(conv.access_token_encrypted, secret_key),
            to_phone=str(conv.customer_phone),
            message_type=message_type,
            body=body,
            template_name=template_name,
            template_language=template_language,
            template_params=template_params,
        )
    else:
        raise OrderConflict("whatsapp_not_connected", "The WhatsApp connection is incomplete")

    row = db.execute(
        text(
            "INSERT INTO whatsapp_messages "
            "(id, tenant_id, conversation_id, direction, message_type, body, template_name, "
            "external_message_id, delivery_status, error_message, order_id, sent_by_user_id) "
            "VALUES (:id, :tid, :cid, 'outbound', :mtype, :body, :tpl, :ext, :st, "
            ":err, :oid, :uid) "
            "RETURNING id, direction, message_type, body, template_name, external_message_id, "
            "delivery_status, error_message, order_id, created_at"
        ),
        {
            "id": mid,
            "tid": actor.tenant_id,
            "cid": conversation_id,
            "mtype": message_type,
            "body": body,
            "tpl": template_name,
            "ext": ext_id,
            "st": delivery_status,
            "err": err_msg,
            "oid": order_id,
            "uid": actor.user_id,
        },
    ).one()

    db.execute(
        text(
            "UPDATE whatsapp_conversations SET last_message_at = now(), "
            "last_message_preview = :preview, last_message_type = :mtype WHERE id = :id"
        ),
        {"id": conversation_id, "preview": body[:200], "mtype": message_type},
    )

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="whatsapp.message_sent",
        target_type="whatsapp_conversation",
        target_id=conversation_id,
        data={"message_type": message_type, "delivery_status": delivery_status},
        ip=actor.ip,
    )
    message = {
        "id": str(row.id),
        "direction": row.direction,
        "message_type": row.message_type,
        "body": row.body,
        "template_name": row.template_name,
        "external_message_id": row.external_message_id,
        "delivery_status": row.delivery_status,
        "error_message": row.error_message,
        "order_id": str(row.order_id) if row.order_id else None,
        "media": None,
        "details": None,
        "created_at": row.created_at.isoformat(),
    }
    return mid, message, deliver


def record_inbound_message(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    store_id: uuid.UUID,
    customer_phone: str,
    customer_name: str | None,
    content: Inbound,
    external_message_id: str | None,
) -> dict[str, Any]:
    """Idempotently store an inbound WhatsApp message and open the 24-hour window."""
    if external_message_id:
        # The same webhook delivered twice at once: the second waits here, then finds the row.
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:ext, 0))"),
            {"ext": external_message_id},
        )
        dup = db.execute(
            text(
                "SELECT id, conversation_id FROM whatsapp_messages WHERE external_message_id = :ext"
            ),
            {"ext": external_message_id},
        ).one_or_none()
        if dup is not None:
            return {
                "id": str(dup.id),
                "conversation_id": str(dup.conversation_id),
                "duplicate": True,
            }

    try:
        norm_phone = normalize_phone(customer_phone)
    except InvalidIdentifier:
        norm_phone = customer_phone.strip()[:32]

    conv_id: uuid.UUID = db.execute(
        text(
            "INSERT INTO whatsapp_conversations "
            "(id, tenant_id, store_id, customer_id, customer_phone, customer_name, status, "
            "last_inbound_at, last_message_at, last_message_preview, last_message_type, "
            "unread_count) "
            "SELECT :id, :tid, :sid, c.id, :phone, coalesce(:name, c.name), 'open', "
            "now(), now(), :prev, :mtype, 1 "
            "FROM (SELECT 1) AS _one "
            "LEFT JOIN ("
            "SELECT id, name FROM customers WHERE phone_key = lower(btrim(:phone)) LIMIT 1"
            ") c ON true "
            "ON CONFLICT (tenant_id, store_id, customer_phone) DO UPDATE SET "
            "last_inbound_at = now(), "
            "last_message_at = now(), "
            "last_message_preview = EXCLUDED.last_message_preview, "
            "last_message_type = EXCLUDED.last_message_type, "
            "unread_count = whatsapp_conversations.unread_count + 1, "
            "status = 'open' "
            "RETURNING id"
        ),
        {
            "id": uuid.uuid4(),
            "tid": tenant_id,
            "sid": store_id,
            "phone": norm_phone,
            "name": customer_name or None,
            "prev": content.body[:200] or None,
            "mtype": content.message_type,
        },
    ).scalar_one()

    mid = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO whatsapp_messages "
            "(id, tenant_id, conversation_id, direction, message_type, body, "
            "external_message_id, delivery_status, media_id, media_status, media_mime, "
            "media_filename, details, created_at) "
            # Not now(): the messages of one webhook share a transaction and must keep order.
            "VALUES (:id, :tid, :cid, 'inbound', :mtype, :body, :ext, 'received', "
            ":media_id, :media_status, :media_mime, :media_filename, "
            "CAST(:details AS jsonb), clock_timestamp())"
        ),
        {
            "id": mid,
            "tid": tenant_id,
            "cid": conv_id,
            "mtype": content.message_type,
            "body": content.body,
            "ext": external_message_id,
            "media_id": content.media_id,
            "media_status": content.media_status,
            "media_mime": content.media_mime,
            "media_filename": content.media_filename,
            "details": json.dumps(content.details) if content.details is not None else None,
        },
    )
    return {"id": str(mid), "conversation_id": str(conv_id), "duplicate": False}


def _status_reason(status: dict[str, Any]) -> str | None:
    """Why Meta reports a message as failed, from the first of its ``errors``."""
    errors = status.get("errors")
    for error in objects(errors[:1] if isinstance(errors, list) else None):
        reason = _error_details(error) or clean(error.get("message")) or clean(error.get("title"))
        return reason[:MAX_REASON_LENGTH] or None
    return None


def process_webhook_payload(
    engine: Engine, payload: dict[str, Any], *, queue: QueueMedia | None = None
) -> int:
    """Process an official Meta Cloud API webhook payload idempotently across entries.

    ``queue`` receives each newly stored message with a file, once it is committed.
    """
    processed = 0
    conn_cache: dict[str, tuple[uuid.UUID, uuid.UUID] | None] = {}
    for entry in objects(payload.get("entry")):
        for change in objects(entry.get("changes")):
            value = change.get("value")
            if not isinstance(value, dict):
                continue
            meta = value.get("metadata") or {}
            phone_number_id = clean(meta.get("phone_number_id")) if isinstance(meta, dict) else ""
            if not phone_number_id:
                continue

            if phone_number_id not in conn_cache:
                with engine.connect() as conn:
                    found = conn.execute(
                        text("SELECT tenant_id, store_id FROM whatsapp_lookup_connection(:pnid)"),
                        {"pnid": phone_number_id},
                    ).one_or_none()
                conn_cache[phone_number_id] = (
                    (found.tenant_id, found.store_id) if found is not None else None
                )
            cached = conn_cache[phone_number_id]
            if cached is None:
                continue
            tenant_id, store_id = cached

            contacts = {
                clean(c.get("wa_id")): clean(c["profile"].get("name"))[:120] or None
                for c in objects(value.get("contacts"))
                if isinstance(c.get("profile"), dict)
            }

            to_download: list[uuid.UUID] = []
            with tenant_transaction(engine, tenant_id) as db:
                for msg in objects(value.get("messages")):
                    sender = clean(msg.get("from")).lstrip("+")
                    content = whatsapp_media.parse_message(msg)
                    if not sender or content is None:
                        continue
                    stored = record_inbound_message(
                        db,
                        tenant_id=tenant_id,
                        store_id=store_id,
                        customer_phone=f"+{sender}",
                        customer_name=contacts.get(sender),
                        content=content,
                        external_message_id=clean(msg.get("id"))[:160] or None,
                    )
                    processed += 1
                    if content.media_status == "pending" and not stored["duplicate"]:
                        to_download.append(uuid.UUID(stored["id"]))

                status_by_ext: dict[str, str] = {}
                reason_by_ext: dict[str, str] = {}
                for st in objects(value.get("statuses")):
                    ext_id = clean(st.get("id"))
                    status = st.get("status")
                    if ext_id and status in (
                        "sent",
                        "delivered",
                        "read",
                        "failed",
                    ):
                        status_by_ext[ext_id] = status
                        reason = _status_reason(st) if status == "failed" else None
                        if reason:
                            reason_by_ext[ext_id] = reason
                if status_by_ext:
                    db.execute(
                        text(
                            "UPDATE whatsapp_messages AS m "
                            "SET delivery_status = v.st, "
                            "error_message = "
                            "coalesce(v.reason, nullif(m.error_message, :unconfirmed)) "
                            "FROM unnest(CAST(:exts AS text[]), CAST(:sts AS text[]), "
                            "CAST(:reasons AS text[])) AS v(ext, st, reason) "
                            "WHERE m.external_message_id = v.ext"
                        ),
                        {
                            "exts": list(status_by_ext.keys()),
                            "sts": list(status_by_ext.values()),
                            "reasons": [reason_by_ext.get(ext) for ext in status_by_ext],
                            "unconfirmed": NO_CONFIRMATION,
                        },
                    )
            if queue is not None:
                for message_id in to_download:
                    queue(tenant_id, message_id)
    return processed
