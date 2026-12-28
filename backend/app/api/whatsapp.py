"""WhatsApp Cloud API Inbox & Webhook HTTP routes (M3.5)."""

from __future__ import annotations

import hmac
import logging
import os
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from typing import Any

from flask import Blueprint, Response, current_app, jsonify, request, send_file
from flask.typing import ResponseReturnValue
from sqlalchemy import text
from werkzeug.exceptions import RequestedRangeNotSatisfiable

from app.api.common import client_ip, json_body, require_record, validation_failed
from app.core.db import engine_of
from app.core.idempotency import idempotent
from app.core.identifiers import InvalidIdentifier, normalize_phone
from app.core.permissions import public, require
from app.core.request_context import (
    current_user,
    not_found_in_scope,
    not_found_in_tenant,
    on_commit,
    request_db,
)
from app.core.storage import StorageError, storage_for
from app.errors import ApiError
from app.services import whatsapp, whatsapp_media
from app.services.common import NotFound
from app.services.orders import OrderConflict, OutOfScope
from app.services.whatsapp import (
    COEXISTENCE_STATUSES,
    DEFAULT_TEMPLATE_LANGUAGE,
    MESSAGE_TYPES,
)

bp = Blueprint("whatsapp", __name__, url_prefix="/api/v1")

log = logging.getLogger("bos.whatsapp")

MAX_BODY_LENGTH = 4096
_TEMPLATE_LANGUAGE = re.compile(r"[a-z]{2,3}(_[A-Z]{2})?")


def _actor() -> whatsapp.Actor:
    user = current_user()
    return whatsapp.Actor(user_id=user.user_id, tenant_id=user.tenant_id, ip=client_ip())


def _secret_key() -> str:
    return str(current_app.extensions["bos_config"].secret_key)


@contextmanager
def _outcomes() -> Iterator[None]:
    try:
        yield
    except NotFound as missing:
        not_found_in_tenant(missing.target_type, missing.target_id)
    except OutOfScope as outside:
        not_found_in_scope(outside.target_type, outside.target_id, outside.permission)
    except OrderConflict as exc:
        raise ApiError(409, exc.code, exc.message, extra=exc.extra) from None


def _queue_media(tenant_id: uuid.UUID, message_id: uuid.UUID) -> None:
    whatsapp_media.queue(current_app, tenant_id, message_id)


def _queue_media_on_commit(tenant_id: uuid.UUID, message_id: uuid.UUID) -> None:
    on_commit(partial(_queue_media, tenant_id, message_id))


# ---- Store Connections --------------------------------------------------------------------------


@bp.get("/chat/connections")
@require("chat.view", store_filtered=True)
def list_connections() -> ResponseReturnValue:
    return jsonify(
        {"connections": whatsapp.list_connections(request_db(), current_user().access)}
    ), 200


@bp.put("/chat/connections")
@require("store.manage")
def save_connection() -> ResponseReturnValue:
    body = json_body()
    errors: dict[str, str] = {}
    raw_store = body.get("store_id")
    store_id: uuid.UUID | None = None
    if not isinstance(raw_store, str):
        errors["store_id"] = "required"
    else:
        try:
            store_id = uuid.UUID(raw_store)
        except ValueError:
            errors["store_id"] = "invalid"

    status = body.get("coexistence_status", "pending")
    if not isinstance(status, str) or status not in COEXISTENCE_STATUSES:
        errors["coexistence_status"] = "invalid"
        status = "pending"

    if errors or store_id is None:
        raise validation_failed(errors)
    assert store_id is not None

    def _opt(field: str, limit: int) -> str | None:
        v = body.get(field)
        return v.strip()[:limit] if isinstance(v, str) and v.strip() else None

    with _outcomes():
        res = whatsapp.upsert_connection(
            request_db(),
            _actor(),
            store_id=store_id,
            identifiers={
                field: _opt(field, limit)
                for field, limit in (
                    ("phone_number_id", 80),
                    ("waba_id", 80),
                    ("display_phone", 32),
                )
                if field in body
            },
            access_token=_opt("access_token", 1000),
            webhook_verify_token=_opt("webhook_verify_token", 120),
            coexistence_status=status,
            is_active=bool(body.get("is_active", True)),
            secret_key=_secret_key(),
        )
    return jsonify(res), 200


# ---- Conversations & Messages -------------------------------------------------------------------


@bp.get("/chat/conversations")
@require("chat.view", store_filtered=True)
def list_conversations() -> ResponseReturnValue:
    raw_store = request.args.get("store_id")
    store_id: uuid.UUID | None = None
    if raw_store:
        try:
            store_id = uuid.UUID(raw_store)
        except ValueError:
            raise validation_failed({"store_id": "invalid"}) from None
    with _outcomes():
        convs = whatsapp.list_conversations(request_db(), current_user().access, store_id=store_id)
    return jsonify({"conversations": convs}), 200


