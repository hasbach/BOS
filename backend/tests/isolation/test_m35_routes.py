"""Isolation, permission, and cross-store coverage for M3.5 WhatsApp Inbox routes."""

from __future__ import annotations

import hmac
import io
import json
import threading
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy import Connection, Engine, text
from sqlalchemy.orm import Session

from app.config import Config
from app.core.db import engine_of
from app.core.storage import LocalDiskStorage
from app.services import whatsapp
from tests.dbsupport import TwoTenants, World, insert
from tests.isolation.coverage import covers

CONNS = "/api/v1/chat/connections"
CONVS = "/api/v1/chat/conversations"
CONV = "/api/v1/chat/conversations/<uuid:conversation_id>"
MSGS = "/api/v1/chat/conversations/<uuid:conversation_id>/messages"
MEDIA = "/api/v1/chat/conversations/<uuid:conversation_id>/messages/<uuid:message_id>/media"
RETRY = f"{MEDIA}/retry"
SIM = "/api/v1/chat/conversations/<uuid:conversation_id>/simulate-inbound"
CSRF = {"X-BOS-CSRF": "1"}


@covers("GET", CONNS, "missing_permission")
@covers("PUT", CONNS, "missing_permission")
@covers("GET", CONVS, "missing_permission")
@covers("POST", CONVS, "missing_permission")
@covers("GET", CONV, "missing_permission")
@covers("POST", MSGS, "missing_permission")
@covers("POST", SIM, "missing_permission")
@covers("GET", MEDIA, "missing_permission")
@covers("POST", RETRY, "missing_permission")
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
        ("GET", f"{CONVS}/{cid}/messages/{cid}/media"),
        ("POST", f"{CONVS}/{cid}/messages/{cid}/media/retry"),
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
@covers("GET", MEDIA, "cross_tenant")
@covers("POST", RETRY, "cross_tenant")
@covers("GET", CONNS, "cross_store")
@covers("GET", CONVS, "cross_store")
@covers("POST", CONVS, "cross_store")
@covers("GET", CONV, "cross_store")
@covers("POST", MSGS, "cross_store")
@covers("POST", SIM, "cross_store")
@covers("GET", MEDIA, "cross_store")
@covers("POST", RETRY, "cross_store")
def test_m35_cross_tenant_and_cross_store(
    app: Flask,
    config: Config,
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
    owner_engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(app.extensions, "bos_config", replace(config, environment="development"))
    storage = app.extensions["bos_storage"] = LocalDiskStorage(tmp_path)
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

    def add_file(conversation_id: str, tenant_id: uuid.UUID, status: str) -> uuid.UUID:
        message_id = uuid.uuid4()
        path = storage.save(tenant_id, b"file", suffix=".bin") if status == "ready" else None
        with owner_engine.begin() as conn:
            insert(
                conn,
                "whatsapp_messages",
                id=message_id,
                tenant_id=tenant_id,
                conversation_id=uuid.UUID(conversation_id),
                direction="inbound",
                message_type="document",
                body="",
                media_status=status,
                media_path=path,
            )
        return message_id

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
        # The file, its retry and a visible conversation's address with the hidden message.
        hidden_tenant = b.tenant_id if hidden == other_tenant else a.tenant_id
        ready = add_file(hidden, hidden_tenant, "ready")
        failed = add_file(hidden, hidden_tenant, "failed")
        missing = client.get(f"{CONVS}/{uuid.uuid4()}").get_json()
        for chat in (hidden, local):
            messages = f"{CONVS}/{chat}/messages"
            for result in (
                client.get(f"{messages}/{ready}/media"),
                client.post(f"{messages}/{failed}/media/retry", headers=CSRF),
            ):
                assert (result.status_code, result.get_json()) == (404, missing)
        with owner_engine.connect() as conn:
            status = conn.execute(
                text("SELECT media_status FROM whatsapp_messages WHERE id = :id"), {"id": failed}
            ).scalar_one()
        assert status == "failed"

    own = f"{CONVS}/{local}/messages/{add_file(local, a.tenant_id, 'ready')}/media"
    for client in (owner_a, limited):
        assert client.get(own).data == b"file"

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


# ---- Newest messages, templates, partial connection saves and failure reasons -------------------


def _connect(owner: FlaskClient, world: World, **changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"store_id": str(world.store_id), "coexistence_status": "connected"}
    result = owner.put(CONNS, headers=CSRF, json={**body, **changes})
    assert result.status_code == 200, result.get_json()
    saved: dict[str, Any] = result.get_json()
    return saved


def _start_chat(owner: FlaskClient, world: World) -> dict[str, Any]:
    result = owner.post(
        CONVS,
        headers=CSRF,
        json={"store_id": str(world.store_id), "customer_phone": "+96170123456"},
    )
    assert result.status_code == 201, result.get_json()
    chat: dict[str, Any] = result.get_json()
    return chat


def _webhook(app: Flask, value: dict[str, Any]) -> int:
    metadata = {"metadata": {"phone_number_id": "123456789"}}
    return whatsapp.process_webhook_payload(
        engine_of(app), {"entry": [{"changes": [{"value": {**metadata, **value}}]}]}
    )


def test_conversation_returns_the_newest_200_messages_in_order(
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
    owner_engine: Engine,
) -> None:
    a = fresh_staffed_tenants.a
    owner = user_client(a.user_id, a.tenant_id)
    chat = _start_chat(owner, a)
    assert (chat["messages"], chat["has_older_messages"]) == ([], False)
    start = datetime(2026, 11, 30, tzinfo=UTC)

    def add(conn: Connection, number: int, minute: int) -> None:
        # Ids run against the insertion order, so only the id can explain the order of a tie.
        insert(
            conn,
            "whatsapp_messages",
            id=uuid.UUID(int=1000 - number),
            tenant_id=a.tenant_id,
            conversation_id=uuid.UUID(chat["id"]),
            direction="inbound",
            body=f"m{number}",
            delivery_status="received",
            created_at=start + timedelta(minutes=minute),
        )

    with owner_engine.begin() as conn:
        for number in range(200):
            add(conn, number, number)
    url = f"{CONVS}/{chat['id']}"
    full = owner.get(url).get_json()
    assert [m["body"] for m in full["messages"]] == [f"m{n}" for n in range(200)]
    assert full["has_older_messages"] is False

    with owner_engine.begin() as conn:
        add(conn, 200, 200)
        add(conn, 201, 200)
    expected = [f"m{n}" for n in range(2, 200)] + ["m201", "m200"]
    for page in (owner.get(url).get_json(), _start_chat(owner, a)):
        assert [m["body"] for m in page["messages"]] == expected
        assert page["has_older_messages"] is True


def test_messages_of_one_webhook_keep_their_order(
    app: Flask,
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
) -> None:
    a = fresh_staffed_tenants.a
    owner = user_client(a.user_id, a.tenant_id)
    _connect(owner, a, phone_number_id="123456789")
    bodies = [f"line {n}" for n in range(12)]
    messages = [
        {"from": "96170123456", "id": f"wamid.{n}", "text": {"body": body}}
        for n, body in enumerate(bodies)
    ]
    assert _webhook(app, {"messages": messages}) == 12
    assert [m["body"] for m in _start_chat(owner, a)["messages"]] == bodies


def test_template_send_stores_what_the_customer_receives(
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    def dispatch(**call: Any) -> tuple[str, str, None]:
        calls.append(call)
        return f"wamid.{len(calls)}", "sent", None

    monkeypatch.setattr(whatsapp, "_dispatch_to_meta_cloud_api", dispatch)
    a = fresh_staffed_tenants.a
    owner = user_client(a.user_id, a.tenant_id)
    _connect(owner, a, phone_number_id="123456789", access_token="test-token")
    url = f"{CONVS}/{_start_chat(owner, a)['id']}"
    template = {"message_type": "template", "template_name": "order_ready"}

    def send(**changes: Any) -> Any:
        return owner.post(f"{url}/messages", headers=CSRF, json={**template, **changes})

    plain = send(body="Never delivered")
    assert plain.status_code == 201, plain.get_json()
    assert plain.get_json()["body"] == "order_ready"
    assert (calls[0]["template_language"], calls[0]["template_params"]) == ("en_US", [])

    filled = send(template_language="ar", template_params=[" Rana ", "42"])
    assert filled.status_code == 201, filled.get_json()
    assert filled.get_json()["body"] == "Rana\n42"
    assert (calls[1]["template_language"], calls[1]["template_params"]) == ("ar", ["Rana", "42"])
    chat = owner.get(url).get_json()
    assert [m["body"] for m in chat["messages"]] == ["order_ready", "Rana\n42"]
    assert chat["last_message_preview"] == "Rana\n42"
    # 4096 characters once joined with three line breaks: the most the column holds.
    assert send(template_params=["x" * 1024] * 3 + ["x" * 1021]).status_code == 201

    bad_params: list[Any] = [
        "Rana",
        {"1": "Rana"},
        ["x"] * 11,
        ["Rana", "  "],
        [42],
        ["two\nlines"],
        ["a\tb"],
        ["x" * 1025],
        ["x" * 1024] * 3 + ["x" * 1022],
    ]
    for params in bad_params:
        refused = send(template_params=params)
        assert refused.status_code == 400, params
        assert refused.get_json()["error"]["fields"] == {"template_params": "invalid"}
    for language in ("", "EN", "en-US", "en_us", "english", "en_US\n", 5):
        refused = send(template_language=language)
        assert refused.status_code == 400, language
        assert refused.get_json()["error"]["fields"] == {"template_language": "invalid"}
    assert send(template_name=" ").get_json()["error"]["fields"] == {"template_name": "required"}
    assert send(message_type="text").get_json()["error"]["fields"] == {"body": "required"}
    assert len(calls) == 3


def test_partial_connection_save_keeps_what_was_not_sent(
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
    owner_engine: Engine,
) -> None:
    a = fresh_staffed_tenants.a
    owner = user_client(a.user_id, a.tenant_id)
    store_number = "+96170999888"
    with owner_engine.begin() as conn:
        conn.execute(
            text("UPDATE stores SET whatsapp_e164 = :number WHERE id = :sid"),
            {"number": store_number, "sid": a.store_id},
        )

    def stored() -> tuple[Any, ...]:
        with owner_engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT phone_number_id, waba_id, display_phone, access_token_encrypted, "
                    "webhook_verify_token FROM whatsapp_connections WHERE store_id = :sid"
                ),
                {"sid": a.store_id},
            ).one()
            return tuple(row)

    values = {"phone_number_id": "123456789", "waba_id": "waba-1", "display_phone": "+9611234567"}
    secrets = {"access_token": "test-token", "webhook_verify_token": "test-verify"}
    first = _connect(owner, a, **values, **secrets)
    before = stored()
    assert before[:3] == tuple(values.values())

    for unsent in ({}, dict.fromkeys(secrets), dict.fromkeys(secrets, "  ")):
        assert _connect(owner, a, **unsent) == first
        assert stored() == before

    assert _connect(owner, a, waba_id="waba-2") == {**first, "waba_id": "waba-2"}
    assert stored() == (before[0], "waba-2", *before[2:])

    for blank in (None, " "):
        _connect(owner, a, **values)
        cleared = _connect(owner, a, **dict.fromkeys(values, blank))
        assert (cleared["phone_number_id"], cleared["waba_id"]) == (None, None)
        assert cleared["display_phone"] == store_number
        assert (cleared["has_token"], cleared["has_verify_token"]) == (True, True)
        assert stored() == (None, None, store_number, *before[3:])
        assert "test-token" not in str(cleared)
        assert "test-verify" not in str(cleared)


