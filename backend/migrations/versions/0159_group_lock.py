"""/underattack (owner, 2026-12-26): groups closed to new joiners until an admin sends /underattack again. Additive.

Revision ID: 0159_group_lock
Revises: 0158_group_captcha
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0159_group_lock'
down_revision: str | None = '0158_group_captcha'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "group_locks",
        sa.Column("chat_id", sa.BigInteger(), primary_key=True),
        sa.Column("by_user", sa.BigInteger()),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("group_locks")
