"""Market Battles monitoring (owner, 2026-12-06: "verify the first public battle, pinned message, voting experience and settlement; over
the next seven days measure unique daily players, new and returning players, participation compared with the old prediction game, most
popular sectors, weekly championship participation, settlement accuracy and delivery reliability; the scheduled checks must keep running
even if the Claude session closes, using existing monitoring infrastructure").

Runs inside the existing newsdesk.daily_report job (every 10 minutes on the server), so nothing depends on a laptop or a chat session:
- watch(): once a tick, DMs the owner (app.alerts, one message per problem) when today's battle wasn't opened, posted or pinned, a
  battle is held, settlement is late, the results message is missing, an old higher / lower call is posted again, or an independent
  re-read of the settlement prices disagrees with what was settled. The re-read (recheck) runs once per settled battle, within
  Hyperliquid's 1-minute history (about 3.5 days): every snapshot price read again and the ranking recomputed from the stored prices.
- report_lines(): the battles section of the owner's 08:00 UTC daily report (app/terminal/dailyops).

Read only, apart from the recheck result kept on the battle (evidence["recheck"]) and the alert markers. Never posts to a group, never
changes a battle, a vote or XP.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

SWITCH = date(2026, 12, 6)  # battles live in the group, the old calls retired from Telegram (owner, 2026-12-06)
POST_GRACE = timedelta(minutes=10)
SETTLE_GRACE = timedelta(minutes=45)  # snapshot + 2 reads 10 minutes apart: settled about 15 minutes after the close
RESULTS_GRACE = timedelta(minutes=30)
RECHECK_WITHIN = timedelta(days=3)
ONCE = timedelta(days=30)  # an alert key is sent once (per battle and problem)


def _aware(t: datetime | None) -> datetime | None:
    from app.predictions import service

    return service._aware(t)


def _battles(db: Session, since: date) -> list[Any]:
    from app.models.predictions import PredQuestion

    return list(db.scalars(select(PredQuestion).where(PredQuestion.qtype == "battle", PredQuestion.ref_day >= since)
                           .order_by(PredQuestion.ref_day, PredQuestion.id)))


# --- the watchdog -------------------------------------------------------------------------------------------------------------------


def problems(db: Session, now: datetime, settings: Any) -> list[tuple[str, str]]:
    """(alert key, text) for everything wrong right now. Pure reads."""
    from app.models.predictions import PredQuestion
    from app.predictions import battles, community
    from app.predictions import telegram as tg

    if battles.mode(settings) != "live":
        return []
    out: list[tuple[str, str]] = []
    today = now.date()
    w = battles.window(today)
    main = [q for q in _battles(db, today - timedelta(days=7)) if q.kind == "battle"]
    todays = next((q for q in main if q.ref_day == today), None)
    if w is not None and now >= w["opens_at"] + POST_GRACE and now < w["locks_at"]:
        if todays is None:
            out.append((f"battles:missing:{today}", f"⚠️ Market Battles: today's battle ({today}) was not opened by {now:%H:%M} UTC."))
        elif not todays.tg_message_id:
            out.append((f"battles:unposted:{todays.id}", f"⚠️ Market Battles: today's battle #{todays.id} is open but not posted to the group."))
        elif not ((todays.evidence or {}).get("pin") or {}).get("pinned_at"):
            err = ((todays.evidence or {}).get("pin") or {}).get("error") or "no pin recorded"
            out.append((f"battles:unpinned:{todays.id}", f"⚠️ Market Battles: today's battle post isn't pinned ({err[:120]})."))
    for q in main:
        if q.status == "held":
            why = next((a.get("reason") for a in reversed(q.audit or []) if a.get("what") == "held"), "")
            out.append((f"battles:held:{q.id}", f"⚠️ Market Battle {q.ref_day} is on hold: {str(why)[:200]}. "
                                                f"Release or cancel it in Admin › Community › Predictions."))
        end = _aware(q.settles_at)
        if q.status == "locked" and end is not None and now > end + SETTLE_GRACE:
            snaps = (q.evidence or {}).get("snaps") or {}
            left = {n: [c for c in battles.snapshot_coins(q, n) if c not in (snaps.get(n) or {}).get("px", {})]
                    for n in battles.snapshot_times(q)}
            left = {n: c for n, c in left.items() if c}
            out.append((f"battles:late:{q.id}", f"⚠️ Market Battle {q.ref_day} isn't settled {int((now - end).total_seconds() // 60)} min after "
                                                f"the close. Unread: {left or 'none'}."))
        settled = _aware(q.settled_at) or _done_at(q)
        if q.status in ("settled", "void") and q.tg_message_id and not community.state(q).get("results_sent") \
                and settled is not None and now > settled + RESULTS_GRACE:
            out.append((f"battles:results:{q.id}", f"⚠️ Market Battle {q.ref_day} is {q.status} but its results message hasn't gone out."))
        rc = (q.evidence or {}).get("recheck") or {}
        if rc and not rc.get("ok"):
            out.append((f"battles:recheck:{q.id}", f"❗ Market Battle {q.ref_day}: an independent re-read disagrees with the settlement: "
                                                   f"{'; '.join(rc.get('diff') or [])[:300]}. Nothing was changed; check it before the next results."))
    group = str(tg.group_chat(settings) or "")
    for q in db.scalars(select(PredQuestion).where(PredQuestion.qtype != "battle", PredQuestion.tg_message_id.is_not(None),
                                                   PredQuestion.ref_day > SWITCH, PredQuestion.ref_day >= today - timedelta(days=2))):
        if str(q.tg_chat) == group:
            out.append((f"battles:oldpost:{q.id}", f"⚠️ An old higher / lower call ({q.slot}) was posted to the group although battles are live."))
    return out


def _done_at(q: Any) -> datetime | None:
    """When a battle was settled or made void, from its audit."""
    at = next((a.get("at") for a in reversed(q.audit or []) if a.get("what") in ("settled", "void", "cancelled")), None)
    return _aware(datetime.fromisoformat(at)) if at else None


def recheck(q: Any, now: datetime, minutes: Any = None) -> dict[str, Any]:
    """Re-read every snapshot price of a settled battle from Hyperliquid (the same 5-minute mean) and recompute the ranking from the
    stored prices. {"ok", "prices", "diff": [...], "at"}. Network: one 1-minute candle read per coin and snapshot."""
    from app.predictions import battles

    read = minutes or battles.read_minutes
    diff: list[str] = []
    n = 0
    snaps = (q.evidence or {}).get("snaps") or {}
    for name, at in battles.snapshot_times(q).items():
        px = (snaps.get(name) or {}).get("px") or {}
        for coin, stored in px.items():
            rows = read(coin, at)
            t = battles.twap(rows, at) if rows else None
            n += 1
            if t is None:
                diff.append(f"{name} {coin}: not readable now")
            elif abs(float(t["px"]) - float(stored)) > 1e-9 * max(1.0, abs(float(stored))):
                diff.append(f"{name} {coin}: settled {stored} vs re-read {t['px']}")
    prices, _hold = battles.prices_from(q)
    again = battles.rank(q, prices)
    res = (q.evidence or {}).get("battle") or {}
    if again.get("returns") != res.get("returns") or sorted(again.get("winners") or []) != sorted(res.get("winners") or []):
        diff.append(f"ranking recomputed {again.get('returns')} winners {again.get('winners')} vs settled {res.get('returns')} {res.get('winners')}")
    real = [d for d in diff if "not readable" not in d]  # a price no longer served is not a disagreement
    return {"ok": not real, "prices": n, "unreadable": len(diff) - len(real), "diff": (real or diff)[:8], "at": now.isoformat()}


async def watch(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    """The tick: recheck newly settled battles, then alert the owner about every open problem (each once)."""
    from app import alerts
    from app.predictions import battles

    if battles.mode(settings) == "off":
        return {"mode": "off"}
    checked = 0
    for q in _battles(db, now.date() - timedelta(days=7)):
        settled = _aware(q.settled_at)
        if q.status != "settled" or (q.evidence or {}).get("recheck") or settled is None or now - settled > RECHECK_WITHIN:
            continue
        try:
            rc = await asyncio.to_thread(recheck, q, now)
        except Exception as exc:  # noqa: BLE001 - a recheck failure is retried on the next tick
            log.warning("battlewatch: recheck of %s failed (%s)", q.slot, type(exc).__name__)
            continue
        q.evidence = {**(q.evidence or {}), "recheck": rc}
        db.commit()
        checked += 1
        log.info("battlewatch: recheck %s: %s (%s prices)%s", q.slot, "ok" if rc["ok"] else "DIFFERS", rc["prices"],
                 "" if rc["ok"] else f" {rc['diff']}")
    sent = 0
    for key, text in problems(db, now, settings):
        log.warning("battlewatch: %s", text)
        if await alerts.notify_owner(db, key, text, settings=settings, now=now, cooldown=ONCE):
            sent += 1
    return {"rechecked": checked, "alerts": sent}


# --- the daily report -------------------------------------------------------------------------------------------------------------


def _votes(db: Session, battle: bool, since: date, until: date) -> list[tuple[str, date, Any]]:
    """(player, day, question) of counted votes, battles or the old game, by vote day."""
    from app.models.predictions import PredQuestion, PredVote
    from app.predictions import analytics

    q = (select(PredVote.member_id, PredVote.tg_user_id, PredVote.voter_key, PredVote.voted_at, PredVote.option, PredQuestion)
         .join(PredQuestion, PredQuestion.id == PredVote.question_id).where(PredVote.status == "counted"))
    q = q.where(PredQuestion.qtype == "battle") if battle else q.where(PredQuestion.qtype != "battle")
    out = []
    for m, tg, key, at, opt, pq in db.execute(q).all():
        d = analytics._day(at)
        if d is not None and since <= d <= until:
            out.append((analytics._who(m, tg, key), d, (pq, opt)))
    return out


def measures(db: Session, now: datetime) -> dict[str, Any]:
    """The seven-day measures (owner, 2026-12-06), from SWITCH to yesterday, next to the old game's seven days before SWITCH."""
    from app.predictions import battles, community, progress

    y = now.date() - timedelta(days=1)
    b_all = _votes(db, True, date(2000, 1, 1), y)
    first: dict[str, date] = {}
    for p, d, _ in b_all:
        first[p] = min(first.get(p, d), d)
    old_before = {p for p, _d, _ in _votes(db, False, date(2000, 1, 1), SWITCH - timedelta(days=1))}
    days = [SWITCH + timedelta(days=i) for i in range((y - SWITCH).days + 1)] if y >= SWITCH else []
    daily = []
    for d in days:
        ps = {p for p, dd, _ in b_all if dd == d}
        new = {p for p in ps if first.get(p) == d}
        daily.append({"day": d.isoformat(), "players": len(ps), "new": len(new), "returning": len(ps) - len(new),
                      "from_old_game": len(ps & old_before), "first_game_ever": len(new - old_before)})
    played = [r for r in daily if markets_day(r["day"])]
    old = _votes(db, False, SWITCH - timedelta(days=7), SWITCH - timedelta(days=1))
    old_daily = Counter()
    for d in {d for _, d, _ in old}:
        old_daily[d] = len({p for p, dd, _ in old if dd == d})
    window = [x for x in b_all if x[1] >= SWITCH]
    picks = Counter()
    labels: dict[str, str] = {}
    for _p, _d, (q, opt) in window:
        if q.kind == "battle":
            picks[opt] += 1
            labels[opt] = battles.label_of(q, opt)
    total_picks = sum(picks.values())
    week = progress.monday(now.date())
    ch = battles.championship(db, week)
    qs = [q for q in _battles(db, SWITCH) if q.kind == "battle"]
    settle_rows = []
    for q in qs:
        end, settled = _aware(q.settles_at), _aware(q.settled_at)
        ev = q.evidence or {}
        settle_rows.append({"day": q.ref_day.isoformat(), "status": q.status, "posted": bool(q.tg_message_id),
                            "pinned": bool((ev.get("pin") or {}).get("pinned_at")), "split": bool((ev.get("post") or {}).get("split_at")),
                            "results": bool(community.state(q).get("results_sent")),
                            "late_min": int((settled - end).total_seconds() // 60) if settled and end else None,
                            "recheck": None if not ev.get("recheck") else bool(ev["recheck"].get("ok")),
                            "winner": ", ".join(battles.label_of(q, k) for k in (ev.get("battle") or {}).get("winners") or [])})
    return {"daily": daily, "battle_days": played,
            "old_avg": round(sum(old_daily.values()) / len(old_daily), 1) if old_daily else 0.0,
            "old_unique": len({p for p, _, _ in old}),
            "battle_avg": round(sum(r["players"] for r in played) / len(played), 1) if played else 0.0,
            "battle_unique": len({p for p, _, _ in window}),
            "sectors": [(labels[k], n, n / total_picks) for k, n in picks.most_common()] if total_picks else [],
            "championship": {"week": ch["week"], "players": len(ch["rows"]), "battles": ch["battles"],
                             "champions": len(ch["champions"]), "complete": ch["complete"]},
            "settlement": settle_rows}


def markets_day(iso: str) -> bool:
    from app.predictions import markets

    return markets.is_business_day(date.fromisoformat(iso))


def report_lines(db: Session, now: datetime, settings: Any) -> list[str]:
    from app.predictions import battles

    if battles.mode(settings) == "off":
        return []
    m = measures(db, now)
    last = m["daily"][-1] if m["daily"] else None
    L = [f"⚔️ Market Battles ({battles.mode(settings)}, since {SWITCH:%d %b})"]
    if last:
        L.append(f"• yesterday {last['players']} players: {last['new']} new to battles ({last['first_game_ever']} never played before), "
                 f"{last['returning']} returning; {last['from_old_game']} from the old game")
    L.append(f"• avg daily players: battles {m['battle_avg']} on {len(m['battle_days'])} battle days vs old game {m['old_avg']} "
             f"(7 days before); unique {m['battle_unique']} vs {m['old_unique']}")
    if m["sectors"]:
        L.append("• picks: " + " · ".join(f"{lab} {share:.0%}" for lab, _n, share in m["sectors"]))
    c = m["championship"]
    L.append(f"• championship week of {c['week']}: {c['players']} players over {c['battles']} battles"
             + (f", {c['champions']} champion(s)" if c["complete"] else ""))
    rows = m["settlement"][-5:]
    if rows:
        def flag(r: dict[str, Any]) -> str:
            bits = [r["status"]]
            if r["late_min"] is not None:
                bits.append(f"{r['late_min']} min after close")
            miss = [k for k in ("posted", "pinned", "split", "results") if not r[k] and not (k in ("split", "results") and r["status"] == "open")]
            if r["status"] == "open":
                miss = [k for k in ("posted", "pinned") if not r[k]]
            if miss:
                bits.append("missing " + "/".join(miss))
            if r["recheck"] is not None:
                bits.append("re-read ✓" if r["recheck"] else "re-read ✗")
            return f"{r['day'][5:]} {r['winner'] or ''} ({', '.join(bits)})".replace("  ", " ")
        L.append("• battles: " + " · ".join(flag(r) for r in rows))
    return L


__all__ = ["SWITCH", "measures", "problems", "recheck", "report_lines", "watch"]
