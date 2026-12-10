"""Master orders: drafts, atomic confirmation, cancellation, and controlled amendments (M2)."""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import audit
from app.core.permissions import Access
from app.services import allocation
from app.services.common import NotFound
from app.services.inventory import StockActor

TWO_PLACES = Decimal("0.01")
AMENDABLE_FULFILLMENT = frozenset({"pending_pick", "picking", "exception"})


class OutOfScope(Exception):
    """The record belongs to this business, outside the caller's stores."""

    def __init__(self, target_type: str, target_id: uuid.UUID, permission: str) -> None:
        super().__init__(f"{target_type} {target_id} outside store scope")
        self.target_type = target_type
        self.target_id = target_id
        self.permission = permission


class OrderConflict(Exception):
    """A state or concurrency conflict on an order."""

    def __init__(self, code: str, message: str, *, extra: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra or {}


class OrderValidation(Exception):
    """Domain validation error that carries field error codes."""

    def __init__(self, fields: dict[str, str]) -> None:
        super().__init__("validation_failed")
        self.fields = fields


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    ip: str | None


@dataclass(frozen=True)
class LineIn:
    owning_store_id: uuid.UUID
    quantity: int
    is_custom: bool = False
    variant_id: uuid.UUID | None = None
    custom_description: str | None = None
    unit_price: Decimal | None = None


@dataclass(frozen=True)
class DraftIn:
    source_store_id: uuid.UUID
    source_channel: str = "whatsapp"
    customer_id: uuid.UUID | None = None
    customer_name: str | None = None
    customer_phone: str | None = None
    delivery_address: str | None = None
    delivery_area: str | None = None
    delivery_landmark: str | None = None
    delivery_notes: str | None = None
    currency: str = "USD"
    delivery_fee: Decimal = Decimal("0.00")
    discount_amount: Decimal = Decimal("0.00")
    notes: str | None = None
    lines: tuple[LineIn, ...] = ()


@dataclass(frozen=True)
class _ResolvedLine:
    position: int
    owning_store_id: uuid.UUID
    is_custom: bool
    product_id: uuid.UUID | None
    variant_id: uuid.UUID | None
    inventory_item_id: uuid.UUID | None
    photo_id: uuid.UUID | None
    sku: str | None
    title_en: str | None
    title_ar: str | None
    variant_label: str | None
    custom_description: str | None
    quantity: int
    unit_price: Decimal
    line_total: Decimal


def fmt_money(value: Decimal, currency: str) -> str:
    if currency == "LBP":
        return str(int(value.to_integral_value()))
    return format(value.quantize(TWO_PLACES), "f")


def compute_totals(
    lines: list[_ResolvedLine], delivery_fee: Decimal, discount_amount: Decimal
) -> tuple[Decimal, Decimal]:
    subtotal = sum((line.line_total for line in lines), Decimal("0.00"))
    total_cod = subtotal + delivery_fee - discount_amount
    if total_cod < Decimal("0.00"):
        total_cod = Decimal("0.00")
    return subtotal.quantize(TWO_PLACES), total_cod.quantize(TWO_PLACES)


def aggregate_tracked_items(
    lines: list[tuple[uuid.UUID, int]],
) -> list[tuple[uuid.UUID, int]]:
    """Combine quantities for duplicate inventory items in deterministic order."""
    totals: dict[uuid.UUID, int] = defaultdict(int)
    for item_id, qty in lines:
        totals[item_id] += qty
    return sorted(totals.items(), key=lambda pair: pair[0])


def _stock_actor(actor: Actor) -> StockActor:
    return StockActor(
        tenant_id=actor.tenant_id,
        user_id=actor.user_id,
        ip=actor.ip,
    )


def _next_order_number(db: Session, tenant_id: uuid.UUID) -> str:
    db.execute(
        text(
            "INSERT INTO tenant_order_counters (tenant_id, last_number) "
            "VALUES (:tid, 1000) ON CONFLICT (tenant_id) DO NOTHING"
        ),
        {"tid": tenant_id},
    )
    seq: int = db.execute(
        text(
            "UPDATE tenant_order_counters SET last_number = last_number + 1 "
            "WHERE tenant_id = :tid RETURNING last_number"
        ),
        {"tid": tenant_id},
    ).scalar_one()
    return f"BOS-{seq}"


def _check_store(db: Session, access: Access, store_id: uuid.UUID, permission: str) -> None:
    exists = db.execute(
        text("SELECT 1 FROM stores WHERE id = :id"), {"id": store_id}
    ).scalar_one_or_none()
    if exists is None:
        raise NotFound("store", store_id)
    if not access.can_see_store(store_id):
        raise OutOfScope("store", store_id, permission)


def _order_store_ids(
    db: Session, order_id: uuid.UUID, source_store_id: uuid.UUID
) -> set[uuid.UUID]:
    rows = db.execute(
        text("SELECT DISTINCT owning_store_id FROM order_lines WHERE order_id = :id"),
        {"id": order_id},
    )
    return {source_store_id, *(r.owning_store_id for r in rows)}


def _check_order_readable(
    db: Session, access: Access, order_id: uuid.UUID, source_store_id: uuid.UUID
) -> None:
    if access.sees_all_stores:
        return
    stores = _order_store_ids(db, order_id, source_store_id)
    if not (stores & access.store_ids):
        raise OutOfScope("order", order_id, "store.view")


def _check_order_writable(
    db: Session, access: Access, order_id: uuid.UUID, source_store_id: uuid.UUID, permission: str
) -> None:
    if access.sees_all_stores:
        return
    stores = _order_store_ids(db, order_id, source_store_id)
    if not stores.issubset(access.store_ids):
        raise OutOfScope("order", order_id, permission)


def _resolve_lines(
    db: Session,
    access: Access,
    currency: str,
    lines: tuple[LineIn, ...],
    permission: str,
) -> list[_ResolvedLine]:
    if not lines:
        return []

    store_ids = list({line.owning_store_id for line in lines})
    existing_stores = set(
        db.execute(
            text("SELECT id FROM stores WHERE id = ANY(:ids)"),
            {"ids": store_ids},
        ).scalars()
    )

    variant_ids = list(
        {
            line.variant_id
            for line in lines
            if not line.is_custom and line.variant_id is not None
        }
    )
    variants_by_id: dict[uuid.UUID, Any] = {}
    if variant_ids:
        vrows = db.execute(
            text(
                "SELECT v.id, v.product_id, v.inventory_item_id, v.sku, v.price, v.currency, "
                "v.photo_id, p.name_en, p.name_ar, "
                "ov1.label AS opt1, ov2.label AS opt2 "
                "FROM variants v "
                "JOIN products p ON p.id = v.product_id "
                "LEFT JOIN option_values ov1 ON ov1.id = v.option1_value_id "
                "LEFT JOIN option_values ov2 ON ov2.id = v.option2_value_id "
                "WHERE v.id = ANY(:vids)"
            ),
            {"vids": variant_ids},
        )
        variants_by_id = {r.id: r for r in vrows}

    resolved: list[_ResolvedLine] = []
    for idx, line in enumerate(lines):
        if line.owning_store_id not in existing_stores:
            raise NotFound("store", line.owning_store_id)
        if not access.can_see_store(line.owning_store_id):
            raise OutOfScope("store", line.owning_store_id, permission)
        if line.is_custom:
            desc = (line.custom_description or "").strip()
            if not desc:
                raise OrderValidation({f"lines.{idx}.custom_description": "required"})
            if line.unit_price is None or line.unit_price < Decimal("0"):
                raise OrderValidation({f"lines.{idx}.unit_price": "invalid"})
            if currency == "LBP" and line.unit_price != line.unit_price.to_integral_value():
                raise OrderValidation({f"lines.{idx}.unit_price": "not_whole"})
            unit_price = line.unit_price.quantize(TWO_PLACES)
            resolved.append(
                _ResolvedLine(
                    position=idx,
                    owning_store_id=line.owning_store_id,
                    is_custom=True,
                    product_id=None,
                    variant_id=None,
                    inventory_item_id=None,
                    photo_id=None,
                    sku=None,
                    title_en=None,
                    title_ar=None,
                    variant_label=None,
                    custom_description=desc,
                    quantity=line.quantity,
                    unit_price=unit_price,
                    line_total=(unit_price * line.quantity).quantize(TWO_PLACES),
                )
            )
        else:
            if line.variant_id is None:
                raise OrderValidation({f"lines.{idx}.variant_id": "required"})
            row = variants_by_id.get(line.variant_id)
            if row is None:
                raise NotFound("variant", line.variant_id)
            parts = [p for p in (row.opt1, row.opt2) if p]
            variant_label = " / ".join(parts) if parts else None
            unit_price = (
                line.unit_price.quantize(TWO_PLACES)
                if line.unit_price is not None
                else Decimal(row.price).quantize(TWO_PLACES)
            )
            if currency == "LBP" and unit_price != unit_price.to_integral_value():
                raise OrderValidation({f"lines.{idx}.unit_price": "not_whole"})
            resolved.append(
                _ResolvedLine(
                    position=idx,
                    owning_store_id=line.owning_store_id,
                    is_custom=False,
                    product_id=row.product_id,
                    variant_id=row.id,
                    inventory_item_id=row.inventory_item_id,
                    photo_id=row.photo_id,
                    sku=row.sku,
                    title_en=row.name_en,
                    title_ar=row.name_ar,
                    variant_label=variant_label,
                    custom_description=None,
                    quantity=line.quantity,
                    unit_price=unit_price,
                    line_total=(unit_price * line.quantity).quantize(TWO_PLACES),
                )
            )
    return resolved


def _insert_lines(
    db: Session, tenant_id: uuid.UUID, order_id: uuid.UUID, lines: list[_ResolvedLine]
) -> None:
    if not lines:
        return
    db.execute(
        text(
            "INSERT INTO order_lines "
            "(id, tenant_id, order_id, position, owning_store_id, is_custom, "
            "product_id, variant_id, inventory_item_id, photo_id, sku, title_en, title_ar, "
            "variant_label, custom_description, quantity, unit_price, line_total) "
            "VALUES (:id, :tid, :oid, :pos, :store_id, :is_custom, "
            ":pid, :vid, :iid, :photo_id, :sku, :title_en, :title_ar, "
            ":vlabel, :cdesc, :qty, :uprice, :ltotal)"
        ),
        [
            {
                "id": uuid.uuid4(),
                "tid": tenant_id,
                "oid": order_id,
                "pos": line.position,
                "store_id": line.owning_store_id,
                "is_custom": line.is_custom,
                "pid": line.product_id,
                "vid": line.variant_id,
                "iid": line.inventory_item_id,
                "photo_id": line.photo_id,
                "sku": line.sku,
                "title_en": line.title_en,
                "title_ar": line.title_ar,
                "vlabel": line.variant_label,
                "cdesc": line.custom_description,
                "qty": line.quantity,
                "uprice": line.unit_price,
                "ltotal": line.line_total,
            }
            for line in lines
        ],
    )


def _fetch_detail(
    db: Session, order_id: uuid.UUID, *, access: Access | None = None
) -> dict[str, Any]:
    row = db.execute(
        text(
            "SELECT o.*, s.name AS source_store_name "
            "FROM orders o JOIN stores s ON s.id = o.source_store_id "
            "WHERE o.id = :id"
        ),
        {"id": order_id},
    ).one_or_none()
    if row is None:
        raise NotFound("order", order_id)

    line_rows = list(
        db.execute(
            text(
                "SELECT l.*, s.name AS owning_store_name, "
                "(sb.on_hand - sb.allocated) AS available_stock "
                "FROM order_lines l "
                "JOIN stores s ON s.id = l.owning_store_id "
                "LEFT JOIN stock_balances sb ON sb.inventory_item_id = l.inventory_item_id "
                "WHERE l.order_id = :id ORDER BY l.position ASC"
            ),
            {"id": order_id},
        )
    )

    if access is not None and not access.sees_all_stores:
        visible_stores = {row.source_store_id, *(lr.owning_store_id for lr in line_rows)}
        if not (visible_stores & access.store_ids):
            raise OutOfScope("order", order_id, "store.view")

    amendment_rows = list(
        db.execute(
            text(
                "SELECT a.id, a.reason, a.changes, a.actor_user_id, "
                "u.name AS actor_name, a.created_at "
                "FROM order_amendments a JOIN users u ON u.id = a.actor_user_id "
                "WHERE a.order_id = :id ORDER BY a.created_at DESC"
            ),
            {"id": order_id},
        )
    )

    currency = str(row.currency)
    lines = []
    store_ids = {row.source_store_id}
    for lr in line_rows:
        store_ids.add(lr.owning_store_id)
        avail = (
            None
            if lr.is_custom
            else (int(lr.available_stock) if lr.available_stock is not None else 0)
        )
        warning = (
            not lr.is_custom
            and row.sales_status == "draft"
            and (avail is None or avail < lr.quantity)
        )
        lines.append(
            {
                "id": str(lr.id),
                "position": lr.position,
                "owning_store_id": str(lr.owning_store_id),
                "owning_store_name": lr.owning_store_name,
                "is_custom": lr.is_custom,
                "product_id": str(lr.product_id) if lr.product_id else None,
                "variant_id": str(lr.variant_id) if lr.variant_id else None,
                "inventory_item_id": str(lr.inventory_item_id) if lr.inventory_item_id else None,
                "sku": lr.sku,
                "title_en": lr.title_en,
                "title_ar": lr.title_ar,
                "variant_label": lr.variant_label,
                "custom_description": lr.custom_description,
                "photo_id": str(lr.photo_id) if lr.photo_id else None,
                "quantity": lr.quantity,
                "unit_price": fmt_money(Decimal(lr.unit_price), currency),
                "line_total": fmt_money(Decimal(lr.line_total), currency),
                "available_stock": avail,
                "stock_warning": warning,
            }
        )

    amendments = [
        {
            "id": str(ar.id),
            "reason": ar.reason,
            "changes": ar.changes if isinstance(ar.changes, dict) else {},
            "actor_user_id": str(ar.actor_user_id),
            "actor_name": ar.actor_name,
            "created_at": ar.created_at.isoformat(),
        }
        for ar in amendment_rows
    ]

    return {
        "id": str(row.id),
        "order_number": row.order_number,
        "version": row.version,
        "customer_id": str(row.customer_id) if row.customer_id else None,
        "customer_name": row.customer_name,
        "customer_phone": row.customer_phone,
        "delivery_address": row.delivery_address,
        "delivery_area": row.delivery_area,
        "delivery_landmark": row.delivery_landmark,
        "delivery_notes": row.delivery_notes,
        "source_channel": row.source_channel,
        "source_store_id": str(row.source_store_id),
        "source_store_name": row.source_store_name,
        "sales_status": row.sales_status,
        "fulfillment_status": row.fulfillment_status,
        "delivery_status": row.delivery_status,
        "payment_status": row.payment_status,
        "integration_sync_status": row.integration_sync_status,
        "currency": currency,
        "subtotal": fmt_money(Decimal(row.subtotal), currency),
        "delivery_fee": fmt_money(Decimal(row.delivery_fee), currency),
        "discount_amount": fmt_money(Decimal(row.discount_amount), currency),
        "total_cod": fmt_money(Decimal(row.total_cod), currency),
        "allocation_id": str(row.allocation_id) if row.allocation_id else None,
        "notes": row.notes,
        "cancel_reason": row.cancel_reason,
        "line_count": len(lines),
        "store_count": len(store_ids),
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
        "lines": lines,
        "amendments": amendments,
    }


def list_orders(
    db: Session,
    access: Access,
    *,
    q: str | None = None,
    sales_status: str | None = None,
    fulfillment_status: str | None = None,
    delivery_status: str | None = None,
    payment_status: str | None = None,
    store_id: uuid.UUID | None = None,
    source_channel: str | None = None,
    limit: int = 25,
) -> list[dict[str, Any]]:
    if store_id is not None:
        _check_store(db, access, store_id, "store.view")

    where = ["true"]
    params: dict[str, Any] = {"limit": limit}

    if not access.sees_all_stores:
        allowed = list(access.store_ids)
        if not allowed:
            return []
        where.append(
            "(o.source_store_id = ANY(:allowed) OR EXISTS ("
            "SELECT 1 FROM order_lines ol "
            "WHERE ol.order_id = o.id AND ol.owning_store_id = ANY(:allowed)"
            "))"
        )
        params["allowed"] = allowed

    if q:
        where.append(
            "(lower(o.order_number) LIKE :pat OR lower(coalesce(o.customer_name, '')) LIKE :pat "
            "OR lower(coalesce(o.customer_phone, '')) LIKE :pat)"
        )
        params["pat"] = f"%{q.lower()}%"
    if sales_status:
        where.append("o.sales_status = :sales_status")
        params["sales_status"] = sales_status
    if fulfillment_status:
        where.append("o.fulfillment_status = :fulfillment_status")
        params["fulfillment_status"] = fulfillment_status
    if delivery_status:
        where.append("o.delivery_status = :delivery_status")
        params["delivery_status"] = delivery_status
    if payment_status:
        where.append("o.payment_status = :payment_status")
        params["payment_status"] = payment_status
    if source_channel:
        where.append("o.source_channel = :source_channel")
        params["source_channel"] = source_channel
    if store_id is not None:
        where.append(
            "(o.source_store_id = :store_id OR EXISTS ("
            "SELECT 1 FROM order_lines ol "
            "WHERE ol.order_id = o.id AND ol.owning_store_id = :store_id"
            "))"
        )
        params["store_id"] = store_id

    sql = (
        "WITH page AS ("  # noqa: S608
        "SELECT o.id, o.order_number, o.customer_id, o.customer_name, o.customer_phone, "
        "o.source_channel, o.source_store_id, s.name AS source_store_name, "
        "o.sales_status, o.fulfillment_status, o.delivery_status, o.payment_status, "
        "o.integration_sync_status, o.currency, o.subtotal, o.delivery_fee, "
        "o.discount_amount, o.total_cod, o.created_at, o.updated_at, o.confirmed_at "
        "FROM orders o JOIN stores s ON s.id = o.source_store_id "
        f"WHERE {' AND '.join(where)} "
        "ORDER BY o.created_at DESC, o.id DESC LIMIT :limit"
        ") "
        "SELECT p.*, "
        "coalesce(agg.line_count, 0) AS line_count, "
        "coalesce(agg.other_store_count, 0) + 1 AS store_count "
        "FROM page p "
        "LEFT JOIN LATERAL ("
        "SELECT count(*) AS line_count, "
        "count(DISTINCT ol.owning_store_id) FILTER ("
        "WHERE ol.owning_store_id <> p.source_store_id"
        ") AS other_store_count "
        "FROM order_lines ol WHERE ol.order_id = p.id"
        ") agg ON true "
        "ORDER BY p.created_at DESC, p.id DESC"
    )
    rows = db.execute(text(sql), params)
    result = []
    for r in rows:
        cur = str(r.currency)
        result.append(
            {
                "id": str(r.id),
                "order_number": r.order_number,
                "customer_id": str(r.customer_id) if r.customer_id else None,
                "customer_name": r.customer_name,
                "customer_phone": r.customer_phone,
                "source_channel": r.source_channel,
                "source_store_id": str(r.source_store_id),
                "source_store_name": r.source_store_name,
                "sales_status": r.sales_status,
                "fulfillment_status": r.fulfillment_status,
                "delivery_status": r.delivery_status,
                "payment_status": r.payment_status,
                "integration_sync_status": r.integration_sync_status,
                "currency": cur,
                "subtotal": fmt_money(Decimal(r.subtotal), cur),
                "delivery_fee": fmt_money(Decimal(r.delivery_fee), cur),
                "discount_amount": fmt_money(Decimal(r.discount_amount), cur),
                "total_cod": fmt_money(Decimal(r.total_cod), cur),
                "line_count": int(r.line_count),
                "store_count": int(r.store_count),
                "created_at": r.created_at.isoformat(),
                "updated_at": r.updated_at.isoformat(),
                "confirmed_at": r.confirmed_at.isoformat() if r.confirmed_at else None,
            }
        )
    return result


def get_order(db: Session, access: Access, order_id: uuid.UUID) -> dict[str, Any]:
    return _fetch_detail(db, order_id, access=access)


def create_draft(
    db: Session, access: Access, actor: Actor, data: DraftIn
) -> tuple[uuid.UUID, dict[str, Any]]:
    _check_store(db, access, data.source_store_id, "order.create")
    customer_name = data.customer_name
    customer_phone = data.customer_phone
    delivery_address = data.delivery_address
    delivery_area = data.delivery_area
    delivery_landmark = data.delivery_landmark
    delivery_notes = data.delivery_notes

    if data.customer_id is not None:
        crow = db.execute(
            text(
                "SELECT name, phone, address_line, area, landmark, notes "
                "FROM customers WHERE id = :id"
            ),
            {"id": data.customer_id},
        ).one_or_none()
        if crow is None:
            raise NotFound("customer", data.customer_id)
        customer_name = customer_name or crow.name
        customer_phone = customer_phone or crow.phone
        delivery_address = delivery_address if delivery_address is not None else crow.address_line
        delivery_area = delivery_area if delivery_area is not None else crow.area
        delivery_landmark = delivery_landmark if delivery_landmark is not None else crow.landmark
        delivery_notes = delivery_notes if delivery_notes is not None else crow.notes

    resolved = _resolve_lines(db, access, data.currency, data.lines, "order.create")
    subtotal, total_cod = compute_totals(resolved, data.delivery_fee, data.discount_amount)
    order_id = uuid.uuid4()
    order_number = _next_order_number(db, actor.tenant_id)

    db.execute(
        text(
            "INSERT INTO orders "
            "(id, tenant_id, order_number, customer_id, customer_name, customer_phone, "
            "delivery_address, delivery_area, delivery_landmark, delivery_notes, "
            "source_channel, source_store_id, sales_status, integration_sync_status, "
            "currency, subtotal, delivery_fee, discount_amount, total_cod, "
            "notes, created_by_user_id) "
            "VALUES (:id, :tid, :num, :cid, :cname, :cphone, :addr, :area, :landmark, :dnotes, "
            ":chan, :store_id, 'draft', 'not_required', :cur, :sub, :fee, :disc, :cod, "
            ":notes, :actor)"
        ),
        {
            "id": order_id,
            "tid": actor.tenant_id,
            "num": order_number,
            "cid": data.customer_id,
            "cname": customer_name,
            "cphone": customer_phone,
            "addr": delivery_address,
            "area": delivery_area,
            "landmark": delivery_landmark,
            "dnotes": delivery_notes,
            "chan": data.source_channel,
            "store_id": data.source_store_id,
            "cur": data.currency,
            "sub": subtotal,
            "fee": data.delivery_fee,
            "disc": data.discount_amount,
            "cod": total_cod,
            "notes": data.notes,
            "actor": actor.user_id,
        },
    )
    _insert_lines(db, actor.tenant_id, order_id, resolved)

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="order.draft_created",
        target_type="order",
        target_id=order_id,
        data={"order_number": order_number, "line_count": len(resolved)},
        ip=actor.ip,
    )
    return order_id, _fetch_detail(db, order_id)


