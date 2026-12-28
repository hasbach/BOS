"""Reading a customer's message, and which address may receive the access token."""

from __future__ import annotations

import io
import json
import math
import time
import urllib.error
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from PIL import Image

from app.config import Config
from app.core.storage import LocalDiskStorage, StorageError, UploadRejected, prepare_chat_photo
from app.services import whatsapp_media
from app.services.whatsapp_media import UNSUPPORTED, Inbound, StoredMedia, parse_message
from tests.integration.us3_support import huge_dimension_png, image_bytes
from tests.integration.whatsapp_support import FILE_URL, TOKEN, fake_meta

JUNK: list[Any] = [None, True, 5, 1.5, "x", "\x00", [], ["x"], [[{}]], {}, {"a": {"b": 1}}]


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ({"type": "text", "text": {"body": " Hi\x00 \ud800"}}, Inbound("text", "Hi")),
        ({"text": {"body": "no type"}}, Inbound("text", "no type")),
        ({"type": "text", "text": {"body": "x" * 5000}}, Inbound("text", "x" * 4096)),
        ({"type": "text", "text": {"body": " \x00 "}}, UNSUPPORTED),
        ({"type": "button", "button": {"text": "Yes", "payload": "p"}}, Inbound("text", "Yes")),
        (
            {
                "type": "interactive",
                "interactive": {"type": "button_reply", "button_reply": {"id": "1", "title": "A"}},
            },
            Inbound("text", "A"),
        ),
        (
            {
                "type": "interactive",
                "interactive": {"type": "list_reply", "list_reply": {"id": "1", "title": "B"}},
            },
            Inbound("text", "B"),
        ),
        ({"type": "interactive", "interactive": {"nfm_reply": {"body": "Sent"}}}, UNSUPPORTED),
        (
            {"type": "reaction", "reaction": {"message_id": "m", "emoji": "👍"}},
            Inbound("text", "👍"),
        ),
        ({"type": "reaction", "reaction": {"message_id": "m"}}, None),
        ({"type": "reaction", "reaction": {"message_id": "m", "emoji": ""}}, None),
        ({"type": "order", "order": {}}, UNSUPPORTED),
        ({"type": "unsupported", "errors": [{"code": 131051}]}, UNSUPPORTED),
    ],
)
def test_text_like_messages(message: dict[str, Any], expected: Inbound | None) -> None:
    assert parse_message(message) == expected


@pytest.mark.parametrize("kind", ["image", "sticker", "audio", "video", "document"])
def test_media_messages(kind: str) -> None:
    value = {
        "id": "123_a-B",
        "caption": " blue one?\x00 ",
        "mime_type": "audio/ogg; codecs=opus",
        "filename": "bill\r\n\u202e.pdf\x00",
        "url": "https://evil.example/file",
    }
    assert parse_message({"type": kind, kind: value}) == Inbound(
        kind,
        "blue one?",
        media_id="123_a-B",
        media_status="pending",
        media_mime="audio/ogg; codecs=opus",
        media_filename="bill.pdf",
    )
    long = {"id": "1", "caption": "c" * 5000, "mime_type": "m" * 200, "filename": "f" * 300}
    parsed = parse_message({"type": kind, kind: long})
    assert parsed is not None and parsed.media_mime is not None
    assert (len(parsed.body), len(parsed.media_mime), parsed.media_filename) == (
        4096,
        120,
        "f" * 255,
    )
    for bad in (None, 5, "", "a/b", "../me", "1?x=1", "1\n", "x" * 161, "é", ["1"]):
        failed = parse_message({"type": kind, kind: {"id": bad, "caption": "Hi"}})
        assert failed == Inbound(kind, "Hi", media_status="failed"), bad


def test_locations() -> None:
    def parse(latitude: Any, longitude: Any = 35.5, **more: Any) -> Inbound | None:
        value = {"latitude": latitude, "longitude": longitude, **more}
        return parse_message({"type": "location", "location": value})

    assert parse(33.9, name=" Shop\x00", address=5) == Inbound(
        "location",
        details={"latitude": 33.9, "longitude": 35.5, "name": "Shop", "address": None},
    )
    assert parse(-90, 180) != UNSUPPORTED
    for bad in (None, True, "33.9", 90.1, -91, math.nan, math.inf, -math.inf, 10**400, [], {}):
        assert parse(bad) == UNSUPPORTED, bad
    assert parse(0, 180.1) == UNSUPPORTED


