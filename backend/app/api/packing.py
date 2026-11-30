"""Packing API, ``/api/v1/packing`` (M3, US-05)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from flask import Blueprint, jsonify
from flask.typing import ResponseReturnValue

from app.api.common import client_ip, json_body, require_record, validation_failed
from app.core.permissions import require
from app.core.request_context import (
    current_user,
    not_found_in_scope,
    not_found_in_tenant,
    request_db,
)
from app.errors import ApiError
from app.services import packing
from app.services.common import NotFound
from app.services.orders import OrderConflict, OutOfScope

bp = Blueprint("packing", __name__, url_prefix="/api/v1")


def _actor() -> packing.Actor:
    user = current_user()
    return packing.Actor(user_id=user.user_id, tenant_id=user.tenant_id, ip=client_ip())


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


@bp.get("/packing/queue")
@require("packing.work", store_filtered=True)
def get_queue() -> ResponseReturnValue:
    with _outcomes():
        items = packing.list_queue(request_db(), current_user().access)
    return jsonify({"queue": items}), 200


@bp.get("/packing/orders/<uuid:order_id>")
@require("packing.work", store_filtered=True)
def get_picklist(order_id: uuid.UUID) -> ResponseReturnValue:
    with _outcomes():
        return jsonify(packing.get_picklist(request_db(), current_user().access, order_id)), 200


@bp.post("/packing/orders/<uuid:order_id>/start")
@require("packing.work", store_filtered=True)
def start_picking(order_id: uuid.UUID) -> ResponseReturnValue:
    with _outcomes():
        res = packing.start_picking(request_db(), current_user().access, _actor(), order_id)
    return jsonify(res), 200


@bp.post("/packing/orders/<uuid:order_id>/check-line")
@require("packing.work", store_filtered=True)
def check_line(order_id: uuid.UUID) -> ResponseReturnValue:
    require_record("order", order_id)
    body = json_body()
    errors: dict[str, str] = {}
    raw_line = body.get("order_line_id")
    line_id: uuid.UUID | None = None
    if not isinstance(raw_line, str):
        errors["order_line_id"] = "required"
    else:
        try:
            line_id = uuid.UUID(raw_line)
        except ValueError:
            errors["order_line_id"] = "invalid"

    qty = body.get("picked_quantity")
    if isinstance(qty, bool) or not isinstance(qty, int) or qty < 0 or qty > 1_000_000:
        errors["picked_quantity"] = "invalid"

    if errors or line_id is None or not isinstance(qty, int):
        raise validation_failed(errors)
    assert line_id is not None
    assert isinstance(qty, int)

    with _outcomes():
        res = packing.check_line(
            request_db(), current_user().access, _actor(), order_id, line_id, qty
        )
    return jsonify(res), 200


@bp.post("/packing/orders/<uuid:order_id>/exception")
@require("packing.work", store_filtered=True)
def flag_exception(order_id: uuid.UUID) -> ResponseReturnValue:
    require_record("order", order_id)
    body = json_body()
    raw_note = body.get("note")
    note = raw_note.strip() if isinstance(raw_note, str) else ""
    if not note:
        raise validation_failed({"note": "required"})
    if len(note) > 500:
        raise validation_failed({"note": "too_long"})
    with _outcomes():
        res = packing.flag_exception(request_db(), current_user().access, _actor(), order_id, note)
    return jsonify(res), 200


@bp.post("/packing/orders/<uuid:order_id>/pack")
@require("packing.work", store_filtered=True)
def mark_packed(order_id: uuid.UUID) -> ResponseReturnValue:
    require_record("order", order_id)
    body = json_body() if body_present() else {}
    raw_override = body.get("override_reason")
    override_reason = (
        raw_override.strip()[:500]
        if isinstance(raw_override, str) and raw_override.strip()
        else None
    )
    with _outcomes():
        res = packing.mark_packed(
            request_db(), current_user().access, _actor(), order_id, override_reason
        )
    return jsonify(res), 200


def body_present() -> bool:
    from flask import request

    return bool(request.get_data(cache=True))
