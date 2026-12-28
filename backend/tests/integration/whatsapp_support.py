"""A stand-in for Meta's servers below urllib, so its redirect and error handling is real."""

from __future__ import annotations

import io
import json
import urllib.request
import urllib.response
from collections.abc import Callable
from email.message import Message
from typing import Any

import pytest

TOKEN = "test-meta-token"
MEDIA_ID = "1234567890"
FILE_URL = "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=1&hash=a%2Bb"


class FakeMeta:
    """Answers by url; every request that would leave the computer is in ``requests``."""

    def __init__(self) -> None:
        self.answers: dict[str, tuple[int, bytes, dict[str, str]]] = {}
        self.requests: list[tuple[str, str | None]] = []
        self.during: Callable[[], None] = lambda: None
        self.offer(b"file")

    def offer(
        self, data: bytes = b"", *, url: str = FILE_URL, code: int = 200, **headers: str
    ) -> None:
        self.info(url=url, mime_type="application/x-meta")
        named = {name.replace("_", "-"): value for name, value in headers.items()}
        self.answers[url] = (code, data, {"Content-Length": str(len(data)), **named})

    def info(self, code: int = 200, **fields: Any) -> None:
        url = f"https://graph.facebook.com/v21.0/{MEDIA_ID}"
        self.answers[url] = (code, json.dumps(fields).encode(), {})

    def open(self, request: urllib.request.Request) -> Any:
        self.requests.append((request.full_url, request.get_header("Authorization")))
        self.during()
        code, data, fields = self.answers.get(request.full_url, (404, b"{}", {}))
        headers = Message()
        for name, value in fields.items():
            headers[name] = value
        answer: Any = urllib.response.addinfourl(io.BytesIO(data), headers, request.full_url, code)
        answer.msg = "Answer"
        return answer


def fake_meta(monkeypatch: pytest.MonkeyPatch) -> FakeMeta:
    meta = FakeMeta()

    def answer(_: Any, request: urllib.request.Request) -> Any:
        return meta.open(request)

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", answer)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", answer)
    return meta
