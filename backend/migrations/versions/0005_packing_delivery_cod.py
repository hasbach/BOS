"""Packing, delivery, COD settlements, and returns quarantine (M3).

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30

Implements specs/004-packing-delivery-cod/data-model.md. Every table has row-level security
enabled and forced with ``tenant_isolation``, and ``shipment_events`` and
``settlement_entries`` are append-only for every role.

Rollback: ``flask db downgrade 0004`` drops all seven M3 tables and the two append-only
triggers. Take a backup first on any database with live fulfillment or settlement data.
"""

from __future__ import annotations

import os
import re

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TABLES = (
    "pick_tasks",
    "pick_task_lines",
    "couriers",
    "shipments",
    "shipment_events",
    "settlement_entries",
    "order_returns",
)


def _app_role() -> str:
    role = os.environ.get("BOS_APP_DB_USER", "bos_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise RuntimeError("BOS_APP_DB_USER is not a valid role name")
    return role


def _tenant_policies() -> str:
    statements = []
    for table in TABLES:
        statements.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        statements.append(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        statements.append(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = app_tenant_id()) WITH CHECK (tenant_id = app_tenant_id());"
        )
    return "\n".join(statements)


SCHEMA = f"""
CREATE TABLE pick_tasks (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    order_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'picking'
        CHECK (status IN ('picking', 'packed', 'exception')),
    assigned_user_id uuid,
    exception_note text CHECK (char_length(exception_note) <= 500),
    override_reason text CHECK (char_length(override_reason) <= 500),
    started_at timestamptz NOT NULL DEFAULT now(),
    packed_at timestamptz,
    packed_by_user_id uuid,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, order_id),
    FOREIGN KEY (tenant_id, order_id) REFERENCES orders (tenant_id, id),
    FOREIGN KEY (tenant_id, assigned_user_id) REFERENCES users (tenant_id, id),
    FOREIGN KEY (tenant_id, packed_by_user_id) REFERENCES users (tenant_id, id)
);

CREATE TABLE pick_task_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    pick_task_id uuid NOT NULL,
    order_line_id uuid NOT NULL,
    required_quantity integer NOT NULL CHECK (required_quantity >= 1),
    picked_quantity integer NOT NULL DEFAULT 0 CHECK (picked_quantity >= 0),
    checked_by_user_id uuid,
    checked_at timestamptz,
    UNIQUE (pick_task_id, order_line_id),
    FOREIGN KEY (tenant_id, pick_task_id) REFERENCES pick_tasks (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, order_line_id) REFERENCES order_lines (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, checked_by_user_id) REFERENCES users (tenant_id, id)
);

CREATE TABLE couriers (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
    name_key text GENERATED ALWAYS AS (lower(btrim(name))) STORED,
    phone text CHECK (char_length(phone) <= 32),
    default_fee numeric(14, 2) NOT NULL DEFAULT 0 CHECK (default_fee >= 0),
    currency text NOT NULL DEFAULT 'USD' CHECK (currency IN ('USD', 'LBP')),
    is_active boolean NOT NULL DEFAULT true,
    notes text CHECK (char_length(notes) <= 500),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id) REFERENCES tenants (id)
);
CREATE UNIQUE INDEX couriers_name_key_uq ON couriers (tenant_id, name_key);

CREATE TABLE shipments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    order_id uuid NOT NULL,
    courier_id uuid NOT NULL,
    tracking_ref text CHECK (char_length(tracking_ref) <= 80),
    cod_amount numeric(14, 2) NOT NULL DEFAULT 0 CHECK (cod_amount >= 0),
    courier_fee numeric(14, 2) NOT NULL DEFAULT 0 CHECK (courier_fee >= 0),
    currency text NOT NULL CHECK (currency IN ('USD', 'LBP')),
    status text NOT NULL DEFAULT 'with_courier'
        CHECK (status IN ('with_courier', 'delivered', 'failed', 'rescheduled',
            'returning', 'returned', 'lost')),
    notes text CHECK (char_length(notes) <= 500),
    created_by_user_id uuid NOT NULL,
    dispatched_at timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, order_id),
    FOREIGN KEY (tenant_id, order_id) REFERENCES orders (tenant_id, id),
    FOREIGN KEY (tenant_id, courier_id) REFERENCES couriers (tenant_id, id),
    FOREIGN KEY (tenant_id, created_by_user_id) REFERENCES users (tenant_id, id)
);
CREATE INDEX shipments_courier_status_idx ON shipments (tenant_id, courier_id, status);

CREATE TABLE shipment_events (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    shipment_id uuid NOT NULL,
    status text NOT NULL,
    note text CHECK (char_length(note) <= 500),
    actor_user_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, shipment_id) REFERENCES shipments (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_user_id) REFERENCES users (tenant_id, id)
);
CREATE INDEX shipment_events_shipment_idx ON shipment_events (tenant_id, shipment_id, created_at DESC);

CREATE TABLE settlement_entries (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    courier_id uuid NOT NULL,
    order_id uuid,
    shipment_id uuid,
    kind text NOT NULL
        CHECK (kind IN ('cod_collected', 'courier_fee', 'remittance', 'adjustment', 'dispute')),
    amount numeric(14, 2) NOT NULL,
    currency text NOT NULL CHECK (currency IN ('USD', 'LBP')),
    reference text CHECK (char_length(reference) <= 120),
    note text CHECK (char_length(note) <= 500),
    actor_user_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, courier_id) REFERENCES couriers (tenant_id, id),
    FOREIGN KEY (tenant_id, order_id) REFERENCES orders (tenant_id, id),
    FOREIGN KEY (tenant_id, shipment_id) REFERENCES shipments (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_user_id) REFERENCES users (tenant_id, id)
);
CREATE INDEX settlement_entries_courier_idx
    ON settlement_entries (tenant_id, courier_id, created_at DESC);

CREATE TABLE order_returns (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    order_id uuid NOT NULL,
    shipment_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'quarantine'
        CHECK (status IN ('quarantine', 'inspected_restocked', 'inspected_damaged', 'closed')),
    inspection_notes text CHECK (char_length(inspection_notes) <= 500),
    inspected_by_user_id uuid,
    inspected_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, shipment_id),
    FOREIGN KEY (tenant_id, order_id) REFERENCES orders (tenant_id, id),
    FOREIGN KEY (tenant_id, shipment_id) REFERENCES shipments (tenant_id, id),
    FOREIGN KEY (tenant_id, inspected_by_user_id) REFERENCES users (tenant_id, id)
);

CREATE FUNCTION m3_entries_are_append_only() RETURNS trigger
    LANGUAGE plpgsql
    AS $$ BEGIN RAISE EXCEPTION 'ledger table is append-only' USING ERRCODE = '42501'; END $$;

CREATE TRIGGER shipment_events_no_change
    BEFORE UPDATE OR DELETE ON shipment_events
    FOR EACH ROW EXECUTE FUNCTION m3_entries_are_append_only();

CREATE TRIGGER settlement_entries_no_change
    BEFORE UPDATE OR DELETE ON settlement_entries
    FOR EACH ROW EXECUTE FUNCTION m3_entries_are_append_only();

{_tenant_policies()}
"""


def _grants(role: str) -> str:
    return f"""
GRANT SELECT, INSERT, UPDATE, DELETE ON pick_tasks, pick_task_lines TO {role};
GRANT SELECT, INSERT, UPDATE ON couriers, shipments, order_returns TO {role};
GRANT SELECT, INSERT ON shipment_events, settlement_entries TO {role};
"""


DROP = f"""
DROP TRIGGER IF EXISTS settlement_entries_no_change ON settlement_entries;
DROP TRIGGER IF EXISTS shipment_events_no_change ON shipment_events;
DROP FUNCTION IF EXISTS m3_entries_are_append_only();
DROP TABLE IF EXISTS {", ".join(reversed(TABLES))};
"""


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql(SCHEMA)
    bind.exec_driver_sql(_grants(_app_role()))


def downgrade() -> None:
    op.get_bind().exec_driver_sql(DROP)