def update_draft(
    db: Session,
    access: Access,
    actor: Actor,
    order_id: uuid.UUID,
    patch: dict[str, Any],
) -> dict[str, Any]:
    row = db.execute(
        text("SELECT * FROM orders WHERE id = :id FOR UPDATE"), {"id": order_id}
    ).one_or_none()
    if row is None:
        raise NotFound("order", order_id)
    _check_order_writable(db, access, order_id, row.source_store_id, "order.create")
    if row.sales_status != "draft":
        raise OrderConflict("order_not_draft", "Only draft orders may be edited directly")
    if "version" in patch and patch["version"] != row.version:
        raise OrderConflict("version_conflict", "This draft was updated elsewhere")

    source_store_id: uuid.UUID = patch.get("source_store_id", row.source_store_id)
    _check_store(db, access, source_store_id, "order.create")
    currency: str = patch.get("currency", row.currency)
    delivery_fee: Decimal = patch.get("delivery_fee", Decimal(row.delivery_fee))
    discount_amount: Decimal = patch.get("discount_amount", Decimal(row.discount_amount))

    customer_id = patch.get("customer_id", row.customer_id)
    customer_name = patch.get("customer_name", row.customer_name)
    customer_phone = patch.get("customer_phone", row.customer_phone)
    delivery_address = patch.get("delivery_address", row.delivery_address)
    delivery_area = patch.get("delivery_area", row.delivery_area)
    delivery_landmark = patch.get("delivery_landmark", row.delivery_landmark)
    delivery_notes = patch.get("delivery_notes", row.delivery_notes)

    if "customer_id" in patch and customer_id is not None:
        crow = db.execute(
            text(
                "SELECT name, phone, address_line, area, landmark, notes "
                "FROM customers WHERE id = :id"
            ),
            {"id": customer_id},
        ).one_or_none()
        if crow is None:
            raise NotFound("customer", customer_id)
        if "customer_name" not in patch:
            customer_name = crow.name
        if "customer_phone" not in patch:
            customer_phone = crow.phone
        if "delivery_address" not in patch:
            delivery_address = crow.address_line
        if "delivery_area" not in patch:
            delivery_area = crow.area
        if "delivery_landmark" not in patch:
            delivery_landmark = crow.landmark
        if "delivery_notes" not in patch:
            delivery_notes = crow.notes

    if "lines" in patch:
        resolved = _resolve_lines(db, access, currency, patch["lines"], "order.create")
        db.execute(text("DELETE FROM order_lines WHERE order_id = :id"), {"id": order_id})
        _insert_lines(db, actor.tenant_id, order_id, resolved)
        subtotal, total_cod = compute_totals(resolved, delivery_fee, discount_amount)
    else:
        subtotal = Decimal(row.subtotal)
        total_cod = max(Decimal("0.00"), subtotal + delivery_fee - discount_amount).quantize(
            TWO_PLACES
        )

    db.execute(
        text(
            "UPDATE orders SET source_store_id = :store_id, source_channel = :chan, "
            "customer_id = :cid, customer_name = :cname, customer_phone = :cphone, "
            "delivery_address = :addr, delivery_area = :area, delivery_landmark = :landmark, "
            "delivery_notes = :dnotes, currency = :cur, subtotal = :sub, delivery_fee = :fee, "
            "discount_amount = :disc, total_cod = :cod, notes = :notes, "
            "version = version + 1, updated_at = now() WHERE id = :id"
        ),
        {
            "id": order_id,
            "store_id": source_store_id,
            "chan": patch.get("source_channel", row.source_channel),
            "cid": customer_id,
            "cname": customer_name,
            "cphone": customer_phone,
            "addr": delivery_address,
            "area": delivery_area,
            "landmark": delivery_landmark,
            "dnotes": delivery_notes,
            "cur": currency,
            "sub": subtotal,
            "fee": delivery_fee,
            "disc": discount_amount,
            "cod": total_cod,
            "notes": patch.get("notes", row.notes),
        },
    )

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="order.draft_updated",
        target_type="order",
        target_id=order_id,
        data={"order_number": row.order_number},
        ip=actor.ip,
    )
    return _fetch_detail(db, order_id)


