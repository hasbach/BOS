"""Sales and orders: customers, order counters, orders, order lines, order amendments.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-30

Implements specs/003-sales-orders/data-model.md. Every new table follows M0/M1's isolation
model: row-level security enabled and forced with the ``tenant_isolation`` policy, and
composite foreign keys ``(tenant_id, parent_id)`` so no row can reference another business.

Rollback: ``flask db downgrade 0003`` drops the five M2 tables and the append-only trigger
on ``order_amendments``. Take a backup first on any database with real orders.
"""

from __future__ import annotations

import os
import re

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TABLES = (
    "customers",
    "tenant_order_counters",
    "orders",
    "order_lines",
    "order_amendments",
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
CREATE TABLE customers (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
    phone text NOT NULL CHECK (char_length(phone) BETWEEN 1 AND 32),
    phone_key text GENERATED ALWAYS AS (lower(btrim(phone))) STORED,
    address_line text CHECK (char_length(address_line) <= 300),
    area text CHECK (char_length(area) <= 120),
    landmark text CHECK (char_length(landmark) <= 200),
    notes text CHECK (char_length(notes) <= 500),
    created_by_user_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, created_by_user_id) REFERENCES users (tenant_id, id)
);
CREATE UNIQUE INDEX customers_phone_key_uq ON customers (tenant_id, phone_key);
CREATE INDEX customers_name_trgm_idx ON customers USING gin (lower(name) gin_trgm_ops);
CREATE INDEX customers_phone_trgm_idx ON customers USING gin (phone_key gin_trgm_ops);

CREATE TABLE tenant_order_counters (
    tenant_id uuid PRIMARY KEY REFERENCES tenants (id),
    last_number integer NOT NULL DEFAULT 1000 CHECK (last_number >= 0)
);

CREATE TABLE orders (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    order_number text NOT NULL CHECK (char_length(order_number) BETWEEN 1 AND 32),
    customer_id uuid,
    customer_name text CHECK (char_length(customer_name) <= 120),
    customer_phone text CHECK (char_length(customer_phone) <= 32),
    delivery_address text CHECK (char_length(delivery_address) <= 300),
    delivery_area text CHECK (char_length(delivery_area) <= 120),
    delivery_landmark text CHECK (char_length(delivery_landmark) <= 200),
    delivery_notes text CHECK (char_length(delivery_notes) <= 500),
    source_channel text NOT NULL DEFAULT 'whatsapp'
        CHECK (source_channel IN ('whatsapp', 'instagram', 'facebook', 'phone', 'in_person', 'other')),
    source_store_id uuid NOT NULL,
    sales_status text NOT NULL DEFAULT 'draft'
        CHECK (sales_status IN ('draft', 'confirmed', 'cancelled')),
    fulfillment_status text
        CHECK (fulfillment_status IN ('pending_pick', 'picking', 'packed', 'dispatched', 'exception')),
    delivery_status text
        CHECK (delivery_status IN ('not_assigned', 'with_courier', 'delivered', 'failed',
            'rescheduled', 'returning', 'returned', 'lost')),
    payment_status text
        CHECK (payment_status IN ('not_collected', 'collected_by_courier', 'partially_remitted', 'settled')),
    integration_sync_status text NOT NULL DEFAULT 'not_required'
        CHECK (integration_sync_status IN ('not_required', 'pending', 'synced', 'retrying', 'recovery_required')),
    currency text NOT NULL CHECK (currency IN ('USD', 'LBP')),
    subtotal numeric(14, 2) NOT NULL DEFAULT 0 CHECK (subtotal >= 0),
    delivery_fee numeric(14, 2) NOT NULL DEFAULT 0 CHECK (delivery_fee >= 0),
    discount_amount numeric(14, 2) NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
    total_cod numeric(14, 2) NOT NULL DEFAULT 0 CHECK (total_cod >= 0),
    allocation_id uuid,
    notes text CHECK (char_length(notes) <= 500),
    cancel_reason text CHECK (char_length(cancel_reason) <= 500),
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_by_user_id uuid NOT NULL,
    confirmed_by_user_id uuid,
    cancelled_by_user_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    confirmed_at timestamptz,
    cancelled_at timestamptz,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, order_number),
    CONSTRAINT orders_lbp_whole CHECK (
        currency = 'USD' OR (
            subtotal = trunc(subtotal)
            AND delivery_fee = trunc(delivery_fee)
            AND discount_amount = trunc(discount_amount)
            AND total_cod = trunc(total_cod)
        )
    ),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customers (tenant_id, id),
    FOREIGN KEY (tenant_id, source_store_id) REFERENCES stores (tenant_id, id),
    FOREIGN KEY (tenant_id, allocation_id) REFERENCES allocations (tenant_id, id),
    FOREIGN KEY (tenant_id, created_by_user_id) REFERENCES users (tenant_id, id),
    FOREIGN KEY (tenant_id, confirmed_by_user_id) REFERENCES users (tenant_id, id),
    FOREIGN KEY (tenant_id, cancelled_by_user_id) REFERENCES users (tenant_id, id)
);
CREATE INDEX orders_tenant_created_idx ON orders (tenant_id, created_at DESC, id DESC);
CREATE INDEX orders_tenant_sales_status_idx ON orders (tenant_id, sales_status, created_at DESC);
CREATE INDEX orders_tenant_fulfillment_idx ON orders (tenant_id, fulfillment_status, created_at DESC);
CREATE INDEX orders_tenant_delivery_idx ON orders (tenant_id, delivery_status, created_at DESC);

