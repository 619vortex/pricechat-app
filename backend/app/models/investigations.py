"""Persistent investigation state (owner, 2026-12-17, foundation piece 2; migration 0156_investigations).

One case per thing being explained (an anomaly a detector or the market lane saw), the append-only trail of every think / tool step, the
evidence the tools returned (each number with the recipe that recomputes it), and the drafts made from verified evidence. The Research
Desk's vocabulary (rd_research: verdict supported | contradicted | mixed, confidence low | medium | high, origin) is kept so Radar answers
can be carried over as origin="radar" rows; rd_research itself stays untouched (its questions are about stored feed items, it has no step
trail, no budgets and no resume point, so it is not widened in place).

Nothing here publishes: a draft's review state only records the owner's feedback (LEARN).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime

CASE_STATUSES = ("open", "investigating", "concluded", "verified", "rejected", "stale")
STAGES = ("observe", "detect", "investigate", "connect", "verify", "rank", "create", "publish", "learn")


class InvCase(IdMixin, TimestampMixin, Base):
    __tablename__ = "inv_cases"
    __table_args__ = (Index("ix_inv_cases_status", "status", "next_at"), Index("ix_inv_cases_opened", "opened_at"))

    key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)  # dedup: "<kind>:<subject>:<window day/hour>:<up|down>"
    origin: Mapped[str] = mapped_column(String(24), default="detector", nullable=False)  # detector | lane | radar | owner | replay
    trigger: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {kind, detector, ref, at, start, t_move, pct, cls, ...}
    subject: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    asset_class: Mapped[str] = mapped_column(String(16), default="macro", nullable=False)  # resolver class: fx_eur, oil, crypto, stock...
    question: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(14), default="open", nullable=False)
    stage: Mapped[str] = mapped_column(String(12), default="detect", nullable=False)  # the loop stage reached (STAGES)
    stages: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # stage -> {at, note}
    hypotheses: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{n, text, status, evidence: [ids]}]
    catalyst: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # catalyst.Resolver shape + "evidence_id"
    verdict: Mapped[str] = mapped_column(String(14), default="", nullable=False)  # supported | contradicted | mixed | ""
    confidence: Mapped[str] = mapped_column(String(8), default="", nullable=False)
    planner: Mapped[str] = mapped_column(String(40), default="", nullable=False)  # deterministic | llm:<model> | llm->deterministic
    budget: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {steps_max, tools_max, seconds_max, tokens_max, ...used}
    finding: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # the detector's Finding (growth.findings) as a dict
    pending: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {think_job: id} while a worker thinks (resume point)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # RANK
    next_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # when the runner should look at it again (follow-up)
    follow_up: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    concluded_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    error: Mapped[str | None] = mapped_column(Text)


class InvStep(IdMixin, Base):
    """Append-only: the audit trail and the resume point. kind think | tool | rule | owner."""

    __tablename__ = "inv_steps"
    __table_args__ = (Index("ix_inv_steps_case", "case_id", "n"),)

    case_id: Mapped[int] = mapped_column(Integer, ForeignKey("inv_cases.id", ondelete="CASCADE"), nullable=False)
    n: Mapped[int] = mapped_column(Integer, nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    actor: Mapped[str] = mapped_column(String(40), default="", nullable=False)  # deterministic | llm:<model> | resolver | verifier
    tool: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    args: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # secrets never stored (keys are redacted)
    ok: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    summary: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # compact: rows_count, url, first/last rows
    ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)


class InvEvidence(IdMixin, Base):
    __tablename__ = "inv_evidence"
    __table_args__ = (Index("ix_inv_evidence_case", "case_id"),)

    case_id: Mapped[int] = mapped_column(Integer, ForeignKey("inv_cases.id", ondelete="CASCADE"), nullable=False)
    step_id: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # number | release | filing | series | lead
    role: Mapped[str] = mapped_column(String(10), default="context", nullable=False)  # catalyst | supports | refutes | context | lead
    claim: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    source_key: Mapped[str] = mapped_column(String(40), default="", nullable=False)  # registry name (growth.sources)
    url: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # the release / observation time
    fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    value: Mapped[float | None] = mapped_column(Float)
    text: Mapped[str] = mapped_column(String(80), default="", nullable=False)  # the number as it would be written
    recipe: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # growth.factcheck recipe
    verified: Mapped[bool | None] = mapped_column(Boolean)  # None = not checked yet
    recomputed: Mapped[float | None] = mapped_column(Float)
    why: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    licence_class: Mapped[str] = mapped_column(String(40), default="", nullable=False)  # growth.sources.status at the time


class InvDraft(IdMixin, TimestampMixin, Base):
    """Made only from verified evidence: the template writer fills numbers from evidence; a model may only re-word (no new numbers)."""

    __tablename__ = "inv_drafts"
    __table_args__ = (Index("ix_inv_drafts_case", "case_id"),)

    case_id: Mapped[int] = mapped_column(Integer, ForeignKey("inv_cases.id", ondelete="CASCADE"), nullable=False)
    headline: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    x_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    writer: Mapped[str] = mapped_column(String(40), default="template", nullable=False)  # template | template+llm:<model>
    numbers: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # factcheck rows for every figure in the text
    verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    problems: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    originality: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    band: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    licence: Mapped[str] = mapped_column(String(12), default="blocked", nullable=False)  # publishable | blocked
    blocked_by: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    chart_png: Mapped[bytes | None] = mapped_column(LargeBinary)
    chart_meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    review: Mapped[str] = mapped_column(String(10), default="pending", nullable=False)  # pending | good | rejected (feedback only)
    review_reason: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
