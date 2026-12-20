"""Price Chat Predictions API.

/api/members/predictions/*  the Passport (member session; under the public /api/members/ prefix). 404 while PREDICTIONS_MODE is off; in
                            preview only the members listed in PREDICTIONS_PREVIEW_MEMBERS see it.
/api/predictions/*          Admin › Community › Predictions (owner login): calls, create, post now, resolve by hand, cancel.
The Passport and Telegram share one backend (app/predictions/service.py): a vote made in either is the same vote.
Beyond crypto (PREDICTIONS_MULTI_MODE, app/predictions/markets.py): every route only shows calls on the instruments the visitor may see
(_assets): all active ones once live, all for preview members in preview, Bitcoin only otherwise. Boards take ?category=.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DbSession
from app.api.routes.members import SessionToken, _current, _require
from app.config.settings import get_settings
from app.db.base import utcnow
from app.models.members import Member
from app.models.predictions import PredQuestion, PredVote
from app.predictions import battles, cards, markets, rules, service, settle

router = APIRouter(tags=["predictions"])


def _visible(member: Member | None) -> bool:
    s = get_settings()
    if s.predictions_mode == "live":
        return True
    if s.predictions_mode == "preview" and member is not None:
        allowed = {u.strip().lower().lstrip("@") for u in s.predictions_preview_members.split(",") if u.strip()}
        return (member.username or "").lower() in allowed
    return False


def _assets(member: Member | None) -> tuple[str, ...]:
    """The instruments this visitor sees (markets.py): every active one once the expansion is live; in its preview, all of them for
    the preview members and Bitcoin only for everyone else; Bitcoin only while it is off."""
    s = get_settings()
    if markets.mode(s) == "live":
        return markets.active_keys(s)
    if markets.mode(s) == "preview" and member is not None:
        allowed = {u.strip().lower().lstrip("@") for u in s.predictions_preview_members.split(",") if u.strip()}
        if (member.username or "").lower() in allowed:
            return markets.active_keys(s)
    return ("BTC",)


def _gate(db: DbSession, token: str | None, need: bool = False) -> Member | None:
    member = _require(db, token) if need else _current(db, token)
    if not _visible(member):
        raise HTTPException(404, "Not found.")
    service.ensure_catalog(db)
    return member


def _q_out(db: DbSession, q: PredQuestion, member: Member | None, now: datetime) -> dict[str, Any]:
    mine = service.my_vote(db, q, service.Voter(member=member)) if member is not None else None
    t = service.tallies(db, q)
    total = sum(t.values())
    reveal = q.status != "open"  # the split stays hidden until the call locks
    return {"id": q.id, "kind": q.kind, "type": q.qtype, "asset": q.asset, "title": q.title, "options": q.options,
            "ref_price": q.ref_price, "ref_day": q.ref_day.isoformat() if q.ref_day else None, "settle_day": q.settle_day.isoformat(),
            "opens_at": service._aware(q.opens_at).isoformat(), "locks_at": service._aware(q.locks_at).isoformat(),  # type: ignore[union-attr]
            "settles_at": service._aware(q.settles_at).isoformat(), "status": q.status, "outcome": q.outcome,  # type: ignore[union-attr]
            "settle_price": q.settle_price, "void_reason": q.void_reason, "calls": total,
            "split": ({k: (v / total if total else 0.0) for k, v in t.items()} if reveal else None),
            "my_call": mine.option if mine else None,
            "xp": {"play": rules.XP[f"predictions.{q.kind}_play"], "right": rules.XP[f"predictions.{q.kind}_right"]},
            "source": _source(q), "category": markets.category_of(q.asset), "asset_name": markets.name(q.asset),
            "decimals": (markets.get(q.asset).decimals if markets.get(q.asset) else 0),  # type: ignore[union-attr]
            "ref_label": _ref_label(q)}


def _source(q: PredQuestion) -> str:
    inst = markets.get(q.asset)
    if inst is None or not inst.timed:
        return f"Hyperliquid {q.asset} perpetual, daily close (00:00 UTC)"
    return inst.source


def _ref_label(q: PredQuestion) -> str:
    from app.predictions import telegram as tg

    return tg.ref_words(q)


@router.get("/members/predictions")
def overview(db: DbSession, pc_session: SessionToken = None) -> dict[str, Any]:
    member = _gate(db, pc_session)
    now = utcnow()
    keys = _assets(member)
    open_qs = service.current(db, now, assets=keys)
    recent = list(db.scalars(select(PredQuestion).where(PredQuestion.status.in_(("locked", "held", "settled", "void")),
                                                        PredQuestion.asset.in_(list(keys)))
                             .order_by(PredQuestion.settles_at.desc()).limit(6 if len(keys) == 1 else 30)))
    out: dict[str, Any] = {"open": [_q_out(db, q, member, now) for q in open_qs], "recent": [_q_out(db, q, member, now) for q in recent],
                           "signed_in": member is not None, "rules": _rules(multi=len(keys) > 1)}
    if len(keys) > 1:
        today = now.date()
        out["categories"] = [{"key": c, "label": markets.CATEGORIES[c], "assets": ks} for c, ks in markets.by_category(keys).items()]
        out["markets"] = [{"key": k, "name": markets.name(k), "category": markets.category_of(k), "source": markets.INSTRUMENTS[k].source,
                           "today": markets.why_no_call(markets.INSTRUMENTS[k], today)} for k in keys if k in markets.INSTRUMENTS]
    if member is not None:
        voter = service.Voter(member=member)
        out["stats"] = service.stats(db, voter, now, assets=keys)
        out["history"] = service.history(db, voter)
    if battles.visible_to(get_settings(), member):  # Market Battles (PREDICTIONS_BATTLES): live for everyone, preview for preview members
        voter_b = service.Voter(member=member) if member is not None else None
        out["battles"] = {"items": [battles.public(db, q, voter_b, now) for q in battles.current(db, now)], "rules": battles.RULES,
                          "me": battles.player(db, voter_b.key) if voter_b is not None else None, "mode": battles.mode(get_settings())}
    return out


class VoteIn(BaseModel):
    option: str = Field(min_length=1, max_length=16)


@router.post("/members/predictions/{question_id}/vote")
def vote(question_id: int, body: VoteIn, db: DbSession, pc_session: SessionToken = None) -> dict[str, Any]:
    member = _gate(db, pc_session, need=True)
    q = db.get(PredQuestion, question_id)
    if q is None or (q.qtype == "battle" and not battles.visible_to(get_settings(), member)):
        raise HTTPException(404, "No such call.")
    try:
        res = service.vote(db, q, service.Voter(member=member), body.option, "web")
    except service.PredictionError as e:
        if q.qtype == "battle" and e.status == 409:
            raise HTTPException(409, "Voting on this battle has closed.") from None
        raise HTTPException(e.status, str(e)) from None
    if q.qtype == "battle":
        return {**res, "battle": battles.public(db, q, service.Voter(member=member), utcnow())}
    return {**res, "question": _q_out(db, q, member, utcnow())}


@router.get("/members/predictions/leaderboard")
def leaderboard(db: DbSession, period: Literal["week", "month", "all"] = Query("week"),
                category: Literal["all", "crypto", "metals", "stocks", "energy"] = Query("all"), pc_session: SessionToken = None) -> dict[str, Any]:
    """The overall board (every market the visitor sees) or one category's. Same points and minimums on each."""
    member = _gate(db, pc_session)
    keys = _assets(member)
    if category != "all":
        keys = tuple(k for k in keys if markets.category_of(k) == category)
    board = service.leaderboard(db, period, utcnow(), limit=10_000, linked_only=True, assets=keys)
    me = next((r for r in board["rows"] if member is not None and r["voter_key"] == f"m:{member.id}"), None)
    rows = [{k: r[k] for k in ("position", "name", "points", "right", "decided", "calls", "accuracy")} for r in board["rows"][:50]]
    return {"period": period, "category": category, "since": board["since"], "min_calls": board["min_calls"], "players": board["players"], "rows": rows,
            "me": {k: me[k] for k in ("position", "points", "right", "decided", "calls", "accuracy")} if me else None}


