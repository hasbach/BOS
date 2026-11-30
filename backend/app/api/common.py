"""Helpers shared by the API blueprints: request bodies, field checks, response shapes."""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from flask import Response, current_app, request

from app.core import sessions
from app.core.identifiers import InvalidIdentifier
from app.errors import ApiError
from app.services.common import IssuedLink


def json_body() -> dict[str, Any]:
    """The JSON object sent with the request; anything else is a validation error."""
    body = request.get_json(silent=True)
    if body is None and not request.get_data(cache=True):
        return {}
    if not isinstance(body, dict):
        raise ApiError(400, "validation_failed", "The request body must be a JSON object")
    return body


def validation_failed(fields: dict[str, str]) -> ApiError:
    return ApiError(400, "validation_failed", "Some fields are not valid", fields=fields)


def text_field(
    body: dict[str, Any],
    name: str,
    max_length: int,
    errors: dict[str, str],
    *,
    required: bool = True,
) -> str | None:
    """A trimmed text field of 1 to ``max_length`` characters; problems go into ``errors``."""
    value = body.get(name)
    if value is None:
        if required:
            errors[name] = "required"
        return None
    if not isinstance(value, str):
        errors[name] = "invalid"
        return None
    value = value.strip()
    if not value:
        errors[name] = "required"
        return None
    if len(value) > max_length:
        errors[name] = "too_long"
        return None
    return value


def identifier_field(
    body: dict[str, Any], name: str, normalize: Callable[[str], str], errors: dict[str, str]
) -> str | None:
    """An optional phone number or email, normalized; absent or blank gives ``None``."""
    value = body.get(name)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        errors[name] = "invalid"
        return None
    try:
        return normalize(value)
    except InvalidIdentifier as exc:
        errors[name] = exc.code
        return None


def iso(moment: datetime) -> str:
    """ISO 8601 in UTC, as the contract requires."""
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return iso(value)
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    return value


def link_result(link: IssuedLink) -> dict[str, str]:
    """A one-time link, for the one response that creates it."""
    return {"link": link.url, "expires_at": iso(link.expires_at)}


def client_ip() -> str | None:
    return request.remote_addr


def user_agent() -> str:
    return request.headers.get("User-Agent", "")


def set_cookie(response: Response, token: str, *, operator: bool) -> None:
    from app import get_config

    sessions.set_session_cookie(response, token, operator=operator, config=get_config(current_app))


def clear_cookie(response: Response, *, operator: bool) -> None:
    from app import get_config

    sessions.clear_session_cookie(response, operator=operator, config=get_config(current_app))


def encode_cursor(at: datetime, record_id: uuid.UUID) -> str:
    """An opaque keyset position (a time and an id), as the history and catalog lists use."""
    raw = json.dumps([at.isoformat(), str(record_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(raw: str) -> tuple[datetime, uuid.UUID] | None:
    """The position in a cursor from ``encode_cursor``; None if it is not one."""
    try:
        at, record_id = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        position = (datetime.fromisoformat(at), uuid.UUID(record_id))
    except (ValueError, TypeError, binascii.Error):
        return None
    return position if position[0].tzinfo is not None else None


# Tables a route may look a record up in before reading its body (see ``require_record``).
_RECORD_TABLES = {
    "customer": "customers",
    "order": "orders",
    "courier": "couriers",
    "shipment": "shipments",
    "order_return": "order_returns",
    "whatsapp_conversation": "whatsapp_conversations",
}


def require_record(target_type: str, record_id: uuid.UUID) -> None:
    """Answer 404 ``not_found`` (``access.denied_tenant``) unless this business has the record.

    Called before the request body is read, so that another business's id and a made-up id
    get the same answer whatever the body (row-level security hides the other business).
    """
    from sqlalchemy import text

    from app.core.request_context import not_found_in_tenant, request_db

    table = _RECORD_TABLES[target_type]
    found = request_db().execute(
        text(f"SELECT 1 FROM {table} WHERE id = :id"),  # noqa: S608 - fixed table names
        {"id": record_id},
    )
    if found.first() is None:
        not_found_in_tenant(target_type, record_id)
