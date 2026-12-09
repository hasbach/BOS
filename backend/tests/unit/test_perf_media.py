"""Unit tests for PR 5: Media, Photo & Store Logo Serving Optimization."""

from __future__ import annotations

import dataclasses
import io
import uuid
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from PIL import Image

from app.config import Config
from app.core.storage import (
    LocalDiskStorage,
    StorageError,
    prepare_product_photo,
    storage_for,
    stream_file,
)
from app.services import photos, stores
from tests.integration.us3_support import image_bytes


def _open(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


# ---- prepare_product_photo single-pass downscale -----------------------------------------------


@pytest.mark.parametrize(
    ("source_size", "expected_large", "expected_thumb"),
    [
        ((3000, 2000), (1080, 720), (320, 213)),
        ((1000, 2000), (540, 1080), (160, 320)),
        ((640, 480), (640, 480), (320, 240)),
        ((200, 150), (200, 150), (200, 150)),
    ],
)
def test_prepare_product_photo_dimensions_and_webp_format(
    source_size: tuple[int, int],
    expected_large: tuple[int, int],
    expected_thumb: tuple[int, int],
) -> None:
    prepared = prepare_product_photo(image_bytes("PNG", source_size))

    large_img = _open(prepared.large)
    thumb_img = _open(prepared.thumb)
    assert large_img.format == "WEBP"
    assert thumb_img.format == "WEBP"
    assert large_img.size == expected_large
    assert thumb_img.size == expected_thumb
    assert (prepared.width, prepared.height) == expected_large
    assert max(large_img.size) <= 1080
    assert max(thumb_img.size) <= 320


def test_prepare_product_photo_derives_thumb_from_large_without_second_full_res_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thumbnail_inputs: list[tuple[int, int]] = []
    real_thumbnail = Image.Image.thumbnail

    def spy_thumbnail(
        self: Image.Image,
        size: tuple[int, int],
        resample: Image.Resampling = Image.Resampling.BICUBIC,
        reducing_gap: float | None = 2.0,
    ) -> None:
        thumbnail_inputs.append(self.size)
        real_thumbnail(self, size, resample=resample, reducing_gap=reducing_gap)

    monkeypatch.setattr(Image.Image, "thumbnail", spy_thumbnail)

    prepared = prepare_product_photo(image_bytes("PNG", (2400, 1600)))

    assert (prepared.width, prepared.height) == (1080, 720)
    # First thumbnail operates on the decoded source (2400x1600 -> 1080x720);
    # second thumbnail operates on the already-downscaled large image (1080x720 -> 320x213).
    assert thumbnail_inputs == [(2400, 1600), (1080, 720)]


# ---- LocalDiskStorage resolved root & storage_for caching --------------------------------------


def test_local_disk_storage_caches_resolved_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = LocalDiskStorage(tmp_path)
    expected_root = tmp_path.resolve()
    assert storage._resolved_root == expected_root

    resolve_targets: list[Path] = []
    real_resolve = Path.resolve

    def spy_resolve(self: Path, strict: bool = False) -> Path:
        resolve_targets.append(self)
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", spy_resolve)

    tenant = uuid.uuid4()
    path = storage.save(tenant, b"webp-bytes")
    with storage.open(path) as handle:
        assert handle.read() == b"webp-bytes"
    storage.delete(path)

    # self.root itself is never re-resolved after __init__.
    assert tmp_path not in resolve_targets
    with pytest.raises(StorageError):
        storage.open("../escape.webp")


def _config(upload_dir: Path) -> Config:
    return Config(
        secret_key="x" * 32,
        database_url="postgresql://unused",
        migration_database_url="postgresql://unused",
        public_base_url="http://localhost:3000",
        cookie_secure=False,
        operator_emails=frozenset(),
        upload_dir=str(upload_dir),
        smtp_host="localhost",
        smtp_port=1025,
        smtp_user="",
        smtp_password="",
        smtp_from="BOS <no-reply@example.test>",
        testing=True,
    )


def test_storage_for_caches_per_upload_dir_and_respects_overrides(tmp_path: Path) -> None:
    app = Flask(__name__)
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    cfg = _config(dir_a)
    app.extensions["bos_config"] = cfg

    first = storage_for(app)
    second = storage_for(app)
    assert isinstance(first, LocalDiskStorage)
    assert first is second
    assert first.root == dir_a

    # Changing upload_dir (as tests do via with_upload_dir) returns a distinct cached instance.
    app.extensions["bos_config"] = dataclasses.replace(cfg, upload_dir=str(dir_b))
    third = storage_for(app)
    fourth = storage_for(app)
    assert isinstance(third, LocalDiskStorage)
    assert third is fourth
    assert third is not first
    assert third.root == dir_b

    # Explicit bos_storage override still takes precedence.
    sentinel = LocalDiskStorage(tmp_path / "override")
    app.extensions["bos_storage"] = sentinel
    assert storage_for(app) is sentinel


# ---- stream_file streaming and cleanup ---------------------------------------------------------


def test_stream_file_streams_bytes_sets_content_length_and_closes_handle(tmp_path: Path) -> None:
    payload = b"RIFF\x00\x00\x00\x00WEBP" * 1024
    file_path = tmp_path / "sample.webp"
    file_path.write_bytes(payload)

    opened: list[Any] = []
    app = Flask(__name__)

    @app.get("/sample")
    def _sample() -> Any:
        handle = file_path.open("rb")
        opened.append(handle)
        resp = stream_file(handle, mimetype="image/webp")
        assert resp.direct_passthrough is True
        return resp

    with app.test_client().get("/sample") as response:
        assert response.status_code == 200
        assert response.mimetype == "image/webp"
        assert response.content_length == len(payload)
        assert response.data == payload
    assert len(opened) == 1 and opened[0].closed is True


def test_stream_file_handles_non_fileno_stream_and_closes() -> None:
    payload = b"in-memory-webp"
    buf = io.BytesIO(payload)
    app = Flask(__name__)

    @app.get("/mem")
    def _mem() -> Any:
        resp = stream_file(buf, mimetype="image/webp")
        assert resp.direct_passthrough is True
        assert resp.content_length is None
        return resp

    with app.test_client().get("/mem") as response:
        assert response.status_code == 200
        assert response.mimetype == "image/webp"
        assert response.data == payload
    assert buf.closed is True


# ---- single-query photos.find & stores.logo ----------------------------------------------------


class _FakeResult:
    def __init__(self, row: Any) -> None:
        self._row = row

    def one_or_none(self) -> Any:
        return self._row


class _RecordingSession:
    def __init__(self, row: Any) -> None:
        self.row = row
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        self.calls.append((str(statement), dict(params or {})))
        return _FakeResult(self.row)


def test_photos_find_joins_only_requested_size_and_folds_visibility() -> None:
    photo_id = uuid.uuid4()
    product_id = uuid.uuid4()
    file_id = uuid.uuid4()

    class _Row:
        pass

    row = _Row()
    row.product_id = product_id  # type: ignore[attr-defined]
    row.file_id = file_id  # type: ignore[attr-defined]
    row.storage_path = f"tenant/{uuid.uuid4()}/abc.webp"  # type: ignore[attr-defined]
    row.visible = True  # type: ignore[attr-defined]

    # Manager path: single JOIN on thumb_file_id, no products join.
    db_mgr = _RecordingSession(row)
    found_mgr = photos.find(db_mgr, photo_id, "thumb", visibility=("true", {}))  # type: ignore[arg-type]
    assert found_mgr == photos.PhotoFile(product_id, file_id, row.storage_path, True)  # type: ignore[attr-defined]
    assert len(db_mgr.calls) == 1
    sql_mgr = db_mgr.calls[0][0]
    assert "thumb_file_id" in sql_mgr
    assert "large_file_id" not in sql_mgr
    assert "LEFT JOIN products" not in sql_mgr

    # Store-filtered path: single JOIN on large_file_id + folded visibility check in 1 query.
    db_staff = _RecordingSession(row)
    store_id = uuid.uuid4()
    found_staff = photos.find(
        db_staff,  # type: ignore[arg-type]
        photo_id,
        "large",
        visibility=(
            "pr.status = 'active' AND EXISTS (SELECT 1 FROM product_stores vps WHERE vps.product_id = pr.id)",
            {"scope_all": False, "scope_stores": [store_id]},
        ),
    )
    assert found_staff is not None and found_staff.visible is True
    assert len(db_staff.calls) == 1
    sql_staff, params_staff = db_staff.calls[0]
    assert "large_file_id" in sql_staff
    assert "thumb_file_id" not in sql_staff
    assert "LEFT JOIN products pr" in sql_staff
    assert params_staff["scope_stores"] == [store_id]


def test_stores_logo_returns_logo_file_id() -> None:
    store_id = uuid.uuid4()
    logo_file_id = uuid.uuid4()

    class _Row:
        pass

    row = _Row()
    row.status = "active"  # type: ignore[attr-defined]
    row.logo_file_id = logo_file_id  # type: ignore[attr-defined]
    row.storage_path = f"tenant/{uuid.uuid4()}/logo.webp"  # type: ignore[attr-defined]

    db = _RecordingSession(row)
    result = stores.logo(db, store_id)  # type: ignore[arg-type]
    assert result == stores.Logo(
        store_status="active",
        logo_file_id=logo_file_id,
        storage_path=row.storage_path,  # type: ignore[attr-defined]
    )
    assert "s.logo_file_id" in db.calls[0][0]
