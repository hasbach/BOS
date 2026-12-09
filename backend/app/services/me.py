"""What the web app needs to know about the signed-in user (the contract's ``Me``).

Always read inside the user's own tenant context, so row-level security limits it to their
business.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.permissions import Access, Role, start_tab_for, tabs_for

_STORE_COLUMNS = "s.id, s.name, s.whatsapp_e164, s.logo_file_id, s.status"


def store_json(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "whatsapp_number": row.whatsapp_e164,
        "has_logo": row.logo_file_id is not None,
        "status": row.status,
    }


def visible_stores(db: Session, user_id: uuid.UUID, access: Access) -> list[dict[str, Any]]:
    """The active stores the user may work in."""
    if access.sees_all_stores:
        rows = db.execute(
            text(
                f"SELECT {_STORE_COLUMNS} FROM stores s WHERE s.status = 'active' "  # noqa: S608
                "ORDER BY s.created_at, s.name"
            )
        ).all()
    else:
        rows = db.execute(
            text(
                f"SELECT {_STORE_COLUMNS} FROM stores s "  # noqa: S608
                "JOIN user_stores us ON us.store_id = s.id AND us.user_id = :user_id "
                "WHERE s.status = 'active' ORDER BY s.created_at, s.name"
            ),
            {"user_id": user_id},
        ).all()
    return [store_json(row) for row in rows]


def build_me(db: Session, user_id: uuid.UUID, tenant_id: uuid.UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            "SELECT u.id, u.name, u.phone_e164, u.email, u.locale, u.roles, u.all_stores, "
            "t.id AS tenant_id, t.name AS tenant_name, t.edition AS tenant_edition "
            "FROM users u "
            "JOIN tenants t ON t.id = u.tenant_id "
            "WHERE u.id = :id AND u.tenant_id = :tenant_id"
        ),
        {"id": user_id, "tenant_id": tenant_id},
    ).one()
    roles = [Role(role) for role in row.roles]
    access = Access(roles=frozenset(roles), all_stores=row.all_stores, store_ids=frozenset())
    return {
        "user": {
            "id": str(row.id),
            "name": row.name,
            "phone": row.phone_e164,
            "email": row.email,
            "locale": row.locale,
            "roles": [str(role) for role in roles],
        },
        "business": {
            "id": str(row.tenant_id),
            "name": row.tenant_name,
            "edition": row.tenant_edition,
        },
        "permissions": sorted(access.permissions),
        "all_stores": access.sees_all_stores,
        "stores": visible_stores(db, row.id, access),
        "tabs": tabs_for(roles),
        "start_tab": start_tab_for(roles),
    }
