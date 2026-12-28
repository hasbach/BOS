"""What a customer sends besides text: reading it from the webhook and saving its file.

Design and limits: ``specs/005-whatsapp-inbox/media.md``. A webhook only names a file; the file
is downloaded from Meta after the message is committed, in a small background pool, and kept in
storage. A download stopped half-way is taken up again when staff open the conversation.
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from typing import Any

from flask import Flask
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.db import engine_of
from app.core.permissions import Access
from app.core.storage import (
    CHAT_MEDIA_MAX_BYTES,
    PHOTO_MIME,
    Storage,
    Suffix,
    prepare_chat_photo,
    storage_for,
)
from app.core.tenancy import tenant_transaction
from app.services.common import NotFound
from app.services.orders import OutOfScope

PICTURES = frozenset({"image", "sticker"})
MEDIA_TYPES = PICTURES | {"audio", "video", "document"}
MAX_BODY = 4096
MAX_DETAIL = 500
MAX_CONTACTS = 10
MAX_PHONES = 5
MAX_ATTEMPTS = 3

SOCKET_TIMEOUT_SECONDS = 10
# Shorter than the two minutes a claim holds, so a slow download never overlaps the next one.
DOWNLOAD_SECONDS = 100
MAX_ANSWER_BYTES = 65536

# Types a browser may show or play as themselves, with the extension of a download.
SERVED_TYPES = {
    "image/webp": ".webp",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/amr": ".amr",
    "video/mp4": ".mp4",
    "video/3gpp": ".3gp",
}

_MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{1,160}")
# The access token goes only to these hosts. One pattern over the raw text, because urllib and
# urlsplit do not read an odd url the same way (urllib also decodes %xx in the host).
_META_URL = re.compile(
    r"https://(?:[a-z0-9-]+\.)*(?:facebook\.com|fbsbx\.com|fbcdn\.net|whatsapp\.net)(?::443)?"
    r"(?:[/?][!-~]*)?",
    re.ASCII | re.IGNORECASE,
)

_CLAIMABLE = (
    "media_status = 'pending' "
    "AND (media_claimed_at IS NULL OR media_claimed_at < now() - interval '2 minutes')"
)

log = logging.getLogger("bos.whatsapp")

# Asks for a committed message's file to be downloaded: (tenant id, message id).
QueueMedia = Callable[[uuid.UUID, uuid.UUID], None]


# ---- Reading the webhook ------------------------------------------------------------------------


@dataclass(frozen=True)
class Inbound:
    """The content of a customer's message, within the limits of its columns."""

    message_type: str
    body: str = ""
    media_id: str | None = None
    media_status: str | None = None
    media_mime: str | None = None
    media_filename: str | None = None
    details: dict[str, Any] | None = None


UNSUPPORTED = Inbound("unsupported")


def clean(value: object) -> str:
    """Trimmed text from an outside payload that PostgreSQL can store; "" if it is not text."""
    if not isinstance(value, str):
        return ""
    return value.encode("utf-8", "ignore").decode("utf-8").replace("\x00", "").strip()


