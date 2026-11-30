"""Tenant-scoped customers for sales and orders (M2, US-03)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import audit
from app.services.common import NotFound


class CustomerPhoneInUse(Exception):
    """Another customer in this business already uses this phone number."""


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    ip: str | None


@dataclass(frozen=True)
class CustomerIn:
    name: str
    phone: str
    address_line: str | None = None
    area: str | None = None
    landmark: str | None = None
    notes: str | None = None


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "phone": row.phone,
        "address_line": row.address_line,
        "area": row.area,
        "landmark": row.landmark,
        "notes": row.notes,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def list_customers(db: Session, *, q: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
    if q:
        pattern = f"%{q.lower()}%"
        rows = db.execute(
            text(
                "SELECT id, name, phone, address_line, area, landmark, notes, "
                "created_at, updated_at FROM customers "
                "WHERE lower(name) LIKE :pat OR phone_key LIKE :pat "
                "ORDER BY updated_at DESC, id DESC LIMIT :limit"
            ),
            {"pat": pattern, "limit": limit},
        )
    else:
        rows = db.execute(
            text(
                "SELECT id, name, phone, address_line, area, landmark, notes, "
                "created_at, updated_at FROM customers "
                "ORDER BY updated_at DESC, id DESC LIMIT :limit"
            ),
            {"limit": limit},
        )
    return [_row_to_dict(r) for r in rows]


def get_customer(db: Session, customer_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            "SELECT id, name, phone, address_line, area, landmark, notes, "
            "created_at, updated_at FROM customers WHERE id = :id"
        ),
        {"id": customer_id},
    ).one_or_none()
    if row is None:
        raise NotFound("customer", customer_id)
    return _row_to_dict(row)


def create_customer(db: Session, actor: Actor, data: CustomerIn) -> dict[str, Any]:
    customer_id = uuid.uuid4()
    try:
        with db.begin_nested():
            row = db.execute(
                text(
                    "INSERT INTO customers "
                    "(id, tenant_id, name, phone, address_line, area, landmark, "
                    "notes, created_by_user_id) "
                    "VALUES (:id, :tenant_id, :name, :phone, :address_line, :area, "
                    ":landmark, :notes, :actor) "
                    "RETURNING id, name, phone, address_line, area, landmark, "
                    "notes, created_at, updated_at"
                ),
                {
                    "id": customer_id,
                    "tenant_id": actor.tenant_id,
                    "name": data.name,
                    "phone": data.phone,
                    "address_line": data.address_line,
                    "area": data.area,
                    "landmark": data.landmark,
                    "notes": data.notes,
                    "actor": actor.user_id,
                },
            ).one()
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint == "customers_phone_key_uq":
            raise CustomerPhoneInUse() from None
        raise

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="customer.created",
        target_type="customer",
        target_id=customer_id,
        data={"name": data.name, "phone_hint": audit.phone_hint(data.phone)},
        ip=actor.ip,
    )
    return _row_to_dict(row)


def update_customer(
    db: Session, actor: Actor, customer_id: uuid.UUID, patch: dict[str, Any]
) -> dict[str, Any]:
    current = db.execute(
        text(
            "SELECT id, name, phone, address_line, area, landmark, notes "
            "FROM customers WHERE id = :id FOR UPDATE"
        ),
        {"id": customer_id},
    ).one_or_none()
    if current is None:
        raise NotFound("customer", customer_id)

    name = patch.get("name", current.name)
    phone = patch.get("phone", current.phone)
    address_line = patch.get("address_line", current.address_line)
    area = patch.get("area", current.area)
    landmark = patch.get("landmark", current.landmark)
    notes = patch.get("notes", current.notes)

    try:
        with db.begin_nested():
            row = db.execute(
                text(
                    "UPDATE customers SET name = :name, phone = :phone, "
                    "address_line = :address_line, area = :area, landmark = :landmark, "
                    "notes = :notes, updated_at = now() WHERE id = :id "
                    "RETURNING id, name, phone, address_line, area, landmark, "
                    "notes, created_at, updated_at"
                ),
                {
                    "id": customer_id,
                    "name": name,
                    "phone": phone,
                    "address_line": address_line,
                    "area": area,
                    "landmark": landmark,
                    "notes": notes,
                },
            ).one()
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint == "customers_phone_key_uq":
            raise CustomerPhoneInUse() from None
        raise

    audit.record(
        db,
        tenant_id=actor.tenant_id,
        actor_type="user",
        actor_id=actor.user_id,
        event="customer.updated",
        target_type="customer",
        target_id=customer_id,
        data={"name": name, "phone_hint": audit.phone_hint(phone)},
        ip=actor.ip,
    )
    return _row_to_dict(row)
