"""Terminal Intelligence Radar (owner, 2026-12-01, approved R1-R3; migration 0131, app/radar/). Terminal's persistent memory:

- rd_items: one compact record per thing Terminal saw (headline, source, link, time, sector, entities). Permitted metadata only: never an
  article's text or summary. Kept 180 days; the vector (nomic on the owner's PC, 256 dims, int8) is dropped after 30.
- rd_entities / rd_mentions: the normalised assets, companies, countries, institutions and themes, and where each was mentioned.
- rd_threads: one developing story across hours, days and weeks, with its state, timeline (its items) and a log of what changed.
- rd_narratives: themes that run across threads and days, with a confidence level, first discovery, latest development, the supporting
  evidence, and whether Terminal had it before the benchmark desks.
- rd_contradictions: two items in one thread that can't both be right, kept as confirmed or speculative (or dismissed).

Internal only: nothing in these tables is ever published.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin, UTCDateTime


class RdItem(IdMixin, TimestampMixin, Base):
    __tablename__ = "rd_items"
    __table_args__ = (Index("ix_rd_items_at", "at"), Index("ix_rd_items_thread", "thread_id", "at"))

    key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)  # story:<sha1 of link> | event:<id> | signal:<id> | finding:<id> | community:<id>
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # news | update | market | signal | finding | community
    lane: Mapped[str] = mapped_column(String(16), default="", nullable=False)  # filing, exchange, record, unexplained, rising ...
    source: Mapped[str] = mapped_column(String(60), default="", nullable=False)  # outlet or data source
    tier: Mapped[int] = mapped_column(Integer, default=2, nullable=False)  # 0 official / primary, 1 major outlet, 2 other, 3 unverified (X, community)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    url: Mapped[str | None] = mapped_column(String(500))
    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    sector: Mapped[str] = mapped_column(String(12), default="other", nullable=False)
    entities: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # entity keys, strongest first
    facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # small: pct, direction, hedged, ref ids
    vec: Mapped[str | None] = mapped_column(Text)  # int8 base64, 256 dims; dropped after 30 days
    vec_job: Mapped[int | None] = mapped_column(Integer)
    thread_id: Mapped[int | None] = mapped_column(Integer)


class RdEntity(IdMixin, TimestampMixin, Base):
    __tablename__ = "rd_entities"

    key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)  # type:canonical, e.g. asset:BTC, inst:Fed, country:Iran
    type: Mapped[str] = mapped_column(String(12), nullable=False)  # asset | company | country | inst | theme
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    first_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    mentions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class RdMention(IdMixin, Base):
    __tablename__ = "rd_mentions"
    __table_args__ = (UniqueConstraint("item_id", "entity_id", name="uq_rd_mentions_item_entity"), Index("ix_rd_mentions_entity", "entity_id", "at"))

    item_id: Mapped[int] = mapped_column(Integer, nullable=False)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class RdThread(IdMixin, TimestampMixin, Base):
    __tablename__ = "rd_threads"
    __table_args__ = (Index("ix_rd_threads_last", "last_at"),)

    title: Mapped[str] = mapped_column(String(300), nullable=False)  # the strongest source's headline so far
    state: Mapped[str] = mapped_column(String(12), default="emerging", nullable=False)  # emerging | developing | established | dormant
    sector: Mapped[str] = mapped_column(String(12), default="other", nullable=False)
    entities: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # top entity keys
    centroid: Mapped[str | None] = mapped_column(Text)  # mean of its item vectors (int8 base64)
    first_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    items_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sources_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # independent sources (outlets / data sources)
    lead: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {kind: first seen at} — which lane saw it first
    changes: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{at, item, what}] what really changed, newest last
    narrative_id: Mapped[int | None] = mapped_column(Integer)


class RdNarrative(IdMixin, TimestampMixin, Base):
    __tablename__ = "rd_narratives"
    __table_args__ = (Index("ix_rd_narratives_latest", "latest_at"),)

    key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)  # the entities that hold it together
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    thesis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    named_by: Mapped[str] = mapped_column(String(10), default="rules", nullable=False)  # rules | pc
    state: Mapped[str] = mapped_column(String(12), default="emerging", nullable=False)  # emerging | active | fading
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # 0..1
    level: Mapped[str] = mapped_column(String(8), default="low", nullable=False)  # low | medium | high
    entities: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    thread_ids: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    first_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)  # its earliest evidence
    discovered_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)  # when Terminal first identified it as a narrative
    latest_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    latest: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # the latest development {item, title, at, source, url}
    evidence: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{item, title, source, tier, kind, at, url}]
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # momentum, sources, days, kinds, confidence parts
    competitor: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # first benchmark post, ahead_min, outcome
    name_job: Mapped[int | None] = mapped_column(Integer)


class RdContradiction(IdMixin, TimestampMixin, Base):
    __tablename__ = "rd_contradictions"
    __table_args__ = (Index("ix_rd_contradictions_status", "status", "created_at"),)

    key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)  # <a item>:<b item>
    thread_id: Mapped[int | None] = mapped_column(Integer)
    a_item: Mapped[int] = mapped_column(Integer, nullable=False)
    b_item: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # figure | denial | price | direction
    # confirmed: both sides on the record (primary / major outlets, not hedged) and checked (measured data or the PC's judgement, or the owner)
    # speculative: a side is hedged, anonymous, a rumour or an unverified source, or the check was unsure
    # pending: waiting for the PC's check | dismissed: compatible after all
    status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # what conflicts, both sides' words and figures, why the status
    judge_job: Mapped[int | None] = mapped_column(Integer)
    decided_by: Mapped[str] = mapped_column(String(12), default="", nullable=False)  # rules | pc | owner


class RdClaim(IdMixin, TimestampMixin, Base):
    """R4 (owner, 2026-12-01): a measurable public claim, prediction or promise, where it was first reported, its deadline, what happened
    after, and its outcome. The source's headline, outlet, link and date are copied here, so the record survives the 180-day archive.

    status: open (deadline ahead, or no evidence yet) | fulfilled | partially_fulfilled | contradicted | overdue (the deadline passed with no
    evidence either way, under 30 days ago) | unresolved (still no evidence 30 days after the deadline, or none within 180 days without one) |
    dismissed (not a claim: the owner's call). An outcome says what happened, never why: an incorrect prediction is not dishonesty."""

    __tablename__ = "rd_claims"
    __table_args__ = (Index("ix_rd_claims_status", "status", "deadline"), Index("ix_rd_claims_speaker", "speaker_key", "made_at"))

    key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)  # <source item key>:<n>
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # prediction | promise | target | guidance
    speaker: Mapped[str] = mapped_column(String(120), nullable=False)  # as named in the source
    speaker_key: Mapped[str] = mapped_column(String(80), nullable=False)  # an entity key (inst:Fed, company:Tesla) or person:<Name>
    claim: Mapped[str] = mapped_column(String(300), nullable=False)  # what was claimed, in the source's words where possible
    subject: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # entity keys it is about
    asset: Mapped[str | None] = mapped_column(String(16))  # a measured instrument (BTC, GOLD, NVDA ...) when it is a price claim
    comparator: Mapped[str] = mapped_column(String(10), default="happens", nullable=False)  # at_least | at_most | happens
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(12), default="", nullable=False)
    deadline: Mapped[datetime | None] = mapped_column(UTCDateTime())
    deadline_text: Mapped[str] = mapped_column(String(60), default="", nullable=False)  # as said: "by the end of 2026"
    made_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    source: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {item, key, title, name, url, tier, at}
    hedged: Mapped[bool] = mapped_column(default=False, nullable=False)
    extracted_by: Mapped[str] = mapped_column(String(8), default="rules", nullable=False)  # rules | pc
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    resolution: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # how, by whom (rules | pc | owner), measured figures, why
    evidence: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{item, key, title, source, url, tier, at, role}]
    baseline: Mapped[float | None] = mapped_column(Float)  # the measured price when it was made (price claims)
    judge_job: Mapped[int | None] = mapped_column(Integer)
    finding_id: Mapped[int | None] = mapped_column(Integer)
    significant: Mapped[bool] = mapped_column(default=False, nullable=False)



