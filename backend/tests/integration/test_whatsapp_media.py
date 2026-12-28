"""Customer files in the WhatsApp inbox, from the webhook to the browser (005, media.md)."""

from __future__ import annotations

import hmac
import json
import threading
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from app.cli import alembic_config
from app.config import Config
from app.core import storage as storage_module
from app.core.db import engine_of
from app.core.storage import LocalDiskStorage
from app.services import whatsapp, whatsapp_media
from tests.contract.support import assert_matches_contract
from tests.dbsupport import TwoTenants, World, insert, make_two_tenants, truncate_all
from tests.integration.us3_support import huge_dimension_png, image_bytes
from tests.integration.whatsapp_support import FILE_URL, MEDIA_ID, TOKEN, FakeMeta, fake_meta

CSRF = {"X-BOS-CSRF": "1"}
CONVS = "/api/v1/chat/conversations"
SENDER = "96170123456"
GRAPH_URL = f"https://graph.facebook.com/v21.0/{MEDIA_ID}"


@dataclass
class Inbox:
    app: Flask
    owner: FlaskClient
    world: World
    db: Engine
    meta: FakeMeta
    folder: Path

    def receive(self, *messages: dict[str, Any], **value: Any) -> int:
        """One webhook, with its downloads run at once."""
        return whatsapp.process_webhook_payload(
            engine_of(self.app),
            payload(*messages, **value),
            queue=lambda tenant, message: whatsapp_media.queue(self.app, tenant, message),
        )

    def store(self, **fields: Any) -> None:
        """A stored message whose download never started."""
        whatsapp.process_webhook_payload(engine_of(self.app), payload(media(**fields)))

    def chat(self) -> dict[str, Any]:
        listing = self.owner.get(CONVS)
        assert_matches_contract(listing)
        found = listing.get_json()["conversations"]
        [summary] = [c for c in found if c["customer_phone"] == f"+{SENDER}"]
        answer = self.owner.get(f"{CONVS}/{summary['id']}")
        assert_matches_contract(answer)
        chat: dict[str, Any] = answer.get_json()
        assert chat["last_message_type"] == summary["last_message_type"]
        return chat

    def message(self) -> dict[str, Any]:
        [message] = self.chat()["messages"]
        return dict(message)

    def url(self) -> str:
        with self.db.connect() as conn:
            row = conn.execute(text("SELECT id, conversation_id FROM whatsapp_messages")).one()
        return f"{CONVS}/{row.conversation_id}/messages/{row.id}/media"

    def row(self) -> Any:
        with self.db.connect() as conn:
            return conn.execute(text("SELECT * FROM whatsapp_messages")).one()

    def change(self, assignments: str) -> None:
        with self.db.begin() as conn:
            conn.execute(text(f"UPDATE whatsapp_messages SET {assignments}"))  # noqa: S608

    def files(self) -> list[Path]:
        return [path for path in self.folder.rglob("*") if path.is_file()]


def media(kind: str = "document", wamid: str = "wamid.1", **fields: Any) -> dict[str, Any]:
    return {"from": SENDER, "id": wamid, "type": kind, kind: {"id": MEDIA_ID, **fields}}


def payload(*messages: dict[str, Any], **value: Any) -> dict[str, Any]:
    value = {"metadata": {"phone_number_id": "123456789"}, "messages": list(messages), **value}
    return {"entry": [{"changes": [{"value": value}]}]}


