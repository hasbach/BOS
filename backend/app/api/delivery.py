"""Delivery, couriers, COD settlements, and returns API (M3, US-06)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from typing import Any

from flask import Blueprint, Response, current_app, jsonify, request, stream_with_context
from flask.typing import ResponseReturnValue

from app.api.common import client_ip, json_body, require_record, validation_failed
from app.core.db import engine_of
from app.core.idempotency import idempotent
from app.core.permissions import require
from app.core.request_context import (
    current_user,
    not_found_in_scope,
    not_found_in_tenant,
    request_db,
)
from app.core.tenancy import tenant_transaction
from app.errors import ApiError
from app.services import delivery
from app.services.common import NotFound
from app.services.delivery import SHIPMENT_STATUSES, CourierNameInUse
from app.services.orders import OrderConflict, OutOfScope

bp = Blueprint("delivery", __name__, url_prefix="/api/v1")

CURRENCIES = frozenset({"USD", "LBP"})
REMITTANCE_KINDS = frozenset({"remittance", "adjustment", "dispute", "courier_fee"})
RETURN_ACTIONS = frozenset({"restock", "damaged"})


def _actor() -> delivery.Actor:
    user = current_user()
    return delivery.Actor(user_id=user.user_id, tenant_id=user.tenant_id, ip=client_ip())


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
    except CourierNameInUse:
        raise ApiError(
            409,
            "courier_name_in_use",
            "Another courier already uses this name",
            fields={"name": "in_use"},
        ) from None


def _opt_uuid(
    raw: Any, field: str, errors: dict[str, str], *, required: bool = False
) -> uuid.UUID | None:
    if raw is None or raw == "":
        if required:
            errors[field] = "required"
        return None
    if not isinstance(raw, str):
        errors[field] = "invalid"
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        errors[field] = "invalid"
        return None


def _parse_decimal(
    raw: Any, field: str, errors: dict[str, str], *, allow_negative: bool = False
) -> Decimal | None:
    if raw is None:
        return None
    try:
        val = Decimal(str(raw).strip())
    except InvalidOperation:
        errors[field] = "invalid"
        return None
    if not allow_negative and val < Decimal("0"):
        errors[field] = "invalid"
        return None
    return val


# ---- Couriers -----------------------------------------------------------------------------------


@bp.get("/couriers")
@require("dispatch.work")
def list_couriers() -> ResponseReturnValue:
    return jsonify({"couriers": delivery.list_couriers(request_db())}), 200


@bp.post("/couriers")
@require("dispatch.work")
def create_courier() -> ResponseReturnValue:
    body = json_body()
    errors: dict[str, str] = {}
    raw_name = body.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if not name:
        errors["name"] = "required"
    elif len(name) > 120:
        errors["name"] = "too_long"

    currency = body.get("currency", "USD")
    if currency not in CURRENCIES:
        errors["currency"] = "invalid"
        currency = "USD"
    fee = _parse_decimal(body.get("default_fee", "0"), "default_fee", errors)
    if fee is None:
        fee = Decimal("0")
    if errors:
        raise validation_failed(errors)

    raw_phone = body.get("phone")
    phone = raw_phone.strip()[:32] if isinstance(raw_phone, str) and raw_phone.strip() else None
    raw_notes = body.get("notes")
    notes = raw_notes.strip()[:500] if isinstance(raw_notes, str) and raw_notes.strip() else None

    def _create() -> tuple[uuid.UUID, ResponseReturnValue]:
        with _outcomes():
            cid, res = delivery.create_courier(
                request_db(),
                _actor(),
                name=name,
                phone=phone,
                default_fee=fee,
                currency=currency,
                notes=notes,
            )
        return cid, (jsonify(res), 201)

    def _replay(cid: uuid.UUID) -> ResponseReturnValue:
        with _outcomes():
            return jsonify(delivery.get_courier(request_db(), cid)), 201

    return idempotent("courier", create=_create, replay=_replay)


@bp.patch("/couriers/<uuid:courier_id>")
@require("dispatch.work")
def update_courier(courier_id: uuid.UUID) -> ResponseReturnValue:
    require_record("courier", courier_id)
    body = json_body()
    errors: dict[str, str] = {}
    patch: dict[str, Any] = {}
    if "name" in body:
        n = body["name"].strip() if isinstance(body["name"], str) else ""
        if not n:
            errors["name"] = "required"
        else:
            patch["name"] = n[:120]
    if "phone" in body:
        patch["phone"] = (
            body["phone"].strip()[:32]
            if isinstance(body["phone"], str) and body["phone"].strip()
            else None
        )
    if "default_fee" in body:
        fee = _parse_decimal(body["default_fee"], "default_fee", errors)
        if fee is not None:
            patch["default_fee"] = fee
    if "currency" in body:
        if body["currency"] not in CURRENCIES:
            errors["currency"] = "invalid"
        else:
            patch["currency"] = body["currency"]
    if "is_active" in body:
        patch["is_active"] = bool(body["is_active"])
    if "notes" in body:
        patch["notes"] = (
            body["notes"].strip()[:500]
            if isinstance(body["notes"], str) and body["notes"].strip()
            else None
        )
    if errors:
        raise validation_failed(errors)
    with _outcomes():
        return jsonify(delivery.update_courier(request_db(), _actor(), courier_id, patch)), 200


# ---- Shipments & Manifests ----------------------------------------------------------------------


@bp.get("/delivery/shipments")
@require("dispatch.work", store_filtered=True)
def list_shipments() -> ResponseReturnValue:
    errors: dict[str, str] = {}
    courier_id = _opt_uuid(request.args.get("courier_id"), "courier_id", errors)
    status = request.args.get("status") or None
    if status and status not in SHIPMENT_STATUSES:
        errors["status"] = "invalid"
    if errors:
        raise validation_failed(errors)
    with _outcomes():
        items = delivery.list_shipments(
            request_db(), current_user().access, courier_id=courier_id, status=status
        )
    return jsonify({"shipments": items}), 200


@bp.post("/delivery/shipments")
@require("dispatch.work", store_filtered=True)
def create_shipment() -> ResponseReturnValue:
    body = json_body()
    errors: dict[str, str] = {}
    order_id = _opt_uuid(body.get("order_id"), "order_id", errors, required=True)
    courier_id = _opt_uuid(body.get("courier_id"), "courier_id", errors, required=True)
    fee = (
        _parse_decimal(body.get("courier_fee"), "courier_fee", errors)
        if "courier_fee" in body
        else None
    )
    if errors or order_id is None or courier_id is None:
        raise validation_failed(errors)
    assert order_id is not None and courier_id is not None

    tracking_ref = (
        body["tracking_ref"].strip()[:80]
        if isinstance(body.get("tracking_ref"), str) and body["tracking_ref"].strip()
        else None
    )
    notes = (
        body["notes"].strip()[:500]
        if isinstance(body.get("notes"), str) and body["notes"].strip()
        else None
    )

    def _create() -> tuple[uuid.UUID, ResponseReturnValue]:
        with _outcomes():
            sid, res = delivery.dispatch_shipment(
                request_db(),
                current_user().access,
                _actor(),
                order_id=order_id,
                courier_id=courier_id,
                tracking_ref=tracking_ref,
                courier_fee=fee,
                notes=notes,
            )
        return sid, (jsonify(res), 201)

    def _replay(sid: uuid.UUID) -> ResponseReturnValue:
        with _outcomes():
            return jsonify(delivery._fetch_shipment(request_db(), sid)), 201

    return idempotent("shipment", create=_create, replay=_replay)


@bp.get("/delivery/manifest")
@require("dispatch.work", store_filtered=True)
def export_manifest() -> ResponseReturnValue:
    errors: dict[str, str] = {}
    courier_id = _opt_uuid(request.args.get("courier_id"), "courier_id", errors)
    status = request.args.get("status") or "with_courier"
    if status not in SHIPMENT_STATUSES:
        errors["status"] = "invalid"
    if errors:
        raise validation_failed(errors)
    engine = engine_of(current_app)
    user = current_user()
    tenant_id = user.tenant_id
    access = user.access

    def _generate() -> Iterator[str]:
        with tenant_transaction(engine, tenant_id) as db:
            yield from delivery.iter_manifest_csv(
                db, access, courier_id=courier_id, status=status
            )

    return Response(
        stream_with_context(_generate()),
        status=200,
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="bos-manifest.csv"'},
    )


@bp.post("/delivery/shipments/<uuid:shipment_id>/status")
@require("dispatch.work", store_filtered=True)
def update_shipment_status(shipment_id: uuid.UUID) -> ResponseReturnValue:
    require_record("shipment", shipment_id)
    body = json_body()
    status = body.get("status")
    if not isinstance(status, str) or status not in SHIPMENT_STATUSES:
        raise validation_failed({"status": "invalid"})
    assert isinstance(status, str)
    raw_note = body.get("note")
    note = raw_note.strip() if isinstance(raw_note, str) and raw_note.strip() else None
    if note and len(note) > 500:
        raise validation_failed({"note": "too_long"})
    with _outcomes():
        res = delivery.update_shipment_status(
            request_db(), current_user().access, _actor(), shipment_id, status, note
        )
    return jsonify(res), 200


# ---- COD Settlements ----------------------------------------------------------------------------


@bp.get("/settlements/summary")
@require("settlement.manage")
def get_settlement_summary() -> ResponseReturnValue:
    currency = request.args.get("currency", "USD")
    if currency not in CURRENCIES:
        raise validation_failed({"currency": "invalid"})
    return jsonify({"couriers": delivery.settlement_summary(request_db(), currency=currency)}), 200


@bp.get("/settlements/entries")
@require("settlement.manage")
def get_settlement_entries() -> ResponseReturnValue:
    errors: dict[str, str] = {}
    courier_id = _opt_uuid(request.args.get("courier_id"), "courier_id", errors)
    if errors:
        raise validation_failed(errors)
    return jsonify(
        {"entries": delivery.list_settlement_entries(request_db(), courier_id=courier_id)}
    ), 200


@bp.post("/settlements/remittances")
@require("settlement.manage")
def record_remittance() -> ResponseReturnValue:
    body = json_body()
    errors: dict[str, str] = {}
    courier_id = _opt_uuid(body.get("courier_id"), "courier_id", errors, required=True)
    order_id = _opt_uuid(body.get("order_id"), "order_id", errors)
    kind = body.get("kind", "remittance")
    if kind not in REMITTANCE_KINDS:
        errors["kind"] = "invalid"
    currency = body.get("currency", "USD")
    if currency not in CURRENCIES:
        errors["currency"] = "invalid"
        currency = "USD"
    allow_neg = kind in ("adjustment", "dispute")
    amount = _parse_decimal(body.get("amount"), "amount", errors, allow_negative=allow_neg)
    if amount is None:
        errors["amount"] = "invalid"
    if errors or courier_id is None or amount is None:
        raise validation_failed(errors)
    assert courier_id is not None and amount is not None

    reference = (
        body["reference"].strip()[:120]
        if isinstance(body.get("reference"), str) and body["reference"].strip()
        else None
    )
    note = (
        body["note"].strip()[:500]
        if isinstance(body.get("note"), str) and body["note"].strip()
        else None
    )
    mark_settled = bool(body.get("mark_settled", False))

    def _create() -> tuple[uuid.UUID, ResponseReturnValue]:
        with _outcomes():
            eid, res = delivery.record_settlement(
                request_db(),
                _actor(),
                courier_id=courier_id,
                kind=kind,
                amount=amount,
                currency=currency,
                order_id=order_id,
                reference=reference,
                note=note,
                mark_settled=mark_settled,
            )
        return eid, (jsonify(res), 201)

    def _replay(eid: uuid.UUID) -> ResponseReturnValue:
        entry = delivery.get_settlement_entry(request_db(), eid)
        if entry is not None:
            return jsonify(entry), 201
        return jsonify({"id": str(eid)}), 201

    return idempotent("settlement", create=_create, replay=_replay)


# ---- Returns Quarantine & Inspection ------------------------------------------------------------


@bp.get("/returns")
@require("dispatch.work", store_filtered=True)
def list_returns() -> ResponseReturnValue:
    status = request.args.get("status") or None
    return jsonify(
        {"returns": delivery.list_returns(request_db(), current_user().access, status=status)}
    ), 200


@bp.post("/returns/<uuid:return_id>/inspect")
@require("stock.adjust")
def inspect_return(return_id: uuid.UUID) -> ResponseReturnValue:
    require_record("order_return", return_id)
    body = json_body()
    action = body.get("action")
    if not isinstance(action, str) or action not in RETURN_ACTIONS:
        raise validation_failed({"action": "invalid"})
    assert isinstance(action, str)
    raw_notes = body.get("notes")
    notes = raw_notes.strip() if isinstance(raw_notes, str) and raw_notes.strip() else None
    if notes and len(notes) > 500:
        raise validation_failed({"notes": "too_long"})
    with _outcomes():
        res = delivery.inspect_return(request_db(), _actor(), return_id, action=action, notes=notes)
    return jsonify(res), 200