@router.get("/members/predictions/card.png")
def my_card(db: DbSession, fmt: Literal["portrait", "landscape"] = Query("portrait"), pc_session: SessionToken = None) -> Response:
    """The member's shareable card: this week's calls (a dot each), accuracy, streak and Predictor level."""
    member = _gate(db, pc_session, need=True)
    assert member is not None
    now = utcnow()
    voter = service.Voter(member=member)
    st = service.stats(db, voter, now, assets=_assets(member))
    start = service.period_start("week", now)
    week = [h for h in service.history(db, voter, limit=40) if h["settle_day"] >= start.isoformat() and h["kind"] == "daily"]  # type: ignore[union-attr]
    week.reverse()
    right = sum(1 for h in week if h["result"] == "right")
    decided = sum(1 for h in week if h["result"] in ("right", "wrong"))
    png = cards.share_card({"name": f"@{member.username}", "level": st["level"]["name"],
                            "kicker": "Called it" if decided and right / decided >= 0.5 else "This week",
                            "headline": f"{right} of {decided}" if decided else f"{st['calls']} calls",
                            "sub": (f"Week {now.isocalendar()[1]} · #{st['week_position']} of {st['week_players']} callers" if st["week_position"]
                                    else f"Week {now.isocalendar()[1]} · Price Chat Predictions"),
                            "dots": [h["result"] == "right" if h["result"] in ("right", "wrong") else None for h in week],
                            "period_label": f"{get_settings().predictions_site_url.removeprefix('https://')}/u/{member.username}",
                            "accuracy_label": f"{st['accuracy']:.0%}" if st["accuracy"] is not None else "—", "streak": st["streak"]},
                           portrait=fmt == "portrait")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=120",
                                                          "Content-Disposition": f'inline; filename="price-chat-predictions-{fmt}.png"'})