def delete_draft(db: Session, access: Access, actor: Actor, order_id: uuid.UUID) -> None:
    row = db.execute(
        text(
            "SELECT id, order_number, source_store_id, sales_status "
            "FROM orders WHERE id = :id FOR UPDATE"
        ),
        {"id": order_id},
    ).one_or_none()
    if row is None:
        raise NotFound("order", order_id)
    _check_order_writable(db, access, order_id, row.source_store_id, "order.create")
    if row.sales_status != "draft":
        raise OrderConflict("order_not_draft", "Only draft orders may be deleted")
    db.execute(text("DELETE FROM orders WHERE id = :id"), {"id": order_id})
    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="order.draft_deleted",
        target_type="order",
        target_id=order_id,
        data={"order_number": row.order_number},
        ip=actor.ip,
    )


def confirm_order(
    db: Session, access: Access, actor: Actor, order_id: uuid.UUID
) -> tuple[uuid.UUID, dict[str, Any]]:
    row = db.execute(
        text("SELECT * FROM orders WHERE id = :id FOR UPDATE"), {"id": order_id}
    ).one_or_none()
    if row is None:
        raise NotFound("order", order_id)
    _check_order_writable(db, access, order_id, row.source_store_id, "order.confirm")

    if row.sales_status == "confirmed":
        return order_id, _fetch_detail(db, order_id)
    if row.sales_status == "cancelled":
        raise OrderConflict("order_cancelled", "A cancelled order cannot be confirmed")

    line_rows = list(
        db.execute(
            text(
                "SELECT is_custom, inventory_item_id, quantity "
                "FROM order_lines WHERE order_id = :id"
            ),
            {"id": order_id},
        )
    )
    errors: dict[str, str] = {}
    if not (row.customer_phone and str(row.customer_phone).strip()):
        errors["customer_phone"] = "required"
    if not (row.delivery_address and str(row.delivery_address).strip()):
        errors["delivery_address"] = "required"
    if not line_rows:
        errors["lines"] = "required"
    if errors:
        raise OrderValidation(errors)

    tracked = [
        (lr.inventory_item_id, int(lr.quantity))
        for lr in line_rows
        if not lr.is_custom and lr.inventory_item_id is not None
    ]
    alloc_id: uuid.UUID | None = None
    if tracked:
        items = aggregate_tracked_items(tracked)
        alloc = allocation.allocate(db, _stock_actor(actor), f"order:{order_id}:confirm", items)
        alloc_id = alloc.id

    db.execute(
        text(
            "UPDATE orders SET sales_status = 'confirmed', fulfillment_status = 'pending_pick', "
            "delivery_status = 'not_assigned', payment_status = 'not_collected', "
            "allocation_id = :alloc_id, confirmed_by_user_id = :actor, confirmed_at = now(), "
            "version = version + 1, updated_at = now() WHERE id = :id"
        ),
        {"id": order_id, "alloc_id": alloc_id, "actor": actor.user_id},
    )

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="order.confirmed",
        target_type="order",
        target_id=order_id,
        data={
            "order_number": row.order_number,
            "total_cod": fmt_money(Decimal(row.total_cod), str(row.currency)),
            "currency": row.currency,
            "allocation_id": str(alloc_id) if alloc_id else None,
        },
        ip=actor.ip,
    )
    return order_id, _fetch_detail(db, order_id)


