"""Admin → Trading OS (owner login required: every non-public /api route is guarded by the admin middleware), plus the
website's read-only view of published signals."""

import asyncio
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import Field
from sqlalchemy import func, select

from app.db.base import utcnow
from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.arbitrage import funding_alerts
from app.models.tradingos import TsAudit, TsSignal
from app.security import admin_auth, rate_limit
from app.telegram import destinations
from app.tradingos import assist, autodelete, bot, kitchen, market, performance, risk, signals

router = APIRouter(tags=["trading-os"])


def _actor(db: Any, request: Request) -> str:
    s = admin_auth.current(db, request.cookies.get(admin_auth.COOKIE))
    return f"admin:{s.username}" if s else "admin"


def sig_out(db: Any, s: TsSignal) -> dict[str, Any]:
    part = signals.participation(db, s)  # once per signal (it was read twice: for the counts and for the card)
    return {"id": s.id, "number": s.number, "coin": s.coin, "side": s.side, "timeframe": s.timeframe, "strategy": s.strategy,
            "entry": [s.entry_lo, s.entry_hi], "stop": s.stop, "target": s.target, "leverage": [s.lev_lo, s.lev_hi], "rr": s.rr,
            "status": s.status, "status_label": signals.STATUS_LABEL.get(s.status, s.status), "reason": s.reason,
            "created_at": s.created_at.isoformat(), "expires_at": s.expires_at.isoformat(),
            "published_at": s.published_at.isoformat() if s.published_at else None, "last_price": s.last_price,
            "activated_at": s.activated_at.isoformat() if s.activated_at else None, "closed_at": s.closed_at.isoformat() if s.closed_at else None,
            "tp2": risk.tp2_of((s.entry_lo + s.entry_hi) / 2, s.target),
            "model_pnl_pct": s.model_pnl_pct, "exit_price": s.exit_price, "tg_error": s.tg_error,
            "participation": part, "card": signals.card(s, part)}


@router.get("/tradingos/admin/overview")
def overview(db: DbSession) -> dict[str, Any]:
    s = signals.settings(db)
    md = market.data()
    try:
        _, ms = md.markets()
        exchange = {"ok": True, "markets": len(ms)}
    except market.MarketError as e:
        exchange = {"ok": False, "error": str(e)}
    db.commit()
    counts = {st: int(db.scalar(select(func.count()).select_from(TsSignal).where(TsSignal.status == st)) or 0)
              for st in signals.STATUS_LABEL}
    return {"settings": {k: getattr(s, k) for k in ("scanner_enabled", "auto_publish", "paused", "publish_chat", "main_chat", "chart_routing", "brief_enabled", "brief_hour", "timeframe", "universe_size",
                                                     "min_volume_usd", "max_spread_bps", "max_open_signals", "min_rr", "strategies", "allowed_coins")},
            "funding_alerts": funding_alerts.config(db), "autodelete": autodelete.config(db),
            "vortex_assist": {**assist.config(db), "pending": assist.pending_count(db), "online": assist.online(db)},
            "exchange": exchange, "counts": counts, "stats": signals.stats(db), "kitchen": kitchen.modes(db, s),
            "execution": "ENTER → private preview → confirm. PAPER by default; TESTNET with an approved API wallet; LIVE only for the "
                         "allowlist after the pre-live checks"}


@router.get("/tradingos/admin/performance")
def signal_performance(db: DbSession, days: int | None = Query(None, ge=1, le=3650)) -> dict[str, Any]:
    """The internal signal performance report (performance.py): outcomes, win rate, R, costs, data quality, findings."""
    from app.tradingos import performance

    return performance.report(db, days=days)


