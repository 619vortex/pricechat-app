"""Group captcha (owner, 2026-12-26): people who joined the community and still have to tap "I'm human". Additive.

Revision ID: 0158_group_captcha
Revises: 0157_vortex_ai_brand
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0158_group_captcha'
down_revision: str | None = '0157_vortex_ai_brand'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "group_captchas",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(64), nullable=False, server_default=""),
        sa.Column("message_id", sa.BigInteger()),
        sa.Column("join_message_id", sa.BigInteger()),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("chat_id", "user_id", name="uq_group_captchas_chat_user"),
    )


def downgrade() -> None:
    op.drop_table("group_captchas")