def objects(value: object) -> list[dict[str, Any]]:
    """The JSON objects in a payload list; anything malformed is left out."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _object(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: object) -> Inbound:
    body = clean(value)[:MAX_BODY]
    return Inbound("text", body) if body else UNSUPPORTED


def parse_message(message: dict[str, Any]) -> Inbound | None:
    """The content of one webhook message, or None when there is nothing to store."""
    kind = message.get("type", "text")
    if not isinstance(kind, str):
        return UNSUPPORTED
    value = _object(message.get(kind))
    if kind == "text":
        return _text(value.get("body"))
    if kind == "button":
        return _text(value.get("text"))
    if kind == "interactive":
        reply = _object(value.get("button_reply")) or _object(value.get("list_reply"))
        return _text(reply.get("title"))
    if kind == "reaction":
        if isinstance(message.get("reaction"), dict) and value.get("emoji") in (None, ""):
            return None  # the customer took the reaction back
        return _text(value.get("emoji"))
    if kind in MEDIA_TYPES:
        return _media(kind, value)
    if kind == "location":
        return _location(value)
    if kind == "contacts":
        return _contacts(message.get("contacts"))
    return UNSUPPORTED


def _media(kind: str, value: dict[str, Any]) -> Inbound:
    media_id = value.get("id")
    valid = isinstance(media_id, str) and _MEDIA_ID.fullmatch(media_id) is not None
    # Control and direction characters would break the download header or disguise the extension.
    filename = "".join(ch for ch in clean(value.get("filename")) if ch.isprintable())
    return Inbound(
        kind,
        clean(value.get("caption"))[:MAX_BODY],
        media_id=media_id if valid else None,
        media_status="pending" if valid else "failed",
        media_mime=clean(value.get("mime_type"))[:120] or None,
        media_filename=filename[:255] or None,
    )


def _within(value: object, limit: int) -> bool:
    # False for NaN and infinities too.
    return (
        isinstance(value, int | float) and not isinstance(value, bool) and -limit <= value <= limit
    )


def _location(value: dict[str, Any]) -> Inbound:
    latitude, longitude = value.get("latitude"), value.get("longitude")
    if not _within(latitude, 90) or not _within(longitude, 180):
        return UNSUPPORTED
    return Inbound(
        "location",
        details={
            "latitude": latitude,
            "longitude": longitude,
            "name": clean(value.get("name"))[:MAX_DETAIL] or None,
            "address": clean(value.get("address"))[:MAX_DETAIL] or None,
        },
    )


def _contacts(value: object) -> Inbound:
    contacts = []
    for contact in objects(value):
        numbers = [clean(p.get("phone"))[:MAX_DETAIL] for p in objects(contact.get("phones"))]
        phones = [number for number in numbers if number][:MAX_PHONES]
        name = clean(_object(contact.get("name")).get("formatted_name"))[:MAX_DETAIL]
        if name or phones:
            contacts.append({"name": name or phones[0], "phones": phones})
    if not contacts:
        return UNSUPPORTED
    return Inbound("contacts", details={"contacts": contacts[:MAX_CONTACTS]})


# ---- Downloading from Meta ----------------------------------------------------------------------


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """urllib would send the access token along to wherever a redirect points."""

    def redirect_request(self, *_: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirects)


class _TooLarge(Exception):
    pass


def _get(url: object, token: str, limit: int, deadline: float) -> bytes:
    if not isinstance(url, str) or not _META_URL.fullmatch(url):
        raise ValueError("not a Meta url")
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})  # noqa: S310
    with _OPENER.open(request, timeout=SOCKET_TIMEOUT_SECONDS) as answer:
        declared = answer.headers.get("Content-Length") or ""
        size = int(declared) if declared.isdecimal() else None
        if size is not None and size > limit:
            raise _TooLarge
        data = bytearray()
        while len(data) <= limit:
            if time.monotonic() > deadline:
                raise TimeoutError
            piece = answer.read1(min(65536, limit + 1 - len(data)))
            if not piece:
                break
            data += piece
    if len(data) > limit:
        raise _TooLarge
    # http.client does not report a connection that closed early.
    if not data or (size is not None and size != len(data)):
        raise EOFError
    return bytes(data)


@dataclass(frozen=True)
class _File:
    data: bytes
    suffix: Suffix
    mime: str | None
    width: int | None = None
    height: int | None = None


def _fetch(claim: Any, secret_key: str) -> _File:
    from app.services.whatsapp import decrypt_token  # that module imports this one

    deadline = time.monotonic() + DOWNLOAD_SECONDS
    token = decrypt_token(claim.access_token_encrypted, secret_key)
    answer = json.loads(
        _get(
            f"https://graph.facebook.com/v21.0/{claim.media_id}", token, MAX_ANSWER_BYTES, deadline
        )
    )
    data = _get(answer["url"], token, CHAT_MEDIA_MAX_BYTES, deadline)
    if claim.message_type in PICTURES:
        photo = prepare_chat_photo(data)
        return _File(photo.data, ".webp", PHOTO_MIME, photo.width, photo.height)
    return _File(data, ".bin", claim.media_mime or clean(answer.get("mime_type"))[:120] or None)


def _failure(exc: Exception, *, week_old: bool) -> str:
    if isinstance(exc, _TooLarge):
        return "too_large"
    if isinstance(exc, urllib.error.HTTPError):
        gone = 400 <= exc.code < 500 and exc.code not in (401, 403, 429)
        if gone and week_old:
            return "expired"
    return "failed"


def _claim(engine: Engine, tenant_id: uuid.UUID, message_id: uuid.UUID) -> Any:
    """Take the message's download for two minutes; None if it is not free or not needed."""
    with tenant_transaction(engine, tenant_id) as db:
        return db.execute(
            text(
                "UPDATE whatsapp_messages m SET media_claimed_at = clock_timestamp(), "  # noqa: S608
                "media_attempts = media_attempts + 1 "
                "FROM whatsapp_conversations c "
                "LEFT JOIN whatsapp_connections wc ON wc.store_id = c.store_id "
                f"WHERE m.id = :id AND c.id = m.conversation_id AND {_CLAIMABLE} "
                "AND media_attempts < :attempts "
                "RETURNING m.message_type, m.media_id, m.media_mime, m.media_claimed_at, "
                "m.created_at <= now() - interval '7 days' AS week_old, "
                "wc.access_token_encrypted"
            ),
            {"id": message_id, "attempts": MAX_ATTEMPTS},
        ).one_or_none()


