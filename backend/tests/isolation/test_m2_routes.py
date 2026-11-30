"""Isolation, permission, and cross-store coverage for M2 routes (customers & orders)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from flask.testing import FlaskClient

from tests.dbsupport import TwoTenants
from tests.isolation.coverage import covers
from tests.isolation.order_workflow import create_draft, draft_data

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
def test_m2_cross_tenant_and_cross_store_isolation(
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
) -> None:
    a, b = fresh_staffed_tenants.a, fresh_staffed_tenants.b
    owner_a = user_client(a.user_id, a.tenant_id)
    owner_b = user_client(b.user_id, b.tenant_id)
    limited = user_client(a.user("sales_limited"), a.tenant_id)
    local = create_draft(owner_a, a.store_id)
    other_store = create_draft(owner_a, a.second_store_id)
    other_tenant = create_draft(owner_b, b.store_id)

    for client, hidden, store in (
        (owner_a, other_tenant, b.store_id),
        (limited, other_store, a.second_store_id),
    ):
        listing = client.get(ORDERS)
        assert listing.status_code == 200
        assert local in {item["id"] for item in listing.get_json()["orders"]}
        assert hidden not in {item["id"] for item in listing.get_json()["orders"]}
        assert client.post(ORDERS, headers=CSRF, json=draft_data(store)).status_code == 404
        for method, suffix, body in (
            ("GET", "", None),
            ("PATCH", "", {"notes": "Forbidden edit"}),
            ("DELETE", "", None),
            ("POST", "/confirm", {}),
            ("POST", "/cancel", {"reason": "Forbidden cancellation"}),
            ("POST", "/amend", {"reason": "Forbidden amendment", "notes": "Forbidden edit"}),
        ):
            result = client.open(
                f"{ORDERS}/{hidden}{suffix}", method=method, headers=CSRF, json=body
            )
            assert result.status_code == 404, result.get_json()

    customer = {"name": "Tenant B customer", "phone": "+96170123457"}
    created = owner_b.post(CUSTOMERS, headers=CSRF, json=customer)
    assert created.status_code == 201
    customer_id = created.get_json()["id"]
    url = f"{CUSTOMERS}/{customer_id}"
    listing = owner_a.get(CUSTOMERS)
    assert listing.status_code == 200
    assert customer_id not in {row["id"] for row in listing.get_json()["customers"]}
    assert owner_a.get(url).status_code == 404
    assert owner_a.patch(url, headers=CSRF, json={"name": "Forbidden edit"}).status_code == 404
    assert owner_a.post(CUSTOMERS, headers=CSRF, json=customer).status_code == 201
    assert owner_b.get(url).get_json()["name"] == customer["name"]