@pytest.fixture()
def inbox(
    app: Flask,
    user_client: Callable[[uuid.UUID, uuid.UUID], FlaskClient],
    fresh_staffed_tenants: TwoTenants,
    owner_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Inbox:
    a = fresh_staffed_tenants.a
    owner = user_client(a.user_id, a.tenant_id)
    saved = owner.put(
        "/api/v1/chat/connections",
        headers=CSRF,
        json={
            "store_id": str(a.store_id),
            "phone_number_id": "123456789",
            "coexistence_status": "connected",
            "access_token": TOKEN,
        },
    )
    assert saved.status_code == 200, saved.get_json()
    app.extensions["bos_storage"] = LocalDiskStorage(tmp_path)
    return Inbox(app, owner, a, owner_engine, fake_meta(monkeypatch), tmp_path)


# ---- What is stored -----------------------------------------------------------------------------


def test_every_kind_of_message_is_stored_and_named_in_the_list(inbox: Inbox) -> None:
    inbox.meta.offer(image_bytes("PNG", (64, 48)))
    location = {"latitude": 33.9, "longitude": 35.5, "name": "Shop", "address": "Hamra"}
    contacts = [{"name": {"formatted_name": "Rana"}, "phones": [{"phone": "+961 70"}]}]
    cases: list[tuple[dict[str, Any], str, str, str | None, Any]] = [
        ({"type": "text", "text": {"body": "Hi"}}, "text", "Hi", None, None),
        ({"type": "button", "button": {"text": "Yes"}}, "text", "Yes", None, None),
        (
            {"type": "interactive", "interactive": {"list_reply": {"title": "Blue"}}},
            "text",
            "Blue",
            None,
            None,
        ),
        ({"type": "reaction", "reaction": {"emoji": "👍"}}, "text", "👍", None, None),
        (
            {"type": "image", "image": {"id": MEDIA_ID, "caption": "blue one?"}},
            "image",
            "blue one?",
            "ready",
            None,
        ),
        ({"type": "sticker", "sticker": {"id": MEDIA_ID}}, "sticker", "", "ready", None),
        ({"type": "audio", "audio": {"id": MEDIA_ID}}, "audio", "", "ready", None),
        ({"type": "video", "video": {"id": MEDIA_ID}}, "video", "", "ready", None),
        ({"type": "document", "document": {"id": MEDIA_ID}}, "document", "", "ready", None),
        ({"type": "document", "document": {"id": "a/b"}}, "document", "", "failed", None),
        ({"type": "document"}, "document", "", "failed", None),
        ({"type": "location", "location": location}, "location", "", None, location),
        (
            {"type": "contacts", "contacts": contacts},
            "contacts",
            "",
            None,
            {"contacts": [{"name": "Rana", "phones": ["+961 70"]}]},
        ),
        ({"type": "location", "location": {"latitude": 91}}, "unsupported", "", None, None),
        ({"type": "order"}, "unsupported", "", None, None),
        ({"type": "text", "text": {"body": " "}}, "unsupported", "", None, None),
    ]
    for number, (message, kind, body, status, details) in enumerate(cases):
        assert inbox.receive({"from": SENDER, "id": f"wamid.{number}", **message}) == 1
        chat = inbox.chat()
        last = chat["messages"][-1]
        assert (last["message_type"], last["body"], last["details"]) == (kind, body, details)
        assert (last["media"] and last["media"]["status"]) == status
        assert (chat["last_message_type"], chat["last_message_preview"]) == (kind, body or None)
    removed = {"from": SENDER, "id": "wamid.r", "type": "reaction", "reaction": {"message_id": "x"}}
    assert inbox.receive(removed) == 0
    assert len(inbox.chat()["messages"]) == len(cases)


def test_media_answer_holds_neither_the_reference_nor_the_path(inbox: Inbox) -> None:
    inbox.meta.offer(image_bytes("JPEG", (3200, 1600)))
    inbox.receive(media("image", mime_type="image/jpeg", url="https://evil.example/x"))
    message = inbox.message()
    [file] = inbox.files()
    assert message["media"] == {
        "status": "ready",
        "mime": "image/webp",
        "filename": None,
        "size": file.stat().st_size,
        "width": 1600,
        "height": 800,
    }
    assert not {"media_id", "media_path"} & set(message)
    assert MEDIA_ID not in json.dumps(message)
    # The url in the webhook is ignored; both calls carry the token.
    assert inbox.meta.requests == [(GRAPH_URL, f"Bearer {TOKEN}"), (FILE_URL, f"Bearer {TOKEN}")]


def test_malformed_parts_do_not_lose_the_other_messages(inbox: Inbox) -> None:
    junk: list[Any] = [None, True, 5, "x", "\x00\ud800", ["x"], {"a": 1}, "y" * 9000]
    for number, bad in enumerate(junk):
        kinds = ["text", "image", "document", "location", "contacts", "reaction", "interactive"]
        messages: list[Any] = [
            {"from": SENDER, "id": f"wamid.{number}.{kind}", "type": kind, kind: value}
            for kind in kinds
            for value in (bad, {"id": bad, "caption": bad, "filename": bad, "mime_type": bad})
        ]
        messages += [
            bad,
            {"from": bad, "id": bad, "type": bad},
            {"from": SENDER, "id": bad, "type": bad},
        ]
        good = {"from": SENDER, "id": f"wamid.good{number}", "text": {"body": f"good {number}"}}
        names = [{"wa_id": SENDER, "profile": {"name": bad}}]
        assert inbox.receive(*messages, good, contacts=names) >= 1
        assert inbox.chat()["messages"][-1]["body"] == f"good {number}"
    body = payload()
    body["entry"][0]["changes"][0]["value"]["metadata"] = {"phone_number_id": "1\x00"}
    assert whatsapp.process_webhook_payload(engine_of(inbox.app), body) == 0


def test_sends_and_simulated_messages_set_the_last_type(
    inbox: Inbox, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        whatsapp, "_dispatch_to_meta_cloud_api", lambda **_: ("wamid.out", "sent", None)
    )
    monkeypatch.setitem(
        inbox.app.extensions, "bos_config", replace(config, environment="development")
    )
    inbox.receive(media("sticker"))
    url = f"{CONVS}/{inbox.chat()['id']}"
    template = {"message_type": "template", "template_name": "order_ready"}
    sent = inbox.owner.post(f"{url}/messages", headers=CSRF, json=template)
    assert sent.status_code == 201
    assert (sent.get_json()["media"], sent.get_json()["details"]) == (None, None)
    assert_matches_contract(sent)
    assert inbox.chat()["last_message_type"] == "template"
    simulated = inbox.owner.post(f"{url}/simulate-inbound", headers=CSRF, json={"body": "Hi"})
    assert simulated.status_code == 201
    chat = inbox.chat()
    assert (chat["last_message_type"], chat["last_message_preview"]) == ("text", "Hi")


# ---- Downloads ----------------------------------------------------------------------------------


def test_the_file_is_downloaded_after_the_commit_with_no_transaction_open(inbox: Inbox) -> None:
    seen: list[Any] = []

    def look() -> None:
        row = inbox.row()
        pool: Any = engine_of(inbox.app).pool
        seen.append((row.media_status, row.media_attempts, pool.checkedout()))

    inbox.meta.during = look
    secret = "test-only-meta-app-secret"
    inbox.app.extensions["bos_config"] = replace(
        inbox.app.extensions["bos_config"], whatsapp_app_secret=secret
    )
    body = json.dumps(payload(media(filename="a.pdf"))).encode()
    signature = "sha256=" + hmac.digest(secret.encode(), body, "sha256").hex()
    answer = inbox.app.test_client().post(
        "/api/v1/webhooks/whatsapp",
        data=body,
        content_type="application/json",
        headers={"X-Hub-Signature-256": signature},
    )
    assert (answer.status_code, answer.get_json()) == (200, {"processed": 1})
    assert seen == [("pending", 1, 0)] * 2
    assert inbox.message()["media"]["status"] == "ready"


def test_nothing_is_downloaded_when_the_webhook_is_not_saved(
    inbox: Inbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_: Any) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr(whatsapp, "_status_reason", broken)
    with pytest.raises(RuntimeError):
        inbox.receive(media(), statuses=[{"id": "x", "status": "failed"}])
    assert inbox.meta.requests == []


@pytest.mark.parametrize(
    ("kind", "answer", "age", "expected"),
    [
        ("document", {"data": b"x", "Content_Length": str(25 * 1024 * 1024 + 1)}, 0, "too_large"),
        ("document", {"code": 404}, 6, "failed"),
        ("document", {"code": 404}, 7, "expired"),
        ("document", {"code": 400}, 7, "expired"),
        ("document", {"code": 401}, 7, "failed"),
        ("document", {"code": 403}, 7, "failed"),
        ("document", {"code": 429}, 7, "failed"),
        ("document", {"code": 500}, 7, "failed"),
        ("document", {"code": 302, "Location": "https://evil.example/x"}, 7, "failed"),
        ("document", {"data": b"half", "Content_Length": "8"}, 0, "failed"),
        ("image", {"data": b"<svg onload='alert(1)'/>"}, 0, "failed"),
        ("image", {"data": huge_dimension_png(8000, 8000)}, 0, "failed"),
    ],
)
def test_download_outcomes(
    inbox: Inbox,
    caplog: pytest.LogCaptureFixture,
    kind: str,
    answer: dict[str, Any],
    age: int,
    expected: str,
) -> None:
    inbox.store(kind=kind)
    inbox.change(f"created_at = now() - interval '{age} days 1 minute'")
    inbox.meta.offer(**answer)
    assert inbox.message()["media"]["status"] == "pending"
    media_now = inbox.message()["media"]
    assert (media_now["status"], media_now["size"]) == (expected, None)
    assert all(url in (GRAPH_URL, FILE_URL) for url, _ in inbox.meta.requests)
    assert inbox.files() == []
    for secret in (TOKEN, "evil.example", "lookaside", MEDIA_ID):
        assert secret not in caplog.text


def test_a_file_over_the_limit_without_a_declared_size(
    inbox: Inbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(whatsapp_media, "CHAT_MEDIA_MAX_BYTES", 10)
    inbox.meta.offer(b"x" * 11, Content_Length="unknown")
    inbox.receive(media())
    assert inbox.message()["media"]["status"] == "too_large"


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"url": None},
        {"url": "https://evil.example/x"},
        {"url": "http://facebook.com/x"},
        {"code": 404},
    ],
)
def test_the_token_never_leaves_metas_hosts(inbox: Inbox, answer: dict[str, Any]) -> None:
    inbox.meta.info(**answer)
    inbox.receive(media())
    assert inbox.message()["media"]["status"] == "failed"
    assert [url for url, _ in inbox.meta.requests] == [GRAPH_URL]


