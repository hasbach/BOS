"""Orders API, ``/api/v1/orders`` (M2, US-03, US-04, US-07 core)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from typing import Any

from flask import Blueprint, jsonify, request
from flask.typing import ResponseReturnValue

from app.api.common import client_ip, json_body, require_record, validation_failed
from app.core.idempotency import idempotent
from app.core.permissions import require
from app.core.request_context import (
    current_user,
    not_found_in_scope,
    not_found_in_tenant,
    request_db,
)
from app.errors import ApiError
from app.services import allocation, orders
from app.services.common import NotFound
from app.services.orders import DraftIn, LineIn, OrderConflict, OrderValidation, OutOfScope

bp = Blueprint("orders", __name__, url_prefix="/api/v1")

CURRENCIES = frozenset({"USD", "LBP"})
SOURCE_CHANNELS = frozenset({"whatsapp", "instagram", "facebook", "phone", "in_person", "other"})
SALES_STATUSES = frozenset({"draft", "confirmed", "cancelled"})
FULFILLMENT_STATUSES = frozenset({"pending_pick", "picking", "packed", "dispatched", "exception"})
DELIVERY_STATUSES = frozenset(
    {
        "not_assigned",
        "with_courier",
        "delivered",
        "failed",
        "rescheduled",
        "returning",
        "returned",
        "lost",
    }
)
PAYMENT_STATUSES = frozenset(
    {"not_collected", "collected_by_courier", "partially_remitted", "settled"}
)
MAX_LINES = 100
MAX_MONEY = Decimal("99999999999.99")
_MONEY_RE = re.compile(r"^[0-9]{1,16}(\.[0-9]{1,2})?$", re.ASCII)


def _actor() -> orders.Actor:
    user = current_user()
    return orders.Actor(user_id=user.user_id, tenant_id=user.tenant_id, ip=client_ip())


@contextmanager
def _outcomes() -> Iterator[None]:
    try:
        yield
    except NotFound as missing:
        not_found_in_tenant(missing.target_type, missing.target_id)
    except OutOfScope as outside:
        not_found_in_scope(outside.target_type, outside.target_id, outside.permission)
    except OrderValidation as exc:
        raise validation_failed(exc.fields) from None
    except OrderConflict as exc:
        raise ApiError(409, exc.code, exc.message, extra=exc.extra) from None
    except allocation.AllocationRefused as exc:
        if exc.code == "insufficient_stock":
            raise ApiError(
                409,
                "insufficient_stock",
                "Not enough available stock for one or more items",
                extra={"lines": exc.lines},
            ) from None
        if exc.code == "variant_archived":
            raise ApiError(
                409,
                "variant_archived",
                "One or more selected variants are archived",
                extra={"lines": exc.lines},
            ) from None
        raise ApiError(409, exc.code, "Stock reservation refused") from None


def _parse_uuid(
    value: Any, field: str, errors: dict[str, str], *, required: bool = False
) -> uuid.UUID | None:
    if value is None:
        if required:
            errors[field] = "required"
        return None
    if not isinstance(value, str):
        errors[field] = "invalid"
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        errors[field] = "invalid"
        return None


def _parse_money(
    value: Any, field: str, currency: str, errors: dict[str, str], *, default: Decimal | None = None
) -> Decimal | None:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        errors[field] = "invalid"
        return None
    text_val = str(value).strip()
    if not _MONEY_RE.match(text_val):
        errors[field] = "invalid"
        return None
    try:
        amount = Decimal(text_val)
    except InvalidOperation:
        errors[field] = "invalid"
        return None
    if amount < Decimal("0") or amount > MAX_MONEY:
        errors[field] = "invalid"
        return None
    if currency == "LBP" and amount != amount.to_integral_value():
        errors[field] = "not_whole"
        return None
    return amount


def _parse_lines(raw_lines: Any, currency: str, errors: dict[str, str]) -> tuple[LineIn, ...]:
    if not isinstance(raw_lines, list):
        errors["lines"] = "invalid"
        return ()
    if len(raw_lines) > MAX_LINES:
        errors["lines"] = "too_many"
        return ()
    parsed: list[LineIn] = []
    for idx, item in enumerate(raw_lines):
        if not isinstance(item, dict):
            errors[f"lines.{idx}"] = "invalid"
            continue
        store_id = _parse_uuid(
            item.get("owning_store_id"), f"lines.{idx}.owning_store_id", errors, required=True
        )
        is_custom = bool(item.get("is_custom", False))
        qty_raw = item.get("quantity")
        if (
            isinstance(qty_raw, bool)
            or not isinstance(qty_raw, int)
            or not 1 <= qty_raw <= 1_000_000
        ):
            errors[f"lines.{idx}.quantity"] = "invalid"
            continue
        variant_id = _parse_uuid(
            item.get("variant_id"),
            f"lines.{idx}.variant_id",
            errors,
            required=not is_custom,
        )
        custom_desc = item.get("custom_description")
        if is_custom:
            if not isinstance(custom_desc, str) or not custom_desc.strip():
                errors[f"lines.{idx}.custom_description"] = "required"
                continue
            custom_desc = custom_desc.strip()[:200]
        else:
            custom_desc = None
        unit_price = _parse_money(
            item.get("unit_price"), f"lines.{idx}.unit_price", currency, errors
        )
        if is_custom and unit_price is None:
            errors[f"lines.{idx}.unit_price"] = "invalid"
            continue
        if store_id is not None:
            parsed.append(
                LineIn(
                    owning_store_id=store_id,
                    quantity=qty_raw,
                    is_custom=is_custom,
                    variant_id=variant_id,
                    custom_description=custom_desc,
                    unit_price=unit_price,
                )
            )
    return tuple(parsed)


def _opt_text(body: dict[str, Any], field: str, max_len: int) -> str | None:
    raw = body.get(field)
    if raw is None or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    return cleaned[:max_len] if cleaned else None


@bp.get("/orders")
@require("store.view", store_filtered=True)
def list_orders() -> ResponseReturnValue:
    args = request.args
    errors: dict[str, str] = {}
    q = args.get("q")
    if q is not None:
        q = q.strip() or None
        if q is not None and len(q) > 100:
            errors["q"] = "too_long"

    sales_status = args.get("sales_status") or None
    if sales_status and sales_status not in SALES_STATUSES:
        errors["sales_status"] = "invalid"

    fulfillment_status = args.get("fulfillment_status") or None
    if fulfillment_status and fulfillment_status not in FULFILLMENT_STATUSES:
        errors["fulfillment_status"] = "invalid"

    delivery_status = args.get("delivery_status") or None
    if delivery_status and delivery_status not in DELIVERY_STATUSES:
        errors["delivery_status"] = "invalid"

    payment_status = args.get("payment_status") or None
    if payment_status and payment_status not in PAYMENT_STATUSES:
        errors["payment_status"] = "invalid"

    source_channel = args.get("source_channel") or None
    if source_channel and source_channel not in SOURCE_CHANNELS:
        errors["source_channel"] = "invalid"

    store_id = _parse_uuid(args.get("store_id") or None, "store_id", errors)

    limit = 25
    raw_limit = args.get("limit")
    if raw_limit is not None:
        try:
            limit = int(raw_limit)
            if not 1 <= limit <= 50:
                errors["limit"] = "invalid"
        except ValueError:
            errors["limit"] = "invalid"

    if errors:
        raise validation_failed(errors)

    with _outcomes():
        items = orders.list_orders(
            request_db(),
            current_user().access,
            q=q,
            sales_status=sales_status,
            fulfillment_status=fulfillment_status,
            delivery_status=delivery_status,
            payment_status=payment_status,
            store_id=store_id,
            source_channel=source_channel,
            limit=limit,
        )
    return jsonify({"orders": items}), 200


@bp.post("/orders")
@require("order.create", store_filtered=True)
def create_order() -> ResponseReturnValue:
    body = json_body()
    errors: dict[str, str] = {}

    source_store_id = _parse_uuid(
        body.get("source_store_id"), "source_store_id", errors, required=True
    )
    source_channel = body.get("source_channel", "whatsapp")
    if not isinstance(source_channel, str) or source_channel not in SOURCE_CHANNELS:
        errors["source_channel"] = "invalid"
    currency = body.get("currency", "USD")
    if not isinstance(currency, str) or currency not in CURRENCIES:
        errors["currency"] = "invalid"
        currency = "USD"

    customer_id = _parse_uuid(body.get("customer_id"), "customer_id", errors)
    delivery_fee = _parse_money(
        body.get("delivery_fee"), "delivery_fee", currency, errors, default=Decimal("0.00")
    )
    discount_amount = _parse_money(
        body.get("discount_amount"), "discount_amount", currency, errors, default=Decimal("0.00")
    )
    lines = _parse_lines(body.get("lines", []), currency, errors)

    if errors or source_store_id is None or delivery_fee is None or discount_amount is None:
        raise validation_failed(errors)
    assert source_store_id is not None
    assert delivery_fee is not None
    assert discount_amount is not None

    data = DraftIn(
        source_store_id=source_store_id,
        source_channel=source_channel,
        customer_id=customer_id,
        customer_name=_opt_text(body, "customer_name", 120),
        customer_phone=_opt_text(body, "customer_phone", 32),
        delivery_address=_opt_text(body, "delivery_address", 300),
        delivery_area=_opt_text(body, "delivery_area", 120),
        delivery_landmark=_opt_text(body, "delivery_landmark", 200),
        delivery_notes=_opt_text(body, "delivery_notes", 500),
        currency=currency,
        delivery_fee=delivery_fee,
        discount_amount=discount_amount,
        notes=_opt_text(body, "notes", 500),
        lines=lines,
    )

    def _create() -> tuple[uuid.UUID, ResponseReturnValue]:
        with _outcomes():
            order_id, detail = orders.create_draft(
                request_db(), current_user().access, _actor(), data
            )
        return order_id, (jsonify(detail), 201)

    def _replay(order_id: uuid.UUID) -> ResponseReturnValue:
        with _outcomes():
            return jsonify(orders.get_order(request_db(), current_user().access, order_id)), 201

    return idempotent("order", create=_create, replay=_replay)


@bp.get("/orders/<uuid:order_id>")
@require("store.view", store_filtered=True)
def get_order(order_id: uuid.UUID) -> ResponseReturnValue:
    with _outcomes():
        return jsonify(orders.get_order(request_db(), current_user().access, order_id)), 200


@bp.patch("/orders/<uuid:order_id>")
@require("order.create", store_filtered=True)
def update_order(order_id: uuid.UUID) -> ResponseReturnValue:
    require_record("order", order_id)
    body = json_body()
    errors: dict[str, str] = {}
    patch: dict[str, Any] = {}

    if "version" in body:
        ver = body["version"]
        if isinstance(ver, bool) or not isinstance(ver, int) or ver < 1:
            errors["version"] = "invalid"
        else:
            patch["version"] = ver

    if "source_store_id" in body:
        sid = _parse_uuid(body["source_store_id"], "source_store_id", errors, required=True)
        if sid is not None:
            patch["source_store_id"] = sid

    if "source_channel" in body:
        sc = body["source_channel"]
        if not isinstance(sc, str) or sc not in SOURCE_CHANNELS:
            errors["source_channel"] = "invalid"
        else:
            patch["source_channel"] = sc

    currency = "USD"
    if "currency" in body:
        cur = body["currency"]
        if not isinstance(cur, str) or cur not in CURRENCIES:
            errors["currency"] = "invalid"
        else:
            patch["currency"] = cur
            currency = cur

    if "customer_id" in body:
        patch["customer_id"] = _parse_uuid(body["customer_id"], "customer_id", errors)

    for field, max_len in (
        ("customer_name", 120),
        ("customer_phone", 32),
        ("delivery_address", 300),
        ("delivery_area", 120),
        ("delivery_landmark", 200),
        ("delivery_notes", 500),
        ("notes", 500),
    ):
        if field in body:
            patch[field] = _opt_text(body, field, max_len)

    if "delivery_fee" in body:
        fee = _parse_money(body["delivery_fee"], "delivery_fee", currency, errors)
        if fee is not None:
            patch["delivery_fee"] = fee

    if "discount_amount" in body:
        disc = _parse_money(body["discount_amount"], "discount_amount", currency, errors)
        if disc is not None:
            patch["discount_amount"] = disc

    if "lines" in body:
        patch["lines"] = _parse_lines(body["lines"], currency, errors)

    if errors:
        raise validation_failed(errors)

    with _outcomes():
        detail = orders.update_draft(request_db(), current_user().access, _actor(), order_id, patch)
    return jsonify(detail), 200


@bp.delete("/orders/<uuid:order_id>")
@require("order.create", store_filtered=True)
def delete_order(order_id: uuid.UUID) -> ResponseReturnValue:
    with _outcomes():
        orders.delete_draft(request_db(), current_user().access, _actor(), order_id)
    return "", 204


@bp.post("/orders/<uuid:order_id>/confirm")
@require("order.confirm", store_filtered=True)
def confirm_order(order_id: uuid.UUID) -> ResponseReturnValue:
    def _confirm() -> tuple[uuid.UUID, ResponseReturnValue]:
        with _outcomes():
            oid, detail = orders.confirm_order(
                request_db(), current_user().access, _actor(), order_id
            )
        return oid, (jsonify(detail), 200)

    def _replay(oid: uuid.UUID) -> ResponseReturnValue:
        with _outcomes():
            return jsonify(orders.get_order(request_db(), current_user().access, oid)), 200

    return idempotent("order_confirm", create=_confirm, replay=_replay)


@bp.post("/orders/<uuid:order_id>/cancel")
@require("order.cancel", store_filtered=True)
def cancel_order(order_id: uuid.UUID) -> ResponseReturnValue:
    require_record("order", order_id)
    body = json_body()
    raw_reason = body.get("reason")
    reason = raw_reason.strip() if isinstance(raw_reason, str) else ""
    if not reason:
        raise validation_failed({"reason": "required"})
    if len(reason) > 500:
        raise validation_failed({"reason": "too_long"})

    with _outcomes():
        detail = orders.cancel_order(
            request_db(), current_user().access, _actor(), order_id, reason
        )
    return jsonify(detail), 200


@bp.post("/orders/<uuid:order_id>/amend")
@require("order.amend", store_filtered=True)
def amend_order(order_id: uuid.UUID) -> ResponseReturnValue:
    require_record("order", order_id)
    body = json_body()
    errors: dict[str, str] = {}
    raw_reason = body.get("reason")
    reason = raw_reason.strip() if isinstance(raw_reason, str) else ""
    if not reason:
        errors["reason"] = "required"
    elif len(reason) > 500:
        errors["reason"] = "too_long"

    patch: dict[str, Any] = {}
    for field, max_len in (
        ("delivery_address", 300),
        ("delivery_area", 120),
        ("delivery_landmark", 200),
        ("delivery_notes", 500),
        ("notes", 500),
    ):
        if field in body:
            patch[field] = _opt_text(body, field, max_len)

    if "delivery_fee" in body:
        fee = _parse_money(body["delivery_fee"], "delivery_fee", "USD", errors)
        if fee is not None:
            patch["delivery_fee"] = fee
    if "discount_amount" in body:
        disc = _parse_money(body["discount_amount"], "discount_amount", "USD", errors)
        if disc is not None:
            patch["discount_amount"] = disc
    if "lines" in body:
        patch["lines"] = _parse_lines(body["lines"], "USD", errors)

    if errors:
        raise validation_failed(errors)

    with _outcomes():
        detail = orders.amend_order(
            request_db(), current_user().access, _actor(), order_id, reason, patch
        )
    return jsonify(detail), 200
