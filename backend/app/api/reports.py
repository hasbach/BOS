"""Reports API, ``/api/v1/reports`` (M3, US-09)."""

from __future__ import annotations

import uuid

from flask import Blueprint, Response, jsonify, request
from flask.typing import ResponseReturnValue

from app.api.common import validation_failed
from app.core.permissions import require
from app.core.request_context import request_db
from app.services import reports

bp = Blueprint("reports", __name__, url_prefix="/api/v1")

CURRENCIES = frozenset({"USD", "LBP"})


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
    source_channel = request.args.get("source_channel") or None
    data = reports.kpi_summary(
        request_db(),
        currency=currency,
        store_id=store_id,
        source_channel=source_channel,
        courier_id=courier_id,
    )
    return jsonify(data), 200


@bp.get("/reports/orders.csv")
@require("reports.view")
def orders_csv() -> ResponseReturnValue:
    content = reports.export_orders_csv(request_db())
    return Response(
        content,
        status=200,
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="bos-orders-report.csv"'},
    )