@router.get("/tradingos/admin/decisions")
def trade_decisions(db: DbSession, days: int = Query(30, ge=1, le=180), limit: int = Query(50, ge=1, le=200),
                    coin: str | None = Query(None, max_length=32), state: str | None = Query(None, max_length=24)) -> dict[str, Any]:
    """Engine v2: the structured kitchen decisions with their shadow outcomes, and the report (approved vs rejected, per
    filter, per regime, score calibration). Hypothetical results, labelled so."""
    from app.tradingos import decisions

    return {"report": decisions.report(db, days=days), "recent": decisions.recent(db, limit, coin, state)}


@router.get("/tradingos/admin/markets")
def markets(db: DbSession) -> dict[str, Any]:
    try:
        top = market.data().top(30)
    except market.MarketError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    return {"items": [{"coin": m.coin, "price": m.mark, "change_24h": round(m.change_24h, 2), "funding_h": m.funding, "oi_usd": m.oi_usd,
                       "volume_24h": m.day_volume, "spread_bps": m.spread_bps, "max_leverage": m.max_leverage} for m in top]}


@router.get("/tradingos/admin/signals")
def list_signals(db: DbSession, status_: str | None = Query(None, alias="status")) -> dict[str, Any]:
    q = select(TsSignal).where(TsSignal.status != "MANUAL").order_by(TsSignal.number.desc()).limit(100)  # members' own trades aren't signals
    if status_:
        q = q.where(TsSignal.status == status_)
    return {"items": [sig_out(db, s) for s in db.scalars(q)]}


@router.post("/tradingos/admin/scan")
async def scan_now(request: Request, db: DbSession) -> dict[str, Any]:
    return await asyncio.to_thread(signals.scan, db, market.data(), _actor(db, request))


@router.get("/tradingos/admin/analyze")
async def analyze(db: DbSession, coin: str = Query(..., min_length=1, max_length=20)) -> dict[str, Any]:
    s = signals.settings(db)
    try:
        a = await asyncio.to_thread(signals.analyze, market.data(), coin, s.timeframe, s.min_volume_usd, s.max_spread_bps, s.min_rr)
    except market.MarketError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    return {"coin": a.coin, "decision": a.decision, "reasons": a.reasons, "indicators": a.indicators, "entry": a.entry, "stop": a.stop,
            "target": a.target, "rr": a.rr, "leverage": a.lev}


def _sig(db: Any, sid: int) -> TsSignal:
    s = db.get(TsSignal, sid)
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such signal.")
    return s


