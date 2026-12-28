"""Inbound media, locations and contacts in the WhatsApp inbox (M3.5).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-28

Implements specs/005-whatsapp-inbox/media.md: eight more message types, the downloaded file of
a message and the type of a conversation's newest message.

Rollback: ``flask db downgrade 0007`` turns rows of the new types into ``text`` with their
caption (``[media]`` when empty) and drops the new columns. Downloaded files stay on disk.
"""

from __future__ import annotations

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

OLD_TYPES = "'text', 'template', 'order_confirmation'"
NEW_TYPES = (
    "'image', 'sticker', 'audio', 'video', 'document', 'location', 'contacts', 'unsupported'"
)

UPGRADE_SQL = f"""
ALTER TABLE whatsapp_messages
    DROP CONSTRAINT whatsapp_messages_message_type_check,
    DROP CONSTRAINT whatsapp_messages_body_check,
    ADD COLUMN media_id text CHECK (char_length(media_id) <= 160),
    ADD COLUMN media_status text
        CHECK (media_status IN ('pending', 'ready', 'failed', 'expired', 'too_large')),
    ADD COLUMN media_mime text CHECK (char_length(media_mime) <= 120),
    ADD COLUMN media_filename text CHECK (char_length(media_filename) <= 255),
    ADD COLUMN media_size integer,
    ADD COLUMN media_width integer,
    ADD COLUMN media_height integer,
    ADD COLUMN media_path text,
    ADD COLUMN media_attempts integer NOT NULL DEFAULT 0,
    ADD COLUMN media_claimed_at timestamptz,
    ADD COLUMN details jsonb,
    ADD CONSTRAINT whatsapp_messages_message_type_check
        CHECK (message_type IN ({OLD_TYPES}, {NEW_TYPES})),
    ADD CONSTRAINT whatsapp_messages_body_check
        CHECK (char_length(body) <= 4096 AND (body <> '' OR message_type IN ({NEW_TYPES}))),
    -- IS NOT DISTINCT FROM: a null status must not make the check pass as unknown.
    ADD CONSTRAINT whatsapp_messages_media_ready_check
        CHECK ((media_status IS NOT DISTINCT FROM 'ready') = (media_path IS NOT NULL));

ALTER TABLE whatsapp_conversations
    ADD COLUMN last_message_type text
        CHECK (last_message_type IN ({OLD_TYPES}, {NEW_TYPES}));
"""

DOWNGRADE_SQL = f"""
ALTER TABLE whatsapp_conversations DROP COLUMN last_message_type;

UPDATE whatsapp_messages
SET message_type = 'text', body = coalesce(nullif(body, ''), '[media]')
WHERE message_type IN ({NEW_TYPES});

ALTER TABLE whatsapp_messages
    DROP CONSTRAINT whatsapp_messages_media_ready_check,
    DROP CONSTRAINT whatsapp_messages_message_type_check,
    DROP CONSTRAINT whatsapp_messages_body_check,
    DROP COLUMN media_id,
    DROP COLUMN media_status,
    DROP COLUMN media_mime,
    DROP COLUMN media_filename,
    DROP COLUMN media_size,
    DROP COLUMN media_width,
    DROP COLUMN media_height,
    DROP COLUMN media_path,
    DROP COLUMN media_attempts,
    DROP COLUMN media_claimed_at,
    DROP COLUMN details,
    ADD CONSTRAINT whatsapp_messages_message_type_check CHECK (message_type IN ({OLD_TYPES})),
    ADD CONSTRAINT whatsapp_messages_body_check CHECK (char_length(body) BETWEEN 1 AND 4096);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(UPGRADE_SQL)


def downgrade() -> None:
    op.get_bind().exec_driver_sql(DOWNGRADE_SQL)