def _rules(multi: bool = False) -> dict[str, Any]:
    extra = {"markets": "Metals, stocks, indices and energy: one daily call each on that market's trading days. It opens at 13:30 UTC "
                        "and locks 2 hours before the market's close or settlement time, or at 20:00 UTC if that is earlier. It settles "
                        "on the Hyperliquid XYZ perpetual's price at that time (the last trade before it), against the previous trading "
                        "day's price at the same time. This is not the exchange's official close.",
             "calendar": "No call on weekends, US market holidays or early-close days (stocks settle at 1 pm New York on early "
                         "closes), or while an oil, gas or copper futures roll is under way.",
             "checks": "The price is read twice, 10 minutes apart, and must also match the perpetual's oracle recorded at that "
                       "moment. If anything is off, the call is held and checked by hand."} if multi else {}
    return {**extra, "daily": "Opens 13:30 UTC, locks 20:00 UTC, settles on the Hyperliquid BTC perpetual's daily close (00:00 UTC) against the day before.",
            "weekly": "Opens Monday 13:30 UTC, locks Wednesday 23:59 UTC, settles on Sunday's close. A boundary price belongs to the range above it.",
            "settlement": "The closed candle is read twice, 10 minutes apart; the call settles only when both reads match.",
            "tie": "A close exactly equal to the reference is a tie: no winner, taking part still earns its XP, streaks are unaffected.",
            "missing": "No verified close 6 hours after the close: the call is held and resolved by hand with a logged reason, or cancelled.",
            "cancelled": "A cancelled call earns no XP; XP already written for it is reversed.",
            "xp": "Predictor XP builds your Predictor level and achievements only. It never counts towards the Price Chat rank or any reward with money value.",
            "boards": f"Calendar week (Mon-Sun UTC), month and all time, by prediction points. Minimum settled calls: "
                      f"{rules.MIN_CALLS['week']} / {rules.MIN_CALLS['month']} / {rules.MIN_CALLS['all']}.",
            "money": "Free to play. No entry fees, no stakes, no cash prizes. Not financial advice."}


# --- admin -------------------------------------------------------------------------------------------------------------------------

admin = APIRouter(prefix="/predictions", tags=["predictions-admin"])