def test_contacts() -> None:
    def contact(name: Any, *phones: Any) -> dict[str, Any]:
        return {"name": {"formatted_name": name}, "phones": [{"phone": p} for p in phones]}

    def parse(contacts: Any) -> Any:
        parsed = parse_message({"type": "contacts", "contacts": contacts})
        return parsed and parsed.details

    many = [contact(f"C{n}", *(f"+{p}" for p in range(8))) for n in range(12)]
    details = parse(many)
    assert [c["name"] for c in details["contacts"]] == [f"C{n}" for n in range(10)]
    assert all(c["phones"] == ["+0", "+1", "+2", "+3", "+4"] for c in details["contacts"])
    mixed = [None, contact("Rana\x00", 5, " +961 70 "), contact(None, "+1"), contact(None), {}]
    assert parse(mixed) == {
        "contacts": [{"name": "Rana", "phones": ["+961 70"]}, {"name": "+1", "phones": ["+1"]}]
    }
    assert parse_message({"type": "contacts", "contacts": [{}]}) == UNSUPPORTED


def test_malformed_messages_never_raise_and_can_be_stored() -> None:
    kinds = ["text", "button", "interactive", "reaction", "image", "document", "location"]
    fields = [
        "body",
        "text",
        "button_reply",
        "list_reply",
        "emoji",
        "id",
        "caption",
        "mime_type",
        "filename",
    ]
    fields += ["latitude", "longitude", "name", "address", "phones"]
    for junk in JUNK:
        assert parse_message({"type": junk}) == UNSUPPORTED or junk == "text"
        for kind in [*kinds, "contacts"]:
            for value in (junk, dict.fromkeys(fields, junk), [dict.fromkeys(fields, junk)]):
                parsed = parse_message({"type": kind, kind: value})
                assert parsed is None or "\\u0000" not in json.dumps(parsed.__dict__)


# ---- The access token only goes to Meta ---------------------------------------------------------


def _get(url: object, limit: int = 100) -> bytes:
    return whatsapp_media._get(url, TOKEN, limit, time.monotonic() + 5)


@pytest.mark.parametrize(
    "url",
    [
        FILE_URL,
        "https://facebook.com/x",
        "https://a.b.fbcdn.net:443/x",
        "https://mmg.whatsapp.net?x=1",
        "https://LOOKASIDE.FBSBX.COM/x",
    ],
)
def test_metas_own_addresses_are_called(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    meta = fake_meta(monkeypatch)
    meta.offer(b"data", url=url)
    assert _get(url) == b"data"
    assert meta.requests == [(url, f"Bearer {TOKEN}")]


@pytest.mark.parametrize(
    "url",
    [
        None,
        5,
        ["https://facebook.com/"],
        "",
        "http://lookaside.fbsbx.com/x",
        "file:///etc/passwd",
        "https://evil.example/x",
        "https://evilfacebook.com/x",
        "https://facebook.com.evil.example/x",
        "https://facebook.com./x",
        "https://facebook.com:8443/x",
        "https://facebook.com:/x",
        "https://user@facebook.com/x",
        "https://facebook.com@evil.example/x",
        "https://facebook.com:443@evil.example/x",
        "https://evil.example\\.facebook.com/x",
        "https://evil.example%2F.facebook.com/x",
        "https://evil.example%3A443%2F.facebook.com/x",
        "https://evil.example#.facebook.com/x",
        "https://evil.example/.facebook.com",
        "https://faceboo\u212a.com/x",
        " https://facebook.com/x",
        "https://facebook.com/x\n",
        "https://facebook.com/x\r\nHost: evil.example",
        "https://[::1]/x",
        "https:facebook.com/x",
    ],
)
def test_other_addresses_are_never_called(monkeypatch: pytest.MonkeyPatch, url: object) -> None:
    meta = fake_meta(monkeypatch)
    with pytest.raises(ValueError, match="not a Meta url"):
        _get(url)
    assert meta.requests == []


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("target", ["https://evil.example/x", "https://facebook.com/y"])
def test_a_redirect_is_refused(monkeypatch: pytest.MonkeyPatch, code: int, target: str) -> None:
    meta = fake_meta(monkeypatch)
    meta.offer(b"stolen", url=target)
    meta.offer(url=FILE_URL, code=code, Location=target)
    with pytest.raises(urllib.error.HTTPError):
        _get(FILE_URL)
    assert [url for url, _ in meta.requests] == [FILE_URL]


def test_an_answer_is_read_to_the_limit_and_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    meta = fake_meta(monkeypatch)
    meta.offer(b"x" * 100)
    assert _get(FILE_URL) == b"x" * 100
    # Refused from the announced size alone, and also when the size is not announced.
    for size, data in (("101", b""), ("junk", b"x" * 101)):
        meta.offer(data, Content_Length=size)
        with pytest.raises(whatsapp_media._TooLarge):
            _get(FILE_URL)
    for size, data in (("99", b"x" * 50), ("0", b"")):
        meta.offer(data, Content_Length=size)
        with pytest.raises(EOFError):
            _get(FILE_URL)
    meta.offer(b"x")
    with pytest.raises(TimeoutError):
        whatsapp_media._get(FILE_URL, TOKEN, 100, time.monotonic() - 1)


def test_tests_cannot_reach_the_network() -> None:
    with pytest.raises(urllib.error.URLError, match="tests may not use the network"):
        _get(FILE_URL)


# ---- Files --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "mime", "served", "attachment"),
    [
        ("image", "image/webp", "image/webp", False),
        ("audio", "audio/ogg; codecs=opus", "audio/ogg", False),
        ("audio", "AUDIO/AMR", "audio/amr", False),
        ("video", "video/mp4", "video/mp4", False),
        ("video", "text/html", "application/octet-stream", True),
        ("audio", "image/svg+xml", "application/octet-stream", True),
        ("audio", None, "application/octet-stream", True),
        ("document", "text/html", "application/octet-stream", True),
        ("document", "image/webp", "application/octet-stream", True),
        ("document", "video/mp4", "application/octet-stream", True),
    ],
)
def test_only_safe_types_are_served_as_themselves(
    kind: str, mime: str | None, served: str, attachment: bool
) -> None:
    media = StoredMedia(uuid.uuid4(), kind, "path", mime, None)
    assert (media.served_mime, media.attachment) == (served, attachment)


