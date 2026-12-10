"""Couriers, shipments, manifests, COD settlements, and returns quarantine (M3, US-06)."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import audit
from app.core.permissions import Access
from app.services import allocation, inventory
from app.services.common import NotFound
from app.services.inventory import StockActor
from app.services.orders import OrderConflict, OutOfScope, _check_order_readable, fmt_money

SHIPMENT_STATUSES = frozenset(
    {"with_courier", "delivered", "failed", "rescheduled", "returning", "returned", "lost"}
)
SETTLEMENT_KINDS = frozenset({"remittance", "adjustment", "dispute", "courier_fee"})


class CourierNameInUse(Exception):
    """Another courier in this business already uses this name."""


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    ip: str | None


def _stock_actor(actor: Actor) -> StockActor:
    return StockActor(tenant_id=actor.tenant_id, user_id=actor.user_id, ip=actor.ip)


# ---- Couriers -----------------------------------------------------------------------------------


def _courier_dict(r: Any) -> dict[str, Any]:
    cur = str(r.currency)
    return {
        "id": str(r.id),
        "name": r.name,
        "phone": r.phone,
        "default_fee": fmt_money(Decimal(r.default_fee), cur),
        "currency": cur,
        "is_active": bool(r.is_active),
        "notes": r.notes,
        "created_at": r.created_at.isoformat(),
        "updated_at": r.updated_at.isoformat(),
    }


def list_couriers(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id, name, phone, default_fee, currency, is_active, notes, "
            "created_at, updated_at FROM couriers ORDER BY is_active DESC, name ASC"
        )
    )
    return [_courier_dict(r) for r in rows]


def get_courier(db: Session, courier_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            "SELECT id, name, phone, default_fee, currency, is_active, notes, "
            "created_at, updated_at FROM couriers WHERE id = :id"
        ),
        {"id": courier_id},
    ).one_or_none()
    if row is None:
        raise NotFound("courier", courier_id)
    return _courier_dict(row)


def create_courier(
    db: Session,
    actor: Actor,
    *,
    name: str,
    phone: str | None,
    default_fee: Decimal,
    currency: str,
    notes: str | None,
) -> tuple[uuid.UUID, dict[str, Any]]:
    cid = uuid.uuid4()
    try:
        with db.begin_nested():
            row = db.execute(
                text(
                    "INSERT INTO couriers "
                    "(id, tenant_id, name, phone, default_fee, currency, notes) "
                    "VALUES (:id, :tid, :name, :phone, :fee, :cur, :notes) "
                    "RETURNING id, name, phone, default_fee, currency, is_active, notes, "
                    "created_at, updated_at"
                ),
                {
                    "id": cid,
                    "tid": actor.tenant_id,
                    "name": name,
                    "phone": phone,
                    "fee": default_fee,
                    "cur": currency,
                    "notes": notes,
                },
            ).one()
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint == "couriers_name_key_uq":
            raise CourierNameInUse() from None
        raise
    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="courier.created",
        target_type="courier",
        target_id=cid,
        data={"name": name},
        ip=actor.ip,
    )
    return cid, _courier_dict(row)


def update_courier(
    db: Session, actor: Actor, courier_id: uuid.UUID, patch: dict[str, Any]
) -> dict[str, Any]:
    cur = db.execute(
        text("SELECT * FROM couriers WHERE id = :id FOR UPDATE"), {"id": courier_id}
    ).one_or_none()
    if cur is None:
        raise NotFound("courier", courier_id)
    try:
        with db.begin_nested():
            row = db.execute(
                text(
                    "UPDATE couriers SET name = :name, phone = :phone, default_fee = :fee, "
                    "currency = :cur, is_active = :active, notes = :notes, updated_at = now() "
                    "WHERE id = :id "
                    "RETURNING id, name, phone, default_fee, currency, is_active, notes, "
                    "created_at, updated_at"
                ),
                {
                    "id": courier_id,
                    "name": patch.get("name", cur.name),
                    "phone": patch.get("phone", cur.phone),
                    "fee": patch.get("default_fee", cur.default_fee),
                    "cur": patch.get("currency", cur.currency),
                    "active": patch.get("is_active", cur.is_active),
                    "notes": patch.get("notes", cur.notes),
                },
            ).one()
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint == "couriers_name_key_uq":
            raise CourierNameInUse() from None
        raise
    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="courier.updated",
        target_type="courier",
        target_id=courier_id,
        data={"name": row.name},
        ip=actor.ip,
    )
    return _courier_dict(row)


# ---- Shipments & Manifests ----------------------------------------------------------------------


def _shipment_dict(r: Any) -> dict[str, Any]:
    cur = str(r.currency)
    return {
        "id": str(r.id),
        "order_id": str(r.order_id),
        "order_number": r.order_number,
        "courier_id": str(r.courier_id),
        "courier_name": r.courier_name,
        "customer_name": r.customer_name,
        "customer_phone": r.customer_phone,
        "delivery_address": r.delivery_address,
        "delivery_area": r.delivery_area,
        "tracking_ref": r.tracking_ref,
        "cod_amount": fmt_money(Decimal(r.cod_amount), cur),
        "courier_fee": fmt_money(Decimal(r.courier_fee), cur),
        "currency": cur,
        "status": r.status,
        "payment_status": r.payment_status,
        "notes": r.notes,
        "dispatched_at": r.dispatched_at.isoformat(),
        "delivered_at": r.delivered_at.isoformat() if r.delivered_at else None,
    }


def _fetch_shipment(db: Session, shipment_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            "SELECT sh.*, o.order_number, o.customer_name, o.customer_phone, "
            "o.delivery_address, o.delivery_area, o.payment_status, c.name AS courier_name "
            "FROM shipments sh "
            "JOIN orders o ON o.id = sh.order_id "
            "JOIN couriers c ON c.id = sh.courier_id "
            "WHERE sh.id = :id"
        ),
        {"id": shipment_id},
    ).one_or_none()
    if row is None:
        raise NotFound("shipment", shipment_id)
    return _shipment_dict(row)


def list_shipments(
    db: Session,
    access: Access,
    *,
    courier_id: uuid.UUID | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    where = ["true"]
    params: dict[str, Any] = {}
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
    if courier_id is not None:
        where.append("sh.courier_id = :cid")
        params["cid"] = courier_id
    if status:
        where.append("sh.status = :status")
        params["status"] = status

    sql = (
        "SELECT sh.*, o.order_number, o.customer_name, o.customer_phone, "  # noqa: S608
        "o.delivery_address, o.delivery_area, o.payment_status, c.name AS courier_name "
        "FROM shipments sh "
        "JOIN orders o ON o.id = sh.order_id "
        "JOIN couriers c ON c.id = sh.courier_id "
        f"WHERE {' AND '.join(where)} "
        "ORDER BY sh.dispatched_at DESC"
    )
    return [_shipment_dict(r) for r in db.execute(text(sql), params)]


def dispatch_shipment(
    db: Session,
    access: Access,
    actor: Actor,
    *,
    order_id: uuid.UUID,
    courier_id: uuid.UUID,
    tracking_ref: str | None = None,
    courier_fee: Decimal | None = None,
    notes: str | None = None,
) -> tuple[uuid.UUID, dict[str, Any]]:
    order = db.execute(
        text("SELECT * FROM orders WHERE id = :oid FOR UPDATE"), {"oid": order_id}
    ).one_or_none()
    if order is None:
        raise NotFound("order", order_id)
    try:
        _check_order_readable(db, access, order_id, order.source_store_id)
    except OutOfScope:
        raise OutOfScope("order", order_id, "dispatch.work") from None

    if order.sales_status != "confirmed" or order.fulfillment_status != "packed":
        raise OrderConflict("order_not_packed", "Only packed confirmed orders can be dispatched")

    courier = db.execute(
        text("SELECT id, name, default_fee, currency FROM couriers WHERE id = :cid"),
        {"cid": courier_id},
    ).one_or_none()
    if courier is None:
        raise NotFound("courier", courier_id)

    fee = courier_fee if courier_fee is not None else Decimal(courier.default_fee)
    sid = uuid.uuid4()

    # Consume stock allocation atomically on dispatch (physical stock leaves warehouse).
    if order.allocation_id is not None:
        allocation.consume(db, _stock_actor(actor), order.allocation_id)

    try:
        with db.begin_nested():
            db.execute(
                text(
                    "INSERT INTO shipments "
                    "(id, tenant_id, order_id, courier_id, tracking_ref, cod_amount, "
                    "courier_fee, currency, status, notes, created_by_user_id) "
                    "VALUES (:id, :tid, :oid, :cid, :ref, :cod, :fee, :cur, 'with_courier', "
                    ":notes, :uid)"
                ),
                {
                    "id": sid,
                    "tid": actor.tenant_id,
                    "oid": order_id,
                    "cid": courier_id,
                    "ref": tracking_ref,
                    "cod": order.total_cod,
                    "fee": fee,
                    "cur": order.currency,
                    "notes": notes,
                    "uid": actor.user_id,
                },
            )
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint == "shipments_tenant_id_order_id_key":
            raise OrderConflict(
                "shipment_exists", "A shipment already exists for this order"
            ) from None
        raise

    db.execute(
        text(
            "INSERT INTO shipment_events (id, tenant_id, shipment_id, status, note, actor_user_id) "
            "VALUES (:id, :tid, :sid, 'with_courier', :note, :uid)"
        ),
        {
            "id": uuid.uuid4(),
            "tid": actor.tenant_id,
            "sid": sid,
            "note": notes,
            "uid": actor.user_id,
        },
    )
    db.execute(
        text(
            "UPDATE orders SET fulfillment_status = 'dispatched', "
            "delivery_status = 'with_courier', "
            "updated_at = now() WHERE id = :oid"
        ),
        {"oid": order_id},
    )
    if fee > Decimal("0"):
        db.execute(
            text(
                "INSERT INTO settlement_entries "
                "(id, tenant_id, courier_id, order_id, shipment_id, kind, amount, currency, "
                "reference, note, actor_user_id) "
                "VALUES (:id, :tid, :cid, :oid, :sid, 'courier_fee', :amt, :cur, :ref, :note, :uid)"
            ),
            {
                "id": uuid.uuid4(),
                "tid": actor.tenant_id,
                "cid": courier_id,
                "oid": order_id,
                "sid": sid,
                "amt": fee,
                "cur": order.currency,
                "ref": order.order_number,
                "note": "Courier delivery fee",
                "uid": actor.user_id,
            },
        )

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="shipment.dispatched",
        target_type="shipment",
        target_id=sid,
        data={"order_number": order.order_number, "courier": courier.name},
        ip=actor.ip,
    )
    return sid, _fetch_shipment(db, sid)


def update_shipment_status(
    db: Session,
    access: Access,
    actor: Actor,
    shipment_id: uuid.UUID,
    new_status: str,
    note: str | None = None,
) -> dict[str, Any]:
    sh = db.execute(
        text(
            "SELECT sh.*, o.order_number, o.source_store_id "
            "FROM shipments sh JOIN orders o ON o.id = sh.order_id "
            "WHERE sh.id = :sid FOR UPDATE"
        ),
        {"sid": shipment_id},
    ).one_or_none()
    if sh is None:
        raise NotFound("shipment", shipment_id)
    try:
        _check_order_readable(db, access, sh.order_id, sh.source_store_id)
    except OutOfScope:
        raise OutOfScope("shipment", shipment_id, "dispatch.work") from None

    prev_status = sh.status
    db.execute(
        text(
            "UPDATE shipments SET status = :st, "
            "delivered_at = CASE WHEN :st = 'delivered' THEN coalesce(delivered_at, now()) "
            "ELSE delivered_at END, updated_at = now() WHERE id = :sid"
        ),
        {"st": new_status, "sid": shipment_id},
    )
    db.execute(
        text(
            "INSERT INTO shipment_events (id, tenant_id, shipment_id, status, note, actor_user_id) "
            "VALUES (:id, :tid, :sid, :st, :note, :uid)"
        ),
        {
            "id": uuid.uuid4(),
            "tid": actor.tenant_id,
            "sid": shipment_id,
            "st": new_status,
            "note": note,
            "uid": actor.user_id,
        },
    )

    # The original delivery timestamp survives status corrections and retries.
    if new_status == "delivered" and sh.delivered_at is None:
        # Delivered => COD collected by courier, NOT settled to merchant!
        db.execute(
            text(
                "UPDATE orders SET delivery_status = 'delivered', "
                "payment_status = 'collected_by_courier', updated_at = now() WHERE id = :oid"
            ),
            {"oid": sh.order_id},
        )
        db.execute(
            text(
                "INSERT INTO settlement_entries "
                "(id, tenant_id, courier_id, order_id, shipment_id, kind, amount, currency, "
                "reference, note, actor_user_id) "
                "VALUES (:id, :tid, :cid, :oid, :sid, 'cod_collected', "
                ":amt, :cur, :ref, :note, :uid)"
            ),
            {
                "id": uuid.uuid4(),
                "tid": actor.tenant_id,
                "cid": sh.courier_id,
                "oid": sh.order_id,
                "sid": shipment_id,
                "amt": sh.cod_amount,
                "cur": sh.currency,
                "ref": sh.order_number,
                "note": "COD collected upon delivery",
                "uid": actor.user_id,
            },
        )
    else:
        db.execute(
            text("UPDATE orders SET delivery_status = :st, updated_at = now() WHERE id = :oid"),
            {"st": new_status, "oid": sh.order_id},
        )

    if new_status == "returned":
        ret_id = uuid.uuid4()
        inserted = db.execute(
            text(
                "INSERT INTO order_returns (id, tenant_id, order_id, shipment_id, status) "
                "VALUES (:id, :tid, :oid, :sid, 'quarantine') "
                "ON CONFLICT (tenant_id, shipment_id) DO NOTHING RETURNING id"
            ),
            {"id": ret_id, "tid": actor.tenant_id, "oid": sh.order_id, "sid": shipment_id},
        ).scalar_one_or_none()
        if inserted is not None:
            audit.record(
                db,
                tenant_id=actor.tenant_id,
                actor_type="user",
                actor_id=actor.user_id,
                event="return.quarantined",
                target_type="order_return",
                target_id=ret_id,
                data={"order_number": sh.order_number},
                ip=actor.ip,
            )

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="shipment.status_updated",
        target_type="shipment",
        target_id=shipment_id,
        data={"order_number": sh.order_number, "before": prev_status, "after": new_status},
        ip=actor.ip,
    )
    return _fetch_shipment(db, shipment_id)


def iter_manifest_csv(
    db: Session,
    access: Access,
    *,
    courier_id: uuid.UUID | None = None,
    status: str | None = "with_courier",
) -> Iterator[str]:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "order_number",
            "courier",
            "tracking_ref",
            "customer_name",
            "customer_phone",
            "delivery_address",
            "delivery_area",
            "cod_amount",
            "currency",
            "status",
        ]
    )
    yield buf.getvalue()
    buf.seek(0)
    buf.truncate(0)

    where = ["true"]
    params: dict[str, Any] = {}
    if not access.sees_all_stores:
        allowed = list(access.store_ids)
        if not allowed:
            return
        where.append(
            "(o.source_store_id = ANY(:allowed) OR EXISTS ("
            "SELECT 1 FROM order_lines ol "
            "WHERE ol.order_id = o.id AND ol.owning_store_id = ANY(:allowed)"
            "))"
        )
        params["allowed"] = allowed
    if courier_id is not None:
        where.append("sh.courier_id = :cid")
        params["cid"] = courier_id
    if status:
        where.append("sh.status = :status")
        params["status"] = status

    sql = (
        "SELECT sh.tracking_ref, sh.cod_amount, sh.currency, sh.status, "  # noqa: S608
        "o.order_number, o.customer_name, o.customer_phone, "
        "o.delivery_address, o.delivery_area, c.name AS courier_name "
        "FROM shipments sh "
        "JOIN orders o ON o.id = sh.order_id "
        "JOIN couriers c ON c.id = sh.courier_id "
        f"WHERE {' AND '.join(where)} "
        "ORDER BY sh.dispatched_at DESC"
    )
    rows = db.execute(text(sql).execution_options(yield_per=500), params)
    for r in rows:
        cur = str(r.currency)
        writer.writerow(
            [
                r.order_number,
                r.courier_name,
                r.tracking_ref or "",
                r.customer_name or "",
                r.customer_phone or "",
                r.delivery_address or "",
                r.delivery_area or "",
                fmt_money(Decimal(r.cod_amount), cur),
                cur,
                r.status,
            ]
        )
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)


def export_manifest_csv(
    db: Session,
    access: Access,
    *,
    courier_id: uuid.UUID | None = None,
    status: str | None = "with_courier",
) -> str:
    return "".join(iter_manifest_csv(db, access, courier_id=courier_id, status=status))


# ---- COD Settlements ----------------------------------------------------------------------------


def settlement_summary(db: Session, *, currency: str = "USD") -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT c.id, c.name, "
            "coalesce(sum(se.amount) FILTER (WHERE se.kind = 'cod_collected'), 0) AS collected, "
            "coalesce(sum(se.amount) FILTER (WHERE se.kind = 'courier_fee'), 0) AS fees, "
            "coalesce(sum(se.amount) FILTER (WHERE se.kind = 'remittance'), 0) AS remitted, "
            "coalesce(sum(se.amount) FILTER (WHERE se.kind IN ('adjustment', 'dispute')), 0) "
            "AS adjustments "
            "FROM couriers c "
            "LEFT JOIN settlement_entries se "
            "ON se.courier_id = c.id AND se.currency = :cur "
            "GROUP BY c.id, c.name ORDER BY c.name ASC"
        ),
        {"cur": currency},
    )
    out = []
    for r in rows:
        collected = Decimal(r.collected)
        fees = Decimal(r.fees)
        remitted = Decimal(r.remitted)
        adjustments = Decimal(r.adjustments)
        outstanding = collected - fees - remitted + adjustments
        out.append(
            {
                "courier_id": str(r.id),
                "courier_name": r.name,
                "currency": currency,
                "total_cod_collected": fmt_money(collected, currency),
                "total_courier_fees": fmt_money(fees, currency),
                "total_remitted": fmt_money(remitted, currency),
                "total_adjustments": fmt_money(adjustments, currency),
                "outstanding_receivable": fmt_money(outstanding, currency),
            }
        )
    return out


def _settlement_entry_dict(r: Any) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "courier_id": str(r.courier_id),
        "courier_name": r.courier_name,
        "order_id": str(r.order_id) if r.order_id else None,
        "kind": r.kind,
        "amount": fmt_money(Decimal(r.amount), str(r.currency)),
        "currency": str(r.currency),
        "reference": r.reference,
        "note": r.note,
        "actor_name": r.actor_name,
        "created_at": r.created_at.isoformat(),
    }


def get_settlement_entry(db: Session, entry_id: uuid.UUID) -> dict[str, Any] | None:
    row = db.execute(
        text(
            "SELECT se.*, c.name AS courier_name, u.name AS actor_name "
            "FROM settlement_entries se "
            "JOIN couriers c ON c.id = se.courier_id "
            "JOIN users u ON u.id = se.actor_user_id "
            "WHERE se.id = :id"
        ),
        {"id": entry_id},
    ).one_or_none()
    if row is None:
        return None
    return _settlement_entry_dict(row)


def list_settlement_entries(
    db: Session, *, courier_id: uuid.UUID | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    where = "WHERE se.courier_id = :cid " if courier_id else ""
    params: dict[str, Any] = {"limit": limit}
    if courier_id:
        params["cid"] = courier_id
    rows = db.execute(
        text(
            "SELECT se.*, c.name AS courier_name, u.name AS actor_name "  # noqa: S608
            "FROM settlement_entries se "
            "JOIN couriers c ON c.id = se.courier_id "
            "JOIN users u ON u.id = se.actor_user_id "
            f"{where}"
            "ORDER BY se.created_at DESC LIMIT :limit"
        ),
        params,
    )
    return [_settlement_entry_dict(r) for r in rows]


def record_settlement(
    db: Session,
    actor: Actor,
    *,
    courier_id: uuid.UUID,
    kind: str,
    amount: Decimal,
    currency: str,
    order_id: uuid.UUID | None = None,
    reference: str | None = None,
    note: str | None = None,
    mark_settled: bool = False,
) -> tuple[uuid.UUID, dict[str, Any]]:
    courier = db.execute(
        text("SELECT id, name FROM couriers WHERE id = :cid"), {"cid": courier_id}
    ).one_or_none()
    if courier is None:
        raise NotFound("courier", courier_id)

    if (
        order_id is not None
        and db.execute(
            text("SELECT id FROM orders WHERE id = :id"), {"id": order_id}
        ).scalar_one_or_none()
        is None
    ):
        raise NotFound("order", order_id)

    eid = uuid.uuid4()
    row = db.execute(
        text(
            "INSERT INTO settlement_entries "
            "(id, tenant_id, courier_id, order_id, kind, amount, currency, reference, note, "
            "actor_user_id) "
            "VALUES (:id, :tid, :cid, :oid, :kind, :amt, :cur, :ref, :note, :uid) "
            "RETURNING id, courier_id, order_id, kind, amount, "
            "currency, reference, note, created_at"
        ),
        {
            "id": eid,
            "tid": actor.tenant_id,
            "cid": courier_id,
            "oid": order_id,
            "kind": kind,
            "amt": amount,
            "cur": currency,
            "ref": reference,
            "note": note,
            "uid": actor.user_id,
        },
    ).one()

    if kind == "remittance" and order_id is not None:
        new_pay_status = "settled" if mark_settled else "partially_remitted"
        db.execute(
            text("UPDATE orders SET payment_status = :ps, updated_at = now() WHERE id = :oid"),
            {"ps": new_pay_status, "oid": order_id},
        )

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="settlement.recorded",
        target_type="settlement",
        target_id=eid,
        data={
            "courier": courier.name,
            "kind": kind,
            "amount": fmt_money(amount, currency),
            "currency": currency,
        },
        ip=actor.ip,
    )
    return eid, {
        "id": str(row.id),
        "courier_id": str(row.courier_id),
        "courier_name": courier.name,
        "order_id": str(row.order_id) if row.order_id else None,
        "kind": row.kind,
        "amount": fmt_money(Decimal(row.amount), str(row.currency)),
        "currency": str(row.currency),
        "reference": row.reference,
        "note": row.note,
        "created_at": row.created_at.isoformat(),
    }


# ---- Returns Quarantine & Inspection ------------------------------------------------------------


def list_returns(db: Session, access: Access, *, status: str | None = None) -> list[dict[str, Any]]:
    where = ["true"]
    params: dict[str, Any] = {}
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
    if status:
        where.append("r.status = :st")
        params["st"] = status

    rows = db.execute(
        text(
            "SELECT r.*, o.order_number, o.customer_name, c.name AS courier_name "  # noqa: S608
            "FROM order_returns r "
            "JOIN orders o ON o.id = r.order_id "
            "JOIN shipments sh ON sh.id = r.shipment_id "
            "JOIN couriers c ON c.id = sh.courier_id "
            f"WHERE {' AND '.join(where)} "
            "ORDER BY r.created_at DESC"
        ),
        params,
    )
    return [
        {
            "id": str(r.id),
            "order_id": str(r.order_id),
            "order_number": r.order_number,
            "shipment_id": str(r.shipment_id),
            "customer_name": r.customer_name,
            "courier_name": r.courier_name,
            "status": r.status,
            "inspection_notes": r.inspection_notes,
            "inspected_at": r.inspected_at.isoformat() if r.inspected_at else None,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


def inspect_return(
    db: Session,
    actor: Actor,
    return_id: uuid.UUID,
    *,
    action: str,
    notes: str | None = None,
) -> dict[str, Any]:
    ret = db.execute(
        text(
            "SELECT r.*, o.order_number FROM order_returns r "
            "JOIN orders o ON o.id = r.order_id WHERE r.id = :id FOR UPDATE"
        ),
        {"id": return_id},
    ).one_or_none()
    if ret is None:
        raise NotFound("order_return", return_id)
    if ret.status != "quarantine":
        raise OrderConflict("return_already_inspected", "This return has already been inspected")

    new_status = "inspected_restocked" if action == "restock" else "inspected_damaged"

    if action == "restock":
        tracked_lines = list(
            db.execute(
                text(
                    "SELECT inventory_item_id, sum(quantity)::int AS qty "
                    "FROM order_lines WHERE order_id = :oid AND NOT is_custom "
                    "AND inventory_item_id IS NOT NULL GROUP BY inventory_item_id "
                    "ORDER BY inventory_item_id"
                ),
                {"oid": ret.order_id},
            )
        )
        if tracked_lines:
            item_ids = [r.inventory_item_id for r in tracked_lines]
            locked = inventory.lock_balances(db, item_ids)
            wh_ids = [locked[tl.inventory_item_id].warehouse_id for tl in tracked_lines]
            qtys = [int(tl.qty) for tl in tracked_lines]
            updated_rows = db.execute(
                text(
                    "UPDATE stock_balances AS sb "
                    "SET on_hand = sb.on_hand + v.qty, version = sb.version + 1, "
                    "updated_at = now() "
                    "FROM unnest("
                    "CAST(:whs AS uuid[]), CAST(:items AS uuid[]), CAST(:qtys AS integer[])"
                    ") AS v(wh, item, qty) "
                    "WHERE sb.warehouse_id = v.wh AND sb.inventory_item_id = v.item "
                    "RETURNING sb.inventory_item_id, sb.on_hand"
                ),
                {"whs": wh_ids, "items": item_ids, "qtys": qtys},
            )
            new_on_hand_by_item = {r.inventory_item_id: int(r.on_hand) for r in updated_rows}
            note_text = f"Restocked from return {ret.order_number}: {notes or 'inspected OK'}"
            req_key = f"return:{return_id}:restock"
            db.execute(
                inventory.INSERT_MOVEMENT,
                [
                    {
                        "id": uuid.uuid4(),
                        "tenant_id": actor.tenant_id,
                        "warehouse": locked[tl.inventory_item_id].warehouse_id,
                        "item": tl.inventory_item_id,
                        "quantity": int(tl.qty),
                        "reason": "received",
                        "counted": None,
                        "after": new_on_hand_by_item[tl.inventory_item_id],
                        "allocation_id": None,
                        "source": "manual",
                        "actor_type": "user",
                        "actor_id": actor.user_id,
                        "note": note_text,
                        "request_key": req_key,
                    }
                    for tl in tracked_lines
                ],
            )

    db.execute(
        text(
            "UPDATE order_returns SET status = :st, inspection_notes = :notes, "
            "inspected_by_user_id = :uid, inspected_at = now() WHERE id = :id"
        ),
        {"st": new_status, "notes": notes, "uid": actor.user_id, "id": return_id},
    )
    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="return.inspected",
        target_type="order_return",
        target_id=return_id,
        data={"order_number": ret.order_number, "action": action, "status": new_status},
        ip=actor.ip,
    )
    return {
        "id": str(return_id),
        "order_id": str(ret.order_id),
        "order_number": ret.order_number,
        "status": new_status,
        "inspection_notes": notes,
    }
