"""Check webhook authentication before any database work."""

from __future__ import annotations

import hmac
from dataclasses import replace
from unittest.mock import Mock

import pytest
from flask import Flask
from flask.testing import FlaskClient

from app.config import Config
from app.services import whatsapp


def test_webhook_authenticates_exact_raw_body(
    app: Flask,
    client: FlaskClient,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "test-meta-app-secret"
    payload = b'{ "entry": [] }'
    signature = "sha256=" + hmac.digest(secret.encode(), payload, "sha256").hex()
    headers = {"X-Hub-Signature-256": signature}
    processor = Mock(return_value=0)
    monkeypatch.setattr(whatsapp, "process_webhook_payload", processor)
    url = "/api/v1/webhooks/whatsapp"

    monkeypatch.setitem(app.extensions, "bos_config", replace(config, whatsapp_app_secret=""))
    assert (
        client.post(url, data=payload, content_type="application/json", headers=headers).status_code
        == 403
    )
    monkeypatch.setitem(app.extensions, "bos_config", replace(config, whatsapp_app_secret=secret))
    assert client.post(url, data=payload, content_type="application/json").status_code == 403
    assert (
        client.post(
            url, data=payload + b" ", content_type="application/json", headers=headers
        ).status_code
        == 403
    )
    processor.assert_not_called()

    accepted = client.post(url, data=payload, content_type="application/json", headers=headers)
    assert accepted.status_code == 200
    assert accepted.get_json() == {"processed": 0}
    assert processor.call_args.args[1] == {"entry": []}
    processor.assert_called_once()
