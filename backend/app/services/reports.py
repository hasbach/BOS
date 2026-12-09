"""Reports and KPI summaries (M3, US-09).

Cross-store master orders are counted ONCE in top-level order/sales KPIs, while per-store
attribution sums each order line under its owning store.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.orders import fmt_money


def kpi_summary(
    db: Session,
    *,
    currency: str = "USD",
    store_id: uuid.UUID | None = None,
    source_channel: str | None = None,
    courier_id: uuid.UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> dict[str, Any]:
    where = ["o.sales_status <> 'draft'", "o.currency = :currency"]
    params: dict[str, Any] = {"currency": currency}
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
    if courier_id is not None:
        where.append(
            "EXISTS (SELECT 1 FROM shipments sh WHERE sh.order_id = o.id AND sh.courier_id = :cid)"
        )
        params["cid"] = courier_id
    if date_from is not None:
        where.append("o.created_at >= :date_from")
        params["date_from"] = date_from
    if date_to is not None:
        where.append("o.created_at <= :date_to")
        params["date_to"] = date_to

    w = " AND ".join(where)
    row = db.execute(
        text(
            "SELECT "  # noqa: S608
            "count(*) FILTER (WHERE o.sales_status = 'confirmed') AS ordered_count, "
            "coalesce(sum(o.total_cod) FILTER (WHERE o.sales_status = 'confirmed'), 0) "
            "AS ordered_amount, "
            "count(*) FILTER (WHERE o.fulfillment_status = 'dispatched') AS dispatched_count, "
            "coalesce(sum(o.total_cod) FILTER (WHERE o.fulfillment_status = 'dispatched'), 0) "
            "AS dispatched_amount, "
            "count(*) FILTER (WHERE o.delivery_status = 'delivered') AS delivered_count, "
            "coalesce(sum(o.total_cod) FILTER (WHERE o.delivery_status = 'delivered'), 0) "
            "AS delivered_amount, "
            "count(*) FILTER (WHERE o.sales_status = 'cancelled') AS cancelled_count, "
            "count(*) FILTER (WHERE o.delivery_status = 'returned') AS returned_count "
            f"FROM orders o WHERE {w}"
        ),
        params,
    ).one()

    settle_params: dict[str, Any] = {"currency": currency}
    settle_where = ["currency = :currency"]
    if courier_id is not None:
        settle_where.append("courier_id = :cid")
        settle_params["cid"] = courier_id
    if date_from is not None:
        settle_where.append("created_at >= :date_from")
        settle_params["date_from"] = date_from
    if date_to is not None:
        settle_where.append("created_at <= :date_to")
        settle_params["date_to"] = date_to

    srow = db.execute(
        text(
            "SELECT "  # noqa: S608
            "coalesce(sum(amount) FILTER (WHERE kind = 'cod_collected'), 0) AS collected, "
            "coalesce(sum(amount) FILTER (WHERE kind = 'courier_fee'), 0) AS fees, "
            "coalesce(sum(amount) FILTER (WHERE kind = 'remittance'), 0) AS remitted, "
            "coalesce(sum(amount) FILTER (WHERE kind IN ('adjustment', 'dispute')), 0) "
            "AS adjustments "
            f"FROM settlement_entries WHERE {' AND '.join(settle_where)}"
        ),
        settle_params,
    ).one()

    collected = Decimal(srow.collected)
    fees = Decimal(srow.fees)
    remitted = Decimal(srow.remitted)
    adjustments = Decimal(srow.adjustments)
    outstanding = collected - fees - remitted + adjustments

    store_rows = db.execute(
        text(
            "SELECT s.id, s.name, count(DISTINCT o.id) AS order_count, "  # noqa: S608
            "coalesce(sum(ol.line_total), 0) AS merchandise_total "
            "FROM order_lines ol "
            "JOIN orders o ON o.id = ol.order_id "
            "JOIN stores s ON s.id = ol.owning_store_id "
            f"WHERE {w} AND o.sales_status = 'confirmed' "
            "GROUP BY s.id, s.name ORDER BY merchandise_total DESC"
        ),
        params,
    )

    return {
        "currency": currency,
        "ordered_count": int(row.ordered_count),
        "ordered_amount": fmt_money(Decimal(row.ordered_amount), currency),
        "dispatched_count": int(row.dispatched_count),
        "dispatched_amount": fmt_money(Decimal(row.dispatched_amount), currency),
        "delivered_count": int(row.delivered_count),
        "delivered_amount": fmt_money(Decimal(row.delivered_amount), currency),
        "courier_collected_amount": fmt_money(collected, currency),
        "courier_fees_amount": fmt_money(fees, currency),
        "merchant_remitted_amount": fmt_money(remitted, currency),
        "outstanding_receivable": fmt_money(outstanding, currency),
        "cancelled_count": int(row.cancelled_count),
        "returned_count": int(row.returned_count),
        "by_store": [
            {
                "store_id": str(sr.id),
                "store_name": sr.name,
                "order_count": int(sr.order_count),
                "merchandise_total": fmt_money(Decimal(sr.merchandise_total), currency),
            }
            for sr in store_rows
        ],
    }


def iter_orders_csv(
    db: Session,
    *,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> Iterator[str]:
    where: list[str] = []
    params: dict[str, Any] = {}
    if date_from is not None:
        where.append("o.created_at >= :date_from")
        params["date_from"] = date_from
    if date_to is not None:
        where.append("o.created_at <= :date_to")
        params["date_to"] = date_to
    where_sql = f"WHERE {' AND '.join(where)} " if where else ""

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "order_number",
            "created_at",
            "source_store",
            "source_channel",
            "customer_name",
            "customer_phone",
            "sales_status",
            "fulfillment_status",
            "delivery_status",
            "payment_status",
            "currency",
            "subtotal",
            "delivery_fee",
            "discount_amount",
            "total_cod",
        ]
    )
    yield buf.getvalue()
    buf.seek(0)
    buf.truncate(0)

    rows = db.execute(
        text(
            "SELECT o.order_number, o.created_at, s.name AS source_store, o.source_channel, "  # noqa: S608
            "o.customer_name, o.customer_phone, o.sales_status, o.fulfillment_status, "
            "o.delivery_status, o.payment_status, o.currency, o.subtotal, o.delivery_fee, "
            "o.discount_amount, o.total_cod "
            "FROM orders o JOIN stores s ON s.id = o.source_store_id "
            f"{where_sql}"
            "ORDER BY o.created_at DESC"
        ).execution_options(yield_per=500),
        params,
    )
    for r in rows:
        cur = str(r.currency)
        writer.writerow(
            [
                r.order_number,
                r.created_at.isoformat(),
                r.source_store,
                r.source_channel,
                r.customer_name or "",
                r.customer_phone or "",
                r.sales_status,
                r.fulfillment_status or "",
                r.delivery_status or "",
                r.payment_status or "",
                cur,
                fmt_money(Decimal(r.subtotal), cur),
                fmt_money(Decimal(r.delivery_fee), cur),
                fmt_money(Decimal(r.discount_amount), cur),
                fmt_money(Decimal(r.total_cod), cur),
            ]
        )
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)


def export_orders_csv(
    db: Session,
    *,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> str:
    return "".join(iter_orders_csv(db, date_from=date_from, date_to=date_to))
