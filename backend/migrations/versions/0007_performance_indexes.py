"""Performance indexes for hot query paths and background maintenance cleanup.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-09

Adds covering, partial, composite, and trigram indexes across M0-M3.5 tables to eliminate
sequential scans on catalog search, inventory balances, WhatsApp webhook/inbox lookups,
order search/packing/reporting, audit pagination, fulfillment/settlements, and periodic
cleanup jobs.

Rollback: ``flask db downgrade 0006`` drops all indexes created here without touching data.
"""

from __future__ import annotations

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

# Ordered list of (index_name, index_definition_after_ON).
INDEXES: tuple[tuple[str, str], ...] = (
    # Inventory balances
    (
        "stock_balances_tenant_item_idx",
        "stock_balances (tenant_id, inventory_item_id) INCLUDE (on_hand, allocated)",
    ),
    # WhatsApp webhook and inbox lookups
    (
        "whatsapp_connections_phone_number_id_idx",
        "whatsapp_connections (phone_number_id) WHERE is_active",
    ),
    (
        "whatsapp_connections_verify_token_idx",
        "whatsapp_connections (webhook_verify_token) WHERE is_active",
    ),
    (
        "whatsapp_conversations_tenant_store_last_idx",
        "whatsapp_conversations (tenant_id, store_id, last_message_at DESC)",
    ),
    # Order search, packing queue, customer history, and reporting
    (
        "orders_number_trgm_idx",
        "orders USING gin (lower(order_number) gin_trgm_ops)",
    ),
    (
        "orders_customer_name_trgm_idx",
        "orders USING gin (lower(coalesce(customer_name, '')) gin_trgm_ops)",
    ),
    (
        "orders_customer_phone_trgm_idx",
        "orders USING gin (lower(coalesce(customer_phone, '')) gin_trgm_ops)",
    ),
    (
        "orders_packing_queue_idx",
        "orders (tenant_id, confirmed_at ASC NULLS LAST, created_at ASC) "
        "WHERE sales_status = 'confirmed' "
        "AND fulfillment_status IN ('pending_pick', 'picking', 'exception')",
    ),
    (
        "orders_tenant_customer_idx",
        "orders (tenant_id, customer_id) WHERE customer_id IS NOT NULL",
    ),
    (
        "orders_tenant_source_store_created_idx",
        "orders (tenant_id, source_store_id, created_at DESC)",
    ),
    (
        "orders_tenant_currency_sales_idx",
        "orders (tenant_id, currency, sales_status) WHERE sales_status <> 'draft'",
    ),
    # Customers and catalog
    (
        "customers_tenant_updated_idx",
        "customers (tenant_id, updated_at DESC, id DESC)",
    ),
    (
        "products_tenant_status_created_idx",
        "products (tenant_id, status, created_at DESC, id DESC)",
    ),
    (
        "product_photos_main_idx",
        "product_photos (tenant_id, product_id, position) INCLUDE (id)",
    ),
    (
        "product_photos_staged_exp_idx",
        "product_photos (tenant_id, staged_expires_at) WHERE product_id IS NULL",
    ),
    (
        "variants_tenant_photo_idx",
        "variants (tenant_id, photo_id) WHERE photo_id IS NOT NULL",
    ),
    # Packing
    (
        "pick_task_lines_tenant_order_line_idx",
        "pick_task_lines (tenant_id, order_line_id)",
    ),
    # Audit history pagination and filters
    (
        "audit_entries_tenant_at_id_idx",
        "audit_entries (tenant_id, at DESC, id DESC)",
    ),
    (
        "audit_entries_tenant_event_at_id_idx",
        "audit_entries (tenant_id, event, at DESC, id DESC)",
    ),
    (
        "audit_entries_tenant_actor_at_id_idx",
        "audit_entries (tenant_id, actor_id, at DESC, id DESC) WHERE actor_id IS NOT NULL",
    ),
    # Shipments, returns, and COD settlements
    (
        "shipments_tenant_dispatched_idx",
        "shipments (tenant_id, dispatched_at DESC)",
    ),
    (
        "shipments_tenant_status_dispatched_idx",
        "shipments (tenant_id, status, dispatched_at DESC)",
    ),
    (
        "order_returns_tenant_status_created_idx",
        "order_returns (tenant_id, status, created_at DESC)",
    ),
    (
        "settlement_entries_tenant_created_idx",
        "settlement_entries (tenant_id, created_at DESC)",
    ),
    (
        "settlement_entries_tenant_currency_courier_idx",
        "settlement_entries (tenant_id, currency, courier_id) INCLUDE (kind, amount)",
    ),
    # Maintenance cleanup jobs
    (
        "sessions_idle_exp_idx",
        "sessions (idle_expires_at)",
    ),
    (
        "sessions_abs_exp_idx",
        "sessions (absolute_expires_at)",
    ),
    (
        "sessions_revoked_idx",
        "sessions (revoked_at) WHERE revoked_at IS NOT NULL",
    ),
    (
        "login_attempts_at_idx",
        "login_attempts (at)",
    ),
    (
        "idempotency_keys_created_idx",
        "idempotency_keys (created_at)",
    ),
    (
        "password_resets_expires_idx",
        "password_resets (expires_at)",
    ),
    (
        "invitations_pending_exp_idx",
        "invitations (expires_at) WHERE status = 'pending'",
    ),
    (
        "import_batches_exp_idx",
        "import_batches (expires_at) WHERE status IN ('previewed', 'failed')",
    ),
)

UPGRADE_SQL = "\n".join(
    f"CREATE INDEX IF NOT EXISTS {name} ON {definition};" for name, definition in INDEXES
)

DOWNGRADE_SQL = "\n".join(f"DROP INDEX IF EXISTS {name};" for name, _ in reversed(INDEXES))


def upgrade() -> None:
    op.get_bind().exec_driver_sql(UPGRADE_SQL)


def downgrade() -> None:
    op.get_bind().exec_driver_sql(DOWNGRADE_SQL)
