"""Admin › Price Chat Terminal. Owner only (admin_guard: nothing here is on the public list)."""

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field
from sqlalchemy import select

from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.db.base import utcnow
from app.models.trending import TtTopic
from app.services.agent_service import get_agent_config
from app.terminal import feed

router = APIRouter(prefix="/terminal", tags=["terminal"])


def _part(fn: Any) -> Any:
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - one part failing never blanks the page
        return {"error": type(e).__name__}


@router.get("/validation")
def validation_progress(db: DbSession) -> dict[str, Any]:
    """Settings › Validation (owner, 2026-11-19): the 30-candidate validation round (candidates judged, pictures audited, flags, the report),
    the owner's feedback, story memory and leads, and how posts performed."""
    from app.newsdesk import feedback, memory, performance, validation

    return {**validation.progress(db), "feedback": _part(lambda: feedback.summary(db)),
            "memory": _part(lambda: memory.summary(db)), "performance": _part(lambda: performance.measure(db))}


class FeedbackInput(StrictInput):
    target: str = Field(..., pattern=r"^(event|topic):\d{1,10}$")
    verdict: Literal["great", "boring", "wrong_image", "missed"]
    note: str = Field("", max_length=500)


@router.post("/feedback")
def give_feedback(payload: FeedbackInput, db: DbSession) -> dict[str, Any]:
    """One click: Great / Boring / Wrong image / Missed story, stored against the event or topic with what was decided and published."""
    from app.newsdesk import feedback

    try:
        return feedback.give(db, payload.target, payload.verdict, payload.note)
    except feedback.FeedbackError as e:
        raise HTTPException(409, str(e)) from None


@router.get("/insight")
def insight(db: DbSession, target: str = Query(..., pattern=r"^(event|topic):\d{1,10}$")) -> dict[str, Any]:
    """The story panel's extras: the owner's feedback, the story so far across every lane, its X performance."""
    from app.newsdesk import feedback, memory, performance

    try:
        snap = feedback.snapshot(db, target)
    except feedback.FeedbackError as e:
        raise HTTPException(404, str(e)) from None
    return {"feedback": feedback.current(db, target)["verdicts"], "published": bool(snap.get("published")),
            "picture": bool((snap.get("picture") or {}).get("kind")), "memory": memory.story_of(db, str(snap.get("title") or "")),
            "performance": _part(lambda: performance.of_target(db, target))}


@router.get("")
def overview(db: DbSession, runtime: Runtime, hours: int = Query(24, ge=1, le=72)) -> dict[str, Any]:
    return feed.overview(db, runtime.settings, hours=hours)


def _topic(db: DbSession, topic_id: int) -> TtTopic:
    t = db.get(TtTopic, topic_id)
    if t is None:
        raise HTTPException(404, "No such story.")
    return t


@router.get("/stories/{topic_id}")
def story(topic_id: int, db: DbSession) -> dict[str, Any]:
    return feed.story_detail(db, _topic(db, topic_id))


