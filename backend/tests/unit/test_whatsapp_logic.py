"""Unit tests for M3.5 WhatsApp Cloud API inbox encryption, 24h window, and routes."""

from __future__ import annotations

import http.client
import io
import json
import socket
import ssl
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from email.message import Message
from typing import Any

import pytest

from app import create_app
from app.core.permissions import STORE_SCOPED, Access, Decision, Role
from app.services.whatsapp import (
    NO_CONFIRMATION,
    _dispatch_to_meta_cloud_api,
    decrypt_token,
    encrypt_token,
    is_window_open,
)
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


TOKEN = "EAAG-test-only-token"


def _dispatch(**changes: Any) -> tuple[str | None, str, str | None]:
    call: dict[str, Any] = {
        "phone_number_id": "123456789",
        "access_token": TOKEN,
        "to_phone": "+96170123456",
        "message_type": "text",
        "body": "Hello",
        "template_name": None,
    }
    return _dispatch_to_meta_cloud_api(**{**call, **changes})


def _refuse(
    monkeypatch: pytest.MonkeyPatch, answer: bytes, code: int = 400, reason: str = "Bad Request"
) -> None:
    def urlopen(req: urllib.request.Request, timeout: int) -> io.BytesIO:
        raise urllib.error.HTTPError(req.full_url, code, reason, Message(), io.BytesIO(answer))

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


def test_meta_payload_for_templates_and_text(monkeypatch: pytest.MonkeyPatch) -> None:
    payloads: list[dict[str, Any]] = []

    def urlopen(req: urllib.request.Request, timeout: int) -> io.BytesIO:
        assert isinstance(req.data, bytes)
        payloads.append(json.loads(req.data))
        return io.BytesIO(b'{"messages": [{"id": "wamid.sent"}]}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    sent = ("wamid.sent", "sent", None)
    template = {"message_type": "template", "template_name": "order_ready"}
    assert _dispatch(**template, template_language="ar", template_params=["Rana", "42"]) == sent
    assert _dispatch(**template) == sent
    assert _dispatch() == sent
    assert payloads[0]["template"] == {
        "name": "order_ready",
        "language": {"code": "ar"},
        "components": [
            {
                "type": "body",
                "parameters": [{"type": "text", "text": "Rana"}, {"type": "text", "text": "42"}],
            }
        ],
    }
    assert payloads[1]["template"] == {"name": "order_ready", "language": {"code": "en_US"}}
    assert payloads[2] == {
        "messaging_product": "whatsapp",
        "to": "96170123456",
        "type": "text",
        "text": {"body": "Hello"},
    }


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        ({"message": "(#131030) Not allowed"}, "(#131030) Not allowed"),
        (
            {"message": "Bad parameter", "error_data": {"details": "Wrong count"}},
            "Bad parameter: Wrong count",
        ),
        ({"error_data": {"details": "Wrong count"}}, "Wrong count"),
        ({"message": "Bad parameter", "error_data": "text"}, "Bad parameter"),
        ({"message": "No\u0000 \ud800entry"}, "No entry"),
        ({"message": f"Token {TOKEN} expired"}, "Token [redacted] expired"),
    ],
)
def test_refused_send_keeps_metas_reason(
    monkeypatch: pytest.MonkeyPatch, error: dict[str, Any], reason: str
) -> None:
    _refuse(monkeypatch, json.dumps({"error": error}).encode())
    assert _dispatch() == (None, "failed", reason)


def test_refusal_reason_is_bounded_after_the_token_is_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = "x" * 390 + TOKEN + "y" * 400
    _refuse(monkeypatch, json.dumps({"error": {"message": message}}).encode())
    assert _dispatch() == (None, "failed", "x" * 390 + "[redacted]")


@pytest.mark.parametrize(
    "answer",
    [b"", b"<html>", b"\xff", b"[]", b"1", b'{"error": "x"}', b'{"error": {"message": 5}}'],
)
def test_unreadable_refusal_falls_back_to_the_http_status(
    monkeypatch: pytest.MonkeyPatch, answer: bytes
) -> None:
    _refuse(monkeypatch, answer)
    assert _dispatch() == (None, "failed", "HTTP Error 400: Bad Request")


def test_token_with_a_line_break_is_not_repeated_in_the_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """http.client quotes the whole header, escaped, when it refuses the value."""

    def urlopen(req: urllib.request.Request, timeout: int) -> io.BytesIO:
        value = str(req.get_header("Authorization")).encode()
        raise ValueError(f"Invalid header value {value!r}")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    _, status, reason = _dispatch(access_token="EAAGfirst\nsecondhalf")
    assert status == "failed"
    assert reason is not None
    assert "EAAGfirst" not in reason
    assert "secondhalf" not in reason


UNKNOWN = (None, "queued", NO_CONFIRMATION)


def _raise(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def urlopen(req: urllib.request.Request, timeout: int) -> io.BytesIO:
        raise error

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")),
        urllib.error.URLError(ConnectionRefusedError(10061, "refused")),
        urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed")),
        ValueError("Invalid header value"),
        http.client.InvalidURL("URL can't contain control characters"),
    ],
)
def test_a_message_that_never_left_is_failed(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    _raise(monkeypatch, error)
    assert _dispatch() == (None, "failed", str(error))


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("timed out"),
        urllib.error.URLError(TimeoutError("timed out")),
        http.client.RemoteDisconnected("closed without response"),
        ConnectionResetError(10054, "reset"),
        urllib.error.URLError(ConnectionResetError(10054, "reset")),
        urllib.error.URLError(ssl.SSLEOFError(8, "EOF")),
        http.client.BadStatusLine("junk"),
        RuntimeError("unexpected"),
    ],
)
def test_a_message_that_may_have_left_stays_unconfirmed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    _raise(monkeypatch, error)
    assert _dispatch(body="Private words") == UNKNOWN
    assert TOKEN not in caplog.text
    assert "Private words" not in caplog.text


@pytest.mark.parametrize("code", [500, 502, 503, 504])
def test_a_server_error_of_meta_stays_unconfirmed(
    monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    _refuse(monkeypatch, b'{"error": {"message": "Try later"}}', code, "Server error")
    assert _dispatch() == UNKNOWN


@pytest.mark.parametrize(
    "answer",
    [
        b"",
        b"<html>",
        b"\xff",
        b"[]",
        b"1",
        b"{}",
        b'{"messages": []}',
        b'{"messages": {"id": "x"}}',
        b'{"messages": ["x"]}',
        b'{"messages": [{}]}',
        b'{"messages": [{"id": null}]}',
        b'{"messages": [{"id": 5}]}',
        b'{"messages": [{"id": " "}]}',
    ],
)
def test_an_acceptance_without_a_message_id_stays_unconfirmed(
    monkeypatch: pytest.MonkeyPatch, answer: bytes
) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: io.BytesIO(answer))
    assert _dispatch() == UNKNOWN


@pytest.mark.parametrize(
    "error",
    [http.client.IncompleteRead(b"{"), TimeoutError("timed out"), ConnectionResetError("reset")],
)
def test_an_answer_cut_short_stays_unconfirmed(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    class CutShort(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            raise error

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: CutShort())
    assert _dispatch() == UNKNOWN