def test_without_a_token_nothing_is_called(inbox: Inbox) -> None:
    with inbox.db.begin() as conn:
        conn.execute(text("DELETE FROM whatsapp_connections"))
        insert(
            conn,
            "whatsapp_connections",
            id=uuid.uuid4(),
            tenant_id=inbox.world.tenant_id,
            store_id=inbox.world.store_id,
            phone_number_id="123456789",
        )
    inbox.receive(media())
    assert (inbox.message()["media"]["status"], inbox.meta.requests) == ("failed", [])


def test_the_same_webhook_twice_is_one_message_and_one_file(inbox: Inbox) -> None:
    for _ in range(2):
        inbox.receive(media())
    assert inbox.message()["media"]["status"] == "ready"
    assert (len(inbox.files()), len(inbox.meta.requests)) == (1, 2)
    queued: list[uuid.UUID] = []
    whatsapp.process_webhook_payload(
        engine_of(inbox.app),
        payload(media(), media(wamid="wamid.2")),
        queue=lambda _, message: queued.append(message),
    )
    assert [str(message) for message in queued] == [inbox.chat()["messages"][-1]["id"]]


def _together(count: int, work: Callable[[], object]) -> list[BaseException]:
    errors: list[BaseException] = []
    start = threading.Barrier(count, timeout=10)

    def run() -> None:
        try:
            start.wait()
            work()
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return errors


