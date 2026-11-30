"""Isolation, permission, and cross-store coverage for M3.5 WhatsApp Inbox routes."""

from __future__ import annotations

import hmac
import json
import uuid
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient

from app.config import Config
from app.services import whatsapp
from tests.dbsupport import TwoTenants
from tests.isolation.coverage import covers

CONNS = "/api/v1/chat/connections"
CONVS = "/api/v1/chat/conversations"
CONV = "/api/v1/chat/conversations/<uuid:conversation_id>"
MSGS = "/api/v1/chat/conversations/<uuid:conversation_id>/messages"
SIM = "/api/v1/chat/conversations/<uuid:conversation_id>/simulate-inbound"
CSRF = {"X-BOS-CSRF": "1"}


@covers("GET", CONNS, "missing_permission")
@covers("PUT", CONNS, "missing_permission")
@covers("GET", CONVS, "missing_permission")
@covers("POST", CONVS, "missing_permission")
@covers("GET", CONV, "missing_permission")
@covers("POST", MSGS, "missing_permission")
@covers("POST", SIM, "missing_permission")
def test_m35_missing_permission(client: FlaskClient, two_tenants: Any) -> None:
    cid = uuid.uuid4()
    for method, url in (
        ("GET", CONNS),
        ("PUT", CONNS),
        ("GET", CONVS),
        ("POST", CONVS),
        ("GET", f"{CONVS}/{cid}"),
        ("POST", f"{CONVS}/{cid}/messages"),
        ("POST", f"{CONVS}/{cid}/simulate-inbound"),
    ):
        resp = client.open(url, method=method, headers=CSRF, json={})
        assert resp.status_code in (401, 403)


@covers("GET", CONNS, "cross_tenant")
@covers("PUT", CONNS, "cross_tenant")
@covers("GET", CONVS, "cross_tenant")
@covers("POST", CONVS, "cross_tenant")
@covers("GET", CONV, "cross_tenant")
@covers("POST", MSGS, "cross_tenant")
@covers("POST", SIM, "cross_tenant")
@covers("GET", CONNS, "cross_store")
@covers("GET", CONVS, "cross_store")
@covers("POST", CONVS, "cross_store")
@covers("GET", CONV, "cross_store")
@covers("POST", MSGS, "cross_store")
@covers("POST", SIM, "cross_store")
def test_m35_cross_tenant_and_cross_store(
    app: Flask,
    config: Config,
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(app.extensions, "bos_config", replace(config, environment="development"))
    a, b = fresh_staffed_tenants.a, fresh_staffed_tenants.b
    owner_a = user_client(a.user_id, a.tenant_id)
    owner_b = user_client(b.user_id, b.tenant_id)
    limited = user_client(a.user("sales_limited"), a.tenant_id)

    def open_chat(client: FlaskClient, store_id: uuid.UUID) -> str:
        result = client.post(
            CONVS,
            headers=CSRF,
            json={"store_id": str(store_id), "customer_phone": "+96170123456"},
        )
        assert result.status_code == 201, result.get_json()
        return str(result.get_json()["id"])

    local = open_chat(owner_a, a.store_id)
    other_store = open_chat(owner_a, a.second_store_id)
    other_tenant = open_chat(owner_b, b.store_id)
    for client, hidden, store in (
        (owner_a, other_tenant, b.store_id),
        (limited, other_store, a.second_store_id),
    ):
        listing = client.get(CONVS)
        assert listing.status_code == 200
        assert local in {row["id"] for row in listing.get_json()["conversations"]}
        assert hidden not in {row["id"] for row in listing.get_json()["conversations"]}
        connections = client.get(CONNS)
        assert connections.status_code == 200
        assert str(store) not in {row["store_id"] for row in connections.get_json()["connections"]}
        assert (
            client.post(
                CONVS,
                headers=CSRF,
                json={"store_id": str(store), "customer_phone": "+96170123456"},
            ).status_code
            == 404
        )
        url = f"{CONVS}/{hidden}"
        assert client.get(url).status_code == 404
        for suffix in ("messages", "simulate-inbound"):
            result = client.post(f"{url}/{suffix}", headers=CSRF, json={"body": "Forbidden"})
            assert result.status_code == 404, result.get_json()

    assert owner_a.put(CONNS, headers=CSRF, json={"store_id": str(b.store_id)}).status_code == 404


def test_inbox_receives_signed_messages_and_replays_once(
    app: Flask,
    config: Config,
    client: FlaskClient,
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "test-only-meta-app-secret"
    monkeypatch.setattr(
        whatsapp, "_dispatch_to_meta_cloud_api", lambda **_: ("wamid.outbound", "sent", None)
    )
    monkeypatch.setitem(
        app.extensions,
        "bos_config",
        replace(config, environment="production", whatsapp_app_secret=secret),
    )
    a = fresh_staffed_tenants.a
    owner = user_client(a.user_id, a.tenant_id)
    connection = owner.put(
        CONNS,
        headers=CSRF,
        json={
            "store_id": str(a.store_id),
            "phone_number_id": "123456789",
            "coexistence_status": "connected",
            "access_token": "test-token",
        },
    )
    assert connection.status_code == 200, connection.get_json()
    started = owner.post(
        CONVS,
        headers=CSRF,
        json={
            "store_id": str(a.store_id),
            "customer_phone": "+96170123456",
        },
    )
    assert started.status_code == 201
    url = f"{CONVS}/{started.get_json()['id']}"
    assert (
        owner.post(f"{url}/simulate-inbound", headers=CSRF, json={"body": "Test"}).status_code
        == 404
    )
    outbound = {"body": "Thanks for your order"}
    assert owner.post(f"{url}/messages", headers=CSRF, json=outbound).status_code == 409

    payload = json.dumps(
        {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": "123456789"},
                                "messages": [
                                    {
                                        "from": "96170123456",
                                        "id": "wamid.test",
                                        "text": {"body": "Hello"},
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }
    ).encode()
    signature = "sha256=" + hmac.digest(secret.encode(), payload, "sha256").hex()
    webhook = "/api/v1/webhooks/whatsapp"
    signed = {"X-Hub-Signature-256": signature}
    assert client.post(webhook, data=payload, content_type="application/json").status_code == 403
    assert (
        client.post(
            webhook,
            data=payload + b" ",
            content_type="application/json",
            headers=signed,
        ).status_code
        == 403
    )
    for _ in range(2):
        result = client.post(webhook, data=payload, content_type="application/json", headers=signed)
        assert result.status_code == 200, result.get_json()
    sent = owner.post(f"{url}/messages", headers=CSRF, json=outbound)
    assert sent.status_code == 201, sent.get_json()
    messages = owner.get(url).get_json()["messages"]
    assert [(m["direction"], m["body"]) for m in messages] == [
        ("inbound", "Hello"),
        ("outbound", outbound["body"]),
    ]
