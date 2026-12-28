"""Unit tests for migration 0007 performance indexes and query-plan fixes."""

from __future__ import annotations

import importlib.util
import itertools
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from app.api.audit import _build_audit_query
from app.core.permissions import Access
from app.services import catalog_search
from app.services.inventory import _build_low_stock_query
from app.services.packing import _build_picklist_lines_query

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations" / "versions"


def _load_migration(filename: str) -> Any:
    path = MIGRATIONS_DIR / filename
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_0007_revision_chain_and_sql() -> None:
    m0006 = _load_migration("0006_whatsapp_inbox.py")
    m0007 = _load_migration("0007_performance_indexes.py")

    assert m0007.revision == "0007"
    assert m0007.down_revision == m0006.revision == "0006"

    # Full chain 0001 -> 0008 is contiguous.
    files = sorted(p.name for p in MIGRATIONS_DIR.glob("000*.py"))
    mods = [_load_migration(f) for f in files]
    revisions = [m.revision for m in mods]
    assert revisions == ["0001", "0002", "0003", "0004", "0005", "0006", "0007", "0008"]
    for prev, curr in itertools.pairwise(mods):
        assert curr.down_revision == prev.revision

    # Every index name is unique and well-formed in upgrade & downgrade SQL.
    names = [name for name, _ in m0007.INDEXES]
    assert len(names) == 33
    assert len(set(names)) == 33

    upgrade_lines = [line.strip() for line in m0007.UPGRADE_SQL.splitlines() if line.strip()]
    downgrade_lines = [line.strip() for line in m0007.DOWNGRADE_SQL.splitlines() if line.strip()]
    assert len(upgrade_lines) == 33
    assert len(downgrade_lines) == 33

    for name, up_line in zip(names, upgrade_lines, strict=True):
        assert up_line.startswith(f"CREATE INDEX IF NOT EXISTS {name} ON ")
        assert up_line.endswith(";")

    for name, down_line in zip(reversed(names), downgrade_lines, strict=True):
        assert down_line == f"DROP INDEX IF EXISTS {name};"

    # Verify every referenced table in 0007 was created in 0001..0006.
    created_tables: set[str] = set()
    for fname in files[: files.index("0007_performance_indexes.py")]:
        source = (MIGRATIONS_DIR / fname).read_text(encoding="utf-8")
        created_tables.update(re.findall(r"CREATE TABLE\s+([a-z_][a-z0-9_]*)", source))

    for _, definition in m0007.INDEXES:
        table_name = definition.split()[0]
        assert table_name in created_tables, f"Unknown table {table_name!r} in 0007"

    # upgrade() and downgrade() delegate to op.get_bind().exec_driver_sql(...)
    fake_bind = MagicMock()
    with patch.object(m0007.op, "get_bind", return_value=fake_bind):
        m0007.upgrade()
        m0007.downgrade()
    assert fake_bind.exec_driver_sql.call_args_list[0].args == (m0007.UPGRADE_SQL,)
    assert fake_bind.exec_driver_sql.call_args_list[1].args == (m0007.DOWNGRADE_SQL,)


def test_catalog_search_q_uses_any_array_for_bitmap_or() -> None:
    db = MagicMock()
    store_id = uuid.uuid4()
    sales_access = Access(roles=frozenset({"sales"}), all_stores=False, store_ids=(store_id,))
    manager_access = Access(roles=frozenset({"manager"}), all_stores=True, store_ids=())

    with patch.object(catalog_search, "low_stock_default", return_value=2):
        sales_conds, sales_params = catalog_search._conditions(
            db, sales_access, catalog_search.Query(q="ABC")
        )
        mgr_conds, mgr_params = catalog_search._conditions(
            db, manager_access, catalog_search.Query(q="ABC")
        )

    sales_q = sales_conds[-1]
    mgr_q = mgr_conds[-1]
    assert "OR EXISTS" not in sales_q
    assert "OR p.id = ANY(ARRAY(SELECT sv.product_id FROM variants sv " in sales_q
    assert "AND sv.status = 'active'" in sales_q
    assert sales_params["pattern"] == "%ABC%"

    assert "OR EXISTS" not in mgr_q
    assert "OR p.id = ANY(ARRAY(SELECT sv.product_id FROM variants sv " in mgr_q
    assert "sv.status = 'active'" not in mgr_q
    assert mgr_params["pattern"] == "%ABC%"