def test_the_same_webhook_twice_at_once(inbox: Inbox, monkeypatch: pytest.MonkeyPatch) -> None:
    both_stored = threading.Event()
    parse = whatsapp_media.parse_message
    entered: list[int] = []

    def slow_parse(message: dict[str, Any]) -> Any:
        entered.append(1)
        if len(entered) == 2:
            both_stored.set()
        both_stored.wait(10)  # both transactions are open before either stores anything
        return parse(message)

    monkeypatch.setattr(whatsapp_media, "parse_message", slow_parse)
    assert _together(2, lambda: inbox.receive(media())) == []
    chat = inbox.chat()
    assert len(chat["messages"]) == 1
    assert (len(inbox.files()), len(inbox.meta.requests)) == (1, 2)


def test_two_downloads_at_once_make_one_file(inbox: Inbox) -> None:
    inbox.store()
    row = inbox.row()
    again: list[int] = []

    def second() -> None:
        # While the first download is waiting for Meta.
        if not again:
            again.append(1)
            whatsapp_media.queue(inbox.app, row.tenant_id, row.id)

    inbox.meta.during = second
    whatsapp_media.queue(inbox.app, row.tenant_id, row.id)
    whatsapp_media.queue(inbox.app, row.tenant_id, row.id)
    assert (len(inbox.files()), len(inbox.meta.requests), inbox.row().media_attempts) == (1, 2, 1)