@bp.post("/chat/conversations")
@require("chat.send", store_filtered=True)
def open_conversation() -> ResponseReturnValue:
    body = json_body()
    errors: dict[str, str] = {}
    raw_store = body.get("store_id")
    store_id: uuid.UUID | None = None
    if not isinstance(raw_store, str):
        errors["store_id"] = "required"
    else:
        try:
            store_id = uuid.UUID(raw_store)
        except ValueError:
            errors["store_id"] = "invalid"

    raw_phone = body.get("customer_phone")
    phone = ""
    if not isinstance(raw_phone, str) or not raw_phone.strip():
        errors["customer_phone"] = "required"
    else:
        try:
            phone = normalize_phone(raw_phone)
        except InvalidIdentifier:
            errors["customer_phone"] = "invalid_phone"

    if errors or store_id is None:
        raise validation_failed(errors)
    assert store_id is not None

    raw_name = body.get("customer_name")
    name = raw_name.strip()[:120] if isinstance(raw_name, str) and raw_name.strip() else None

    with _outcomes():
        conv = whatsapp.open_conversation(
            request_db(),
            current_user().access,
            _actor(),
            store_id=store_id,
            customer_phone=phone,
            customer_name=name,
            queue=_queue_media_on_commit,
        )
    return jsonify(conv), 201


@bp.get("/chat/conversations/<uuid:conversation_id>")
@require("chat.view", store_filtered=True)
def get_conversation(conversation_id: uuid.UUID) -> ResponseReturnValue:
    with _outcomes():
        return jsonify(
            whatsapp.get_conversation(
                request_db(),
                current_user().access,
                conversation_id,
                queue=_queue_media_on_commit,
            )
        ), 200


@bp.get("/chat/conversations/<uuid:conversation_id>/messages/<uuid:message_id>/media")
@require("chat.view", store_filtered=True)
def get_media(conversation_id: uuid.UUID, message_id: uuid.UUID) -> ResponseReturnValue:
    user = current_user()
    with _outcomes():
        media = whatsapp_media.find(request_db(), user.access, conversation_id, message_id)
    if media.path is None:
        raise ApiError(404, "not_found", "Not Found")
    etag = str(message_id)
    if request.if_none_match.contains(etag):
        response = Response(status=304)
        response.set_etag(etag)
    else:
        response = _open_media(media, user.tenant_id, etag)
    response.headers["Cache-Control"] = "private, no-cache"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _open_media(media: whatsapp_media.StoredMedia, tenant_id: uuid.UUID, etag: str) -> Response:
    assert media.path is not None
    if not media.path.startswith(f"tenant/{tenant_id}/"):
        log.error("chat media path of another tenant refused")
        raise ApiError(404, "not_found", "Not Found")
    try:
        stored = storage_for(current_app).open(media.path)
    except (FileNotFoundError, StorageError) as exc:
        log.warning("chat media file cannot be opened (%s)", type(exc).__name__)
        raise ApiError(404, "not_found", "Not Found") from None
    try:
        size = os.fstat(stored.fileno()).st_size
        response = send_file(
            stored,
            mimetype=media.served_mime,
            as_attachment=media.attachment or request.args.get("download") == "1",
            download_name=media.download_name,
            conditional=False,  # done below: send_file cannot tell the size of an open file
            etag=etag,
        )
        response.content_length = size
        response.make_conditional(request, accept_ranges=True, complete_length=size)
        return response
    except RequestedRangeNotSatisfiable:
        stored.close()
        return Response(status=416, headers={"Content-Range": f"bytes */{size}"})
    except BaseException:
        stored.close()
        raise


@bp.post("/chat/conversations/<uuid:conversation_id>/messages/<uuid:message_id>/media/retry")
@require("chat.view", store_filtered=True)
def retry_media(conversation_id: uuid.UUID, message_id: uuid.UUID) -> ResponseReturnValue:
    db = request_db()
    with _outcomes():
        whatsapp_media.find(db, current_user().access, conversation_id, message_id)
    if whatsapp_media.reset_failed(db, message_id):
        _queue_media_on_commit(current_user().tenant_id, message_id)
        return jsonify({"status": "pending"}), 202
    return jsonify({"status": whatsapp_media.status_of(db, message_id)}), 200


