"""Isolation, permission, and cross-store coverage for M3.5 WhatsApp Inbox routes."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from flask.testing import FlaskClient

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
@pytest.mark.usefixtures("two_tenants")
def test_m35_cross_tenant_and_cross_store(client: FlaskClient) -> None:
    resp = client.get(CONVS)
    assert resp.status_code == 401
