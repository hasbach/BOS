"""Unit tests for M2 sales & orders pure logic, contract parity, and policy declarations."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app import create_app
from app.config import Config
from app.core import audit
from app.core.permissions import STORE_SCOPED, Access, Decision, Role
from app.services.orders import (
    _ResolvedLine,
    aggregate_tracked_items,
    compute_totals,
    fmt_money,
)
from tests.contract.support import undocumented_routes
from tests.paths import DATA_MODELS, documented_events


def _dummy_config() -> Config:
    return Config(
        secret_key="test-secret-key-at-least-32-characters-long",
        database_url="postgresql+psycopg://bos_app:x@127.0.0.1:5432/bos_test",
        migration_database_url="postgresql+psycopg://bos:x@127.0.0.1:5432/bos_test",
        public_base_url="http://localhost:3000",
        cookie_secure=False,
        operator_emails=frozenset(),
        upload_dir="bos-test-uploads",
        smtp_host="",
        smtp_port=1025,
        smtp_user="",
        smtp_password="",
        smtp_from="no-reply@bos.test",
        testing=True,
    )


def test_fmt_money_formats_usd_and_lbp() -> None:
    assert fmt_money(Decimal("12.5"), "USD") == "12.50"
    assert fmt_money(Decimal("0"), "USD") == "0.00"
    assert fmt_money(Decimal("150000.00"), "LBP") == "150000"


def test_compute_totals_clamps_negative_cod_to_zero() -> None:
    store = uuid.uuid4()
    lines = [
        _ResolvedLine(
            position=0,
            owning_store_id=store,
            is_custom=True,
            product_id=None,
            variant_id=None,
            inventory_item_id=None,
            photo_id=None,
            sku=None,
            title_en=None,
            title_ar=None,
            variant_label=None,
            custom_description="Gift wrap",
            quantity=2,
            unit_price=Decimal("5.00"),
            line_total=Decimal("10.00"),
        )
    ]
    subtotal, total_cod = compute_totals(lines, Decimal("4.00"), Decimal("2.00"))
    assert subtotal == Decimal("10.00")
    assert total_cod == Decimal("12.00")

    subtotal2, total_cod2 = compute_totals(lines, Decimal("0.00"), Decimal("50.00"))
    assert subtotal2 == Decimal("10.00")
    assert total_cod2 == Decimal("0.00")


def test_aggregate_tracked_items_sums_duplicates_in_sorted_order() -> None:
    a = uuid.UUID("00000000-0000-0000-0000-000000000001")
    b = uuid.UUID("00000000-0000-0000-0000-000000000002")
    assert aggregate_tracked_items([(b, 2), (a, 1), (b, 3)]) == [(a, 1), (b, 5)]


def test_m2_order_permissions_are_store_scoped() -> None:
    store_a, store_b = uuid.uuid4(), uuid.uuid4()
    sales = Access(roles=frozenset({Role.SALES}), all_stores=False, store_ids=frozenset({store_a}))
    for perm in ("order.create", "order.confirm", "order.cancel", "order.amend"):
        assert perm in STORE_SCOPED
        assert sales.check(perm, store_id=store_a) is Decision.ALLOWED
        assert sales.check(perm, store_id=store_b) is Decision.STORE_DENIED

    packing = Access(roles=frozenset({Role.PACKING}), all_stores=True, store_ids=frozenset())
    for perm in ("order.create", "order.confirm", "order.cancel", "order.amend"):
        assert packing.check(perm) is Decision.NO_PERMISSION


def test_all_documented_audit_events_match_code() -> None:
    documented: set[str] = set()
    for dm in DATA_MODELS:
        documented |= documented_events(dm)
    assert documented == audit.EVENTS


def test_every_m2_route_is_documented_in_openapi() -> None:
    app = create_app(_dummy_config())
    missing = undocumented_routes(app)
    assert missing == [], f"Undocumented routes: {missing}"


@pytest.mark.parametrize(
    "rule",
    [
        "/api/v1/customers",
        "/api/v1/customers/<uuid:customer_id>",
        "/api/v1/orders",
        "/api/v1/orders/<uuid:order_id>",
        "/api/v1/orders/<uuid:order_id>/confirm",
        "/api/v1/orders/<uuid:order_id>/cancel",
        "/api/v1/orders/<uuid:order_id>/amend",
    ],
)
def test_m2_routes_are_registered(rule: str) -> None:
    app = create_app(_dummy_config())
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert rule in rules
