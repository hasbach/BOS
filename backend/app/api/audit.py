"""The business's history, ``GET /audit`` (T049, FR-033): owners only, newest first.

Row-level security limits the query to the caller's business; platform entries (no business)
are never visible. Pages are cut with an opaque cursor (the position of the last entry
shown), so new entries arriving between pages never shift or repeat what was already shown.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import datetime
from typing import Any

from flask import Blueprint, jsonify, request
from flask.typing import ResponseReturnValue
from sqlalchemy import text

from app.api.common import iso, validation_failed
from app.core.permissions import require
from app.core.request_context import current_user, request_db

bp = Blueprint("audit", __name__, url_prefix="/api/v1")

PAGE_SIZE = 50

# Names are read now, so a renamed store, user or product shows its current name (M1 targets:
# a product's English name else its Arabic name, a variant's SKU, an allocation's request key,
# an import's file name). Every lookup is one join in this single query (no query per entry),
# deferred to the <=51 rows in the ``page`` CTE so index-only/ordered pagination runs before
# the nine lookups. Every join is narrowed to the entry's own business on top of row-level
# security: an id of another business (for example one a refused request probed for) never
# resolves to a name.
_PAGE_JOINS = (
    "SELECT e.id, e.at, e.event, e.actor_type, e.actor_id, e.target_type, e.target_id, e.data, "
    "actor.name AS actor_name, "
    "COALESCE(tu.name, ts.name, ti.invitee_name, tt.name, "
    "         tp.name_en, tp.name_ar, tv.sku, ta.request_key, tb.file_name) AS target_name "
    "FROM page e "
    "LEFT JOIN users actor ON e.actor_type = 'user' AND actor.id = e.actor_id "
    "     AND actor.tenant_id = e.tenant_id "
    "LEFT JOIN users tu ON e.target_type = 'user' AND tu.id = e.target_id "
    "     AND tu.tenant_id = e.tenant_id "
    "LEFT JOIN stores ts ON e.target_type = 'store' AND ts.id = e.target_id "
    "     AND ts.tenant_id = e.tenant_id "
    "LEFT JOIN invitations ti ON e.target_type = 'invitation' AND ti.id = e.target_id "
    "     AND ti.tenant_id = e.tenant_id "
    "LEFT JOIN tenants tt ON e.target_type = 'tenant' AND tt.id = e.target_id "
    "     AND tt.id = e.tenant_id "
    "LEFT JOIN products tp ON e.target_type = 'product' AND tp.id = e.target_id "
    "     AND tp.tenant_id = e.tenant_id "
    "LEFT JOIN variants tv ON e.target_type = 'variant' AND tv.id = e.target_id "
    "     AND tv.tenant_id = e.tenant_id "
    "LEFT JOIN allocations ta ON e.target_type = 'allocation' AND ta.id = e.target_id "
    "     AND ta.tenant_id = e.tenant_id "
    "LEFT JOIN import_batches tb ON e.target_type = 'import_batch' AND tb.id = e.target_id "
    "     AND tb.tenant_id = e.tenant_id "
    "ORDER BY e.at DESC, e.id DESC"
)


def _build_audit_query(
    *,
    tenant_id: uuid.UUID,
    event: str | None,
    actor_id: uuid.UUID | None,
    position: tuple[datetime, uuid.UUID] | None,
    limit: int = PAGE_SIZE + 1,
) -> tuple[str, dict[str, Any]]:
    where = ["e.tenant_id = :tenant_id"]
    params: dict[str, Any] = {"tenant_id": tenant_id, "limit": limit}
    if event is not None:
        where.append("e.event = :event")
        params["event"] = event
    if actor_id is not None:
        where.append("e.actor_id = :actor_id")
        params["actor_id"] = actor_id
    if position is not None:
        where.append("(e.at, e.id) < (:at, :id)")
        params["at"] = position[0]
        params["id"] = position[1]
    sql = (
        "WITH page AS ("  # noqa: S608
        "  SELECT e.id, e.tenant_id, e.at, e.event, e.actor_type, e.actor_id, "
        "         e.target_type, e.target_id, e.data "
        "  FROM audit_entries e "
        f" WHERE {' AND '.join(where)} "
        "  ORDER BY e.at DESC, e.id DESC "
        "  LIMIT :limit"
        ") "
        f"{_PAGE_JOINS}"
    )
    return sql, params


@bp.get("/audit")
@require("audit.view")
def history() -> ResponseReturnValue:
    user = current_user()
    errors: dict[str, str] = {}
    actor_id = _actor(request.args.get("actor_id"), errors)
    position = _position(request.args.get("cursor"), errors)
    if errors:
        raise validation_failed(errors)
    sql, params = _build_audit_query(
        tenant_id=user.tenant_id,
        event=request.args.get("event") or None,
        actor_id=actor_id,
        position=position,
        limit=PAGE_SIZE + 1,
    )
    rows = request_db().execute(text(sql), params).all()
    more = len(rows) > PAGE_SIZE
    rows = rows[:PAGE_SIZE]
    return jsonify(
        {
            "items": [_item(row) for row in rows],
            "next_cursor": _cursor(rows[-1].at, rows[-1].id) if more else None,
        }
    )


def _item(row: Any) -> dict[str, Any]:
    # Operators are never identified to merchants: no id, no name (the client shows the team).
    is_user = row.actor_type == "user"
    return {
        "id": str(row.id),
        "at": iso(row.at),
        "event": row.event,
        "actor_type": row.actor_type,
        "actor_id": str(row.actor_id) if is_user and row.actor_id is not None else None,
        "actor_name": row.actor_name if is_user else None,
        "target_type": row.target_type,
        "target_id": str(row.target_id) if row.target_id is not None else None,
        "target_name": row.target_name,
        "data": row.data,
    }


def _actor(raw: str | None, errors: dict[str, str]) -> uuid.UUID | None:
    if raw is None:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        errors["actor_id"] = "invalid"
        return None


def _cursor(at: datetime, entry_id: uuid.UUID) -> str:
    raw = json.dumps([at.isoformat(), str(entry_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _position(raw: str | None, errors: dict[str, str]) -> tuple[datetime, uuid.UUID] | None:
    if raw is None:
        return None
    try:
        decoded = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        at, entry_id = decoded
        position = (datetime.fromisoformat(at), uuid.UUID(entry_id))
    except (ValueError, TypeError, binascii.Error):
        errors["cursor"] = "invalid"
        return None
    if position[0].tzinfo is None:
        errors["cursor"] = "invalid"
        return None
    return position