def test_failed_status_webhook_stores_the_reason(
    app: Flask,
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        whatsapp, "_dispatch_to_meta_cloud_api", lambda **_: ("wamid.out", "sent", None)
    )
    a = fresh_staffed_tenants.a
    owner = user_client(a.user_id, a.tenant_id)
    _connect(owner, a, phone_number_id="123456789", access_token="test-token")
    url = f"{CONVS}/{_start_chat(owner, a)['id']}"
    sent = owner.post(
        f"{url}/messages",
        headers=CSRF,
        json={"message_type": "template", "template_name": "order_ready", "body": "x"},
    )
    assert sent.status_code == 201, sent.get_json()

    def report(status: str, **fields: Any) -> tuple[str, str | None]:
        _webhook(app, {"statuses": [{"id": "wamid.out", "status": status, **fields}]})
        message = owner.get(url).get_json()["messages"][0]
        return message["delivery_status"], message["error_message"]

    malformed: list[Any] = [None, 5, "x", {}, [], [None], ["x"], [{}], [{"error_data": "x"}]]
    malformed += [[{"message": 5, "title": ["x"]}], [{"error_data": {"details": " "}}]]
    for errors in malformed:
        assert report("failed", errors=errors) == ("failed", None)

    error: dict[str, Any] = {"title": "Undeliverable"}
    assert report("failed", errors=[error]) == ("failed", "Undeliverable")
    error["message"] = "Message undeliverable"
    assert report("failed", errors=[error]) == ("failed", "Message undeliverable")
    error["error_data"] = {"details": "Not a WhatsApp number\u0000"}
    assert report("failed", errors=[error]) == ("failed", "Not a WhatsApp number")
    assert report("failed") == ("failed", "Not a WhatsApp number")
    assert report("failed", errors=[{"title": "x" * 900}]) == ("failed", "x" * 400)
    assert report("delivered") == ("delivered", "x" * 400)