def cancel_order(
    db: Session, access: Access, actor: Actor, order_id: uuid.UUID, reason: str
) -> dict[str, Any]:
    row = db.execute(
        text("SELECT * FROM orders WHERE id = :id FOR UPDATE"), {"id": order_id}
    ).one_or_none()
    if row is None:
        raise NotFound("order", order_id)
    _check_order_writable(db, access, order_id, row.source_store_id, "order.cancel")

    if row.sales_status == "cancelled":
        return _fetch_detail(db, order_id)

    if row.fulfillment_status == "dispatched" or row.delivery_status not in (None, "not_assigned"):
        raise OrderConflict(
            "cannot_cancel_dispatched",
            "Dispatched orders cannot be cancelled; record a return instead",
        )

    if row.allocation_id is not None:
        allocation.release(db, _stock_actor(actor), row.allocation_id)

    db.execute(
        text(
            "UPDATE orders SET sales_status = 'cancelled', cancel_reason = :reason, "
            "cancelled_by_user_id = :actor, cancelled_at = now(), "
            "version = version + 1, updated_at = now() WHERE id = :id"
        ),
        {"id": order_id, "reason": reason, "actor": actor.user_id},
    )

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="order.cancelled",
        target_type="order",
        target_id=order_id,
        data={"order_number": row.order_number, "reason": reason},
        ip=actor.ip,
    )
    return _fetch_detail(db, order_id)


