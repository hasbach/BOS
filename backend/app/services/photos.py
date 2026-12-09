"""Product photos: staging, attaching, ordering, removal and the staged-photo purge (R50).

* ``stage`` — the API has already re-encoded the upload and written both files to storage
  (registering an ``on_rollback`` that removes them again); this records two ``files`` rows
  (kind ``product_photo``) and a staged ``product_photos`` row that belongs to no product and
  expires 24 hours later.
* ``usable`` / ``attach`` — a product save lists ``photo_ids`` in display order: each must be
  a live staged photo of this business or already one of this product's. ``attach`` runs
  under the product row lock (taken by ``app.services.catalog``), so the limit of 8 holds. It
  returns the storage paths of the photos the save removed; the caller deletes those files
  with ``on_commit``, so a rolled-back save never loses a file it still references.
* ``purge_staged`` — maintenance: removes staged photos past their expiry in the current
  business and returns their paths, for deletion after that business's transaction commits.

Everything runs in the caller's transaction and tenant context (row-level security).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.storage import PHOTO_MIME

MAX_PER_PRODUCT = 8
STAGED_HOURS = 24


@dataclass(frozen=True)
class StoredImage:
    path: str
    size_bytes: int


def stage(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    thumb: StoredImage,
    large: StoredImage,
    width: int,
    height: int,
) -> dict[str, Any]:
    """Record an uploaded photo as staged; returns the contract's ``Photo``."""
    file_ids = []
    for image in (thumb, large):
        file_id = uuid.uuid4()
        db.execute(
            text(
                "INSERT INTO files (id, tenant_id, kind, storage_path, mime, size_bytes, "
                "created_by_user_id) VALUES (:id, :tenant_id, 'product_photo', :path, :mime, "
                ":size, :user_id)"
            ),
            {
                "id": file_id,
                "tenant_id": tenant_id,
                "path": image.path,
                "mime": PHOTO_MIME,
                "size": image.size_bytes,
                "user_id": user_id,
            },
        )
        file_ids.append(file_id)
    photo_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO product_photos (id, tenant_id, thumb_file_id, large_file_id, width, "
            "height, staged_expires_at, created_by_user_id) VALUES (:id, :tenant_id, :thumb, "
            ":large, :width, :height, now() + make_interval(hours => :hours), :user_id)"
        ),
        {
            "id": photo_id,
            "tenant_id": tenant_id,
            "thumb": file_ids[0],
            "large": file_ids[1],
            "width": width,
            "height": height,
            "hours": STAGED_HOURS,
            "user_id": user_id,
        },
    )
    return {"id": str(photo_id), "width": width, "height": height}


def usable(db: Session, product_id: uuid.UUID | None, photo_ids: Sequence[uuid.UUID]) -> bool:
    """Every id is a live staged photo of this business, or already this product's."""
    if not photo_ids:
        return True
    found = db.execute(
        text(
            "SELECT count(*) FROM product_photos WHERE id = ANY(:ids) AND ("
            "  (product_id IS NULL AND staged_expires_at > now()) "
            "  OR (CAST(:product AS uuid) IS NOT NULL AND product_id = CAST(:product AS uuid)))"
        ),
        {"ids": list(photo_ids), "product": product_id},
    ).scalar_one()
    return int(found) == len(set(photo_ids))


def _delete(db: Session, photo_ids: list[uuid.UUID]) -> list[str]:
    """Delete photos (and their file rows); returns the storage paths of their files."""
    if not photo_ids:
        return []
    db.execute(
        text("UPDATE variants SET photo_id = NULL, updated_at = now() WHERE photo_id = ANY(:ids)"),
        {"ids": photo_ids},
    )
    files = db.execute(
        text(
            "DELETE FROM product_photos WHERE id = ANY(:ids) RETURNING thumb_file_id, large_file_id"
        ),
        {"ids": photo_ids},
    ).all()
    file_ids = [f for row in files for f in (row.thumb_file_id, row.large_file_id)]
    paths = db.execute(
        text("DELETE FROM files WHERE id = ANY(:ids) RETURNING storage_path"), {"ids": file_ids}
    ).scalars()
    return list(paths)


def attach(db: Session, product_id: uuid.UUID, photo_ids: Sequence[uuid.UUID]) -> list[str]:
    """Make ``photo_ids`` the product's photos in this order; returns removed files' paths.

    Call ``usable`` first. Positions are rewritten in one go (the unique position constraint
    is deferred to the commit).
    """
    current = list(
        db.execute(
            text("SELECT id FROM product_photos WHERE product_id = :p"), {"p": product_id}
        ).scalars()
    )
    removed = [photo for photo in current if photo not in set(photo_ids)]
    paths = _delete(db, removed)
    if photo_ids:
        db.execute(
            text(
                "UPDATE product_photos pp "
                "SET product_id = :p, position = u.position, staged_expires_at = NULL "
                "FROM unnest(CAST(:ids AS uuid[]), CAST(:positions AS smallint[])) "
                "AS u(id, position) "
                "WHERE pp.id = u.id"
            ),
            {
                "p": product_id,
                "ids": list(photo_ids),
                "positions": list(range(len(photo_ids))),
            },
        )
    return paths


def remove_all(db: Session, product_id: uuid.UUID) -> list[str]:
    """Delete every photo of a product (the product is being deleted)."""
    photos = list(
        db.execute(
            text("SELECT id FROM product_photos WHERE product_id = :p"), {"p": product_id}
        ).scalars()
    )
    return _delete(db, photos)


@dataclass(frozen=True)
class Purged:
    photos: int
    paths: list[str]


def purge_staged(db: Session) -> Purged:
    """Delete this business's staged photos whose 24 hours have passed (maintenance)."""
    expired = list(
        db.execute(
            text(
                "SELECT id FROM product_photos WHERE product_id IS NULL "
                "AND staged_expires_at <= now() FOR UPDATE"
            )
        ).scalars()
    )
    return Purged(photos=len(expired), paths=_delete(db, expired))


@dataclass(frozen=True)
class PhotoFile:
    product_id: uuid.UUID | None
    file_id: uuid.UUID
    storage_path: str
    visible: bool


def find(
    db: Session,
    photo_id: uuid.UUID,
    size: Literal["thumb", "large"],
    *,
    visibility: tuple[str, dict[str, Any]] = ("true", {}),
) -> PhotoFile | None:
    file_col = "thumb_file_id" if size == "thumb" else "large_file_id"
    condition, params = visibility
    if condition == "true":
        query = (
            f"SELECT p.product_id, p.{file_col} AS file_id, f.storage_path, true AS visible "  # noqa: S608
            f"FROM product_photos p JOIN files f ON f.id = p.{file_col} "
            "WHERE p.id = :id"
        )
    else:
        query = (
            f"SELECT p.product_id, p.{file_col} AS file_id, f.storage_path, "  # noqa: S608
            f"(p.product_id IS NOT NULL AND ({condition})) AS visible "
            f"FROM product_photos p JOIN files f ON f.id = p.{file_col} "
            "LEFT JOIN products pr ON pr.id = p.product_id "
            "WHERE p.id = :id"
        )
    row = db.execute(text(query), {"id": photo_id, **params}).one_or_none()
    if row is None:
        return None
    return PhotoFile(
        product_id=row.product_id,
        file_id=row.file_id,
        storage_path=row.storage_path,
        visible=bool(row.visible),
    )
