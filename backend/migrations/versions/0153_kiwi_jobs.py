"""Kiwi Services, step 2: the customer job queue for the Spark's customer worker (kiwi_jobs). Additive only; nothing is queued
until a Kiwi AI service is switched to preview in Admin and the worker is online with a passing security report.

Revision ID: 0153_kiwi_jobs
Revises: 0152_kiwi_services
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0153_kiwi_jobs'
down_revision: str | None = '0152_kiwi_services'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "kiwi_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("service", sa.String(16), nullable=False),
        sa.Column("member_id", sa.Integer(), sa.ForeignKey("members.id", ondelete="SET NULL"), nullable=True),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("input", sa.JSON(), nullable=True),
        sa.Column("output", sa.Text(), nullable=True),
        sa.Column("file", sa.LargeBinary(), nullable=True),
        sa.Column("file_mime", sa.String(32), nullable=False, server_default=""),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("worker_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status_msg_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("leased_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("wiped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("queue_ms", sa.Integer(), nullable=True),
        sa.Column("run_ms", sa.Integer(), nullable=True),
        sa.Column("total_ms", sa.Integer(), nullable=True),
        sa.Column("gpu_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("model", sa.String(64), nullable=False, server_default=""),
        sa.Column("error", sa.String(32), nullable=False, server_default=""),
        sa.Column("cost_usd", sa.Float(), nullable=True),
    )
    op.create_index("ix_kiwi_jobs_status_kind_created", "kiwi_jobs", ["status", "kind", "created_at"])
    op.create_index("ix_kiwi_jobs_user_kind_status", "kiwi_jobs", ["tg_user_id", "kind", "status"])
    op.create_index("ix_kiwi_jobs_created", "kiwi_jobs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_kiwi_jobs_created", table_name="kiwi_jobs")
    op.drop_index("ix_kiwi_jobs_user_kind_status", table_name="kiwi_jobs")
    op.drop_index("ix_kiwi_jobs_status_kind_created", table_name="kiwi_jobs")
    op.drop_table("kiwi_jobs")
