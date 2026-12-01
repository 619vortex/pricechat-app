"""Kiwi Reconnect (2026-12-01, app/community/reconnect.py). Additive only: kr_settings, kr_optouts, kr_member_status, kr_tags.

Numbered 0140 because 0131-0139 are taken by the Intelligence Radar branch (owner/feat/intel-radar: radar 0131-0136, Research Desk and
quality work 0137-0139). May need renumbering when the release candidate is assembled. It sits on 0130 here; if the radar
merges first, set down_revision to the radar branch's last revision before deploying.

Revision ID: 0140_kiwi_reconnect
Revises: 0130_terminal_findings
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0140_kiwi_reconnect'
down_revision: str | None = '0130_terminal_findings'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts() -> list[sa.Column]:
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    op.create_table(
        "kr_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("paused", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="Asia/Dubai"),
        sa.Column("windows", sa.String(length=64), nullable=False, server_default="11:00-14:00,18:00-22:00"),
        sa.Column("min_messages", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("inactive_days", sa.Integer(), nullable=False, server_default="14"),
        sa.Column("max_inactive_days", sa.Integer(), nullable=False, server_default="180"),
        sa.Column("cooldown_days", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("return_messages", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("state", sa.JSON(), nullable=False),
    )
    op.create_table(
        "kr_optouts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("user_name", sa.String(length=128), nullable=True),
        sa.Column("via", sa.String(length=16), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="1"),
        *_ts(),
    )
    op.create_table(
        "kr_member_status",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        *_ts(),
        sa.UniqueConstraint("chat_id", "user_id"),
    )
    op.create_table(
        "kr_tags",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("user_name", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("slot", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("picked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column("topic", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("template", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replied_to_tag", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("messages_7d", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("returned", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("opted_out", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
    )
    op.create_index("ix_kr_tags_user", "kr_tags", ["user_id", "picked_at"])


def downgrade() -> None:
    op.drop_index("ix_kr_tags_user", table_name="kr_tags")
    for t in ("kr_tags", "kr_member_status", "kr_optouts", "kr_settings"):
        op.drop_table(t)