def _record(
    engine: Engine,
    tenant_id: uuid.UUID,
    message_id: uuid.UUID,
    claim: Any,
    status: str,
    file: _File | None,
    path: str | None,
) -> bool:
    """Store the outcome; False if the message is gone or no longer ours."""
    with tenant_transaction(engine, tenant_id) as db:
        updated = db.execute(
            text(
                "UPDATE whatsapp_messages SET media_status = :status, media_path = :path, "
                "media_mime = coalesce(:mime, media_mime), media_size = :size, "
                "media_width = :width, media_height = :height "
                "WHERE id = :id AND media_status = 'pending' AND media_claimed_at = :claimed "
                "RETURNING id"
            ),
            {
                "id": message_id,
                "claimed": claim.media_claimed_at,
                "status": status,
                "path": path,
                "mime": file.mime if file else None,
                "size": len(file.data) if file else None,
                "width": file.width if file else None,
                "height": file.height if file else None,
            },
        ).one_or_none()
    return updated is not None


def download(
    engine: Engine,
    storage: Storage,
    secret_key: str,
    *,
    tenant_id: uuid.UUID,
    message_id: uuid.UUID,
) -> None:
    """Save the file of a committed message and store the outcome. Never raises.

    No transaction is open while Meta is called. Only the type of an exception is logged: its
    text can quote the token or the url.
    """
    path: str | None = None
    recorded = False
    try:
        claim = _claim(engine, tenant_id, message_id)
        if claim is None:
            return
        file: _File | None = None
        status = "ready"
        try:
            file = _fetch(claim, secret_key)
            path = storage.save(tenant_id, file.data, suffix=file.suffix)
        except Exception as exc:
            file = None
            status = _failure(exc, week_old=claim.week_old)
            code = exc.code if isinstance(exc, urllib.error.HTTPError) else "-"
            log.warning(
                "media of message %s: %s (%s, http %s)",
                message_id,
                status,
                type(exc).__name__,
                code,
            )
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
        recorded = _record(engine, tenant_id, message_id, claim, status, file, path)
    except Exception as exc:
        log.error("media of message %s not recorded (%s)", message_id, type(exc).__name__)
    finally:
        if path is not None and not recorded:
            with suppress(Exception):
                storage.delete(path)


# Threads start with the first download, so each server process gets its own.
_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bos-media")


def queue(app: Flask, tenant_id: uuid.UUID, message_id: uuid.UUID) -> None:
    """Download a committed message's file in the background; at once in tests."""
    from app import get_config

    config = get_config(app)
    job = partial(
        download,
        engine_of(app),
        storage_for(app),
        config.secret_key,
        tenant_id=tenant_id,
        message_id=message_id,
    )
    if config.testing:
        job()
        return
    try:
        _POOL.submit(job)
    except RuntimeError:
        # The server is stopping; opening the conversation queues the message again.
        log.warning("media of message %s not queued", message_id)