@pytest.mark.parametrize("lost", ["claim", "row", "database"])
def test_a_file_whose_outcome_is_not_stored_is_deleted(
    inbox: Inbox, monkeypatch: pytest.MonkeyPatch, lost: str
) -> None:
    saved: list[Path] = []
    save = LocalDiskStorage.save

    def save_then_lose(self: LocalDiskStorage, *args: Any, **kwargs: Any) -> str:
        path = save(self, *args, **kwargs)
        saved.extend(inbox.files())
        if lost == "claim":
            inbox.change("media_claimed_at = now() + interval '1 second'")
        elif lost == "row":
            with inbox.db.begin() as conn:
                conn.execute(text("DELETE FROM whatsapp_messages"))
        else:
            monkeypatch.setattr(whatsapp_media, "_record", _broken)
        return path

    def _broken(*_: Any) -> bool:
        raise RuntimeError(f"broken with {TOKEN}")

    monkeypatch.setattr(LocalDiskStorage, "save", save_then_lose)
    inbox.receive(media())
    assert len(saved) == 1
    assert inbox.files() == []
    if lost != "row":
        assert inbox.row().media_status == "pending"


def test_a_file_that_cannot_be_saved_is_failed(
    inbox: Inbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: Any, **__: Any) -> str:
        raise OSError("disk full")

    monkeypatch.setattr(LocalDiskStorage, "save", full)
    inbox.receive(media())
    assert inbox.message()["media"]["status"] == "failed"


# ---- Taking up a stopped download ---------------------------------------------------------------


def test_opening_the_chat_takes_up_a_stopped_download(inbox: Inbox) -> None:
    inbox.store()
    inbox.change("media_attempts = 2, media_claimed_at = now() - interval '119 seconds'")
    assert inbox.message()["media"]["status"] == "pending"
    assert (inbox.meta.requests, inbox.row().media_attempts) == ([], 2)  # someone is on it
    inbox.change("media_claimed_at = now() - interval '121 seconds'")
    assert inbox.message()["media"]["status"] == "pending"
    assert inbox.message()["media"]["status"] == "ready"
    assert (len(inbox.files()), inbox.row().media_attempts) == (1, 3)


def test_after_three_attempts_a_stopped_download_is_failed(inbox: Inbox) -> None:
    inbox.store()
    inbox.change("media_attempts = 3, media_claimed_at = now() - interval '3 minutes'")
    row = inbox.row()
    whatsapp_media.queue(inbox.app, row.tenant_id, row.id)
    assert inbox.row().media_attempts == 3
    # Starting the same conversation again opens it too.
    opened = inbox.owner.post(
        CONVS,
        headers=CSRF,
        json={"store_id": str(inbox.world.store_id), "customer_phone": f"+{SENDER}"},
    )
    assert opened.get_json()["messages"][0]["media"]["status"] == "failed"
    assert inbox.meta.requests == []


def test_retry(inbox: Inbox) -> None:
    inbox.meta.info(code=500)
    inbox.receive(media())
    inbox.change("media_attempts = 3")
    url = f"{inbox.url()}/retry"
    assert inbox.owner.post(url).status_code == 403  # no CSRF header
    inbox.meta.offer(b"file")
    seen: list[int] = []
    inbox.meta.during = lambda: seen.append(inbox.row().media_attempts)
    first = inbox.owner.post(url, headers=CSRF)
    assert (first.status_code, first.get_json()) == (202, {"status": "pending"})
    assert seen == [1, 1]
    second = inbox.owner.post(url, headers=CSRF)
    assert (second.status_code, second.get_json()) == (200, {"status": "ready"})
    for status in ("pending", "expired", "too_large", None):
        value = f"'{status}'" if status else "NULL"
        inbox.change(f"media_status = {value}, media_path = NULL")
        other = inbox.owner.post(url, headers=CSRF)
        assert (other.status_code, other.get_json()) == (200, {"status": status})
        assert_matches_contract(other)
    assert_matches_contract(first)
    assert len(seen) == 2


# ---- Serving ------------------------------------------------------------------------------------

DATA = bytes(range(256)) * 40


class ServerFileWrapper:
    """Like gunicorn's ``wsgi.file_wrapper``: it can be read but not moved to a position."""

    def __init__(self, file: Any, size: int = 8192) -> None:
        self.file, self.size, self.close = file, size, file.close

    def __iter__(self) -> ServerFileWrapper:
        return self

    def __next__(self) -> bytes:
        if data := self.file.read(self.size):
            return bytes(data)
        raise StopIteration


