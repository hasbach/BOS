"""Unit tests for M3 packing, delivery, COD settlements, returns, and reports."""

from __future__ import annotations

import uuid

import pytest

from app import create_app
from app.core.permissions import STORE_SCOPED, Access, Decision, Role
from tests.contract.support import undocumented_routes
from tests.unit.test_orders_logic import _dummy_config


def test_m3_permissions_and_store_scoping() -> None:
    store_a, store_b = uuid.uuid4(), uuid.uuid4()
    packer = Access(
        roles=frozenset({Role.PACKING}), all_stores=False, store_ids=frozenset({store_a})
    )
    assert "packing.work" in STORE_SCOPED
    assert packer.check("packing.work", store_id=store_a) is Decision.ALLOWED
    assert packer.check("packing.work", store_id=store_b) is Decision.STORE_DENIED
    assert packer.check("dispatch.work") is Decision.NO_PERMISSION
    assert packer.check("settlement.manage") is Decision.NO_PERMISSION
    assert packer.check("reports.view") is Decision.NO_PERMISSION

    dispatcher = Access(
        roles=frozenset({Role.DISPATCH}), all_stores=False, store_ids=frozenset({store_a})
    )
    assert "dispatch.work" in STORE_SCOPED
    assert dispatcher.check("dispatch.work", store_id=store_a) is Decision.ALLOWED
    assert dispatcher.check("dispatch.work", store_id=store_b) is Decision.STORE_DENIED
    assert dispatcher.check("settlement.manage") is Decision.ALLOWED
    assert dispatcher.check("stock.adjust") is Decision.NO_PERMISSION
    assert dispatcher.check("reports.view") is Decision.NO_PERMISSION


def test_every_m3_route_is_documented_in_openapi() -> None:
    app = create_app(_dummy_config())
    missing = undocumented_routes(app)
    assert missing == [], f"Undocumented routes: {missing}"


@pytest.mark.parametrize(
    "rule",
    [
        "/api/v1/packing/queue",
        "/api/v1/packing/orders/<uuid:order_id>",
        "/api/v1/packing/orders/<uuid:order_id>/start",
        "/api/v1/packing/orders/<uuid:order_id>/check-line",
        "/api/v1/packing/orders/<uuid:order_id>/exception",
        "/api/v1/packing/orders/<uuid:order_id>/pack",
        "/api/v1/couriers",
        "/api/v1/couriers/<uuid:courier_id>",
        "/api/v1/delivery/shipments",
        "/api/v1/delivery/manifest",
        "/api/v1/delivery/shipments/<uuid:shipment_id>/status",
        "/api/v1/settlements/summary",
        "/api/v1/settlements/entries",
        "/api/v1/settlements/remittances",
        "/api/v1/returns",
        "/api/v1/returns/<uuid:return_id>/inspect",
        "/api/v1/reports/summary",
        "/api/v1/reports/orders.csv",
    ],
)
def test_m3_routes_are_registered(rule: str) -> None:
    app = create_app(_dummy_config())
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert rule in rules