# ---- What the inbox shows -----------------------------------------------------------------------


def summary(message: Any) -> dict[str, Any] | None:
    """The ``media`` of a message for the API; never Meta's id or the storage path."""
    if message.media_status is None:
        return None
    return {
        "status": message.media_status,
        "mime": message.media_mime,
        "filename": message.media_filename,
        "size": message.media_size,
        "width": message.media_width,
        "height": message.media_height,
    }


def resume(
    db: Session, conversation_id: uuid.UUID, tenant_id: uuid.UUID, queue: QueueMedia
) -> None:
    """Queue the conversation's files that nobody is downloading; give up after three attempts."""
    waiting = db.execute(
        text(
            "SELECT id, media_attempts FROM whatsapp_messages "  # noqa: S608
            f"WHERE conversation_id = :cid AND {_CLAIMABLE} ORDER BY created_at"
        ),
        {"cid": conversation_id},
    ).all()
    exhausted = [m.id for m in waiting if m.media_attempts >= MAX_ATTEMPTS]
    if exhausted:
        db.execute(
            text(
                "UPDATE whatsapp_messages SET media_status = 'failed' "  # noqa: S608
                f"WHERE id = ANY(:ids) AND {_CLAIMABLE}"
            ),
            {"ids": exhausted},
        )
    for message in waiting:
        if message.media_attempts < MAX_ATTEMPTS:
            queue(tenant_id, message.id)


@dataclass(frozen=True)
class StoredMedia:
    """The file of a message and how it may be served; ``path`` is None unless it is ready."""

    message_id: uuid.UUID
    message_type: str
    path: str | None
    mime: str | None
    filename: str | None

    @property
    def served_mime(self) -> str:
        mime = (self.mime or "").split(";")[0].strip().lower()
        if self.message_type == "document" or mime not in SERVED_TYPES:
            return "application/octet-stream"
        return mime

    @property
    def attachment(self) -> bool:
        return self.served_mime not in SERVED_TYPES

    @property
    def download_name(self) -> str:
        extension = SERVED_TYPES.get(self.served_mime, ".bin")
        return self.filename or f"whatsapp-{self.message_type}-{self.message_id.hex[:8]}{extension}"


def find(
    db: Session, access: Access, conversation_id: uuid.UUID, message_id: uuid.UUID
) -> StoredMedia:
    """The message's file, for someone who may see its conversation."""
    row = db.execute(
        text(
            "SELECT c.store_id, m.id, m.message_type, m.media_path, m.media_mime, "
            "m.media_filename FROM whatsapp_conversations c "
            "LEFT JOIN whatsapp_messages m ON m.conversation_id = c.id AND m.id = :mid "
            "WHERE c.id = :cid"
        ),
        {"cid": conversation_id, "mid": message_id},
    ).one_or_none()
    if row is None:
        raise NotFound("whatsapp_conversation", conversation_id)
    if not access.can_see_store(row.store_id):
        raise OutOfScope("whatsapp_conversation", conversation_id, "chat.view")
    if row.id is None:
        raise NotFound("whatsapp_message", message_id)
    return StoredMedia(row.id, row.message_type, row.media_path, row.media_mime, row.media_filename)


def reset_failed(db: Session, message_id: uuid.UUID) -> bool:
    """Make a failed download pending again; False if it has not failed."""
    reset = db.execute(
        text(
            "UPDATE whatsapp_messages SET media_status = 'pending', media_attempts = 0, "
            "media_claimed_at = NULL WHERE id = :id AND media_status = 'failed' RETURNING id"
        ),
        {"id": message_id},
    ).one_or_none()
    return reset is not None


def status_of(db: Session, message_id: uuid.UUID) -> str | None:
    status: str | None = db.execute(
        text("SELECT media_status FROM whatsapp_messages WHERE id = :id"), {"id": message_id}
    ).scalar_one()
    return status