class RdEarly(IdMixin, TimestampMixin, Base):
    """R5 (owner, 2026-12-01): an early signal (an emerging theme, a cluster of announcements, an accelerating community discussion, a change
    in narrative momentum) found before widespread media coverage, and what happened next: useful (major outlets, a benchmark desk, a
    narrative or an unusual move followed within seven days, with the lead time) or noise. Internal: never published."""

    __tablename__ = "rd_early"
    __table_args__ = (Index("ix_rd_early_status", "status", "detected_at"), Index("ix_rd_early_subject", "kind", "subject_key", "detected_at"))

    key: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)  # theme | cluster | community | momentum
    subject: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # entity keys
    subject_key: Mapped[str] = mapped_column(String(160), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    why: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    detected_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    first_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # its earliest evidence
    strength: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # counts, baseline, ratio, venues
    coverage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # major-outlet coverage at detection
    evidence: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{item, key, title, source, tier, kind, at}]
    status: Mapped[str] = mapped_column(String(10), default="watching", nullable=False)  # watching | useful | noise | dismissed
    settled_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    outcome: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # what came next, reasons, lead_min
    narrative_id: Mapped[int | None] = mapped_column(Integer)



class RdViral(IdMixin, TimestampMixin, Base):
    """R6 (owner, 2026-12-01): a post on X the Viral Radar is following: its engagement over time (snapshots), how it ranks (velocity,
    relative account performance, financial relevance, originality, discussion), what kind of post it is (news, opinion, prediction,
    rumour), whether an on-the-record source backs it (virality never does), the narrative it belongs to, and an internal news draft with
    attribution. Kept 30 days. Never published."""

    __tablename__ = "rd_viral"
    __table_args__ = (Index("ix_rd_viral_seen", "last_seen"), Index("ix_rd_viral_score", "score"))

    post_id: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    handle: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    author_id: Mapped[str | None] = mapped_column(String(32))
    followers: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(String(300), nullable=False)
    url: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    posted_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    source: Mapped[str] = mapped_column(String(12), default="watchlist", nullable=False)  # watchlist | social | discovery
    tier: Mapped[str] = mapped_column(String(2), default="", nullable=False)  # the watchlist's A / B / C
    sector: Mapped[str] = mapped_column(String(12), default="other", nullable=False)
    entities: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    cashtags: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    quoted_id: Mapped[str | None] = mapped_column(String(32))
    snapshots: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [[iso, likes, reposts, replies, quotes, views]]
    scores: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    kind: Mapped[str] = mapped_column(String(12), default="unclassified", nullable=False)  # news | opinion | prediction | rumour
    story: Mapped[str | None] = mapped_column(String(300))
    claims: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    verification: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # verified | unverified | disputed | pending
    narrative_id: Mapped[int | None] = mapped_column(Integer)
    thread_id: Mapped[int | None] = mapped_column(Integer)
    draft: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    pc_job: Mapped[int | None] = mapped_column(Integer)
    read_by: Mapped[str | None] = mapped_column(String(8))  # pc, once the PC has read it