def test_low_stock_query_defers_option_and_photo_lookups_to_outer_select() -> None:
    store_id = uuid.uuid4()

    sql_first, params_first = _build_low_stock_query(store_id=None, cursor=None)
    assert sql_first.startswith("WITH page AS (")
    cte_part, outer_part = sql_first.split(") SELECT ", maxsplit=1)
    assert "LIMIT :limit" in cte_part
    assert "option_values" not in cte_part
    assert "product_photos" not in cte_part
    assert "count(*) OVER () AS total" in cte_part
    assert "LEFT JOIN option_values o1" in outer_part
    assert "LEFT JOIN option_values o2" in outer_part
    assert "FROM product_photos ph" in outer_part
    assert "pg.total" in outer_part
    assert params_first == {"limit": 21}

    sql_next, params_next = _build_low_stock_query(store_id=store_id, cursor=(1, "SKU-1"))
    assert "count(*) OVER ()" not in sql_next
    assert "pg.total" not in sql_next
    assert "product_stores ps" in sql_next
    assert "(stock.available, v.sku) > (:after_available, :after_sku)" in sql_next
    assert params_next == {
        "limit": 21,
        "store_id": store_id,
        "after_available": 1,
        "after_sku": "SKU-1",
    }


def test_audit_query_uses_cte_bounded_pagination_and_dynamic_where() -> None:
    tenant_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    entry_id = uuid.uuid4()
    at = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

    sql_base, params_base = _build_audit_query(
        tenant_id=tenant_id, event=None, actor_id=None, position=None
    )
    assert sql_base.startswith("WITH page AS (")
    cte_part, outer_part = sql_base.split(") SELECT ", maxsplit=1)
    assert "FROM audit_entries e" in cte_part
    assert "LIMIT :limit" in cte_part
    assert "LEFT JOIN" not in cte_part
    assert "IS NULL OR" not in cte_part
    assert "e.event = :event" not in cte_part
    assert "e.actor_id = :actor_id" not in cte_part
    assert "(e.at, e.id) <" not in cte_part
    assert outer_part.count("LEFT JOIN") == 9
    assert params_base == {"tenant_id": tenant_id, "limit": 51}

    sql_filtered, params_filtered = _build_audit_query(
        tenant_id=tenant_id,
        event="order.confirmed",
        actor_id=actor_id,
        position=(at, entry_id),
        limit=25,
    )
    assert "e.event = :event" in sql_filtered
    assert "e.actor_id = :actor_id" in sql_filtered
    assert "(e.at, e.id) < (:at, :id)" in sql_filtered
    assert params_filtered == {
        "tenant_id": tenant_id,
        "event": "order.confirmed",
        "actor_id": actor_id,
        "at": at,
        "id": entry_id,
        "limit": 25,
    }


def test_picklist_lines_query_scopes_by_pick_task_id_or_skips_join() -> None:
    order_id = uuid.uuid4()
    task_id = uuid.uuid4()

    sql_with_task, params_with_task = _build_picklist_lines_query(order_id, task_id)
    assert "ON ptl.order_line_id = ol.id AND ptl.pick_task_id = :ptid" in sql_with_task
    assert params_with_task == {"oid": order_id, "ptid": task_id}

    sql_no_task, params_no_task = _build_picklist_lines_query(order_id, None)
    assert "pick_task_lines" not in sql_no_task
    assert "0 AS picked_quantity, NULL::timestamptz AS checked_at" in sql_no_task
    assert params_no_task == {"oid": order_id}