def _template_params(raw: object) -> list[str] | None:
    """The trimmed body parameters of a template (none if absent); None if not valid."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 10:
        return None
    params = [param.strip() for param in raw if isinstance(param, str)]
    if len(params) != len(raw) or len("\n".join(params)) > MAX_BODY_LENGTH:
        return None
    if any(not 1 <= len(p) <= 1024 or any(ch in p for ch in "\r\n\t") for p in params):
        return None
    return params


@bp.post("/chat/conversations/<uuid:conversation_id>/messages")
@require("chat.send", store_filtered=True)
def send_message(conversation_id: uuid.UUID) -> ResponseReturnValue:
    require_record("whatsapp_conversation", conversation_id)
    body = json_body()
    errors: dict[str, str] = {}
    mtype = body.get("message_type", "text")
    if not isinstance(mtype, str) or mtype not in MESSAGE_TYPES:
        errors["message_type"] = "invalid"
        mtype = "text"

    raw_tpl = body.get("template_name")
    tpl = raw_tpl.strip()[:120] if isinstance(raw_tpl, str) and raw_tpl.strip() else None
    template: dict[str, Any] = {}
    if mtype == "template":
        if not tpl:
            errors["template_name"] = "required"
        language = body.get("template_language")
        if language is None:
            language = DEFAULT_TEMPLATE_LANGUAGE
        if not isinstance(language, str) or not _TEMPLATE_LANGUAGE.fullmatch(language):
            errors["template_language"] = "invalid"
        params = _template_params(body.get("template_params"))
        if params is None:
            errors["template_params"] = "invalid"
        template = {"template_language": language, "template_params": params}
        # What the customer receives, as far as BOS knows: Meta holds the template's own text.
        msg_body = "\n".join(params or []) or tpl or ""
    else:
        raw_text = body.get("body")
        msg_body = raw_text.strip() if isinstance(raw_text, str) else ""
        if not msg_body:
            errors["body"] = "required"

    order_id: uuid.UUID | None = None
    if body.get("order_id"):
        try:
            order_id = uuid.UUID(str(body["order_id"]))
        except ValueError:
            errors["order_id"] = "invalid"

    if errors:
        raise validation_failed(errors)

    def _create() -> tuple[uuid.UUID, ResponseReturnValue]:
        with _outcomes():
            mid, msg, deliver = whatsapp.send_message(
                request_db(),
                current_user().access,
                _actor(),
                conversation_id=conversation_id,
                message_type=mtype,
                body=msg_body[:MAX_BODY_LENGTH],
                template_name=tpl,
                **template,
                order_id=order_id,
                secret_key=_secret_key(),
                allow_sandbox=current_app.extensions["bos_config"].environment == "development",
            )
        if deliver is not None:
            on_commit(partial(deliver, engine_of(current_app)))
        return mid, (jsonify(msg), 201)

    def _replay(mid: uuid.UUID) -> ResponseReturnValue:
        return jsonify({"id": str(mid), "replayed": True}), 201

    return idempotent("whatsapp_message", create=_create, replay=_replay)


@bp.post("/chat/conversations/<uuid:conversation_id>/simulate-inbound")
@require("chat.send", store_filtered=True)
def simulate_inbound(conversation_id: uuid.UUID) -> ResponseReturnValue:
    if current_app.extensions["bos_config"].environment != "development":
        raise ApiError(404, "not_found", "Not found")
    require_record("whatsapp_conversation", conversation_id)
    body = json_body()
    raw_text = body.get("body")
    msg_body = raw_text.strip() if isinstance(raw_text, str) else ""
    if not msg_body:
        raise validation_failed({"body": "required"})

    with _outcomes():
        conv = whatsapp.get_conversation(request_db(), current_user().access, conversation_id)
        res = whatsapp.record_inbound_message(
            request_db(),
            tenant_id=current_user().tenant_id,
            store_id=uuid.UUID(conv["store_id"]),
            customer_phone=conv["customer_phone"],
            customer_name=conv["customer_name"],
            content=whatsapp_media.Inbound("text", msg_body[:MAX_BODY_LENGTH]),
            external_message_id=f"sim-{uuid.uuid4().hex[:16]}",
        )
    return jsonify(res), 201


# ---- Official Meta Cloud API Webhooks -----------------------------------------------------------


@bp.get("/webhooks/whatsapp")
@public
def verify_webhook() -> ResponseReturnValue:
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token") or ""
    challenge = request.args.get("hub.challenge") or ""
    if mode != "subscribe" or not token:
        raise ApiError(403, "forbidden", "Invalid webhook verification request")
    with engine_of(current_app).connect() as conn:
        ok = conn.execute(
            text("SELECT whatsapp_verify_token_exists(:tok)"), {"tok": token}
        ).scalar_one()
    if not ok:
        raise ApiError(403, "forbidden", "Invalid webhook verify token")
    return Response(challenge, status=200, mimetype="text/plain")


@bp.post("/webhooks/whatsapp")
@public
def receive_webhook() -> ResponseReturnValue:
    secret: str = current_app.extensions["bos_config"].whatsapp_app_secret
    signature = request.headers.get("X-Hub-Signature-256", "")
    if not secret or not signature.startswith("sha256="):
        raise ApiError(403, "forbidden", "Invalid webhook signature")
    expected = "sha256=" + hmac.digest(secret.encode("utf-8"), request.get_data(), "sha256").hex()
    if not hmac.compare_digest(expected.encode("ascii"), signature.encode("utf-8")):
        raise ApiError(403, "forbidden", "Invalid webhook signature")
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"processed": 0}), 200
    processed = whatsapp.process_webhook_payload(
        engine_of(current_app), payload, queue=_queue_media
    )
    return jsonify({"processed": processed}), 200