@router.post("/stories/{topic_id}/hooks")
async def hooks(topic_id: int, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    t = _topic(db, topic_id)
    try:
        await feed.model_hooks(db, runtime.settings, t)
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    return feed.story_detail(db, t)


class DraftInput(StrictInput):
    text: str | None = Field(None, max_length=280)


@router.post("/stories/{topic_id}/draft")
async def draft(topic_id: int, payload: DraftInput, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    t = _topic(db, topic_id)
    try:
        await feed.draft(db, runtime.settings, t, payload.text)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return feed.story_detail(db, t)


@router.post("/stories/{topic_id}/publish")
async def publish(topic_id: int, payload: DraftInput, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    t = _topic(db, topic_id)
    try:
        result = await feed.publish_now(db, runtime.settings, runtime.x, get_agent_config(db).id, t, payload.text)
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    return {**result, "story": feed.story_detail(db, t)}


@router.get("/stories/{topic_id}/picture")
async def story_picture(topic_id: int, db: DbSession, fresh: bool = Query(False), thumb: bool = Query(False)) -> dict[str, Any]:
    """The picture a post of this story would carry, where it comes from, its licence and credit (reads only; sends nothing).
    `thumb`: a small JPEG for the feed's row (the same cached choice)."""
    from app.terminal import pictures

    t = _topic(db, topic_id)
    image, meta = await pictures.for_topic(db, t, utcnow(), fresh=fresh)
    return {**pictures.out(image, meta, thumb=thumb), **pictures.state(db, "topic", t)}


@router.get("/events/{event_id}/picture")
async def event_picture(event_id: int, db: DbSession, thumb: bool = Query(False)) -> dict[str, Any]:
    """A News Desk event's picture: what its post used (or will use), or that it goes as text only."""
    from app.models.newsdesk import NdEvent
    from app.terminal import pictures

    got = await pictures.for_event(db, event_id, utcnow())
    ev = db.get(NdEvent, event_id)
    if got is None or ev is None:
        raise HTTPException(404, "No such event.")
    return {**pictures.out(*got, thumb=thumb), **pictures.state(db, "event", ev)}


class RegenerateInput(StrictInput):
    reset: bool = False  # forget the owner's choices for this post (the Visual Editor chooses as before)


async def _regenerate(db: Any, kind: str, item_id: int, reset: bool) -> dict[str, Any]:
    from app.models.newsdesk import NdEvent
    from app.terminal import pictures

    try:
        got = await pictures.regenerate(db, kind, item_id, utcnow(), reset=reset)
    except pictures.AlreadySent as e:
        raise HTTPException(409, str(e)) from None
    if got is None:
        raise HTTPException(404, "No such story." if kind == "topic" else "No such event.")
    item = db.get(TtTopic, item_id) if kind == "topic" else db.get(NdEvent, item_id)
    return {**pictures.out(*got), **pictures.state(db, kind, item)}


@router.post("/events/{event_id}/picture/regenerate")
async def event_picture_regenerate(event_id: int, payload: RegenerateInput, db: DbSession) -> dict[str, Any]:
    """Regenerate (owner, 2026-12-01): a different eligible picture for a post not yet sent (same licence, relevance and vision gates as
    publishing), pinned on the event so it is the one Telegram and X publish; text only when none passes. 409 for a sent post."""
    return await _regenerate(db, "event", event_id, payload.reset)


@router.post("/stories/{topic_id}/picture/regenerate")
async def story_picture_regenerate(topic_id: int, payload: RegenerateInput, db: DbSession) -> dict[str, Any]:
    """Regenerate for a Terminal story: pinned on the story, used by the Terminal's Telegram button and Trending's X post."""
    return await _regenerate(db, "topic", topic_id, payload.reset)


class HeldInput(StrictInput):
    action: Literal["retry", "text", "skip"]


@router.post("/events/{event_id}/held")
def release_held(event_id: int, payload: HeldInput, db: DbSession) -> dict[str, Any]:
    """The owner's decision on a post held because it had no picture: look again, send the words alone, or skip it."""
    try:
        return feed.release_held(db, event_id, payload.action, utcnow())
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


class TelegramInput(StrictInput):
    text: str | None = Field(None, max_length=280)
    text_ok: bool = False  # the owner chose to send the words without a picture (never the default)


@router.post("/stories/{topic_id}/telegram")
async def telegram(topic_id: int, payload: TelegramInput, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    t = _topic(db, topic_id)
    try:
        result = await feed.publish_telegram(db, runtime.settings, t, payload.text, text_ok=payload.text_ok)
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    except Exception as e:  # noqa: BLE001 - Telegram not configured or unreachable: say so, nothing was sent
        raise HTTPException(409, f"Not sent: {e}") from None
    return {**result, "story": feed.story_detail(db, t)}


# --- the benchmark (owner, 2026-11-29: "an independent intelligence source"; app/terminal/benchmark) ---------------------------------


@router.get("/benchmark")
def benchmark_view(db: DbSession, runtime: Runtime, days: int = Query(7, ge=1, le=30)) -> dict[str, Any]:
    """Settings › Benchmark: competitor performance, missed opportunities, publishing speed, stories we broke first, leads, proposals."""
    from app.terminal import benchmark as bench

    return {"mode": runtime.settings.terminal_benchmark, **bench.dashboard(db, utcnow(), days)}


@router.get("/benchmark/head-to-head")
def benchmark_head_to_head(db: DbSession, days: int = Query(7, ge=1, le=30)) -> dict[str, Any]:
    """Benchmark > Head to head (2026-12-01): relevance to traders, radar speed, genuine exclusives and corrections, per desk and for us."""
    from app.radar import compete

    return compete.head_to_head(db, utcnow(), days)


class ProposalInput(StrictInput):
    decision: Literal["accepted", "rejected", "done", "open"]


@router.post("/benchmark/proposals/{proposal_id}")
def benchmark_proposal(proposal_id: str, payload: ProposalInput, db: DbSession) -> dict[str, Any]:
    """The owner's decision on one learning-loop proposal. Accepting keeps its baseline so the metric can be followed; nothing changes a
    rule by itself."""
    from app.terminal import benchmark as bench

    if not proposal_id.isalnum() or len(proposal_id) > 16:
        raise HTTPException(404, "No such proposal")
    view = bench.dashboard(db, utcnow(), 7)
    p = next((x for x in view["proposals"] if x["id"] == proposal_id), None)
    if p is None:
        raise HTTPException(404, "No such proposal")
    entry = bench.decide(db, proposal_id, payload.decision, utcnow(), baseline=p["baseline"] if payload.decision == "accepted" else None,
                         target=p["target"] if payload.decision == "accepted" else None)
    db.commit()
    return {"id": proposal_id, **entry}


@router.post("/benchmark/read")
async def benchmark_read(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Read the channels now (each at most once per interval) and re-judge. Refused while TERMINAL_BENCHMARK is off."""
    from app.terminal import benchmark as bench

    if runtime.settings.terminal_benchmark == "off":
        raise HTTPException(409, "TERMINAL_BENCHMARK is off")
    return await bench.tick(db, utcnow())


# --- the AI editor (owner, 2026-11-29; app/terminal/editor), shadow ----------------------------------------------------------------


@router.get("/editor")
def editor_view(db: DbSession, runtime: Runtime, days: int = Query(7, ge=1, le=30)) -> dict[str, Any]:
    """Settings › AI Editor: learning progress, coverage, accuracy, speed, lessons, the authority criteria and recent decisions."""
    from app.terminal import editor

    return editor.record(db, utcnow(), days, runtime.settings)


class EditorLabelInput(StrictInput):
    verdict: Literal["right", "wrong", "inaccurate"]
    note: str = Field("", max_length=300)


@router.get("/editor/live")
def editor_live(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """The Terminal's front page: what the AI editor is doing now (decisions, releases, primary signals) and its learning progress."""
    from app.terminal import editor

    return editor.live(db, utcnow(), runtime.settings)


@router.get("/ops")
def ops(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Is the Terminal running: the PC, its model, the last publication, the next one (app/terminal/ops.py)."""
    from app.terminal import ops as _ops

    return _ops.view(db, utcnow(), runtime.settings)


@router.get("/ops/detail")
def ops_detail(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """The detailed intelligence and performance report (radar, research, viral, pictures, readers, reconnect, predictions, battles, pulse,
    production jobs): the owner's daily Telegram message until 2026-12-27, now here (app/terminal/dailyops.detail). Read only."""
    from app.terminal import dailyops

    now = utcnow()
    return {"at": now.isoformat(), "text": dailyops.detail(db, now, runtime.settings)}


@router.get("/reports")
def reports(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Everything the owner's daily Telegram messages used to carry (owner, 2026-12-27: "Move technical logs, detailed statistics, research
    queues and diagnostic information into the existing dashboard"): today's executive report as sent, its numbers, the X growth detail and
    the alerts kept for the dashboard. The AI editor's report is in /terminal/editor (reports), the findings queue in /terminal/findings,
    the detailed ops report in /terminal/ops/detail. Read only."""
    from app import alerts
    from app.social import x_conversion
    from app.terminal import dailyops

    now, s = utcnow(), runtime.settings
    numbers = _part(lambda: dailyops.collect(db, now, s))

    def xg() -> dict[str, Any]:
        d = x_conversion.daily_summary(db, now)
        return {"summary": d, "text": x_conversion.daily_message(d)}

    return {"at": now.isoformat(), "mode": "executive" if alerts.executive(s) else "legacy",
            "executive": _part(lambda: dailyops.render(numbers, now)) if "error" not in numbers else numbers,
            "numbers": numbers, "x_growth": _part(xg), "alerts": _part(lambda: alerts.dashboard(db, now))}


@router.get("/radar")
def radar_view(db: DbSession) -> dict[str, Any]:
    """The Intelligence Radar at the bottom of the Terminal (owner, 2026-12-01): the last week of stories, primary signals, findings and
    community topics by sector and age, and the subjects that keep coming back (threads). Read only."""
    from app.terminal import radar

    return radar.view(db, utcnow())

@router.get("/radar/contact")
def radar_contact(db: DbSession, key: str = Query(..., max_length=80, pattern=r"^[a-z]+:[0-9a-f:]{1,60}$")) -> dict[str, Any]:
    """One radar contact opened: the original story, its sources, the timeline of its developing story, related developments, contradictions
    and its narrative."""
    from app.radar import view

    try:
        return view.contact(db, key, utcnow())
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/radar/narratives")
def radar_narratives(db: DbSession) -> dict[str, Any]:
    """Narratives with confidence, first discovery, latest development and evidence, and how often Terminal had them before the benchmark desks."""
    from app.radar import view

    return view.narratives_view(db, utcnow())


@router.get("/radar/contradictions")
def radar_contradictions(db: DbSession) -> dict[str, Any]:
    """Contradictions inside developing stories: confirmed, speculative, waiting for the PC's check, dismissed."""
    from app.radar import view

    return view.contradictions_view(db, utcnow())


class ContradictionInput(StrictInput):
    status: Literal["confirmed", "speculative", "dismissed"]
    note: str = Field("", max_length=300)


@router.post("/radar/contradictions/{contradiction_id}")
def radar_contradiction_decide(contradiction_id: int, payload: ContradictionInput, db: DbSession) -> dict[str, Any]:
    """The owner's call on a contradiction: it always wins over the rules and the PC."""
    from app.radar import contradictions, view

    try:
        c = contradictions.decide(db, contradiction_id, payload.status, payload.note, utcnow())
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    return view._contradiction(c, db)


@router.get("/radar/claims")
def radar_claims(db: DbSession) -> dict[str, Any]:
    """R4: measurable claims, predictions and promises: open (by deadline), overdue, settled, and speakers' track records."""
    from app.radar import view

    return view.claims_view(db, utcnow())


@router.get("/radar/speakers")
def radar_speaker(db: DbSession, key: str = Query(..., max_length=80, min_length=3)) -> dict[str, Any]:
    """One speaker's track record and every claim of theirs Terminal has followed."""
    from app.radar import view

    try:
        return view.speaker_view(db, key)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


class ClaimInput(StrictInput):
    status: Literal["fulfilled", "partially_fulfilled", "delayed", "cancelled", "contradicted", "overdue", "unresolved", "dismissed"]
    note: str = Field("", max_length=300)


@router.post("/radar/claims/{claim_id}")
def radar_claim_decide(claim_id: int, payload: ClaimInput, db: DbSession) -> dict[str, Any]:
    """The owner's call on a claim's outcome, or "dismissed" (not a claim). It always wins over the rules and the PC."""
    from app.radar import claims, view

    try:
        c = claims.decide(db, claim_id, payload.status, payload.note, utcnow())
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return view.claim_out(c)


@router.get("/radar/early")
def radar_early(db: DbSession) -> dict[str, Any]:
    """R5: early signals (emerging themes, clusters of announcements, accelerating community discussions, momentum changes) and whether
    each proved useful or noise, with each detector's precision and lead time."""
    from app.radar import early

    return early.view(db, utcnow())


class EarlyInput(StrictInput):
    status: Literal["useful", "noise", "dismissed"]
    note: str = Field("", max_length=300)


@router.post("/radar/early/{signal_id}")
def radar_early_decide(signal_id: int, payload: EarlyInput, db: DbSession) -> dict[str, Any]:
    """The owner's verdict on an early signal: it always wins."""
    from app.radar import early

    try:
        return early.out(early.decide(db, signal_id, payload.status, payload.note, utcnow()))
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/radar/viral")
def radar_viral(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """R6: the Viral Radar: trending price-related X posts, their engagement growth, emerging topics, news drafts (internal), and what X
    costs and covers now and under each discovery plan."""
    from app.radar import viral

    return viral.view(db, runtime.settings, utcnow())


@router.get("/radar/entities")
def radar_entities(db: DbSession, q: str = Query("", max_length=60)) -> dict[str, Any]:
    """R7: the knowledge graph's entities by recent attention, or matching a search, and the hidden connections between active stories."""
    from app.radar import graph

    now = utcnow()
    return {"entities": graph.directory(db, now, q), "connections": graph.connections(db, now) if not q else []}


@router.get("/radar/entity")
def radar_entity(db: DbSession, key: str = Query(..., min_length=3, max_length=80)) -> dict[str, Any]:
    """Everything Terminal knows about one entity: history, developments, narratives, claims and track record, early signals, viral posts,
    contradictions and related entities, each with its evidence."""
    from app.radar import graph

    try:
        return graph.profile(db, key, utcnow())
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/radar/catalysts")
def radar_catalysts(db: DbSession, days: int = Query(30, ge=1, le=400)) -> dict[str, Any]:
    """R8: upcoming financial events (official first), linked narratives, expectations, and what followed the recent ones."""
    from app.radar import catalysts

    return catalysts.view(db, utcnow(), days)


@router.get("/radar/research")
def radar_research(db: DbSession) -> dict[str, Any]:
    """Research Desk (2026-12-01): what Terminal discovered today, questions under investigation, new discoveries, unanswered questions,
    completed research and findings ready for the owner's approval. Read only."""
    from app.radar import research

    return research.view(db, utcnow())


class ResearchDismiss(StrictInput):
    note: str = Field("", max_length=300)


@router.post("/radar/research/{rid}/dismiss")
def radar_research_dismiss(rid: int, payload: ResearchDismiss, db: DbSession) -> dict[str, Any]:
    """The owner drops a research question (kept, marked dismissed)."""
    from app.radar import research

    try:
        r = research.dismiss(db, rid, payload.note, utcnow())
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    return research.card(r)


@router.get("/radar/briefing")
def radar_briefing(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """R9: the daily intelligence briefing: what changed, what is accelerating, what competitors are missing, what is going viral, what
    to watch, what is ready to publish (on the owner's approval). Every line links to its evidence."""
    from app.radar import briefing

    return briefing.build(db, utcnow(), runtime.settings)


@router.get("/radar/learning")
def radar_learning(db: DbSession) -> dict[str, Any]:
    """R10: how well the radar does (early signals, narratives, claims, contradictions, briefings, missed opportunities), recurring mistakes,
    and proposed rule changes with their evidence. Nothing changes until the owner accepts a proposal."""
    from app.radar import learning

    return learning.view(db, utcnow())


class ProposalDecision(StrictInput):
    accept: bool


@router.post("/radar/learning/proposals/{proposal_id}")
def radar_learning_decide(proposal_id: str, payload: ProposalDecision, db: DbSession) -> dict[str, Any]:
    """The owner accepts or rejects a proposed rule change. Accepting stores a dated, visible, reversible override."""
    from app.radar import learning

    try:
        return learning.decide(db, proposal_id[:40], payload.accept, utcnow())
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/radar/learning/overrides/{rule}/revert")
def radar_learning_revert(rule: str, db: DbSession) -> dict[str, Any]:
    """Undo an accepted rule change: the default applies again."""
    from app.radar import learning

    try:
        return learning.revert(db, rule[:40], utcnow())
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/radar/run")
def radar_run(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """One radar pass now (owner). Off unless RADAR_MODE is shadow."""
    from app.radar import engine

    if runtime.settings.radar_mode == "off":
        raise HTTPException(409, "The Intelligence Radar is off (RADAR_MODE).")
    return engine.tick(db, utcnow(), runtime.settings)



@router.post("/editor/decisions/{decision_id}/label")
def editor_label(decision_id: int, payload: EditorLabelInput, db: DbSession) -> dict[str, Any]:
    """The owner's verdict on one decision: it always wins over the automatic label, and teaches the editor (lessons, examples)."""
    from app.terminal import editor

    try:
        return editor.owner_label(db, decision_id, payload.verdict, payload.note, utcnow())
    except LookupError as e:
        raise HTTPException(404, "No such decision") from e


# --- reader learning (owner, 2026-12-03; app/newsdesk/readers): the owner's Telegram Statistics, typed or pasted -----------------------


class ReadersImportInput(StrictInput):
    text: str = Field("", max_length=20000)
    read_at: str | None = Field(None, max_length=32)  # when the numbers were true (UTC, ISO); default now
    preview: bool = False
    screenshot: str | None = Field(None, max_length=6_000_000)  # a data: URL, kept only to be shown back for transcribing


@router.get("/readers")
def readers_view(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Terminal › AI Editor › Readers: the last learning pass, the lessons with their evidence, recent imports."""
    from app.newsdesk import readers

    return readers.view(db, runtime.settings)


@router.post("/readers/import")
def readers_import(payload: ReadersImportInput, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """One manual import of post numbers (views, shares, reactions). preview=true parses and matches without storing."""
    import base64
    import binascii
    import re
    from datetime import datetime, timezone

    from app.newsdesk import readers

    when = None
    if payload.read_at:
        try:
            when = datetime.fromisoformat(payload.read_at.strip().replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(422, "The time must look like 2026-12-03T18:00.") from None
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    shot, shot_type = None, None
    if payload.screenshot:
        m = re.fullmatch(r"data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=\s]+)", payload.screenshot.strip())
        if not m:
            raise HTTPException(422, "The screenshot must be a PNG, JPEG or WebP image.")
        try:
            shot, shot_type = base64.b64decode(m.group(2)), m.group(1)
        except (binascii.Error, ValueError):
            raise HTTPException(422, "The screenshot couldn't be read.") from None
    if not payload.text.strip() and shot is None:
        raise HTTPException(422, "Paste the numbers, or attach a screenshot to transcribe later.")
    now = utcnow()
    if when is not None and when > now:
        raise HTTPException(422, "That time is in the future.")
    try:
        return readers.import_text(db, payload.text, now, read_at=when, shot=shot, shot_type=shot_type, preview=payload.preview,
                                   settings=runtime.settings)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@router.get("/readers/imports/{import_id}/shot")
def readers_shot(import_id: int, db: DbSession) -> dict[str, Any]:
    """The screenshot attached to one import, shown back so its numbers can be typed in."""
    import base64

    from app.newsdesk import readers

    got = readers.shot(db, import_id)
    if got is None:
        raise HTTPException(404, "No screenshot on that import.")
    return {"image": f"data:{got[1]};base64,{base64.b64encode(got[0]).decode()}"}


# --- the market lane (owner, 2026-11-29: market-first; app/newsdesk/marketlane) ------------------------------------------------------


@router.get("/market")
def market_lane(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Settings › Markets: the switch, every market with its lines and state, recent alerts, statistics waiting for approval, the lane's log."""
    from app.newsdesk import marketlane

    return marketlane.overview(db, runtime.settings)


class MarketPauseInput(StrictInput):
    which: Literal["all", "crypto", "metals", "stocks", "energy", "fx"]
    on: bool
    reason: str = Field("", max_length=200)


@router.post("/market/pause")
def market_pause(payload: MarketPauseInput, db: DbSession) -> dict[str, Any]:
    """Pause or resume the whole lane or one class. Independent of the News Desk's market and liquidation pauses."""
    from app.newsdesk import marketlane

    return {"class_pause": marketlane.set_pause(db, payload.which, payload.on, payload.reason)}


def _stat(db: DbSession, stat_id: int) -> Any:
    from app.models.newsdesk import NdEvent

    ev = db.get(NdEvent, stat_id)
    if ev is None or ev.topic != "lane_stat":
        raise HTTPException(404, "No such statistic.")
    return ev


@router.post("/market/stats/{stat_id}/approve")
async def market_stat_approve(stat_id: int, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """The owner approves a statistic: its figures are re-read from Hyperliquid and it posts only if they still match (preview: to the owner)."""
    from app.newsdesk import marketlane
    from app.telegram.service import make_client

    ev = _stat(db, stat_id)
    client = make_client(runtime.settings)
    try:
        out = await marketlane.approve_stat(db, runtime.settings, client, ev, utcnow())
    finally:
        await client.aclose()
    if not out.get("ok"):
        raise HTTPException(409, out.get("why") or "Not posted.")
    return out


class StatRejectInput(StrictInput):
    reason: str = Field("", max_length=300)


@router.post("/market/stats/{stat_id}/reject")
def market_stat_reject(stat_id: int, payload: StatRejectInput, db: DbSession) -> dict[str, Any]:
    from app.newsdesk import marketlane

    marketlane.reject_stat(db, _stat(db, stat_id), payload.reason)
    return {"ok": True}


class AutomationInput(StrictInput):
    on: bool


@router.post("/automation")
def automation(payload: AutomationInput, db: DbSession) -> dict[str, Any]:
    """Pause or resume automatic publishing (News Desk automation + Trending's automatic mode). Never touches live / dry run or the stops."""
    return feed.set_automation(db, payload.on)


class RejectInput(StrictInput):
    reason: str = Field("", max_length=300)


@router.post("/stories/{topic_id}/reject")
def reject(topic_id: int, payload: RejectInput, db: DbSession) -> dict[str, Any]:
    t = _topic(db, topic_id)
    feed.reject(db, t, payload.reason)
    return feed.story_detail(db, t)


class StopInput(StrictInput):
    which: Literal["trending", "newsdesk"]
    on: bool


@router.post("/stop")
def stop(payload: StopInput, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """The emergency stops, from the Terminal: Trending's stop, or the News Desk's emergency stop (all automatic posting: the Telegram channel,
    the News Desk on X and Trending on X; app/newsdesk/engine.emergency_stop)."""
    from app.models.newsdesk import NdSettings
    from app.trending import engine

    if payload.which == "trending":
        engine.settings_row(db).kill_switch = payload.on
    else:
        nd = db.get(NdSettings, 1)
        if nd is None:
            raise HTTPException(409, "The News Desk isn't set up.")
        nd.kill_switch = payload.on
    db.commit()
    return feed.controls(db, engine.settings_row(db))


# --- X Intelligence -------------------------------------------------------------------------------------------------------------------


@router.get("/x")
def x_overview(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    return feed.x_overview(db, runtime.settings)


class XSettingsInput(StrictInput):
    on: bool | None = None
    confirm_paid: bool = False  # turning paid reads on needs this, sent only after the owner confirmed the price
    daily_usd: float | None = Field(None, ge=0.1, le=50)
    max_posts: int | None = Field(None, ge=10, le=100)


@router.put("/x/settings")
def x_settings(payload: XSettingsInput, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    try:
        feed.x_settings(db, on=payload.on, confirm_paid=payload.confirm_paid, daily_usd=payload.daily_usd, max_posts=payload.max_posts)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return feed.x_overview(db, runtime.settings)


class WatchEntry(StrictInput):
    handle: str = Field(min_length=1, max_length=16)
    group: str = Field(max_length=20)
    tier: Literal["A", "B", "C"]
    note: str = Field("", max_length=120)
    on: bool = True


class WatchlistInput(StrictInput):
    accounts: list[WatchEntry] = Field(max_length=300)


@router.put("/x/watchlist")
def x_watchlist(payload: WatchlistInput, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    feed.x_settings(db, accounts=[a.model_dump() for a in payload.accounts])
    return feed.x_overview(db, runtime.settings)


@router.post("/x/read")
async def x_read_now(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Read the watchlist now (only when X Intelligence is on: it's paid), then score."""
    from app.trending import engine as tt, sources as tsources

    if not (tsources.merged(tt.settings_row(db).sources).get("x_accounts") or {}).get("on"):
        raise HTTPException(409, "X Intelligence is off: reading X accounts is paid. Turn it on first.")
    await tt.tick(db, runtime.settings, runtime.x, get_agent_config(db).id, utcnow(), only={"x_accounts"})
    return feed.x_overview(db, runtime.settings)


# --- original findings (owner, 2026-11-30: "an original financial intelligence source"; app/terminal/findings) ------------------------


@router.get("/findings")
def findings_view(db: DbSession, runtime: Runtime, status: str = Query("pending", max_length=12), kind: str = Query("", max_length=20),
                  limit: int = Query(100, ge=1, le=300)) -> dict[str, Any]:
    """Terminal › Findings: the approval queue, the internal Community Radar, the originality score and the switches."""
    from app.growth import sources as gsrc
    from app.terminal import findings

    s = runtime.settings
    counts = {k: n for k, n in db.execute(select(findings.TmFinding.status, findings.func.count()).group_by(findings.TmFinding.status)).all()}
    return {"mode": {"collect": s.terminal_findings, "publish": s.terminal_findings_publish, "uncleared_market_data": s.terminal_uncleared_market_data},
            "items": findings.queue(db, status, kind, limit), "radar": findings.queue(db, "internal", "radar", 40), "counts": counts,
            "originality": findings.originality(db, utcnow(), 7), "licence": gsrc.get("hyperliquid").notes if gsrc.get("hyperliquid") else ""}


class FindingApproveInput(StrictInput):
    by: str = Field("owner", max_length=80)
    text: str | None = Field(None, max_length=1500)


@router.post("/findings/{finding_id}/approve")
async def findings_approve(finding_id: int, payload: FindingApproveInput, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Re-check the finding, then post it on the Telegram channel (never X). Refused with the reason when it can't go out."""
    from app.telegram.service import make_client
    from app.terminal import findings

    client = make_client(runtime.settings)
    try:
        out = await findings.approve(db, runtime.settings, client, finding_id, payload.by, payload.text, utcnow())
    finally:
        await client.aclose()
    if not out.get("ok"):
        raise HTTPException(409, out.get("why") or "Not posted.")
    return out


class FindingRejectInput(StrictInput):
    by: str = Field("owner", max_length=80)
    reason: str = Field("", max_length=500)


@router.post("/findings/{finding_id}/reject")
def findings_reject(finding_id: int, payload: FindingRejectInput, db: DbSession) -> dict[str, Any]:
    from app.terminal import findings

    out = findings.reject(db, finding_id, payload.by, payload.reason, utcnow())
    if not out.get("ok"):
        raise HTTPException(409, out.get("why") or "Not changed.")
    return out


@router.post("/findings/run")
def findings_run(db: DbSession) -> dict[str, Any]:
    """Collect now instead of at the next 5-minute pass."""
    from app.terminal import findings

    return findings.tick(db, utcnow())
