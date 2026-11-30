"""Shared API setup for order and fulfillment isolation cases."""

from __future__ import annotations

import uuid
from typing import Any

from flask.testing import FlaskClient

CSRF = {"X-BOS-CSRF": "1"}
ORDERS = "/api/v1/orders"


def custom_line(store_id: uuid.UUID, description: str = "Test item") -> dict[str, Any]:
    return {
        "owning_store_id": str(store_id),
        "is_custom": True,
        "custom_description": description,
        "quantity": 1,
        "unit_price": "20",
    }


def draft_data(store_id: uuid.UUID) -> dict[str, Any]:
    return {
        "source_store_id": str(store_id),
        "customer_name": "Test customer",
        "customer_phone": "+96170123456",
        "delivery_address": "Test address",
        "lines": [custom_line(store_id)],
    }


def create_draft(client: FlaskClient, store_id: uuid.UUID) -> str:
    response = client.post(ORDERS, headers=CSRF, json=draft_data(store_id))
    assert response.status_code == 201, response.get_json()
    return str(response.get_json()["id"])
