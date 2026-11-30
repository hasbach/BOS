"""Isolation, permission, and cross-store coverage for M3 routes."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from flask.testing import FlaskClient
from sqlalchemy import Engine, text

from tests.dbsupport import TwoTenants
from tests.isolation.coverage import covers
from tests.isolation.order_workflow import ORDERS, create_draft, custom_line

PACK_QUEUE = "/api/v1/packing/queue"
PACK_ORDER = "/api/v1/packing/orders/<uuid:order_id>"
PACK_START = "/api/v1/packing/orders/<uuid:order_id>/start"
PACK_CHECK = "/api/v1/packing/orders/<uuid:order_id>/check-line"
PACK_EXC = "/api/v1/packing/orders/<uuid:order_id>/exception"
PACK_DONE = "/api/v1/packing/orders/<uuid:order_id>/pack"
COURIERS = "/api/v1/couriers"
COURIER = "/api/v1/couriers/<uuid:courier_id>"
SHIPMENTS = "/api/v1/delivery/shipments"
MANIFEST = "/api/v1/delivery/manifest"
SHIP_STATUS = "/api/v1/delivery/shipments/<uuid:shipment_id>/status"
SETTLE_SUM = "/api/v1/settlements/summary"
SETTLE_ENT = "/api/v1/settlements/entries"
SETTLE_REM = "/api/v1/settlements/remittances"
RETURNS = "/api/v1/returns"
RETURN_INSPECT = "/api/v1/returns/<uuid:return_id>/inspect"
REP_SUM = "/api/v1/reports/summary"
REP_CSV = "/api/v1/reports/orders.csv"

CSRF = {"X-BOS-CSRF": "1"}


@covers("GET", PACK_QUEUE, "missing_permission")
@covers("GET", PACK_ORDER, "missing_permission")
@covers("POST", PACK_START, "missing_permission")
@covers("POST", PACK_CHECK, "missing_permission")
@covers("POST", PACK_EXC, "missing_permission")
@covers("POST", PACK_DONE, "missing_permission")
@covers("GET", COURIERS, "missing_permission")
@covers("POST", COURIERS, "missing_permission")
@covers("PATCH", COURIER, "missing_permission")
@covers("GET", SHIPMENTS, "missing_permission")
@covers("POST", SHIPMENTS, "missing_permission")
@covers("GET", MANIFEST, "missing_permission")
@covers("POST", SHIP_STATUS, "missing_permission")
@covers("GET", SETTLE_SUM, "missing_permission")
@covers("GET", SETTLE_ENT, "missing_permission")
@covers("POST", SETTLE_REM, "missing_permission")
@covers("GET", RETURNS, "missing_permission")
@covers("POST", RETURN_INSPECT, "missing_permission")
@covers("GET", REP_SUM, "missing_permission")
@covers("GET", REP_CSV, "missing_permission")
def test_m3_missing_permission(client: FlaskClient, two_tenants: Any) -> None:
    uid = uuid.uuid4()
    for method, url in (
        ("GET", PACK_QUEUE),
        ("GET", f"/api/v1/packing/orders/{uid}"),
        ("POST", f"/api/v1/packing/orders/{uid}/start"),
        ("POST", f"/api/v1/packing/orders/{uid}/check-line"),
        ("POST", f"/api/v1/packing/orders/{uid}/exception"),
        ("POST", f"/api/v1/packing/orders/{uid}/pack"),
        ("GET", COURIERS),
        ("POST", COURIERS),
        ("PATCH", f"{COURIERS}/{uid}"),
        ("GET", SHIPMENTS),
        ("POST", SHIPMENTS),
        ("GET", MANIFEST),
        ("POST", f"/api/v1/delivery/shipments/{uid}/status"),
        ("GET", SETTLE_SUM),
        ("GET", SETTLE_ENT),
        ("POST", SETTLE_REM),
        ("GET", RETURNS),
        ("POST", f"/api/v1/returns/{uid}/inspect"),
        ("GET", REP_SUM),
        ("GET", REP_CSV),
    ):
        resp = client.open(url, method=method, headers=CSRF, json={})
        assert resp.status_code in (401, 403)


@covers("GET", PACK_QUEUE, "cross_tenant")
@covers("GET", PACK_ORDER, "cross_tenant")
@covers("POST", PACK_START, "cross_tenant")
@covers("POST", PACK_CHECK, "cross_tenant")
@covers("POST", PACK_EXC, "cross_tenant")
@covers("POST", PACK_DONE, "cross_tenant")
@covers("GET", COURIERS, "cross_tenant")
@covers("POST", COURIERS, "cross_tenant")
@covers("PATCH", COURIER, "cross_tenant")
@covers("GET", SHIPMENTS, "cross_tenant")
@covers("POST", SHIPMENTS, "cross_tenant")
@covers("GET", MANIFEST, "cross_tenant")
@covers("POST", SHIP_STATUS, "cross_tenant")
@covers("GET", SETTLE_SUM, "cross_tenant")
@covers("GET", SETTLE_ENT, "cross_tenant")
@covers("POST", SETTLE_REM, "cross_tenant")
@covers("GET", RETURNS, "cross_tenant")
@covers("POST", RETURN_INSPECT, "cross_tenant")
@covers("GET", REP_SUM, "cross_tenant")
@covers("GET", REP_CSV, "cross_tenant")
@covers("GET", PACK_QUEUE, "cross_store")
@covers("GET", PACK_ORDER, "cross_store")
@covers("POST", PACK_START, "cross_store")
@covers("POST", PACK_CHECK, "cross_store")
@covers("POST", PACK_EXC, "cross_store")
@covers("POST", PACK_DONE, "cross_store")
@covers("GET", SHIPMENTS, "cross_store")
@covers("POST", SHIPMENTS, "cross_store")
@covers("GET", MANIFEST, "cross_store")
@covers("POST", SHIP_STATUS, "cross_store")
@covers("GET", RETURNS, "cross_store")
def test_m3_cross_tenant_and_cross_store(
    owner_engine: Engine,
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
) -> None:
    a, b = fresh_staffed_tenants.a, fresh_staffed_tenants.b
    limited_id = a.user("sales_limited")
    with owner_engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET roles = ARRAY['packing', 'dispatch'] WHERE id = :id"),
            {"id": limited_id},
        )
    owner_a = user_client(a.user_id, a.tenant_id)
    owner_b = user_client(b.user_id, b.tenant_id)
    limited = user_client(limited_id, a.tenant_id)

    courier_a = _create_courier(owner_a, "Tenant A courier")
    courier_b = _create_courier(owner_b, "Tenant B courier")
    queue_local = _confirm(owner_a, a.store_id)
    queue_other_store = _confirm(owner_a, a.second_store_id)
    queue_other_tenant = _confirm(owner_b, b.store_id)
    dispatched_local = _confirm(owner_a, a.store_id)
    dispatched_other_store = _confirm(owner_a, a.second_store_id)
    dispatched_other_tenant = _confirm(owner_b, b.store_id)
    ship_local = _dispatch(owner_a, dispatched_local, courier_a)
    ship_other_store = _dispatch(owner_a, dispatched_other_store, courier_a)
    ship_other_tenant = _dispatch(owner_b, dispatched_other_tenant, courier_b)

    for client, target_owner, order_id, shipment_id in (
        (owner_a, owner_b, queue_other_tenant, ship_other_tenant),
        (limited, owner_a, queue_other_store, ship_other_store),
    ):
        status_url = f"{SHIPMENTS}/{shipment_id}/status"
        queue = client.get(PACK_QUEUE)
        assert queue.status_code == 200
        visible_orders = {row["order_id"] for row in queue.get_json()["queue"]}
        assert queue_local in visible_orders
        assert order_id not in visible_orders
        ships = client.get(SHIPMENTS)
        assert ships.status_code == 200
        visible_ships = {row["id"] for row in ships.get_json()["shipments"]}
        assert ship_local in visible_ships
        assert shipment_id not in visible_ships
        manifest = client.get(MANIFEST)
        assert manifest.status_code == 200
        assert len(manifest.get_data(as_text=True).splitlines()) == (3 if client is owner_a else 2)
        packing_url = f"/api/v1/packing/orders/{order_id}"
        picklist = target_owner.get(packing_url)
        assert picklist.status_code == 200
        line_id = picklist.get_json()["lines"][0]["order_line_id"]
        assert client.get(packing_url).status_code == 404
        for suffix, body in (
            ("start", {}),
            ("check-line", {"order_line_id": line_id, "picked_quantity": 1}),
            ("exception", {"note": "Forbidden update"}),
            ("pack", {}),
        ):
            assert (
                client.post(f"{packing_url}/{suffix}", headers=CSRF, json=body).status_code == 404
            )
        assert (
            client.post(
                SHIPMENTS, headers=CSRF, json={"order_id": order_id, "courier_id": courier_a}
            ).status_code
            == 404
        )
        assert client.post(status_url, headers=CSRF, json={"status": "returned"}).status_code == 404

    for owner, sid in ((owner_a, ship_other_store), (owner_b, ship_other_tenant)):
        result = owner.post(f"{SHIPMENTS}/{sid}/status", headers=CSRF, json={"status": "returned"})
        assert result.status_code == 200
    returns_b = owner_b.get(RETURNS).get_json()["returns"]
    assert len(returns_b) == 1
    assert len(owner_a.get(RETURNS).get_json()["returns"]) == 1
    assert limited.get(RETURNS).get_json()["returns"] == []
    assert (
        owner_a.post(
            f"{RETURNS}/{returns_b[0]['id']}/inspect", headers=CSRF, json={"action": "damaged"}
        ).status_code
        == 404
    )

    assert {r["id"] for r in owner_a.get(COURIERS).get_json()["couriers"]} == {courier_a}
    assert (
        owner_a.patch(
            f"{COURIERS}/{courier_b}", headers=CSRF, json={"name": "Forbidden"}
        ).status_code
        == 404
    )
    assert _create_courier(owner_a, "Tenant B courier") != courier_b
    remittance = {"courier_id": courier_b, "order_id": dispatched_other_tenant, "amount": "20"}
    assert owner_b.post(SETTLE_REM, headers=CSRF, json=remittance).status_code == 201
    assert owner_a.post(SETTLE_REM, headers=CSRF, json=remittance).status_code == 404
    assert (
        owner_a.post(
            SETTLE_REM, headers=CSRF, json={**remittance, "courier_id": courier_a}
        ).status_code
        == 404
    )
    assert owner_a.get(SETTLE_ENT).get_json()["entries"] == []
    assert owner_a.get(SETTLE_SUM, query_string={"currency": "USD"}).status_code == 200
    assert courier_b not in owner_a.get(SETTLE_SUM).get_data(as_text=True)
    assert owner_a.get(REP_SUM).get_json()["ordered_count"] == 4
    assert len(owner_a.get(REP_CSV).get_data(as_text=True).splitlines()) == 5


def _create_courier(client: FlaskClient, name: str) -> str:
    result = client.post(COURIERS, headers=CSRF, json={"name": name})
    assert result.status_code == 201, result.get_json()
    return str(result.get_json()["id"])


def _confirm(client: FlaskClient, store_id: uuid.UUID) -> str:
    order_id = create_draft(client, store_id)
    result = client.post(f"{ORDERS}/{order_id}/confirm", headers=CSRF, json={})
    assert result.status_code == 200, result.get_json()
    return order_id


def _dispatch(client: FlaskClient, order_id: str, courier_id: str) -> str:
    packed = client.post(
        f"/api/v1/packing/orders/{order_id}/pack",
        headers=CSRF,
        json={"override_reason": "Test fixture"},
    )
    assert packed.status_code == 200, packed.get_json()
    result = client.post(
        SHIPMENTS, headers=CSRF, json={"order_id": order_id, "courier_id": courier_id}
    )
    assert result.status_code == 201, result.get_json()
    return str(result.get_json()["id"])


def test_amended_picklist_and_repeated_delivery_preserve_settlement(
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
) -> None:
    a = fresh_staffed_tenants.a
    owner = user_client(a.user_id, a.tenant_id)
    order_id = _confirm(owner, a.store_id)
    order_url = f"{ORDERS}/{order_id}"
    packing_url = f"/api/v1/packing/orders/{order_id}"
    started = owner.post(f"{packing_url}/start", headers=CSRF, json={})
    assert started.status_code == 200
    original_line = started.get_json()["lines"][0]["order_line_id"]
    amended = owner.post(
        f"{order_url}/amend",
        headers=CSRF,
        json={
            "reason": "Replace item",
            "lines": [custom_line(a.store_id, "Replacement")],
        },
    )
    assert amended.status_code == 200, amended.get_json()
    replacement = owner.get(packing_url).get_json()["lines"][0]["order_line_id"]
    assert replacement != original_line
    assert owner.post(f"{packing_url}/pack", headers=CSRF, json={}).status_code == 409
    checked = owner.post(
        f"{packing_url}/check-line",
        headers=CSRF,
        json={
            "order_line_id": replacement,
            "picked_quantity": 1,
        },
    )
    assert checked.status_code == 200, checked.get_json()
    assert owner.post(f"{packing_url}/pack", headers=CSRF, json={}).status_code == 200

    courier_id = _create_courier(owner, "Test courier")
    shipment = owner.post(
        SHIPMENTS,
        headers=CSRF,
        json={"order_id": order_id, "courier_id": courier_id},
    )
    assert shipment.status_code == 201, shipment.get_json()
    status_url = f"{SHIPMENTS}/{shipment.get_json()['id']}/status"
    assert owner.post(status_url, headers=CSRF, json={"status": "delivered"}).status_code == 200
    assert owner.get(order_url).get_json()["payment_status"] == "collected_by_courier"
    receipt = owner.post(
        SETTLE_REM,
        headers=CSRF,
        json={
            "courier_id": courier_id,
            "order_id": order_id,
            "amount": "20",
            "mark_settled": True,
        },
    )
    assert receipt.status_code == 201, receipt.get_json()
    for status in ("delivered", "rescheduled", "delivered"):
        assert owner.post(status_url, headers=CSRF, json={"status": status}).status_code == 200
    assert owner.get(order_url).get_json()["payment_status"] == "settled"
    ledger = owner.get(SETTLE_ENT).get_json()["entries"]
    assert sorted(row["kind"] for row in ledger) == ["cod_collected", "remittance"]