def _secured(answer: Any) -> bool:
    return (
        answer.headers["Cache-Control"] == "private, no-cache"
        and answer.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"
        and answer.headers["X-Content-Type-Options"] == "nosniff"
    )


@pytest.fixture()
def handles(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Any]]:
    """Every stored file opened in the test; all must be closed by the end."""
    opened: list[Any] = []
    real = LocalDiskStorage.open

    def spy(self: LocalDiskStorage, path: str) -> Any:
        opened.append(real(self, path))
        return opened[-1]

    monkeypatch.setattr(storage_module.LocalDiskStorage, "open", spy)
    yield opened
    assert [handle.closed for handle in opened] == [True] * len(opened)


def test_a_voice_note_can_be_played_in_parts(inbox: Inbox, handles: list[Any]) -> None:
    inbox.meta.offer(DATA)
    inbox.receive(media("audio", mime_type="audio/ogg; codecs=opus"))
    url = inbox.url()
    message_id = url.split("/")[-2]

    def get(**headers: str) -> Any:
        fields = {name.replace("_", "-"): value for name, value in headers.items()}
        with inbox.owner.get(url, headers=fields) as answer:
            answer.get_data()
        assert_matches_contract(answer)
        return answer

    whole = get()
    assert (whole.status_code, whole.data, whole.content_length) == (200, DATA, len(DATA))
    assert whole.headers["Content-Type"] == "audio/ogg"
    assert whole.headers["Accept-Ranges"] == "bytes"
    assert whole.get_etag() == (message_id, False)
    assert whole.headers["Content-Disposition"].startswith("inline;")
    assert _secured(whole)
    size = len(DATA)
    for asked, start, stop in (
        ("bytes=0-1", 0, 2),
        ("bytes=100-9000", 100, 9001),
        (f"bytes={size - 5}-", size - 5, size),
        ("bytes=-3", size - 3, size),
    ):
        part = get(Range=asked)
        assert (part.status_code, part.data) == (206, DATA[start:stop]), asked
        assert part.headers["Content-Range"] == f"bytes {start}-{stop - 1}/{size}"
        assert (part.content_length, part.mimetype) == (stop - start, "audio/ogg")
        assert _secured(part)
    for asked in (f"bytes={size}-", "bytes=0-1,5-6", "bytes=x"):
        refused = get(Range=asked)
        assert (refused.status_code, refused.data) == (416, b""), asked
        assert refused.headers["Content-Range"] == f"bytes */{size}"
    assert get(Range="bytes=0-1", If_Range='"other"').status_code == 200
    wrapper = {"wsgi.file_wrapper": ServerFileWrapper}
    asked_far = {"Range": "bytes=9000-9999"}
    with inbox.owner.get(url, headers=asked_far, environ_overrides=wrapper) as served:
        assert (served.status_code, served.data) == (206, DATA[9000:10000])
    assert len(handles) == 10
    unchanged = get(If_None_Match=f'"{message_id}"')
    assert (unchanged.status_code, unchanged.data, len(handles)) == (304, b"", 10)
    with inbox.owner.head(url) as head:
        assert (head.status_code, head.content_length) == (200, size)


HTML = b"<!doctype html><script>fetch('/api/v1/me')</script>"


@pytest.mark.parametrize(
    ("kind", "mime"),
    [
        ("document", "text/html"),
        ("document", "image/svg+xml"),
        ("document", "image/webp"),
        ("video", "text/html; charset=utf-8"),
        ("audio", "image/svg+xml"),
    ],
)
def test_a_page_sent_as_a_file_is_only_downloaded(
    inbox: Inbox, handles: list[Any], kind: str, mime: str
) -> None:
    inbox.meta.offer(HTML)
    inbox.receive(media(kind, mime_type=mime, filename='فاتورة "1"\r\nX: y.html'))
    with inbox.owner.get(inbox.url()) as answer:
        assert (answer.status_code, answer.data) == (200, HTML)
    assert answer.headers["Content-Type"] == "application/octet-stream"
    assert answer.headers["Content-Disposition"].startswith("attachment;")
    assert "X" not in answer.headers
    assert _secured(answer)
    [file] = inbox.files()
    assert file.suffix == ".bin"