def test_storage_keeps_two_kinds_of_files(tmp_path: Path) -> None:
    storage = LocalDiskStorage(tmp_path)
    for suffix in (".webp", ".bin"):
        path = storage.save(uuid.uuid4(), b"data", suffix=suffix)  # type: ignore[arg-type]
        assert path.endswith(suffix)
        with storage.open(path) as stored:
            assert stored.read() == b"data"
        for other in (".html", ".bin.html", ".binx", "xbin", ""):
            with pytest.raises(StorageError):
                storage.open(path.removesuffix(suffix) + other)
    with pytest.raises(StorageError):
        storage.save(uuid.uuid4(), b"data", suffix=".html")  # type: ignore[arg-type]


def test_chat_photos_are_made_again_as_webp() -> None:
    photo = prepare_chat_photo(image_bytes("JPEG", (3200, 800)))
    assert (photo.width, photo.height) == (1600, 400)
    small = prepare_chat_photo(image_bytes("PNG", (64, 48)))
    assert (small.width, small.height) == (64, 48)
    frames = [Image.new("RGBA", (20, 10), color) for color in ("red", "blue")]
    animated = io.BytesIO()
    frames[0].save(animated, "WEBP", save_all=True, append_images=frames[1:], lossless=True)
    with Image.open(io.BytesIO(prepare_chat_photo(animated.getvalue()).data)) as sticker:
        assert (sticker.format, sticker.size, getattr(sticker, "n_frames", 1)) == (
            "WEBP",
            (20, 10),
            1,
        )
        red, _, blue, _ = sticker.convert("RGBA").getpixel((5, 5))  # type: ignore[misc]
        assert red > 200 > 50 > blue
    for bad in (b"<svg/>", b"", huge_dimension_png(8000, 8000)):
        with pytest.raises(UploadRejected):
            prepare_chat_photo(bad)


def test_downloads_run_in_the_pool_outside_tests(
    app: Flask, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs: list[Any] = []
    ran: list[uuid.UUID] = []

    class Pool:
        def submit(self, job: Any) -> None:
            jobs.append(job)

    class Stopped:
        def submit(self, job: Any) -> None:
            raise RuntimeError("cannot schedule new futures after shutdown")

    monkeypatch.setattr(
        whatsapp_media, "download", lambda *_, **call: ran.append(call["message_id"])
    )
    monkeypatch.setitem(app.extensions, "bos_config", replace(config, testing=False))
    message_id = uuid.uuid4()
    monkeypatch.setattr(whatsapp_media, "_POOL", Pool())
    whatsapp_media.queue(app, uuid.uuid4(), message_id)
    assert (len(jobs), ran) == (1, [])
    jobs[0]()
    assert ran == [message_id]
    monkeypatch.setattr(whatsapp_media, "_POOL", Stopped())
    whatsapp_media.queue(app, uuid.uuid4(), message_id)
    assert ran == [message_id]
