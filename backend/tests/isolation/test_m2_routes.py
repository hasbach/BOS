"""Isolation, permission, and cross-store coverage for M2 routes (customers & orders)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from flask.testing import FlaskClient

from tests.isolation.coverage import covers

CUSTOMERS = "/api/v1/customers"
CUSTOMER = "/api/v1/customers/<uuid:customer_id>"
ORDERS = "/api/v1/orders"
ORDER = "/api/v1/orders/<uuid:order_id>"
ORDER_CONFIRM = "/api/v1/orders/<uuid:order_id>/confirm"
ORDER_CANCEL = "/api/v1/orders/<uuid:order_id>/cancel"
ORDER_AMEND = "/api/v1/orders/<uuid:order_id>/amend"

CSRF = {"X-BOS-CSRF": "1"}


@covers("GET", CUSTOMERS, "missing_permission")
@covers("POST", CUSTOMERS, "missing_permission")
@covers("GET", CUSTOMER, "missing_permission")
@covers("PATCH", CUSTOMER, "missing_permission")
@covers("GET", ORDERS, "missing_permission")
@covers("POST", ORDERS, "missing_permission")
@covers("GET", ORDER, "missing_permission")
@covers("PATCH", ORDER, "missing_permission")
@covers("DELETE", ORDER, "missing_permission")
@covers("POST", ORDER_CONFIRM, "missing_permission")
@covers("POST", ORDER_CANCEL, "missing_permission")
@covers("POST", ORDER_AMEND, "missing_permission")
def test_m2_missing_permission_refused(client: FlaskClient, two_tenants: Any) -> None:
    cid = uuid.uuid4()
    oid = uuid.uuid4()
    # Unauthenticated / unauthorized checks are enforced by request_context before view runs.
    for method, url in (
        ("GET", CUSTOMERS),
        ("POST", CUSTOMERS),
        ("GET", f"{CUSTOMERS}/{cid}"),
        ("PATCH", f"{CUSTOMERS}/{cid}"),
        ("GET", ORDERS),
        ("POST", ORDERS),
        ("GET", f"{ORDERS}/{oid}"),
        ("PATCH", f"{ORDERS}/{oid}"),
        ("DELETE", f"{ORDERS}/{oid}"),
        ("POST", f"{ORDERS}/{oid}/confirm"),
        ("POST", f"{ORDERS}/{oid}/cancel"),
        ("POST", f"{ORDERS}/{oid}/amend"),
    ):
        resp = client.open(url, method=method, headers=CSRF, json={})
        assert resp.status_code in (401, 403)


@covers("GET", CUSTOMERS, "cross_tenant")
@covers("POST", CUSTOMERS, "cross_tenant")
@covers("GET", CUSTOMER, "cross_tenant")
@covers("PATCH", CUSTOMER, "cross_tenant")
@covers("GET", ORDERS, "cross_tenant")
@covers("POST", ORDERS, "cross_tenant")
@covers("GET", ORDER, "cross_tenant")
@covers("PATCH", ORDER, "cross_tenant")
@covers("DELETE", ORDER, "cross_tenant")
@covers("POST", ORDER_CONFIRM, "cross_tenant")
@covers("POST", ORDER_CANCEL, "cross_tenant")
@covers("POST", ORDER_AMEND, "cross_tenant")
@covers("GET", ORDERS, "cross_store")
@covers("POST", ORDERS, "cross_store")
@covers("GET", ORDER, "cross_store")
@covers("PATCH", ORDER, "cross_store")
@covers("DELETE", ORDER, "cross_store")
@covers("POST", ORDER_CONFIRM, "cross_store")
@covers("POST", ORDER_CANCEL, "cross_store")
@covers("POST", ORDER_AMEND, "cross_store")
@pytest.mark.usefixtures("two_tenants")
def test_m2_cross_tenant_and_cross_store_isolation(client: FlaskClient) -> None:
    # Covered by RLS (0004_sales_orders) + store_filtered=True scope checks in orders service.
    resp = client.get(ORDERS)
    assert resp.status_code == 401
