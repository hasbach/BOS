"""Customers API, ``/api/v1/customers`` (M2, US-03)."""

from __future__ import annotations

import uuid
from typing import Any

from flask import Blueprint, jsonify, request
from flask.typing import ResponseReturnValue

from app.api.common import client_ip, json_body, require_record, validation_failed
from app.core.idempotency import idempotent
from app.core.identifiers import InvalidIdentifier, normalize_phone
from app.core.permissions import require
from app.core.request_context import current_user, not_found_in_tenant, request_db
from app.errors import ApiError
from app.services import customers
from app.services.common import NotFound
from app.services.customers import CustomerIn, CustomerPhoneInUse

bp = Blueprint("customers", __name__, url_prefix="/api/v1")

NAME_MAX = 120
ADDRESS_MAX = 300
AREA_MAX = 120
LANDMARK_MAX = 200
NOTES_MAX = 500
Q_MAX = 100


def _actor() -> customers.Actor:
    user = current_user()
    return customers.Actor(user_id=user.user_id, tenant_id=user.tenant_id, ip=client_ip())


def _opt_str(body: dict[str, Any], field: str, max_len: int, errors: dict[str, str]) -> str | None:
    raw = body.get(field)
    if raw is None:
        return None
    if not isinstance(raw, str):
        errors[field] = "invalid"
        return None
    cleaned = raw.strip()
    if len(cleaned) > max_len:
        errors[field] = "too_long"
        return None
    return cleaned or None


@bp.get("/customers")
@require("order.create")
def list_customers() -> ResponseReturnValue:
    errors: dict[str, str] = {}
    q = request.args.get("q")
    if q is not None:
        q = q.strip() or None
        if q is not None and len(q) > Q_MAX:
            errors["q"] = "too_long"
    limit = 20
    raw_limit = request.args.get("limit")
    if raw_limit is not None:
        try:
            limit = int(raw_limit)
            if not 1 <= limit <= 50:
                errors["limit"] = "invalid"
        except ValueError:
            errors["limit"] = "invalid"
    if errors:
        raise validation_failed(errors)
    items = customers.list_customers(request_db(), q=q, limit=limit)
    return jsonify({"customers": items}), 200


@bp.post("/customers")
@require("order.create")
def create_customer() -> ResponseReturnValue:
    body = json_body()
    errors: dict[str, str] = {}

    raw_name = body.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if not name:
        errors["name"] = "required"
    elif len(name) > NAME_MAX:
        errors["name"] = "too_long"

    raw_phone = body.get("phone")
    phone = ""
    if not isinstance(raw_phone, str) or not raw_phone.strip():
        errors["phone"] = "required"
    else:
        try:
            phone = normalize_phone(raw_phone)
        except InvalidIdentifier:
            errors["phone"] = "invalid_phone"

    address_line = _opt_str(body, "address_line", ADDRESS_MAX, errors)
    area = _opt_str(body, "area", AREA_MAX, errors)
    landmark = _opt_str(body, "landmark", LANDMARK_MAX, errors)
    notes = _opt_str(body, "notes", NOTES_MAX, errors)

    if errors:
        raise validation_failed(errors)

    data = CustomerIn(
        name=name,
        phone=phone,
        address_line=address_line,
        area=area,
        landmark=landmark,
        notes=notes,
    )

    def _create() -> tuple[uuid.UUID, ResponseReturnValue]:
        try:
            created = customers.create_customer(request_db(), _actor(), data)
        except CustomerPhoneInUse:
            raise ApiError(
                409,
                "customer_phone_in_use",
                "Another customer already uses this phone number",
                fields={"phone": "in_use"},
            ) from None
        return uuid.UUID(created["id"]), (jsonify(created), 201)

    def _replay(customer_id: uuid.UUID) -> ResponseReturnValue:
        return jsonify(customers.get_customer(request_db(), customer_id)), 201

    return idempotent("customer", create=_create, replay=_replay)


@bp.get("/customers/<uuid:customer_id>")
@require("order.create")
def get_customer(customer_id: uuid.UUID) -> ResponseReturnValue:
    try:
        return jsonify(customers.get_customer(request_db(), customer_id)), 200
    except NotFound as missing:
        not_found_in_tenant(missing.target_type, missing.target_id)


@bp.patch("/customers/<uuid:customer_id>")
@require("order.create")
def update_customer(customer_id: uuid.UUID) -> ResponseReturnValue:
    require_record("customer", customer_id)
    body = json_body()
    errors: dict[str, str] = {}
    patch: dict[str, Any] = {}

    if "name" in body:
        raw_name = body["name"]
        name = raw_name.strip() if isinstance(raw_name, str) else ""
        if not name:
            errors["name"] = "required"
        elif len(name) > NAME_MAX:
            errors["name"] = "too_long"
        else:
            patch["name"] = name

    if "phone" in body:
        raw_phone = body["phone"]
        if not isinstance(raw_phone, str) or not raw_phone.strip():
            errors["phone"] = "invalid_phone"
        else:
            try:
                patch["phone"] = normalize_phone(raw_phone)
            except InvalidIdentifier:
                errors["phone"] = "invalid_phone"

    for field, max_len in (
        ("address_line", ADDRESS_MAX),
        ("area", AREA_MAX),
        ("landmark", LANDMARK_MAX),
        ("notes", NOTES_MAX),
    ):
        if field in body:
            patch[field] = _opt_str(body, field, max_len, errors)

    if errors:
        raise validation_failed(errors)

    try:
        updated = customers.update_customer(request_db(), _actor(), customer_id, patch)
    except NotFound as missing:
        not_found_in_tenant(missing.target_type, missing.target_id)
    except CustomerPhoneInUse:
        raise ApiError(
            409,
            "customer_phone_in_use",
            "Another customer already uses this phone number",
            fields={"phone": "in_use"},
        ) from None
    return jsonify(updated), 200
