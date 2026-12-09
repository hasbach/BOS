"""Reports API, ``/api/v1/reports`` (M3, US-09)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

from flask import Blueprint, Response, current_app, jsonify, request, stream_with_context
from flask.typing import ResponseReturnValue

from app.api.common import validation_failed
from app.core.db import engine_of
from app.core.permissions import require
from app.core.request_context import current_user, request_db
from app.core.tenancy import tenant_transaction
from app.services import reports

bp = Blueprint("reports", __name__, url_prefix="/api/v1")

CURRENCIES = frozenset({"USD", "LBP"})


def _parse_iso_bound(
    raw: str | None, field: str, *, end_of_day: bool = False
) -> datetime | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        raise validation_failed({field: "invalid"}) from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    if end_of_day and len(cleaned) == 10:
        dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    return dt


@bp.get("/reports/summary")
@require("reports.view")
def summary() -> ResponseReturnValue:
    currency = request.args.get("currency", "USD")
    if currency not in CURRENCIES:
        raise validation_failed({"currency": "invalid"})
    store_id: uuid.UUID | None = None
    raw_store = request.args.get("store_id")
    if raw_store:
        try:
            store_id = uuid.UUID(raw_store)
        except ValueError:
            raise validation_failed({"store_id": "invalid"}) from None
    courier_id: uuid.UUID | None = None
    raw_courier = request.args.get("courier_id")
    if raw_courier:
        try:
            courier_id = uuid.UUID(raw_courier)
        except ValueError:
            raise validation_failed({"courier_id": "invalid"}) from None
    date_from = _parse_iso_bound(request.args.get("from"), "from")
    date_to = _parse_iso_bound(request.args.get("to"), "to", end_of_day=True)
    source_channel = request.args.get("source_channel") or None
    data = reports.kpi_summary(
        request_db(),
        currency=currency,
        store_id=store_id,
        source_channel=source_channel,
        courier_id=courier_id,
        date_from=date_from,
        date_to=date_to,
    )
    return jsonify(data), 200


@bp.get("/reports/orders.csv")
@require("reports.view")
def orders_csv() -> ResponseReturnValue:
    date_from = _parse_iso_bound(request.args.get("from"), "from")
    date_to = _parse_iso_bound(request.args.get("to"), "to", end_of_day=True)
    engine = engine_of(current_app)
    tenant_id = current_user().tenant_id

    def _generate() -> Iterator[str]:
        with tenant_transaction(engine, tenant_id) as db:
            yield from reports.iter_orders_csv(db, date_from=date_from, date_to=date_to)

    return Response(
        stream_with_context(_generate()),
        status=200,
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="bos-orders-report.csv"'},
    )
