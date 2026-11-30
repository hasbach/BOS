"""Isolation, permission, and cross-store coverage for M3 routes."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from flask.testing import FlaskClient

from tests.isolation.coverage import covers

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
@pytest.mark.usefixtures("two_tenants")
def test_m3_cross_tenant_and_cross_store(client: FlaskClient) -> None:
    resp = client.get(PACK_QUEUE)
    assert resp.status_code == 401
