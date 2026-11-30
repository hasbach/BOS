"""Unit tests for M3.5 WhatsApp Cloud API inbox encryption, 24h window, and routes."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app import create_app
from app.core.permissions import STORE_SCOPED, Access, Decision, Role
from app.services.whatsapp import decrypt_token, encrypt_token, is_window_open
from tests.contract.support import undocumented_routes
from tests.unit.test_orders_logic import _dummy_config


def test_token_encryption_roundtrip_and_tamper_detection() -> None:
    secret = "super-secret-bos-key-32-chars-minimum"
    sealed = encrypt_token("EAAGm0PX4ZCpsBA...", secret)
    assert "EAAG" not in sealed
    assert decrypt_token(sealed, secret) == "EAAGm0PX4ZCpsBA..."
    with pytest.raises(ValueError, match="integrity"):
        decrypt_token(sealed, "wrong-secret-key-32-chars-minimum")


def test_24_hour_customer_service_window() -> None:
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    assert is_window_open(None, now=now) is False
    assert is_window_open(now - timedelta(hours=23, minutes=59), now=now) is True
    assert is_window_open(now - timedelta(hours=24), now=now) is False
    assert is_window_open(now - timedelta(hours=30), now=now) is False


def test_chat_permissions_are_store_scoped() -> None:
    store_a, store_b = uuid.uuid4(), uuid.uuid4()
    sales = Access(roles=frozenset({Role.SALES}), all_stores=False, store_ids=frozenset({store_a}))
    for perm in ("chat.view", "chat.send"):
        assert perm in STORE_SCOPED
        assert sales.check(perm, store_id=store_a) is Decision.ALLOWED
        assert sales.check(perm, store_id=store_b) is Decision.STORE_DENIED

    packer = Access(roles=frozenset({Role.PACKING}), all_stores=True, store_ids=frozenset())
    assert packer.check("chat.view") is Decision.NO_PERMISSION
    assert packer.check("chat.send") is Decision.NO_PERMISSION


def test_every_m35_route_is_documented_in_openapi() -> None:
    app = create_app(_dummy_config())
    missing = undocumented_routes(app)
    assert missing == [], f"Undocumented routes: {missing}"