@admin.get("/questions")
def admin_list(db: DbSession, limit: int = Query(40, ge=1, le=200)) -> dict[str, Any]:
    s = get_settings()
    now = utcnow()
    rows = list(db.scalars(select(PredQuestion).order_by(PredQuestion.settles_at.desc()).limit(limit)))
    out = []
    for q in rows:
        t = service.tallies(db, q)
        out.append({**_q_out(db, q, None, now), "split": dict(t), "evidence": q.evidence, "audit": q.audit,
                    "tg_chat": q.tg_chat, "tg_message_id": q.tg_message_id, "created_by": q.created_by, "votes_by": _by_via(db, q.id)})
    return {"questions": out, "mode": s.predictions_mode, "group": s.predictions_group, "preview_chat": bool(s.predictions_preview_chat),
            "preview_members": [u.strip() for u in s.predictions_preview_members.split(",") if u.strip()], "rules": _rules(),
            "players_week": service.leaderboard(db, "week", now, limit=0)["players"]}


@admin.get("/analytics")
def admin_analytics(db: DbSession, days: int = Query(30, ge=7, le=180)) -> dict[str, Any]:
    """Players, returning players, participation by asset and platform, Telegram-to-Passport conversions, activity and retention."""
    from app.predictions import analytics

    return analytics.compute(db, utcnow(), days)


