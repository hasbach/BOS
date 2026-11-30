"""WhatsApp Cloud API inbox: store connections, conversations, and messages (M3.5).

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-30

Implements specs/005-whatsapp-inbox/data-model.md. All tables enforce row-level security
with ``tenant_isolation`` and composite foreign keys ``(tenant_id, id)``.

Rollback: ``flask db downgrade 0005`` drops all three M3.5 tables.
"""

from __future__ import annotations

import os
import re

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TABLES = (
    "whatsapp_connections",
    "whatsapp_conversations",
    "whatsapp_messages",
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
CREATE TABLE whatsapp_connections (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    store_id uuid NOT NULL,
    phone_number_id text CHECK (char_length(phone_number_id) <= 80),
    waba_id text CHECK (char_length(waba_id) <= 80),
    display_phone text CHECK (char_length(display_phone) <= 32),
    access_token_encrypted text,
    webhook_verify_token text CHECK (char_length(webhook_verify_token) <= 120),
    coexistence_status text NOT NULL DEFAULT 'pending'
        CHECK (coexistence_status IN ('pending', 'eligible', 'not_eligible', 'connected')),
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, store_id),
    FOREIGN KEY (tenant_id, store_id) REFERENCES stores (tenant_id, id)
);

CREATE TABLE whatsapp_conversations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    store_id uuid NOT NULL,
    customer_id uuid,
    customer_phone text NOT NULL CHECK (char_length(customer_phone) BETWEEN 1 AND 32),
    customer_name text CHECK (char_length(customer_name) <= 120),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    last_inbound_at timestamptz,
    last_message_at timestamptz NOT NULL DEFAULT now(),
    last_message_preview text CHECK (char_length(last_message_preview) <= 200),
    unread_count integer NOT NULL DEFAULT 0 CHECK (unread_count >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, store_id, customer_phone),
    FOREIGN KEY (tenant_id, store_id) REFERENCES stores (tenant_id, id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customers (tenant_id, id)
);
CREATE INDEX whatsapp_conversations_recent_idx
    ON whatsapp_conversations (tenant_id, last_message_at DESC);

CREATE TABLE whatsapp_messages (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    conversation_id uuid NOT NULL,
    direction text NOT NULL CHECK (direction IN ('inbound', 'outbound')),
    message_type text NOT NULL DEFAULT 'text'
        CHECK (message_type IN ('text', 'template', 'order_confirmation')),
    body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 4096),
    template_name text CHECK (char_length(template_name) <= 120),
    external_message_id text CHECK (char_length(external_message_id) <= 160),
    delivery_status text NOT NULL DEFAULT 'sent'
        CHECK (delivery_status IN ('received', 'queued', 'sent', 'delivered', 'read', 'failed')),
    error_message text CHECK (char_length(error_message) <= 500),
    order_id uuid,
    sent_by_user_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, conversation_id)
        REFERENCES whatsapp_conversations (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, order_id) REFERENCES orders (tenant_id, id),
    FOREIGN KEY (tenant_id, sent_by_user_id) REFERENCES users (tenant_id, id)
);
CREATE UNIQUE INDEX whatsapp_messages_external_id_uq
    ON whatsapp_messages (tenant_id, external_message_id)
    WHERE external_message_id IS NOT NULL;
CREATE INDEX whatsapp_messages_conv_created_idx
    ON whatsapp_messages (tenant_id, conversation_id, created_at ASC);

-- Lookup helper for public Meta Cloud API webhooks (finds tenant/store by phone_number_id).
CREATE FUNCTION whatsapp_lookup_connection(p_phone_number_id text)
RETURNS TABLE(tenant_id uuid, store_id uuid, webhook_verify_token text)
LANGUAGE sql SECURITY DEFINER SET search_path = public
AS $$
    SELECT tenant_id, store_id, webhook_verify_token
    FROM whatsapp_connections
    WHERE phone_number_id = p_phone_number_id AND is_active = true
    LIMIT 1;
$$;

CREATE FUNCTION whatsapp_verify_token_exists(p_token text)
RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = public
AS $$
    SELECT EXISTS(
        SELECT 1 FROM whatsapp_connections
        WHERE webhook_verify_token = p_token AND is_active = true
    );
$$;

{_tenant_policies()}
"""


def _grants(role: str) -> str:
    return f"""
GRANT SELECT, INSERT, UPDATE, DELETE ON whatsapp_connections, whatsapp_conversations,
    whatsapp_messages TO {role};
GRANT EXECUTE ON FUNCTION whatsapp_lookup_connection(text) TO {role};
GRANT EXECUTE ON FUNCTION whatsapp_verify_token_exists(text) TO {role};
"""


DROP = f"""
DROP FUNCTION IF EXISTS whatsapp_verify_token_exists(text);
DROP FUNCTION IF EXISTS whatsapp_lookup_connection(text);
DROP TABLE IF EXISTS {", ".join(reversed(TABLES))};
"""


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql(SCHEMA)
    bind.exec_driver_sql(_grants(_app_role()))


def downgrade() -> None:
    op.get_bind().exec_driver_sql(DROP)
