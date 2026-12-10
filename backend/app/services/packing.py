"""Packing workflow: combined-store picklists, verification, exceptions, and packing (M3, US-05)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import audit
from app.core.permissions import Access
from app.services.common import NotFound
from app.services.orders import OrderConflict, OutOfScope, _check_order_readable

PACKABLE_STATUSES = frozenset({"pending_pick", "picking", "exception"})


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    ip: str | None


def list_queue(db: Session, access: Access, *, limit: int = 200) -> list[dict[str, Any]]:
    where = [
        "o.sales_status = 'confirmed'",
        "o.fulfillment_status IN ('pending_pick', 'picking', 'exception')",
    ]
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

    sql = (
        "WITH page AS ("  # noqa: S608
        "SELECT o.id, o.order_number, o.customer_name, o.customer_phone, "
        "o.source_store_id, s.name AS source_store_name, o.fulfillment_status, "
        "o.confirmed_at, o.created_at, pt.exception_note "
        "FROM orders o "
        "JOIN stores s ON s.id = o.source_store_id "
        "LEFT JOIN pick_tasks pt ON pt.order_id = o.id "
        f"WHERE {' AND '.join(where)} "
        "ORDER BY o.confirmed_at ASC NULLS LAST, o.created_at ASC "
        "LIMIT :limit"
        ") "
        "SELECT p.*, "
        "coalesce(agg.line_count, 0) AS line_count, "
        "coalesce(agg.total_units, 0) AS total_units, "
        "coalesce(agg.store_count, 0) AS store_count "
        "FROM page p "
        "LEFT JOIN LATERAL ("
        "SELECT count(*) AS line_count, "
        "coalesce(sum(ol.quantity), 0) AS total_units, "
        "count(DISTINCT ol.owning_store_id) AS store_count "
        "FROM order_lines ol WHERE ol.order_id = p.id"
        ") agg ON true "
        "ORDER BY p.confirmed_at ASC NULLS LAST, p.created_at ASC"
    )
    rows = db.execute(text(sql), params)
    return [
        {
            "order_id": str(r.id),
            "order_number": r.order_number,
            "customer_name": r.customer_name,
            "customer_phone": r.customer_phone,
            "source_store_id": str(r.source_store_id),
            "source_store_name": r.source_store_name,
            "fulfillment_status": r.fulfillment_status,
            "exception_note": r.exception_note,
            "line_count": int(r.line_count),
            "total_units": int(r.total_units),
            "store_count": int(r.store_count),
            "confirmed_at": r.confirmed_at.isoformat() if r.confirmed_at else None,
        }
        for r in rows
    ]


def _ensure_pick_task(
    db: Session, tenant_id: uuid.UUID, order_id: uuid.UUID, user_id: uuid.UUID
) -> uuid.UUID:
    existing = db.execute(
        text("SELECT id FROM pick_tasks WHERE order_id = :oid"), {"oid": order_id}
    ).scalar_one_or_none()
    task_id = uuid.UUID(str(existing)) if existing is not None else uuid.uuid4()
    if existing is None:
        db.execute(
            text(
                "INSERT INTO pick_tasks (id, tenant_id, order_id, status, assigned_user_id) "
                "VALUES (:id, :tid, :oid, 'picking', :uid)"
            ),
            {"id": task_id, "tid": tenant_id, "oid": order_id, "uid": user_id},
        )
    # Amendments replace order lines and cascade-delete their checklist rows.
    db.execute(
        text(
            "INSERT INTO pick_task_lines "
            "(id, tenant_id, pick_task_id, order_line_id, required_quantity, picked_quantity) "
            "SELECT gen_random_uuid(), :tid, :ptid, ol.id, ol.quantity, 0 "
            "FROM order_lines ol "
            "WHERE ol.order_id = :oid "
            "ON CONFLICT (pick_task_id, order_line_id) DO NOTHING"
        ),
        {"tid": tenant_id, "ptid": task_id, "oid": order_id},
    )
    return task_id


def _build_picklist_lines_query(
    order_id: uuid.UUID, task_id: uuid.UUID | None
) -> tuple[str, dict[str, Any]]:
    if task_id is not None:
        sql = (
            "SELECT ol.id, ol.owning_store_id, st.name AS owning_store_name, "
            "ol.is_custom, ol.sku, ol.title_en, ol.title_ar, ol.variant_label, "
            "ol.custom_description, ol.photo_id, ol.quantity, "
            "coalesce(ptl.picked_quantity, 0) AS picked_quantity, ptl.checked_at "
            "FROM order_lines ol "
            "JOIN stores st ON st.id = ol.owning_store_id "
            "LEFT JOIN pick_task_lines ptl "
            "ON ptl.order_line_id = ol.id AND ptl.pick_task_id = :ptid "
            "WHERE ol.order_id = :oid ORDER BY ol.position ASC"
        )
        return sql, {"oid": order_id, "ptid": task_id}
    sql = (
        "SELECT ol.id, ol.owning_store_id, st.name AS owning_store_name, "
        "ol.is_custom, ol.sku, ol.title_en, ol.title_ar, ol.variant_label, "
        "ol.custom_description, ol.photo_id, ol.quantity, "
        "0 AS picked_quantity, NULL::timestamptz AS checked_at "
        "FROM order_lines ol "
        "JOIN stores st ON st.id = ol.owning_store_id "
        "WHERE ol.order_id = :oid ORDER BY ol.position ASC"
    )
    return sql, {"oid": order_id}


def get_picklist(
    db: Session,
    access: Access,
    order_id: uuid.UUID,
    *,
    verified_readable: bool = False,
) -> dict[str, Any]:
    order = db.execute(
        text(
            "SELECT o.id, o.order_number, o.customer_name, o.customer_phone, "
            "o.delivery_address, o.delivery_area, o.source_store_id, s.name AS source_store_name, "
            "o.sales_status, o.fulfillment_status, pt.id AS task_id, pt.status AS task_status, "
            "pt.exception_note, pt.override_reason, pt.packed_at "
            "FROM orders o "
            "JOIN stores s ON s.id = o.source_store_id "
            "LEFT JOIN pick_tasks pt ON pt.order_id = o.id "
            "WHERE o.id = :oid"
        ),
        {"oid": order_id},
    ).one_or_none()
    if order is None:
        raise NotFound("order", order_id)
    if not verified_readable:
        try:
            _check_order_readable(db, access, order_id, order.source_store_id)
        except OutOfScope:
            raise OutOfScope("order", order_id, "packing.work") from None

    lines_sql, lines_params = _build_picklist_lines_query(order_id, order.task_id)
    lines = db.execute(text(lines_sql), lines_params)
    items = [
        {
            "order_line_id": str(r.id),
            "owning_store_id": str(r.owning_store_id),
            "owning_store_name": r.owning_store_name,
            "is_custom": r.is_custom,
            "sku": r.sku,
            "title_en": r.title_en,
            "title_ar": r.title_ar,
            "variant_label": r.variant_label,
            "custom_description": r.custom_description,
            "photo_id": str(r.photo_id) if r.photo_id else None,
            "required_quantity": int(r.quantity),
            "picked_quantity": int(r.picked_quantity),
            "verified": int(r.picked_quantity) >= int(r.quantity),
            "checked_at": r.checked_at.isoformat() if r.checked_at else None,
        }
        for r in lines
    ]
    return {
        "order_id": str(order.id),
        "order_number": order.order_number,
        "customer_name": order.customer_name,
        "customer_phone": order.customer_phone,
        "delivery_address": order.delivery_address,
        "delivery_area": order.delivery_area,
        "source_store_name": order.source_store_name,
        "sales_status": order.sales_status,
        "fulfillment_status": order.fulfillment_status,
        "exception_note": order.exception_note,
        "override_reason": order.override_reason,
        "packed_at": order.packed_at.isoformat() if order.packed_at else None,
        "all_verified": bool(items) and all(item["verified"] for item in items),
        "lines": items,
    }


def _lock_packable_order(db: Session, access: Access, order_id: uuid.UUID) -> Any:
    row = db.execute(
        text(
            "SELECT id, order_number, source_store_id, sales_status, fulfillment_status "
            "FROM orders WHERE id = :oid FOR UPDATE"
        ),
        {"oid": order_id},
    ).one_or_none()
    if row is None:
        raise NotFound("order", order_id)
    try:
        _check_order_readable(db, access, order_id, row.source_store_id)
    except OutOfScope:
        raise OutOfScope("order", order_id, "packing.work") from None
    if row.sales_status != "confirmed" or row.fulfillment_status not in PACKABLE_STATUSES:
        raise OrderConflict("order_not_packable", "Order is not available for packing")
    return row


def start_picking(db: Session, access: Access, actor: Actor, order_id: uuid.UUID) -> dict[str, Any]:
    order = _lock_packable_order(db, access, order_id)
    _ensure_pick_task(db, actor.tenant_id, order_id, actor.user_id)
    db.execute(
        text(
            "UPDATE pick_tasks SET status = 'picking', assigned_user_id = :uid "
            "WHERE order_id = :oid"
        ),
        {"uid": actor.user_id, "oid": order_id},
    )
    db.execute(
        text(
            "UPDATE orders SET fulfillment_status = 'picking', updated_at = now() WHERE id = :oid"
        ),
        {"oid": order_id},
    )
    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="packing.started",
        target_type="order",
        target_id=order_id,
        data={"order_number": order.order_number},
        ip=actor.ip,
    )
    return get_picklist(db, access, order_id, verified_readable=True)


def check_line(
    db: Session,
    access: Access,
    actor: Actor,
    order_id: uuid.UUID,
    order_line_id: uuid.UUID,
    picked_quantity: int,
) -> dict[str, Any]:
    _lock_packable_order(db, access, order_id)
    task_id = _ensure_pick_task(db, actor.tenant_id, order_id, actor.user_id)
    updated = db.execute(
        text(
            "UPDATE pick_task_lines SET picked_quantity = :qty, "
            "checked_by_user_id = :uid, checked_at = now() "
            "WHERE pick_task_id = :ptid AND order_line_id = :olid RETURNING id"
        ),
        {"qty": picked_quantity, "uid": actor.user_id, "ptid": task_id, "olid": order_line_id},
    ).scalar_one_or_none()
    if updated is None:
        raise NotFound("order_line", order_line_id)
    db.execute(
        text(
            "UPDATE orders SET fulfillment_status = 'picking', updated_at = now() "
            "WHERE id = :oid AND fulfillment_status = 'pending_pick'"
        ),
        {"oid": order_id},
    )
    return get_picklist(db, access, order_id, verified_readable=True)


def flag_exception(
    db: Session, access: Access, actor: Actor, order_id: uuid.UUID, note: str
) -> dict[str, Any]:
    order = _lock_packable_order(db, access, order_id)
    _ensure_pick_task(db, actor.tenant_id, order_id, actor.user_id)
    db.execute(
        text(
            "UPDATE pick_tasks SET status = 'exception', exception_note = :note "
            "WHERE order_id = :oid"
        ),
        {"note": note, "oid": order_id},
    )
    db.execute(
        text(
            "UPDATE orders SET fulfillment_status = 'exception', updated_at = now() WHERE id = :oid"
        ),
        {"oid": order_id},
    )
    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="packing.exception_flagged",
        target_type="order",
        target_id=order_id,
        data={"order_number": order.order_number, "note": note},
        ip=actor.ip,
    )
    return get_picklist(db, access, order_id, verified_readable=True)


def mark_packed(
    db: Session,
    access: Access,
    actor: Actor,
    order_id: uuid.UUID,
    override_reason: str | None = None,
) -> dict[str, Any]:
    order = _lock_packable_order(db, access, order_id)
    task_id = _ensure_pick_task(db, actor.tenant_id, order_id, actor.user_id)
    unverified = db.execute(
        text(
            "SELECT count(*) FROM pick_task_lines "
            "WHERE pick_task_id = :ptid AND picked_quantity < required_quantity"
        ),
        {"ptid": task_id},
    ).scalar_one()
    if int(unverified) > 0 and not (override_reason and override_reason.strip()):
        raise OrderConflict(
            "pick_incomplete",
            "Verify all line quantities before marking packed, or provide an override reason",
        )
    db.execute(
        text(
            "UPDATE pick_tasks SET status = 'packed', override_reason = :reason, "
            "packed_by_user_id = :uid, packed_at = now() WHERE id = :ptid"
        ),
        {"reason": override_reason, "uid": actor.user_id, "ptid": task_id},
    )
    db.execute(
        text("UPDATE orders SET fulfillment_status = 'packed', updated_at = now() WHERE id = :oid"),
        {"oid": order_id},
    )
    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="packing.packed",
        target_type="order",
        target_id=order_id,
        data={"order_number": order.order_number, "override_reason": override_reason},
        ip=actor.ip,
    )
    return get_picklist(db, access, order_id, verified_readable=True)