def _by_via(db: DbSession, qid: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for via, status in db.execute(select(PredVote.via, PredVote.status).where(PredVote.question_id == qid)):
        k = via if status == "counted" else f"{via} ({status})"
        out[k] = out.get(k, 0) + 1
    return out


class CreateIn(BaseModel):
    kind: Literal["daily", "weekly"]
    day: date  # the daily call's day, or the weekly call's Monday
    asset: str = Field("BTC", max_length=16)


@admin.post("/questions")
def admin_create(body: CreateIn, db: DbSession) -> dict[str, Any]:
    """Create a call by hand for a day (the tick creates them on schedule; this is for a missed day or a test). The reference close is
    read from Hyperliquid now."""
    asset = body.asset.upper()
    inst = markets.get(asset)
    if inst is None:
        raise HTTPException(422, "Unknown market.")
    if inst.timed:
        if body.kind != "daily":
            raise HTTPException(422, "Only Bitcoin has a weekly call.")
        plan = markets.schedule_for(inst, body.day)
        if plan is None:
            raise HTTPException(422, f"No call for {inst.name} that day: {markets.why_no_call(inst, body.day)}.")
        if db.scalar(select(PredQuestion.id).where(PredQuestion.slot == service.daily_slot(asset, body.day))) is not None:
            raise HTTPException(409, "That call already exists.")
        ref_t = settle.reference_at(inst.coin, plan["ref_at"])
        if ref_t is None:
            raise HTTPException(503, "The reference price couldn't be read from Hyperliquid. Try again in a minute.")
        q = service.make_timed(inst, plan, ref_t)
        q.created_by = "owner"
        service._audit(q, "owner", "created", utcnow(), ref=ref_t)
        db.add(q)
        db.commit()
        return _q_out(db, q, None, utcnow())
    if asset != "BTC" and body.kind == "weekly":
        raise HTTPException(422, "Only Bitcoin has a weekly call.")
    if body.kind == "weekly" and body.day.weekday() != 0:
        raise HTTPException(422, "A weekly call starts on a Monday.")
    slot = service.daily_slot(asset, body.day) if body.kind == "daily" else service.weekly_slot(asset, body.day)
    if db.scalar(select(PredQuestion.id).where(PredQuestion.slot == slot)) is not None:
        raise HTTPException(409, "That call already exists.")
    ref = settle.reference_close(asset, body.day - timedelta(days=1))
    if ref is None:
        raise HTTPException(503, "The reference close couldn't be read from Hyperliquid. Try again in a minute.")
    q = service.make_daily(asset, body.day, ref) if body.kind == "daily" else service.make_weekly(asset, body.day, ref)
    q.created_by = "owner"
    service._audit(q, "owner", "created", utcnow(), ref=ref)
    db.add(q)
    db.commit()
    return _q_out(db, q, None, utcnow())


class ResolveIn(BaseModel):
    close: float = Field(gt=0)
    reason: str = Field(min_length=5, max_length=300)


@admin.post("/questions/{qid}/resolve")
def admin_resolve(qid: int, body: ResolveIn, db: DbSession) -> dict[str, Any]:
    """Resolve a held (or locked) call by hand from a close you have checked: the reason is logged on the call."""
    q = db.get(PredQuestion, qid)
    if q is None:
        raise HTTPException(404, "No such call.")
    if q.status not in ("locked", "held"):
        raise HTTPException(409, "Only a locked or held call can be resolved by hand.")
    if q.qtype == "battle":
        raise HTTPException(422, "A battle has no single close: release it from its captured prices, or cancel it.")
    try:
        service.finalize(db, q, body.close, utcnow(), how="owner", who="owner", reason=body.reason)
    except service.PredictionError as e:
        raise HTTPException(e.status, str(e)) from None
    return _q_out(db, q, None, utcnow())


class CancelIn(BaseModel):
    reason: str = Field(min_length=5, max_length=300)


@admin.post("/questions/{qid}/cancel")
def admin_cancel(qid: int, body: CancelIn, db: DbSession) -> dict[str, Any]:
    q = db.get(PredQuestion, qid)
    if q is None:
        raise HTTPException(404, "No such call.")
    try:
        out = service.cancel(db, q, body.reason, "owner")
    except service.PredictionError as e:
        raise HTTPException(e.status, str(e)) from None
    return {**_q_out(db, q, None, utcnow()), **out}


@admin.get("/battles")
def admin_battles(db: DbSession, limit: int = Query(12, ge=1, le=60)) -> dict[str, Any]:
    """Market Battles: the flag, where posts go, today's window, the presets, and the recent battles with their snapshots and holds."""
    from app.predictions import progress

    s = get_settings()
    now = utcnow()
    rows = list(db.scalars(select(PredQuestion).where(PredQuestion.qtype == "battle").order_by(PredQuestion.ref_day.desc(), PredQuestion.id.desc())
                           .limit(limit)))
    w = battles.window(now.date())
    special_today = db.scalar(select(PredQuestion.id).where(PredQuestion.qtype == "battle", PredQuestion.kind == "special",
                                                            PredQuestion.ref_day == now.date())) is not None
    out = []
    for q in rows:
        ev = q.evidence or {}
        snaps = {k: {"px": v.get("px"), "missing": v.get("missing"), "oracle": v.get("oracle"), "done": v.get("done")}
                 for k, v in (ev.get("snaps") or {}).items()}
        out.append({**battles.public(db, q, None, now), "split": dict(service.tallies(db, q)), "snaps": snaps,
                    "roll": (ev.get("battle") or {}).get("roll"), "audit": (q.audit or [])[-6:], "tg_chat": q.tg_chat,
                    "tg_message_id": q.tg_message_id, "preset": ev.get("preset")})
    return {"mode": battles.mode(s), "chat": battles.chat(s), "battles": out,
            "today": ({"start": w["start"].isoformat(), "locks_at": w["locks_at"].isoformat(), "end": w["end"].isoformat(),
                       "weekend": w["weekend"], "roll": w["roll"]} if w else None),
            "presets": [{"key": k, "title": t} for k, t in battles.SPECIAL_TITLES.items()],
            "special_available": bool(w) and not special_today and battles.on(s) and now < w["locks_at"] - battles.SPECIAL_MIN_VOTING if w else False,
            "championship": battles.championship(db, progress.monday(now.date()))["rows"][:10]}


class SpecialIn(BaseModel):
    preset: Literal["btc_gold", "nvda_amd", "oil_gas"]


@admin.post("/battles/special")
def admin_battle_special(body: SpecialIn, db: DbSession) -> dict[str, Any]:
    """Start today's special two-way battle from a preset (at most one a day; posted by the next tick to where battles post)."""
    try:
        q = battles.start_special(db, body.preset, utcnow(), "owner", get_settings())
    except service.PredictionError as e:
        raise HTTPException(e.status, str(e)) from None
    return battles.public(db, q, None, utcnow())


@admin.post("/battles/{qid}/release")
def admin_battle_release(qid: int, body: CancelIn, db: DbSession) -> dict[str, Any]:
    """Settle a HELD battle from the prices it captured, after checking them by hand (the reason is logged). Unpriced markets stay
    void. Or cancel it (POST /questions/{id}/cancel)."""
    q = db.get(PredQuestion, qid)
    if q is None or q.qtype != "battle":
        raise HTTPException(404, "No such battle.")
    if q.status != "held":
        raise HTTPException(409, "Only a held battle can be released.")
    state = battles.try_settle(db, q, utcnow(), force=True, who="owner", reason=body.reason)
    return {**battles.public(db, q, None, utcnow()), "state": state}


@admin.get("/questions/{qid}/card.png")
def admin_card(qid: int, db: DbSession) -> Response:
    """The group post's image for a call (what Telegram shows)."""
    from app.predictions import telegram as tg

    q = db.get(PredQuestion, qid)
    if q is None:
        raise HTTPException(404, "No such call.")
    if q.qtype == "battle":
        return Response(tg.battle_card(db, get_settings(), q), media_type="image/png")
    return Response(tg.card_png(q), media_type="image/png")


@admin.get("/coverage")
def admin_coverage(days: int = Query(14, ge=1, le=60)) -> dict[str, Any]:
    """Data coverage for Predictions beyond crypto: every instrument, its source and settlement rule, whether it is active, and the
    next `days` days with their call times or the reason there is none (weekend, holiday, early close, futures roll)."""
    s = get_settings()
    today = utcnow().date()
    reg = markets.registry(s)
    for r in reg:
        r["upcoming"] = markets.upcoming(markets.INSTRUMENTS[r["key"]], today, days)
    return {"mode": markets.mode(s), "active": list(markets.active_keys(s)), "public": list(markets.public_keys(s)),
            "calendar_until": markets.CALENDAR_UNTIL.isoformat(), "oracle_tolerance": markets.ORACLE_TOLERANCE, "instruments": reg}


@admin.get("/preview/digest")
def admin_digest_preview(db: DbSession) -> dict[str, Any]:
    """Today's consolidated post as it would be sent now (caption, buttons, featured markets), for review before activation."""
    from app.predictions import telegram as tg

    s = get_settings()
    now = utcnow()
    anchor = tg._anchor(db, now.date())
    if anchor is None:
        return {"anchor": None}
    state = dict((((anchor.evidence or {}).get("digest") or {}).get(str(tg.digest_chat(s))) or {}))
    if not state.get("featured"):
        state["featured"] = [q.id for q in tg.featured_for(db, now.date(), tg.allowed_for_chat(s))]
    items = tg._digest_items(db, anchor, state)
    return {"anchor": anchor.id, "featured": [q.asset for q in items[1:]], "caption_html": tg.digest_caption(db, s, anchor, state, now),
            "buttons": tg.digest_buttons(db, s, items), "chat": tg.digest_chat(s), "posted": state.get("message_id")}


@admin.get("/preview/digest.png")
def admin_digest_card(db: DbSession) -> Response:
    from app.predictions import telegram as tg

    s = get_settings()
    now = utcnow()
    anchor = tg._anchor(db, now.date())
    if anchor is None:
        raise HTTPException(404, "No Bitcoin call today yet.")
    items = tg._digest_items(db, anchor, {"featured": [q.id for q in tg.featured_for(db, now.date(), tg.allowed_for_chat(s))]})
    return Response(tg.digest_card(db, anchor, items), media_type="image/png")


@admin.get("/preview/telegram")
def admin_preview(db: DbSession) -> dict[str, Any]:
    """The exact group caption and buttons of the newest call, for review before activation."""
    from app.predictions import telegram as tg

    q = db.scalar(select(PredQuestion).order_by(PredQuestion.settles_at.desc()).limit(1))
    if q is None:
        return {"question": None}
    return {"question": q.id, "caption_html": tg.caption(db, q, utcnow()), "buttons": tg.vote_buttons(q) if q.status == "open" else tg.info_buttons(),
            "rules": tg.RULES_TEXT, "now": datetime.now(timezone.utc).isoformat()}


router.include_router(admin)
