"""Reader learning (2026-12-03, app/newsdesk/readers.py). Additive only: nd_reader_readings (the owner's Telegram Statistics numbers per
channel post) and nd_reader_imports (each manual import, with an optional screenshot kept for transcribing).

Revision ID: 0148_reader_readings
Revises: 0147_tg_ai_consent
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0148_reader_readings'
down_revision: str | None = '0147_tg_ai_consent'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "nd_reader_readings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("views", sa.Integer(), nullable=False),
        sa.Column("forwards", sa.Integer(), nullable=True),
        sa.Column("reactions", sa.Integer(), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=12), nullable=False),
        sa.Column("import_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("message_id", "read_at", name="uq_nd_reader_readings_msg_at"),
    )
    op.create_index("ix_nd_reader_readings_msg", "nd_reader_readings", ["message_id"])
    op.create_table(
        "nd_reader_imports",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("stored", sa.Integer(), nullable=False),
        sa.Column("problems", sa.JSON(), nullable=False),
        sa.Column("shot", sa.LargeBinary(), nullable=True),
        sa.Column("shot_type", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("nd_reader_imports")
    op.drop_index("ix_nd_reader_readings_msg", table_name="nd_reader_readings")
    op.drop_table("nd_reader_readings")