def amend_order(
    db: Session,
    access: Access,
    actor: Actor,
    order_id: uuid.UUID,
    reason: str,
    patch: dict[str, Any],
) -> dict[str, Any]:
    row = db.execute(
        text("SELECT * FROM orders WHERE id = :id FOR UPDATE"), {"id": order_id}
    ).one_or_none()
    if row is None:
        raise NotFound("order", order_id)
    _check_order_writable(db, access, order_id, row.source_store_id, "order.amend")

    if row.sales_status != "confirmed" or row.fulfillment_status not in AMENDABLE_FULFILLMENT:
        raise OrderConflict(
            "order_not_amendable",
            "Only confirmed orders that have not been packed or dispatched may be amended",
        )

    amendment_id = uuid.uuid4()
    currency = str(row.currency)
    delivery_fee: Decimal = patch.get("delivery_fee", Decimal(row.delivery_fee))
    discount_amount: Decimal = patch.get("discount_amount", Decimal(row.discount_amount))
    prev_alloc_id: uuid.UUID | None = row.allocation_id
    new_alloc_id: uuid.UUID | None = prev_alloc_id
    changes: dict[str, Any] = {}

    if "lines" in patch:
        line_inputs: tuple[LineIn, ...] = patch["lines"]
        if not line_inputs:
            raise OrderValidation({"lines": "required"})
        resolved = _resolve_lines(db, access, currency, line_inputs, "order.amend")
        subtotal, total_cod = compute_totals(resolved, delivery_fee, discount_amount)

        # Atomic reallocation: release old allocation, allocate new items in the same transaction.
        # If allocate() raises AllocationRefused, the request transaction rolls back cleanly.
        if prev_alloc_id is not None:
            allocation.release(db, _stock_actor(actor), prev_alloc_id)
        tracked = [
            (line.inventory_item_id, line.quantity)
            for line in resolved
            if not line.is_custom and line.inventory_item_id is not None
        ]
        if tracked:
            alloc = allocation.allocate(
                db,
                _stock_actor(actor),
                f"order:{order_id}:amend:{amendment_id}",
                aggregate_tracked_items(tracked),
            )
            new_alloc_id = alloc.id
        else:
            new_alloc_id = None

        db.execute(text("DELETE FROM order_lines WHERE order_id = :id"), {"id": order_id})
        _insert_lines(db, actor.tenant_id, order_id, resolved)
        changes["line_count"] = len(resolved)
    else:
        subtotal = Decimal(row.subtotal)
        total_cod = max(Decimal("0.00"), subtotal + delivery_fee - discount_amount).quantize(
            TWO_PLACES
        )

    if total_cod != Decimal(row.total_cod):
        changes["total_cod"] = {
            "before": fmt_money(Decimal(row.total_cod), currency),
            "after": fmt_money(total_cod, currency),
        }

    db.execute(
        text(
            "UPDATE orders SET delivery_address = :addr, delivery_area = :area, "
            "delivery_landmark = :landmark, delivery_notes = :dnotes, notes = :notes, "
            "subtotal = :sub, delivery_fee = :fee, discount_amount = :disc, total_cod = :cod, "
            "allocation_id = :alloc_id, version = version + 1, updated_at = now() WHERE id = :id"
        ),
        {
            "id": order_id,
            "addr": patch.get("delivery_address", row.delivery_address),
            "area": patch.get("delivery_area", row.delivery_area),
            "landmark": patch.get("delivery_landmark", row.delivery_landmark),
            "dnotes": patch.get("delivery_notes", row.delivery_notes),
            "notes": patch.get("notes", row.notes),
            "sub": subtotal,
            "fee": delivery_fee,
            "disc": discount_amount,
            "cod": total_cod,
            "alloc_id": new_alloc_id,
        },
    )

    db.execute(
        text(
            "INSERT INTO order_amendments "
            "(id, tenant_id, order_id, reason, changes, previous_allocation_id, "
            "new_allocation_id, actor_user_id) "
            "VALUES (:id, :tid, :oid, :reason, CAST(:changes AS jsonb), :prev_a, :new_a, :actor)"
        ),
        {
            "id": amendment_id,
            "tid": actor.tenant_id,
            "oid": order_id,
            "reason": reason,
            "changes": json.dumps(changes),
            "prev_a": prev_alloc_id,
            "new_a": new_alloc_id,
            "actor": actor.user_id,
        },
    )

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="order.amended",
        target_type="order",
        target_id=order_id,
        data={"order_number": row.order_number, "reason": reason, "changes": changes},
        ip=actor.ip,
    )
    return _fetch_detail(db, order_id)
