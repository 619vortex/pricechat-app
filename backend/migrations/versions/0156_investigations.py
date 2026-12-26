"""Persistent investigation state (owner, 2026-12-17, Milestone 1): inv_cases, inv_steps, inv_evidence, inv_drafts. Additive only; nothing
is written until the intel.investigate job is switched on (INTEL_INVESTIGATE, default off) or the local CLI runs against its own database.

Numbering (coordinator, 2026-12-17): 0154 = ops-hygiene's scheduler_lease, 0155 = data_sources, so this is 0156 and belongs after
0155_data_sources (re-chained onto 0155_data_sources at integration, owner/release/intel-m1).

Revision ID: 0156_investigations
Revises: 0155_data_sources
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0156_investigations'
down_revision: str | None = '0155_data_sources'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts() -> list[sa.Column]:
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    op.create_table(
        "inv_cases",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(160), nullable=False, unique=True),
        sa.Column("origin", sa.String(24), nullable=False),
        sa.Column("trigger", sa.JSON(), nullable=False),
        sa.Column("subject", sa.String(80), nullable=False),
        sa.Column("asset_class", sa.String(16), nullable=False),
        sa.Column("question", sa.String(300), nullable=False),
        sa.Column("status", sa.String(14), nullable=False),
        sa.Column("stage", sa.String(12), nullable=False),
        sa.Column("stages", sa.JSON(), nullable=False),
        sa.Column("hypotheses", sa.JSON(), nullable=False),
        sa.Column("catalyst", sa.JSON(), nullable=False),
        sa.Column("verdict", sa.String(14), nullable=False),
        sa.Column("confidence", sa.String(8), nullable=False),
        sa.Column("planner", sa.String(40), nullable=False),
        sa.Column("budget", sa.JSON(), nullable=False),
        sa.Column("finding", sa.JSON(), nullable=False),
        sa.Column("pending", sa.JSON(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("next_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("follow_up", sa.String(200), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("concluded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        *_ts(),
    )
    op.create_index("ix_inv_cases_status", "inv_cases", ["status", "next_at"])
    op.create_index("ix_inv_cases_opened", "inv_cases", ["opened_at"])
    op.create_table(
        "inv_steps",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("inv_cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("actor", sa.String(40), nullable=False),
        sa.Column("tool", sa.String(60), nullable=False),
        sa.Column("args", sa.JSON(), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("summary", sa.String(500), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("ms", sa.Integer(), nullable=False),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_inv_steps_case", "inv_steps", ["case_id", "n"])
    op.create_table(
        "inv_evidence",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("inv_cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("claim", sa.String(400), nullable=False),
        sa.Column("source_key", sa.String(40), nullable=False),
        sa.Column("url", sa.String(600), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("text", sa.String(80), nullable=False),
        sa.Column("recipe", sa.JSON(), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=True),
        sa.Column("recomputed", sa.Float(), nullable=True),
        sa.Column("why", sa.String(300), nullable=False),
        sa.Column("licence_class", sa.String(40), nullable=False),
    )
    op.create_index("ix_inv_evidence_case", "inv_evidence", ["case_id"])
    op.create_table(
        "inv_drafts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("inv_cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("headline", sa.String(300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("x_text", sa.Text(), nullable=False),
        sa.Column("writer", sa.String(40), nullable=False),
        sa.Column("numbers", sa.JSON(), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False),
        sa.Column("problems", sa.JSON(), nullable=False),
        sa.Column("originality", sa.Float(), nullable=False),
        sa.Column("band", sa.String(16), nullable=False),
        sa.Column("licence", sa.String(12), nullable=False),
        sa.Column("blocked_by", sa.JSON(), nullable=False),
        sa.Column("chart_png", sa.LargeBinary(), nullable=True),
        sa.Column("chart_meta", sa.JSON(), nullable=False),
        sa.Column("review", sa.String(10), nullable=False),
        sa.Column("review_reason", sa.String(500), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
    )
    op.create_index("ix_inv_drafts_case", "inv_drafts", ["case_id"])


def downgrade() -> None:
    op.drop_index("ix_inv_drafts_case", table_name="inv_drafts")
    op.drop_table("inv_drafts")
    op.drop_index("ix_inv_evidence_case", table_name="inv_evidence")
    op.drop_table("inv_evidence")
    op.drop_index("ix_inv_steps_case", table_name="inv_steps")
    op.drop_table("inv_steps")
    op.drop_index("ix_inv_cases_opened", table_name="inv_cases")
    op.drop_index("ix_inv_cases_status", table_name="inv_cases")
    op.drop_table("inv_cases")
