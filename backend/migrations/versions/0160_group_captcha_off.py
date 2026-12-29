"""/captcha (owner, 2026-12-26): an admin turns the group captcha off and on again. Additive.

Revision ID: 0160_group_captcha_off
Revises: 0159_group_lock
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0160_group_captcha_off'
down_revision: str | None = '0159_group_lock'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "group_captcha_off",
        sa.Column("chat_id", sa.BigInteger(), primary_key=True),
        sa.Column("by_user", sa.BigInteger()),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("group_captcha_off")