def test_a_photo_is_shown_or_downloaded(inbox: Inbox, handles: list[Any]) -> None:
    inbox.meta.offer(image_bytes("PNG", (64, 48)))
    inbox.receive(media("image", mime_type="text/html"))
    with inbox.owner.get(inbox.url()) as shown:
        assert shown.headers["Content-Type"] == "image/webp"
        assert shown.data[8:12] == b"WEBP"
    assert shown.headers["Content-Disposition"].startswith("inline;")
    with inbox.owner.get(f"{inbox.url()}?download=1") as saved:
        name = f"whatsapp-image-{inbox.row().id.hex[:8]}.webp"
        assert saved.headers["Content-Disposition"] == f"attachment; filename={name}"
        assert saved.headers["Content-Type"] == "image/webp"


def test_only_a_ready_file_of_this_conversation_is_served(inbox: Inbox) -> None:
    inbox.receive(media())
    url = inbox.url()
    other = inbox.owner.post(
        CONVS,
        headers=CSRF,
        json={"store_id": str(inbox.world.store_id), "customer_phone": "+96170999888"},
    ).get_json()["id"]
    message_id = url.split("/")[-2]
    for wrong in (
        f"{CONVS}/{other}/messages/{message_id}/media",
        url.replace(message_id, str(uuid.uuid4())),
    ):
        assert inbox.owner.get(wrong).status_code == 404
        assert inbox.owner.post(f"{wrong}/retry", headers=CSRF).status_code == 404
    [file] = inbox.files()
    file.unlink()
    assert inbox.owner.get(url).status_code == 404
    path = inbox.row().media_path
    inbox.change(f"media_path = '{path.replace(str(inbox.world.tenant_id), str(uuid.uuid4()))}'")
    assert inbox.owner.get(url).status_code == 404
    for status in ("pending", "failed", "expired", "too_large"):
        inbox.change(f"media_status = '{status}', media_path = NULL")
        answer = inbox.owner.get(url)
        assert (answer.status_code, answer.get_json()["error"]["code"]) == (404, "not_found")


# ---- Migration 0008 -----------------------------------------------------------------------------


def test_0008_rolls_back_and_forward_with_rows_of_the_new_types(
    config: Config, owner_engine: Engine
) -> None:
    alembic = alembic_config(config.migration_database_url)
    a = make_two_tenants(owner_engine).a
    conversation = uuid.uuid4()

    def add(kind: str, body: str, **fields: Any) -> None:
        with owner_engine.begin() as conn:
            insert(
                conn,
                "whatsapp_messages",
                id=uuid.uuid4(),
                tenant_id=a.tenant_id,
                conversation_id=conversation,
                direction="inbound",
                message_type=kind,
                body=body,
                **fields,
            )

    def rows() -> list[tuple[str, str]]:
        with owner_engine.connect() as conn:
            query = "SELECT message_type, body FROM whatsapp_messages ORDER BY message_type, body"
            return [tuple(row) for row in conn.execute(text(query))]

    new = "image sticker audio video document location contacts unsupported"
    try:
        with owner_engine.begin() as conn:
            insert(
                conn,
                "whatsapp_conversations",
                id=conversation,
                tenant_id=a.tenant_id,
                store_id=a.store_id,
                customer_phone="+96170123456",
                last_message_type="image",
            )
        for kind in new.split(" "):
            add(kind, "")
        add("image", "blue one?", media_status="ready", media_path="p")
        add("template", "order_ready")
        for bad in (
            {"kind": "text", "body": ""},
            {"kind": "image", "body": "x" * 4097},
            {"kind": "other", "body": "x"},
            {"kind": "image", "body": "", "media_status": "ready"},
            {"kind": "image", "body": "", "media_status": "pending", "media_path": "p"},
            {"kind": "image", "body": "", "media_path": "p"},
        ):
            with pytest.raises(IntegrityError):
                add(**bad)
        before = len(rows())

        command.downgrade(alembic, "0007")
        assert rows() == sorted(
            [("template", "order_ready"), ("text", "blue one?")] + [("text", "[media]")] * 8
        )
        for kind, body in (("image", "x"), ("text", "")):
            with pytest.raises(IntegrityError):
                add(kind, body)

        command.upgrade(alembic, "head")
        assert len(rows()) == before
        with owner_engine.connect() as conn:
            assert conn.execute(
                text("SELECT last_message_type FROM whatsapp_conversations")
            ).scalars().all() == [None]
        add("sticker", "")
    finally:
        command.upgrade(alembic, "head")
        truncate_all(owner_engine)