@router.post("/tradingos/admin/signals/{sid}/publish")
async def publish(sid: int, request: Request, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Approve and post to the signal group. Idempotent (a published signal is never posted twice)."""
    from app.telegram.service import make_client

    sig = _sig(db, sid)
    if sig.status not in ("PENDING_REVIEW", "WAITING"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"A {sig.status} signal can't be published.")
    if signals.settings(db).paused:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Trading OS is paused.")
    client = make_client(runtime.settings, runtime.telegram.transport)
    try:
        await bot.publish(db, client, sig, _actor(db, request))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Telegram didn't take it: {sig.tg_error or e}") from e
    finally:
        await client.aclose()
    return sig_out(db, sig)


@router.post("/tradingos/admin/signals/{sid}/refresh")
async def refresh_card(sid: int, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Redraw a published signal's Telegram card from its record (e.g. after the card layout changed). Nothing else changes."""
    from app.telegram.service import make_client

    sig = _sig(db, sid)
    if sig.tg_message_id:
        client = make_client(runtime.settings, runtime.telegram.transport)
        try:
            await bot.refresh(db, client, sig)
        finally:
            await client.aclose()
    return sig_out(db, sig)


@router.post("/tradingos/admin/signals/{sid}/cancel")
async def cancel(sid: int, request: Request, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    from app.telegram.service import make_client

    sig = _sig(db, sid)
    if sig.status in bot.CLOSED:
        return sig_out(db, sig)
    sig.status, sig.closed_at = "CANCELLED", utcnow()  # the website's Kiwi chat says when it was cancelled
    signals.audit(db, _actor(db, request), "cancelled", sig)
    db.commit()
    if sig.tg_message_id:
        client = make_client(runtime.settings, runtime.telegram.transport)
        try:
            await bot.refresh(db, client, sig)
        finally:
            await client.aclose()
    return sig_out(db, sig)


class TestIn(StrictInput):
    coin: str = Field("BTC", min_length=1, max_length=20)


@router.post("/tradingos/admin/test-signal")
async def test_signal(payload: TestIn, request: Request, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Post a TEST signal (real prices, labelled TEST, excluded from stats) to check Telegram + website sync end to end."""
    from app.telegram.service import make_client

    try:
        sig = await asyncio.to_thread(signals.test_signal, db, market.data(), payload.coin, _actor(db, request))
    except market.MarketError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    client = make_client(runtime.settings, runtime.telegram.transport)
    try:
        await bot.publish(db, client, sig, _actor(db, request))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Telegram didn't take it: {sig.tg_error or e}") from e
    finally:
        await client.aclose()
    return sig_out(db, sig)


@router.post("/tradingos/admin/manual-signal")
async def manual_signal(payload: TestIn, request: Request, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Push a REAL signal now (the owner's manual call): posted to the signal group straight away, entered by members with AUTO on
    (within their own limits and mode), counted in the track record. Refused while signals are stopped."""
    from app.telegram.service import make_client

    if signals.settings(db).paused:
        raise HTTPException(status.HTTP_409_CONFLICT, "Signals are stopped: press Resume signals first.")
    try:
        sig = await asyncio.to_thread(signals.manual_signal, db, market.data(), payload.coin, _actor(db, request))
    except market.MarketError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    client = make_client(runtime.settings, runtime.telegram.transport)
    try:
        await bot.publish(db, client, sig, _actor(db, request))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Telegram didn't take it: {sig.tg_error or e}") from e
    finally:
        await client.aclose()
    return sig_out(db, sig)


class SettingsIn(StrictInput):
    scanner_enabled: bool | None = None
    auto_publish: bool | None = None
    paused: bool | None = None
    publish_chat: str | None = Field(None, max_length=64)
    main_chat: str | None = Field(None, max_length=64)  # "" turns the main-chat notices off
    chart_routing: str | None = Field(None, pattern=r"^(anywhere|bot_chat)$")  # /chart asked in the main chat: answer there, or in Bot Chat
    brief_enabled: bool | None = None  # the daily brief in the signal group
    brief_hour: int | None = Field(None, ge=0, le=23)  # UTC
    timeframe: str | None = Field(None, pattern=r"^(15m|1h|4h)$")
    universe_size: int | None = Field(None, ge=1, le=60)
    min_volume_usd: float | None = Field(None, ge=0)
    max_spread_bps: float | None = Field(None, gt=0, le=100)
    max_open_signals: int | None = Field(None, ge=1, le=10)
    min_rr: float | None = Field(None, ge=1, le=10)
    allowed_coins: str | None = Field(None, max_length=500)
    trend_pullback_v1: bool | None = None
    breakout_4h_v1: bool | None = None
    intraday_15m_v1: bool | None = None  # Kiwi Kitchen: READY proposes signals (off = shadow)
    intraday_live: bool | None = None  # 15m signals may trade TESTNET / LIVE for members who opted in (off = paper only)
    kitchen_mode: str | None = Field(None, pattern=r"^(standard|degen)$")  # Trading mode: Normal (standard) or Degen
    risk_v2_mode: str | None = Field(None, pattern=r"^(advisory|enforce)$")  # Engine v2 portfolio checks: record only, or refuse entries
    funding_alerts_on: bool | None = None  # Earn › Funding Arb alerts to the publish chat (tradingos.funding_alerts)
    funding_alert_min_apr: float | None = Field(None, ge=1, le=1000)  # net spread APR %, after estimated fees
    main_chat_autodelete_min: int | None = Field(None, ge=0, le=1440)  # delete the bot's main-chat messages after N minutes (0 = keep)
    vortex_on: bool | None = None  # Vortex trade checks (/help <trade>)
    vortex_daily_public: int | None = Field(None, ge=0, le=100)  # checks a day per Telegram user
    vortex_daily_ranked: int | None = Field(None, ge=0, le=500)  # ... with a linked Kiwi Passport at vortex_min_rank or above
    vortex_min_rank: int | None = Field(None, ge=1, le=50)


VORTEX_KEYS = {"vortex_on": "on", "vortex_daily_public": "daily_public", "vortex_daily_ranked": "daily_ranked", "vortex_min_rank": "min_rank"}


@router.put("/tradingos/admin/settings")
def put_settings(payload: SettingsIn, request: Request, db: DbSession) -> dict[str, Any]:
    s = signals.settings(db)
    v = payload.model_dump(exclude_none=True)
    if bad := destinations.first_problem(v, ("publish_chat", "main_chat")):
        raise HTTPException(400, bad)
    for k in ("trend_pullback_v1", "breakout_4h_v1", "intraday_15m_v1", "intraday_live"):
        if k in v:
            s.strategies = {**s.strategies, k: v.pop(k)}
    fa = {"on": v.pop("funding_alerts_on", None), "min_net_apr": v.pop("funding_alert_min_apr", None)}
    if any(x is not None for x in fa.values()):
        s.strategies = {**s.strategies, "funding_alerts": {**funding_alerts.config(db), **{k: x for k, x in fa.items() if x is not None}}}
    if "main_chat_autodelete_min" in v:
        s.strategies = {**s.strategies, "autodelete": {"minutes": v.pop("main_chat_autodelete_min")}}
    if "kitchen_mode" in v:
        s.strategies = {**s.strategies, "intraday": {**((s.strategies or {}).get("intraday") or {}), "mode": v.pop("kitchen_mode")}}
    if "risk_v2_mode" in v:
        s.strategies = {**s.strategies, "risk_v2": {**((s.strategies or {}).get("risk_v2") or {}), "mode": v.pop("risk_v2_mode")}}
    vx = {VORTEX_KEYS[k]: v.pop(k) for k in list(v) if k in VORTEX_KEYS}
    if vx:
        s.strategies = {**s.strategies, "vortex_assist": {**((s.strategies or {}).get("vortex_assist") or {}), **vx}}
    for k, val in v.items():
        setattr(s, k, val.strip() if isinstance(val, str) else val)
    signals.audit(db, _actor(db, request), "settings", None, **{k: str(val) for k, val in payload.model_dump(exclude_none=True).items()})
    db.commit()
    return overview(db)


class VortexTokenIn(StrictInput):
    token: str = Field(..., min_length=24, max_length=200, pattern=r"^[A-Za-z0-9_\-.~]+$")


@router.put("/tradingos/admin/vortex-token")
def set_vortex_token(payload: VortexTokenIn, request: Request, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """Write-only: the bearer Vortex uses on /api/vortex/* (kept in the encrypted secret store, never shown again)."""
    from app.security.credentials import secret_store

    secret_store(runtime.settings).set("vortex_assist_token", payload.token)
    signals.audit(db, _actor(db, request), "vortex_token_set", None)
    db.commit()
    return overview(db)


@router.delete("/tradingos/admin/vortex-token")
def clear_vortex_token(request: Request, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    from app.security.credentials import secret_store

    secret_store(runtime.settings).delete("vortex_assist_token")
    signals.audit(db, _actor(db, request), "vortex_token_cleared", None)
    db.commit()
    return overview(db)


@router.get("/tradingos/admin/kiwi-brain/events")
def admin_brain_events(db: DbSession, limit: int = Query(200, ge=1, le=500), before_id: int | None = Query(None, ge=1),
                       member_id: int | None = Query(None, ge=1), kind: str | None = Query(None, max_length=120),
                       signal_id: int | None = Query(None, ge=1)) -> dict[str, Any]:
    """Admin: every Kiwi Brain event (or one member's / one signal's). Event data never holds secrets (brain._clean)."""
    from app.tradingos import brain

    kinds = [k for k in (kind or "").split(",") if k in brain.KINDS] or None
    rows = brain.events_for(db, member_id, limit=limit, before_id=before_id, kinds=kinds, admin=True, signal_id=signal_id)
    return {"items": [brain.event_out(e) | {"member_id": e.member_id} for e in rows]}


@router.get("/tradingos/admin/audit")
def audit_log(db: DbSession) -> dict[str, Any]:
    rows = db.scalars(select(TsAudit).order_by(TsAudit.id.desc()).limit(200))
    return {"items": [{"at": a.created_at.isoformat(), "actor": a.actor, "action": a.action, "signal_id": a.signal_id, "details": a.details} for a in rows]}


# ---------------------------------------------------------------- the website (members): published signals only
@router.get("/members/trading-os/signals")
def site_signals(db: DbSession) -> dict[str, Any]:
    # finished owner pipeline checks (strategy "test") stay out of members' feed; an open one is shown (labelled TEST)
    rows = db.scalars(select(TsSignal).where(TsSignal.published_at.is_not(None), (TsSignal.strategy != "test") | TsSignal.status.in_(signals.OPEN))
                      .order_by(TsSignal.number.desc()).limit(10)).all()
    records = performance.track_record(db)
    return {"items": [{**{k: v for k, v in sig_out(db, s).items() if k != "tg_error"},
                       "record": None if s.strategy == "test" else records.get((s.strategy, s.timeframe))} for s in reversed(rows)],
            "stats": signals.stats(db)}


_charts: dict[tuple[int, int], bytes] = {}


@router.get("/members/trading-os/signals/{sid}/chart.png", dependencies=[Depends(rate_limit.limit("chart"))])  # public: each miss = a fetch + render
async def site_signal_chart(sid: int, db: DbSession) -> Response:
    """The same chart the Telegram card shows (real Hyperliquid candles, the signal's levels), redrawn at most once a minute."""
    from app.tradingos import chart

    s = db.get(TsSignal, sid)
    if s is None or s.published_at is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such signal.")
    db.close()  # the signal is loaded: no connection is held while candles are fetched and drawn
    key = (sid, int(time.time() // 60))
    png = _charts.get(key)
    if png is None:
        try:
            candles = await asyncio.to_thread(market.data().candles, s.coin, s.timeframe, 120)
            png = await asyncio.to_thread(chart.render, candles, f"#{s.number:03d} {s.coin} · {s.side}", (s.entry_lo, s.entry_hi), s.stop,
                                          s.target, f"{s.timeframe} · {s.strategy}")
        except (market.MarketError, ValueError) as e:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
        if len(_charts) > 50:
            _charts.clear()
        _charts[key] = png
    return Response(png, media_type="image/png", headers={"Cache-Control": "public, max-age=60"})


# --- Admin › System › Vortex (owner, 2026-11-30: "add VORTEX to the admin panel") -------------------------------------------------
# One page for the owner's home AI: is it connected, what it did (trade checks from /help, the committee's LLM calls), its settings
# and token (the same routes as Trading OS › Settings), and a box to ask it something. A question becomes an ordinary committee LLM
# job (role "owner"), so Vortex answers it on the channel it already polls; nothing changes on the Vortex side. The answer is shown
# to the owner only, never posted anywhere.

ASK_WAIT = 85.0  # a job unclaimed or unanswered within the committee's TIMEOUT (90 s) expires
ASK_SYSTEM = ("You are the private Vortex, the Price Chat owner's own AI assistant, answering the owner directly in the Price Chat admin panel. "
              "Be clear and concise. Say plainly when you don't know something or would need live data you don't have.")


def _secs(a: Any, b: Any) -> float | None:
    if not a or not b:
        return None
    from app.committee.remote import _aware

    return round((_aware(b) - _aware(a)).total_seconds(), 1)


@router.get("/tradingos/admin/vortex/overview")
def vortex_overview(db: DbSession) -> dict[str, Any]:
    """Status, the last 24 hours and the latest work. Questions and answers are shown shortened."""
    from datetime import timedelta

    from app.committee import remote
    from app.models.committee import CmLlmJob
    from app.models.tradingos import TsAssistJob

    since = utcnow() - timedelta(hours=24)
    checks_24h = dict(db.execute(select(TsAssistJob.status, func.count()).where(TsAssistJob.created_at >= since)
                                 .group_by(TsAssistJob.status)).all())
    llm_24h = dict(db.execute(select(CmLlmJob.status, func.count()).where(CmLlmJob.created_at >= since).group_by(CmLlmJob.status)).all())
    checks = db.scalars(select(TsAssistJob).order_by(TsAssistJob.id.desc()).limit(20)).all()
    calls = db.scalars(select(CmLlmJob).order_by(CmLlmJob.id.desc()).limit(20)).all()
    return {
        "assist": {**assist.config(db), "pending": assist.pending_count(db), "online": assist.online(db)},
        "llm_pending": remote.pending_count(db),
        "last_24h": {"checks": checks_24h, "llm": llm_24h},
        "checks": [{"id": j.public_id, "kind": j.kind, "status": j.status, "question": (j.question or "")[:200],
                    "answer": (j.answer or "")[:400], "created_at": j.created_at.isoformat(),
                    "seconds": _secs(j.created_at, j.finished_at)} for j in checks],
        "calls": [{"id": j.public_id, "role": j.role, "tier": j.tier, "status": j.status, "model": j.model,
                   "tokens_in": j.tokens_in, "tokens_out": j.tokens_out, "created_at": j.created_at.isoformat(),
                   "seconds": _secs(j.created_at, j.answered_at),
                   "question": (j.prompt or "")[:200] if j.role == "owner" else None,
                   "answer": (j.answer or "")[:400] if j.role == "owner" else None} for j in calls],
    }


class VortexAskIn(StrictInput):
    question: str = Field(..., min_length=1, max_length=4000)
    tier: str = Field("fast", pattern=r"^(fast|deep)$")


@router.post("/tradingos/admin/vortex/ask")
async def vortex_ask(payload: VortexAskIn, request: Request, db: DbSession) -> dict[str, Any]:
    """Ask Vortex directly. Refused at once when Vortex isn't connected (no job is left waiting); otherwise waits up to ASK_WAIT."""
    from app.committee import remote

    if not assist.token():
        raise HTTPException(status.HTTP_409_CONFLICT, "The private Vortex has no token yet: set one under Settings below, and the same value in its .env.")
    if not assist.owner_online(db):  # only the owner's own Vortex takes an ask (audience "owner"), never the customer worker
        raise HTTPException(status.HTTP_409_CONFLICT, "The private Vortex is away: it hasn't asked for work in the last few minutes. Start it on the PC and try again.")
    job = remote.create(db, role="owner", tier=payload.tier, system=ASK_SYSTEM, prompt=payload.question.strip(), schema=None,
                        max_tokens=1500 if payload.tier == "deep" else 800, temperature=0.4, audience="owner")
    signals.audit(db, _actor(db, request), "vortex_ask", None, job=job.public_id, tier=payload.tier)
    db.commit()
    started = time.monotonic()
    try:
        r = await remote.wait(job.public_id, ASK_WAIT)
    except remote.RemoteError as e:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, f"No answer from the private Vortex ({e}).") from e
    return {"id": job.public_id, "text": r["text"], "model": r["model"], "tokens_in": r["tokens_in"], "tokens_out": r["tokens_out"],
            "seconds": round(time.monotonic() - started, 1)}