class RdEdge(IdMixin, TimestampMixin, Base):
    """R7 (owner, 2026-12-01): a relationship in the financial knowledge graph between two entities (a < b): how many times and in what way
    they were connected (named together in a report, in one story, in one narrative, one making a claim about the other), since when, and
    a few examples to show the evidence."""

    __tablename__ = "rd_edges"
    __table_args__ = (UniqueConstraint("a", "b", name="uq_rd_edges_pair"), Index("ix_rd_edges_a", "a", "weight"), Index("ix_rd_edges_b", "b", "weight"))

    a: Mapped[str] = mapped_column(String(80), nullable=False)
    b: Mapped[str] = mapped_column(String(80), nullable=False)
    weight: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    kinds: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # comention | thread | narrative | claim: count
    first_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    examples: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)



class RdCatalyst(IdMixin, TimestampMixin, Base):
    """R8 (owner, 2026-12-01): an upcoming financial event (an FOMC decision, a BEA release, a regulatory or promised deadline, a dated
    exchange event, a reported earnings date), where it came from (official or not), the narratives it touches, what was expected and,
    once it has happened, what followed."""

    __tablename__ = "rd_catalysts"
    __table_args__ = (Index("ix_rd_catalysts_at", "at"),)

    key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="economic", nullable=False)  # central_bank | economic | regulatory | deadline | crypto | earnings
    title: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    source: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(500))
    official: Mapped[bool] = mapped_column(default=False, nullable=False)
    entities: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    narrative_ids: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    expectation: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    outcome: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="upcoming", nullable=False)  # upcoming | done
    claim_id: Mapped[int | None] = mapped_column(Integer)


class RdResearch(IdMixin, TimestampMixin, Base):
    """Research Desk (owner, 2026-12-01): an important unanswered question, opened from what the radar already holds (a pending
    contradiction, a valuable single-source report, an unverified viral claim, a claim near its deadline, an early signal, a narrative without
    a primary source), investigated in Terminal's own memory and permitted sources, and kept under watch until answered.

    status: investigating | answered (supported, contradicted or mixed, with a confidence) | unanswered (no decisive evidence in 7 days; still
    watched for 30 days and reopened by new evidence) | dismissed (the owner's call). Nothing here publishes: a strong answer becomes a
    pending Finding (kind research) for the owner to approve."""

    __tablename__ = "rd_research"
    __table_args__ = (Index("ix_rd_research_status", "status", "opened_at"),)

    key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)  # origin:<id>
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # confirm | resolve | verify | deadline | signal | evidence
    question: Mapped[str] = mapped_column(String(300), nullable=False)
    claim: Mapped[str] = mapped_column(String(300), default="", nullable=False)  # the statement under test, as reported
    subject: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # entity keys
    origin: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    value: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # value to traders when opened (app/radar/value)
    status: Mapped[str] = mapped_column(String(14), default="investigating", nullable=False)
    verdict: Mapped[str] = mapped_column(String(14), default="", nullable=False)  # supported | contradicted | mixed | ""
    confidence: Mapped[str] = mapped_column(String(8), default="", nullable=False)  # low | medium | high
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    answered_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    evidence: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{item, title, source, tier, at, url, role, why}]
    history: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # earlier related events [{title, at, source, url, why}]
    log: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)  # [{at, what}] discoveries, status changes
    report: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # {headline, answer, unknowns, written_by}
    gap: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)  # benchmark coverage: {covered, by, at}
    pc_job: Mapped[int | None] = mapped_column(Integer)
    finding_id: Mapped[int | None] = mapped_column(Integer)