def test_malformed_webhook_payloads_do_not_raise(
    app: Flask,
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
) -> None:
    a = fresh_staffed_tenants.a
    _connect(user_client(a.user_id, a.tenant_id), a, phone_number_id="123456789")
    engine = engine_of(app)
    values: list[Any] = [5, "x", True, {"a": 1}, [None, 5, "x", [], {}], [[{}]]]
    for junk in values:
        assert whatsapp.process_webhook_payload(engine, {"entry": junk}) == 0
        assert whatsapp.process_webhook_payload(engine, {"entry": [{"changes": junk}]}) == 0
        assert _webhook(app, {"contacts": junk, "messages": junk, "statuses": junk}) == 0
        contact = {"wa_id": junk, "profile": junk}
        status = {"id": junk, "status": junk, "errors": junk}
        assert _webhook(app, {"contacts": [contact], "statuses": [status]}) == 0
        named = {"wa_id": "96170123456", "profile": {"name": junk}}
        message = {"from": "96170123456", "text": {"body": junk}}
        assert _webhook(app, {"contacts": [named], "messages": [message]}) == 1


# ---- One send, one call to Meta -------------------------------------------------------------


Send = Callable[..., Any]


@pytest.fixture()
def chat(
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
) -> tuple[FlaskClient, str]:
    """A connected store's owner and the URL of an open conversation."""
    a = fresh_staffed_tenants.a
    owner = user_client(a.user_id, a.tenant_id)
    _connect(owner, a, phone_number_id="123456789", access_token="test-token")
    return owner, f"{CONVS}/{_start_chat(owner, a)['id']}"