CREATE TABLE order_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    position integer NOT NULL DEFAULT 0 CHECK (position >= 0),
    owning_store_id uuid NOT NULL,
    is_custom boolean NOT NULL DEFAULT false,
    product_id uuid,
    variant_id uuid,
    inventory_item_id uuid,
    photo_id uuid,
    sku text CHECK (char_length(sku) <= 64),
    title_en text CHECK (char_length(title_en) <= 120),
    title_ar text CHECK (char_length(title_ar) <= 120),
    variant_label text CHECK (char_length(variant_label) <= 120),
    custom_description text CHECK (char_length(custom_description) <= 200),
    quantity integer NOT NULL CHECK (quantity BETWEEN 1 AND 1000000),
    unit_price numeric(14, 2) NOT NULL CHECK (unit_price >= 0),
    line_total numeric(14, 2) NOT NULL CHECK (line_total >= 0),
    UNIQUE (tenant_id, id),
    CONSTRAINT order_lines_custom_or_tracked CHECK (
        (is_custom = true AND inventory_item_id IS NULL AND custom_description IS NOT NULL)
        OR (is_custom = false AND inventory_item_id IS NOT NULL)
    ),
    FOREIGN KEY (tenant_id, order_id) REFERENCES orders (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, owning_store_id) REFERENCES stores (tenant_id, id),
    FOREIGN KEY (tenant_id, product_id) REFERENCES products (tenant_id, id),
    FOREIGN KEY (tenant_id, variant_id) REFERENCES variants (tenant_id, id),
    FOREIGN KEY (tenant_id, inventory_item_id) REFERENCES inventory_items (tenant_id, id)
);
CREATE INDEX order_lines_tenant_order_idx ON order_lines (tenant_id, order_id, position);
CREATE INDEX order_lines_tenant_store_idx ON order_lines (tenant_id, owning_store_id);

CREATE TABLE order_amendments (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    order_id uuid NOT NULL,
    reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 500),
    changes jsonb NOT NULL DEFAULT '{{}}',
    previous_allocation_id uuid,
    new_allocation_id uuid,
    actor_user_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, order_id) REFERENCES orders (tenant_id, id),
    FOREIGN KEY (tenant_id, previous_allocation_id) REFERENCES allocations (tenant_id, id),
    FOREIGN KEY (tenant_id, new_allocation_id) REFERENCES allocations (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_user_id) REFERENCES users (tenant_id, id)
);
CREATE INDEX order_amendments_order_idx ON order_amendments (tenant_id, order_id, created_at DESC);

CREATE FUNCTION order_amendments_are_append_only() RETURNS trigger
    LANGUAGE plpgsql
    AS $$ BEGIN RAISE EXCEPTION 'order_amendments is append-only' USING ERRCODE = '42501'; END $$;

CREATE TRIGGER order_amendments_no_change
    BEFORE UPDATE OR DELETE ON order_amendments
    FOR EACH ROW EXECUTE FUNCTION order_amendments_are_append_only();

{_tenant_policies()}

INSERT INTO tenant_order_counters (tenant_id, last_number)
    SELECT id, 1000 FROM tenants ON CONFLICT DO NOTHING;
"""


def _grants(role: str) -> str:
    return f"""
GRANT SELECT, INSERT, UPDATE, DELETE ON customers, orders, order_lines TO {role};
GRANT SELECT, INSERT, UPDATE ON tenant_order_counters TO {role};
GRANT SELECT, INSERT ON order_amendments TO {role};
"""


DROP = f"""
DROP TRIGGER IF EXISTS order_amendments_no_change ON order_amendments;
DROP FUNCTION IF EXISTS order_amendments_are_append_only();
DROP TABLE IF EXISTS {", ".join(reversed(TABLES))};
"""


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql(SCHEMA)
    bind.exec_driver_sql(_grants(_app_role()))


def downgrade() -> None:
    op.get_bind().exec_driver_sql(DROP)