TEMPLATE = {"message_type": "template", "template_name": "order_ready"}


def _send(owner: FlaskClient, url: str, key: str | None = None) -> Any:
    headers = {**CSRF, "Idempotency-Key": key} if key else CSRF
    return owner.post(f"{url}/messages", headers=headers, json=TEMPLATE)


def _outcome(owner: FlaskClient, url: str) -> tuple[str, str | None, str | None]:
    [message] = owner.get(url).get_json()["messages"]
    return message["delivery_status"], message["external_message_id"], message["error_message"]


def test_meta_is_called_once_the_message_is_committed(
    app: Flask,
    chat: tuple[FlaskClient, str],
    owner_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, url = chat
    seen: list[Any] = []

    def urlopen(req: urllib.request.Request, timeout: int) -> io.BytesIO:
        with owner_engine.connect() as conn:
            row = conn.execute(
                text("SELECT delivery_status, error_message FROM whatsapp_messages")
            ).one()
            keys = conn.execute(
                text("SELECT count(*) FROM idempotency_keys WHERE key = 'one'")
            ).scalar_one()
        # Nothing of the request holds a connection while Meta is slow to answer.
        seen.append((*row, keys, engine_of(app).pool.checkedout()))  # type: ignore[attr-defined]
        return io.BytesIO(b'{"messages": [{"id": "wamid.1"}]}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    first = _send(owner, url, "one")
    assert first.status_code == 201, first.get_json()
    answer = first.get_json()
    assert (answer["delivery_status"], answer["error_message"]) == ("queued", "no_confirmation")
    assert answer["external_message_id"] is None
    assert seen == [("queued", "no_confirmation", 1, 0)]
    assert _outcome(owner, url) == ("sent", "wamid.1", None)

    again = _send(owner, url, "one")
    assert (again.status_code, again.get_json()) == (201, {"id": answer["id"], "replayed": True})
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            urllib.error.URLError(ConnectionRefusedError("refused")),
            ("failed", None, "<urlopen error refused>"),
        ),
        (TimeoutError("timed out"), ("queued", None, "no_confirmation")),
        (RuntimeError("unexpected"), ("queued", None, "no_confirmation")),
    ],
)
def test_the_outcome_is_stored_before_the_answer_and_not_retried(
    chat: tuple[FlaskClient, str],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected: tuple[str, str | None, str | None],
) -> None:
    owner, url = chat
    calls: list[str] = []

    def urlopen(req: urllib.request.Request, timeout: int) -> io.BytesIO:
        calls.append(req.full_url)
        raise error

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    for _ in range(2):
        assert _send(owner, url, "one").status_code == 201
        assert _outcome(owner, url) == expected
    assert len(calls) == 1


def test_a_crash_while_sending_leaves_the_message_unconfirmed(
    chat: tuple[FlaskClient, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    owner, url = chat

    def dispatch(**call: Any) -> tuple[str | None, str, str | None]:
        raise RuntimeError(f"broken with {call['access_token']}")

    monkeypatch.setattr(whatsapp, "_dispatch_to_meta_cloud_api", dispatch)
    assert _send(owner, url).status_code == 201
    assert _outcome(owner, url) == ("queued", None, "no_confirmation")
    assert "RuntimeError" in caplog.text
    assert "test-token" not in caplog.text


def test_an_outcome_that_cannot_be_stored_leaves_the_message_unconfirmed(
    chat: tuple[FlaskClient, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, url = chat
    too_long = "w" * 161  # the column holds 160 characters
    monkeypatch.setattr(
        whatsapp, "_dispatch_to_meta_cloud_api", lambda **_: (too_long, "sent", None)
    )
    assert _send(owner, url).status_code == 201
    assert _outcome(owner, url) == ("queued", None, "no_confirmation")


@pytest.mark.parametrize("broken", ["commit", "view"])
def test_nothing_is_sent_when_the_message_is_not_saved(
    chat: tuple[FlaskClient, str], monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    owner, url = chat
    calls: list[Any] = []

    def dispatch(**call: Any) -> tuple[str, str, None]:
        calls.append(call)
        return "wamid.1", "sent", None

    def fail(*_: Any, **__: Any) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr(whatsapp, "_dispatch_to_meta_cloud_api", dispatch)
    with monkeypatch.context() as patch:
        if broken == "commit":
            patch.setattr(Session, "commit", fail)
        else:
            patch.setattr(whatsapp.audit, "record", fail)
            patch.setitem(owner.application.config, "PROPAGATE_EXCEPTIONS", False)
        assert _send(owner, url, "one").status_code == 500
    assert calls == []
    assert owner.get(url).get_json()["messages"] == []
    # The same key is free again, and this time the message is sent.
    assert _send(owner, url, "one").status_code == 201
    assert len(calls) == 1


def test_simultaneous_duplicates_reach_meta_once(
    chat: tuple[FlaskClient, str],
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, url = chat
    a = fresh_staffed_tenants.a
    clients = [user_client(a.user_id, a.tenant_id) for _ in range(2)]
    both_creating = threading.Barrier(2, timeout=10)
    delivered: list[uuid.UUID] = []
    calls: list[Any] = []
    results: list[Any] = [None, None]
    decrypt, deliver = whatsapp.decrypt_token, whatsapp.deliver_message

    def decrypt_together(sealed: str, secret_key: str) -> str:
        both_creating.wait()  # both are past the key lookup, so one must lose the race
        return decrypt(sealed, secret_key)

    def counting_deliver(engine: Engine, **call: Any) -> None:
        delivered.append(call["message_id"])
        deliver(engine, **call)

    def dispatch(**call: Any) -> tuple[str, str, None]:
        calls.append(call)
        return f"wamid.{len(calls)}", "sent", None

    monkeypatch.setattr(whatsapp, "decrypt_token", decrypt_together)
    monkeypatch.setattr(whatsapp, "deliver_message", counting_deliver)
    monkeypatch.setattr(whatsapp, "_dispatch_to_meta_cloud_api", dispatch)

    def send(index: int) -> None:
        results[index] = _send(clients[index], url, "race")

    threads = [threading.Thread(target=send, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert [r.status_code for r in results] == [201, 201], [r.get_json() for r in results]
    assert len({r.get_json()["id"] for r in results}) == 1
    assert len(set(delivered)) == 2  # the loser's callback ran too, for its rolled-back message
    assert len(calls) == 1
    assert _outcome(owner, url) == ("sent", "wamid.1", None)


def test_the_sandbox_is_sent_at_once_without_a_call(
    app: Flask,
    config: Config,
    chat: tuple[FlaskClient, str],
    fresh_staffed_tenants: TwoTenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, url = chat
    calls: list[Any] = []
    monkeypatch.setattr(whatsapp, "_dispatch_to_meta_cloud_api", lambda **call: calls.append(call))
    monkeypatch.setitem(app.extensions, "bos_config", replace(config, environment="development"))
    _connect(owner, fresh_staffed_tenants.a, phone_number_id="sandbox-1")
    sent = _send(owner, url)
    assert sent.status_code == 201, sent.get_json()
    assert (sent.get_json()["delivery_status"], sent.get_json()["error_message"]) == ("sent", None)
    assert _outcome(owner, url)[0] == "sent"
    assert calls == []


@pytest.mark.parametrize("status", ["sent", "delivered", "read", "failed"])
def test_a_status_webhook_clears_a_leftover_no_confirmation(
    app: Flask,
    chat: tuple[FlaskClient, str],
    owner_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
) -> None:
    owner, url = chat
    monkeypatch.setattr(
        whatsapp, "_dispatch_to_meta_cloud_api", lambda **_: (None, "queued", "no_confirmation")
    )
    assert _send(owner, url).status_code == 201
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE whatsapp_messages SET external_message_id = 'wamid.late'"))
    _webhook(app, {"statuses": [{"id": "wamid.late", "status": status}]})
    assert _outcome(owner, url) == (status, "wamid.late", None)
