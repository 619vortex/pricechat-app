"""The owner's daily report (app/terminal/dailyops).

Owner, 2026-12-27: "Redesign all Price Chat owner Telegram reports ... one concise daily executive report at 10 AM Dubai time, readable within
15 seconds ... Show trends and changes rather than repeating yesterday's information. Never confuse missing data with zero."

- message(): the executive report, the ONLY scheduled owner message (REPORT_HOUR = 06:00 UTC = 10:00 Dubai) while OWNER_REPORT=executive:
  growth, news, ads, community, what waits for approval, what needs the owner, today's priorities. Each metric comes from collect(): None
  means "not measured / not recorded on this server" and prints "no data"; 0 is printed only for a measured zero. Each section is built on
  its own, so one failing renders "no data" and never stops the others. Short: about 900 characters.
- detail(): the previous long intelligence and performance report (owner, 2026-12-01: radar, research, viral, pictures, readers, reconnect,
  predictions, battles, pulse, production). Served by Admin › Terminal (GET /terminal/ops/detail), no longer sent; OWNER_REPORT=legacy
  sends it at 08:00 UTC as before.

Read only (the sent-marker excepted, in tick()).
"""

from __future__ import annotations

import os
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session


def _cut(s: Any, n: int = 110) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _intel(db: Session, now: datetime, settings: Any) -> list[str]:
    from app.radar import briefing

    b = briefing.build(db, now, settings)
    top = b.get("top") or []
    L = [f"🔎 Top intelligence ({len(top)} items worth a trader's time)"]
    for t in top[:3]:
        src = ", ".join(t.get("sources") or [])[:60]
        L.append(f"• [{t.get('value')}] {_cut(t.get('title'))}" + (f" — {src}" if src else ""))
    return L if top else [L[0], "• none above the value bar"]


def _research(db: Session, now: datetime) -> list[str]:
    from app.models.radar import RdResearch
    from app.radar import research

    found = research.discoveries(db, now)
    open_n = int(db.scalar(select(func.count(RdResearch.id)).where(RdResearch.status.in_(("open", "investigating", "watching")))) or 0)
    L = [f"🧪 Research Desk ({len(found)} discoveries, {open_n} questions open)"]
    L += [f"• {_cut(d['text'], 220)}" for d in found[:3]] or ["• nothing new settled today"]
    return L


def _viral(db: Session, now: datetime, settings: Any) -> list[str]:
    from app.models.radar import RdViral
    from app.radar import viral

    rows = list(db.scalars(select(RdViral).where(RdViral.first_seen >= now - timedelta(hours=24)).order_by(RdViral.score.desc())))
    spent = viral._spent_month(db, now)
    cap = float(getattr(settings, "viral_radar_monthly_usd", 8.0) or 0)
    reads = str(getattr(settings, "viral_radar_reads", "off"))
    kinds = Counter(v.kind for v in rows)
    L = [f"🔥 Viral Radar (reads {reads}; {len(rows)} new posts; ${spent:.2f} of ${cap:.0f} this month)"]
    for v in rows[:2]:
        snaps = v.snapshots or []
        vel = ""
        if len(snaps) >= 2:
            (t0, *a), (t1, *b2) = snaps[0], snaps[-1]
            hours = max((datetime.fromisoformat(t1) - datetime.fromisoformat(t0)).total_seconds() / 3600, 0.1)
            vel = f", +{round((sum(b2[:3]) - sum(a[:3])) / hours)}/h"
        status = (v.verification or {}).get("status", "pending")
        who = f"@{v.handle}" if v.handle else "an account not looked up"
        L.append(f"• {who} ({v.kind}, {status}{vel}): {_cut(v.text, 120)}")
    if rows:
        L.append("• kinds: " + ", ".join(f"{k} {n}" for k, n in kinds.most_common(4)))
    elif reads != "on":
        L.append("• reads are off")
    else:
        L.append("• no new posts")
    return L


def _pictures(db: Session, now: datetime) -> list[str]:
    from app.models.newsdesk import NdValidation

    rows = list(db.scalars(select(NdValidation).where(NdValidation.kind == "image", NdValidation.created_at >= now - timedelta(hours=24))))
    flagged = [r for r in rows if r.flag]
    lic = Counter(str((r.data or {}).get("licence") or "none") for r in rows)
    L = [f"🖼 Pictures published ({len(rows)} audited, {len(flagged)} flagged)"]
    if lic:
        L.append("• licences: " + ", ".join(f"{k} {n}" for k, n in lic.most_common(4)))
    for r in flagged[:2]:
        d = r.data or {}
        L.append(f"• ⚠️ {_cut(d.get('headline'), 80)} — {_cut('; '.join(d.get('problems') or []), 120)}")
    if rows and not flagged:
        d = rows[-1].data or {}
        L.append(f"• e.g. {_cut(d.get('headline'), 80)} — {_cut(d.get('credit') or d.get('library') or '', 70)}")
    return L


def _readers(db: Session, now: datetime, settings: Any) -> list[str]:
    """What the owner's imported Telegram Statistics taught (app/newsdesk/readers): lessons learnt and dropped."""
    from app.newsdesk import readers

    return readers.report_lines(db, now, settings)


def _reconnect(db: Session, now: datetime) -> list[str]:
    from app.community import reconnect
    from app.models.reconnect import KrTag

    tags = list(db.scalars(select(KrTag).where(KrTag.picked_at >= now - timedelta(hours=24)).order_by(KrTag.id)))
    st = reconnect.stats(db, now)
    mode = "live" if any(t.mode == "live" for t in tags) else "shadow"
    blk = st.get(mode) or {}
    L = [f"🤝 Member Reconnect ({mode}: {len(tags)} today; replies {blk.get('reply_rate') if blk.get('reply_rate') is not None else '—'}%, "
         f"returns {blk.get('return_rate') if blk.get('return_rate') is not None else '—'}% of {blk.get('settled', 0)} settled; {st.get('optouts', 0)} opted out)"]
    import re as _re
    L += [f"• {_cut(_re.sub(r'<[^>]+>', '', (t.text or '').split(chr(10))[0]), 160)}" for t in tags[:2]] or ["• no drafts today"]
    return L


def _predictions(db: Session, now: datetime) -> list[str]:
    """Owner, 2026-12-01: daily unique players, returning players and participation growth (app/predictions/analytics definitions:
    a player is a person, a Passport or a Telegram account; returning = voted on an earlier day)."""
    from app.predictions import analytics

    week = analytics.compute(db, now, days=7)
    before = analytics.compute(db, now - timedelta(days=7), days=7)
    y = week["daily"][-2] if len(week["daily"]) >= 2 else {"players": 0, "new": 0, "returning": 0, "votes": 0}
    a, b = week["totals"]["players"], before["totals"]["players"]
    growth = f"{(a - b) / b:+.0%}" if b else ("new" if a else "—")
    L = [f"🎯 Predictions (yesterday {y['players']} players: {y['new']} new, {y['returning']} returning; {y['votes']} calls)",
         f"• last 7 days {a} players vs {b} the week before ({growth})"]
    ret = analytics.compute(db, now, days=60).get("retention_summary") or {}

    def pct(k: str) -> str:
        return f"{ret[k]:.0%}" if ret.get(k) is not None else "not yet"
    L.append(f"• retention of new players: 1 day {pct('d1')} · 7 days {pct('d7')} · 30 days {pct('d30')}")
    return L


def _production(db: Session, now: datetime, settings: Any) -> list[str]:
    from app.models.routing import ScheduledJob

    jobs = list(db.scalars(select(ScheduledJob)))
    failing = [j for j in jobs if j.consecutive_failures and j.enabled]
    slow = sorted((j for j in jobs if j.last_duration_ms and j.last_run_at and j.last_run_at >= now - timedelta(hours=24)),
                  key=lambda j: -(j.last_duration_ms or 0))[:3]
    L = [f"⚙️ Production ({len(failing)} jobs failing)"]
    for j in failing[:3]:
        L.append(f"• ❌ {j.name}: {j.consecutive_failures} in a row — {_cut(j.last_error, 90)}")
    if slow:
        L.append("• slowest: " + ", ".join(f"{j.name} {round((j.last_duration_ms or 0) / 1000)}s" for j in slow))
    try:
        url = str(getattr(settings, "database_url", "") or "")
        path = url.split("///", 1)[1] if url.startswith("sqlite") and "///" in url else ""
        if path and os.path.exists(path):
            L.append(f"• database {os.path.getsize(path) / 1e9:.2f} GB")
    except Exception:  # noqa: BLE001
        pass
    return L


SECTIONS = ("intel", "research", "viral", "pictures", "readers", "reconnect", "predictions", "production")


def detail(db: Session, now: datetime, settings: Any) -> str:
    """The long intelligence and performance report (the owner's daily message until 2026-12-27; now the dashboard's detail)."""
    day = (now - timedelta(days=1)).date().isoformat()
    L = [f"📡 Terminal · {day} → today · intelligence and performance", ""]
    build = {"intel": lambda: _intel(db, now, settings), "research": lambda: _research(db, now), "viral": lambda: _viral(db, now, settings),
             "pictures": lambda: _pictures(db, now), "readers": lambda: _readers(db, now, settings), "reconnect": lambda: _reconnect(db, now),
             "predictions": lambda: _predictions(db, now), "production": lambda: _production(db, now, settings)}
    names = list(SECTIONS)
    from app.terminal import battlewatch  # owner, 2026-12-06: the seven-day Market Battles measures, while battles are on

    build["battles"] = lambda: battlewatch.report_lines(db, now, settings)
    names.insert(names.index("predictions") + 1, "battles")
    from app.pulse import modes as _pulse_modes

    if _pulse_modes.mode(settings) != "off":  # Telegram Pulse (owner, 2026-12-03): a short section only while PULSE_MODE is not off
        from app.pulse import view as _pulse_view

        build["pulse"] = lambda: _pulse_view.report_lines(db, now, settings)
        names.insert(names.index("production"), "pulse")
    for name in names:
        try:
            part = build[name]()
        except Exception as e:  # noqa: BLE001
            db.rollback()
            part = [f"• {name}: not available ({type(e).__name__})"]
        if part:
            L += part + [""]
    text = "\n".join(L).strip()
    return text if len(text) <= 4000 else text[:3990] + "…"


# ------------------------------------------------------------------ the executive report (owner, 2026-12-27)

REPORT_HOUR = 6  # UTC = 10:00 Dubai: the executive report
LEGACY_REPORT_HOUR = 8  # UTC, OWNER_REPORT=legacy: the long report, right after the AI editor's report (edreport.REPORT_HOUR)
NO_DATA = "no data"
EXEC_MAX = 1000  # characters: readable in 15 seconds


def _aw(t: datetime | None) -> datetime | None:
    from datetime import timezone

    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=timezone.utc))


def _at(points: list[tuple[datetime, int]], t: datetime, tol: timedelta) -> int | None:
    """The last value at or before `t`, taken no earlier than `t - tol`; None when there is no such reading (never a guess)."""
    got = [v for ts, v in points if t - tol <= ts <= t]
    return got[-1] if got else None


def _delta(a: int | None, b: int | None) -> int | None:
    return a - b if a is not None and b is not None else None


FRESH = timedelta(hours=48)  # an audience count older than this is not "now"
STALE = timedelta(hours=12)  # older than this, the report says when it was taken


def _series(points: list[tuple[datetime, int]], now: datetime) -> dict[str, Any] | None:
    """The latest reading (within FRESH of now) and its change against the readings about 1 and 7 days BEFORE IT, so a count that stopped
    updating never shows as "no change": without a reading at the right age the change is None."""
    pts = [(t, v) for t, v in points if t <= now]
    if not pts or now - pts[-1][0] > FRESH:
        return None
    at, cur = pts[-1]
    return {"now": cur, "at": at.isoformat(), "stale": now - at > STALE,
            "d1": _delta(cur, _at(pts, at - timedelta(days=1), timedelta(hours=12))),
            "d7": _delta(cur, _at(pts, at - timedelta(days=7), timedelta(hours=24)))}


def _job_on(settings: Any, name: str) -> bool:
    try:
        return name not in settings.jobs_off([name])
    except Exception:  # noqa: BLE001
        return False


def tg_growth(db: Session, now: datetime) -> list[dict[str, Any]] | None:
    """Telegram channel / group members now, and their change over 1 and 7 days, per chat (the channel's own hourly count from Telegram
    Pulse, the authorised chats' snapshots). A chat with no reading in the last 48 h is left out; None when no chat has one."""
    from app.models.pulse import PlSubscriber
    from app.models.social_intel import GrowthSnapshot

    since = now - timedelta(days=8, hours=12)
    series: dict[str, dict[str, Any]] = {}
    for chat, chat_id, count, at in db.execute(select(PlSubscriber.chat, PlSubscriber.chat_id, PlSubscriber.count, PlSubscriber.at)
                                                .where(PlSubscriber.at >= since, PlSubscriber.at <= now).order_by(PlSubscriber.at)):
        k = str(chat_id) if chat_id is not None else str(chat)
        series.setdefault(k, {"label": str(chat or k), "points": [], "pulse": True})["points"].append((_aw(at), int(count)))
    for subj, label, members, at in db.execute(select(GrowthSnapshot.subject, GrowthSnapshot.label, GrowthSnapshot.members, GrowthSnapshot.taken_at)
                                                .where(GrowthSnapshot.kind == "telegram_chat", GrowthSnapshot.members.is_not(None),
                                                       GrowthSnapshot.taken_at >= since, GrowthSnapshot.taken_at <= now)
                                                .order_by(GrowthSnapshot.taken_at)):
        if series.get(str(subj), {}).get("pulse"):
            continue  # the channel's own Pulse count wins over a snapshot of the same chat
        series.setdefault(str(subj), {"label": str(label or subj), "points": []})["points"].append((_aw(at), int(members)))
    out = []
    for v in series.values():
        got = _series(v["points"], now)
        if got is not None:
            out.append({"label": v["label"], **got})
    out.sort(key=lambda r: -r["now"])
    return out[:2] or None


def x_growth(db: Session, now: datetime) -> dict[str, Any] | None:
    """X followers and their change (x_conversion.daily_summary), and the impressions / likes + reposts of the last 7 days' posts measured at
    24 h, against the 7 days before. Impressions are None when no post was measured (not 0)."""
    from app.growth import performance
    from app.social import x_conversion

    d = x_conversion.daily_summary(db, now)
    f = _series([(_aw(t), v) for t, v in performance._followers(db, now - timedelta(days=8))], now)  # noqa: SLF001
    w = d.get("last_7d") or {}
    measured = bool(w.get("posts"))
    imp = int(w.get("impressions") or 0) if measured else None
    prev_imp = None
    try:
        p = (x_conversion.daily_summary(db, now - timedelta(days=7)).get("last_7d") or {})
        prev_imp = int(p.get("impressions") or 0) if p.get("posts") else None
    except Exception:  # noqa: BLE001
        db.rollback()
    if f is None and imp is None:
        return None
    return {"followers": f["now"] if f else None, "d1": f["d1"] if f else None, "d7": f["d7"] if f else None,
            "at": f["at"] if f else None, "stale": bool(f and f["stale"]), "impressions_7d": imp,
            "impressions_prev_7d": prev_imp, "engagement_7d": (int(w.get("likes") or 0) + int(w.get("reposts") or 0)) if measured else None}


def news(db: Session, now: datetime, settings: Any) -> dict[str, Any] | None:
    """Posts published in the last 24 h against the 24 h before and the 7-day daily average, on each platform whose posts THIS server
    records: Telegram from the channel's own record (PULSE_OWN_METRICS) or the News Desk Telegram lane while it runs here; X from the News
    Desk X lane while it runs here. A platform published from elsewhere (the Spark publisher) is None, never 0. Original discoveries:
    Terminal findings published and settled exclusive in the last day (TERMINAL_FINDINGS). Delivery failures: kept for the dashboard."""
    from app.models.newsdesk import NdPost, NdTelegramPost
    from app.models.pulse import PlPost

    def counts(model: Any, col: Any, *where: Any) -> dict[str, Any]:
        def n(a: datetime, b: datetime) -> int:
            return int(db.scalar(select(func.count()).select_from(model).where(col >= a, col < b, *where)) or 0)

        return {"d1": n(now - timedelta(days=1), now), "prev": n(now - timedelta(days=2), now - timedelta(days=1)),
                "avg7": round(n(now - timedelta(days=7), now) / 7, 1)}

    tg = x = None
    if str(getattr(settings, "pulse_own_metrics", "off")) == "on":
        tg = counts(PlPost, PlPost.published_at)
    elif _job_on(settings, "newsdesk.telegram"):
        tg = counts(NdTelegramPost, NdTelegramPost.delivered_at, NdTelegramPost.status == "delivered")
    if _job_on(settings, "newsdesk.tick"):
        x = counts(NdPost, NdPost.published_at, NdPost.status == "published")
    views = None
    rows = list(db.execute(select(PlPost.views, PlPost.reactions_total).where(PlPost.published_at >= now - timedelta(days=1),
                                                                                PlPost.published_at <= now, PlPost.views.is_not(None))))
    if rows:
        views = {"views": sum(int(v or 0) for v, _ in rows), "reactions": sum(int(r or 0) for _, r in rows)}
    original = None
    if str(getattr(settings, "terminal_findings", "off")) == "on":
        from app.terminal import findings

        o = findings.originality(db, now, 1)
        original = {"published": int(o.get("published") or 0), "exclusive": int(o.get("exclusive") or 0)}
    from app import alerts
    from app.models.alerts import OwnerAlert

    failed = int(db.scalar(select(func.count()).select_from(OwnerAlert).where(
        OwnerAlert.key.like(alerts.DIGEST_PREFIX + "newsdesk:delivery:%"), OwnerAlert.last_sent_at >= now - timedelta(days=1),
        OwnerAlert.last_sent_at <= now)) or 0)
    if tg is None and x is None and views is None and original is None:
        return None
    return {"telegram": tg, "x": x, "tg_views": views, "original": original, "delivery_failed": failed}


def ads_numbers(db: Session, settings: Any) -> dict[str, Any] | None:
    """Telegram Ads spend and cost per joiner (Admin › Telegram Ads): None unless a spend was entered for a campaign. No other advertising
    spend is recorded anywhere, so nothing else is guessed."""
    from app.gummy_game import ads

    from app.models.gummy_life import TgAdUser

    spend = round(sum(float(c.get("spend_usd") or 0) for c in ads.campaigns(db).values()), 2)
    if spend <= 0:
        return None
    joined = int(db.scalar(select(func.count(TgAdUser.id)).where(TgAdUser.campaign != ads.TEST, TgAdUser.existing.is_(False),
                                                                 TgAdUser.joined_at.is_not(None))) or 0)  # as ads.report's total counts them
    return {"spend": spend, "joined": joined, "per_join": round(spend / joined, 2) if joined else None}


def affiliates(db: Session, now: datetime) -> dict[str, Any] | None:
    """Affiliate partner commissions (app/partners/stats.executive): None while no partner API is connected ("not connected")."""
    from app.partners import stats

    return stats.executive(db, now)


def community(db: Session, now: datetime) -> dict[str, Any] | None:
    """Messages and active members (people, not bots) in the authorised chats: last 24 h against the 7-day daily average, and returning
    posters (of last week's posters, the share who posted again this week). None when no message at all was recorded in 7 days: ingestion
    off is not a silent community."""
    from app.models.telegram import TelegramMessage

    human = (TelegramMessage.author_is_bot.is_(False),)

    def n(a: datetime, b: datetime) -> int:
        return int(db.scalar(select(func.count(TelegramMessage.id)).where(TelegramMessage.sent_at >= a, TelegramMessage.sent_at < b, *human)) or 0)

    def people(a: datetime, b: datetime) -> set[int]:
        return {int(u) for (u,) in db.execute(select(TelegramMessage.author_id).where(TelegramMessage.sent_at >= a, TelegramMessage.sent_at < b,
                                                                                       TelegramMessage.author_id.is_not(None), *human).distinct())}

    week = n(now - timedelta(days=7), now)
    if week == 0:
        return None
    this_week, last_week = people(now - timedelta(days=7), now), people(now - timedelta(days=14), now - timedelta(days=7))
    return {"messages": n(now - timedelta(days=1), now), "messages_avg7": round(week / 7, 1),
            "active": len(people(now - timedelta(days=1), now)),
            "returning_pct": round(100 * len(this_week & last_week) / len(last_week)) if last_week else None}


def awaiting(db: Session, settings: Any) -> dict[str, Any] | None:
    """Findings waiting for the owner's approval (Terminal › Findings) and Telegram Pulse drafts awaiting approval, with the top headlines."""
    from app.models.findings import TmFinding
    from app.models.pulse import PlCandidate

    found = list(db.scalars(select(TmFinding).where(TmFinding.status == "pending").order_by(TmFinding.score.desc(), TmFinding.found_at.desc())))
    pulse = list(db.scalars(select(PlCandidate).where(PlCandidate.status == "awaiting_approval").order_by(PlCandidate.score.desc())))
    if not (str(getattr(settings, "terminal_findings", "off")) == "on" or found or pulse):
        return None
    heads = [f.headline for f in found[:2]] + [c.title for c in pulse[: max(0, 2 - len(found))]]
    return {"findings": len(found), "pulse": len(pulse), "total": len(found) + len(pulse), "headlines": heads}


def needs_you(db: Session, now: datetime) -> list[dict[str, Any]]:
    from app import alerts

    return alerts.open_problems(db, now)["needs_you"]


def collect(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    """Every number the executive report shows. A section that fails is recorded as failed (rendered "no data"), never raised."""
    parts: dict[str, Any] = {"tg": lambda: tg_growth(db, now), "x": lambda: x_growth(db, now), "news": lambda: news(db, now, settings),
                             "ads": lambda: ads_numbers(db, settings), "partners": lambda: affiliates(db, now), "community": lambda: community(db, now),
                             "awaiting": lambda: awaiting(db, settings), "needs": lambda: needs_you(db, now)}
    out: dict[str, Any] = {"failed": []}
    for name, fn in parts.items():
        try:
            out[name] = fn()
        except Exception as e:  # noqa: BLE001 - one section never stops the others
            db.rollback()
            out[name] = None
            out["failed"].append(f"{name}: {type(e).__name__}")
    return out


def partners_line(p: dict[str, Any] | None) -> str:
    """🤝 Partners: $X confirmed · $Y pending · N sales 24h (7d M). A commission the partner doesn't report is "—", never $0."""
    if not p:
        return "🤝 Partners: not connected"

    def usd(v: float | None) -> str:
        return "—" if v is None else f"${v:,.2f}"

    cur = f" {p['currency']}" if p.get("currency") and p["currency"] != "USD" else ""
    return (f"🤝 Partners: {usd(p.get('approved'))}{cur} confirmed · {usd(p.get('pending'))} pending · "
            f"{p.get('sales_24h', 0)} sales 24h (7d {p.get('sales_7d', 0)}) · {p.get('clicks_24h', 0)} clicks")


def _num(v: int | float | None) -> str:
    if v is None:
        return "—"
    v = float(v)
    if abs(v) >= 10_000:
        return f"{v / 1000:.1f}k".replace(".0k", "k")
    return f"{int(v):,}" if v == int(v) else f"{v:,.1f}"


def _avg(v: float | None) -> str:
    """A daily average: whole numbers from 10 up (1,583/day, not 1,583.3/day)."""
    return _num(round(v) if v is not None and v >= 10 else v)


def _chg(v: int | None) -> str:
    """A change: ▲12 / ▼3 / =0 for a measured value, — when it couldn't be measured."""
    if v is None:
        return "—"
    return f"▲{_num(v)}" if v > 0 else f"▼{_num(-v)}" if v < 0 else "=0"


def _pct(cur: float | None, base: float | None) -> str:
    if cur is None or base is None or base <= 0:
        return ""
    p = round(100 * (cur - base) / base)
    return f" {'▲' if p > 0 else '▼' if p < 0 else '='}{abs(p)}%"


def _short(s: Any, n: int = 48) -> str:
    s = " ".join(str(s or "").split())
    for pre in ("Price Chat alert: ", "Price Chat: ", "⚠️ ", "🚨 "):
        s = s.removeprefix(pre)
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def priorities(d: dict[str, Any]) -> list[str]:
    """Up to three things to do today, by fixed rules (no model): an open critical problem, approvals waiting, a follower drop, publishing
    gone quiet or well below its average, delivery failures, a much quieter community."""
    out: list[str] = []
    for p in (d.get("needs") or [])[:1]:
        out.append(f"Fix: {_short(p.get('text'), 40)}")
    a = d.get("awaiting") or {}
    if a.get("total"):
        out.append(f"Review {a['total']} item{'s' if a['total'] != 1 else ''} awaiting approval")
    drops = [(t["label"], t["d1"]) for t in (d.get("tg") or []) if t.get("d1") is not None and t["d1"] < 0]
    x = d.get("x") or {}
    if x.get("d1") is not None and x["d1"] < 0:
        drops.append(("X", x["d1"]))
    if drops:
        lbl, v = min(drops, key=lambda r: r[1])
        out.append(f"Check why {lbl} lost {-v} followers")
    n = d.get("news") or {}
    for plat, lbl in (("telegram", "Telegram"), ("x", "X")):
        c = n.get(plat)
        if c and c["d1"] == 0 and c["avg7"] > 0:
            out.append(f"No {lbl} news in 24 h: check publishing")
        elif c and c["avg7"] >= 4 and c["d1"] < 0.5 * c["avg7"]:
            out.append(f"{lbl} news well below average ({c['d1']} vs {_avg(c['avg7'])}/day)")
    if n.get("delivery_failed"):
        out.append(f"{n['delivery_failed']} post deliveries failed: see dashboard")
    c = d.get("community") or {}
    if c.get("messages_avg7") and c.get("messages") is not None and c["messages"] < 0.7 * c["messages_avg7"]:
        out.append("Community quieter than usual: plan a prompt")
    return out[:3] or ["Nothing urgent"]


def render(d: dict[str, Any], now: datetime) -> str:
    """The executive report from collect()'s numbers. "no data" = not measured; numbers are printed only when measured."""
    L = [f"📊 Price Chat · {now:%a %d %b}"]
    tg, x = d.get("tg"), d.get("x")
    def asof(r: dict[str, Any]) -> str:
        return f", as of {datetime.fromisoformat(r['at']):%d %b %H:%M}" if r.get("stale") and r.get("at") else ""

    g = [f"TG {t['label']} {_num(t['now'])} (1d {_chg(t['d1'])} · 7d {_chg(t['d7'])}{asof(t)})" for t in (tg or [])] or [f"TG {NO_DATA}"]
    if x and x.get("followers") is not None:
        g.append(f"X {_num(x['followers'])} (1d {_chg(x['d1'])} · 7d {_chg(x['d7'])}{asof(x)})")
    else:
        g.append(f"X {NO_DATA}")
    L.append("📈 " + "\n   ".join(g))
    n = d.get("news")
    v = []
    if x and x.get("impressions_7d") is not None:
        v.append(f"X {_num(x['impressions_7d'])} views/7d{_pct(x['impressions_7d'], x.get('impressions_prev_7d'))}, "
                 f"{_num(x.get('engagement_7d'))} likes+reposts")
    if not n:
        L.append(f"📰 News: {NO_DATA}" + (f"\n   {v[0]}" if v else ""))
    else:
        bits = []
        for plat, lbl in (("telegram", "TG"), ("x", "X")):
            c = n.get(plat)
            bits.append(f"{lbl} {c['d1']}{_pct(c['d1'], c['avg7'])} vs {_avg(c['avg7'])}/day" if c else f"{lbl} {NO_DATA}")
        o = n.get("original")
        line = "📰 Published 24h: " + " · ".join(bits)
        if o is not None:
            line += f"\n   Original: {o['exclusive']} exclusive of {o['published']} findings posted"
        tv = n.get("tg_views")
        v.append(f"TG {_num(tv['views'])} views, {_num(tv['reactions'])} reactions" if tv else f"TG views {NO_DATA}")
        line += "\n   " + " · ".join(v)
        if n.get("delivery_failed"):
            line += f"\n   ⚠️ {n['delivery_failed']} delivery failures (dashboard)"
        L.append(line)
    a = d.get("ads")
    L.append("💰 Ads: not tracked yet" if not a else
             f"💰 Ads: ${_num(a['spend'])} spent · {a['joined']} joined · " + (f"${a['per_join']:.2f}/joiner" if a.get("per_join") is not None else "cost/joiner —"))
    L.append(partners_line(d.get("partners")))
    c = d.get("community")
    if not c:
        L.append(f"👥 Community: {NO_DATA}")
    else:
        ret = f" · returning {c['returning_pct']}%" if c.get("returning_pct") is not None else ""
        L.append(f"👥 {_num(c['messages'])} msgs{_pct(c['messages'], c['messages_avg7'])} vs {_avg(c['messages_avg7'])}/day · "
                 f"{_num(c['active'])} active{ret}")
    aw = d.get("awaiting")
    if aw is None:
        L.append(f"✅ Awaiting you: {NO_DATA}")
    elif not aw["total"]:
        L.append("✅ Awaiting you: nothing")
    else:
        L.append(f"✅ Awaiting you: {aw['total']}" + "".join(f"\n   • {_short(h)}" for h in aw["headlines"][:2]))
    needs = d.get("needs")
    if needs is None:
        L.append(f"🚨 Needs you: {NO_DATA}")
    elif not needs:
        L.append("🚨 Needs you: nothing")
    else:
        L.append(f"🚨 Needs you: {len(needs)}" + "".join(f"\n   • {_short(p.get('text'), 60)}" for p in needs[:2]))
    L.append("🎯 Today: " + " · ".join(f"{i}) {p}" for i, p in enumerate(priorities(d), 1)))
    text = "\n".join(L)
    return text if len(text) <= EXEC_MAX else text[: EXEC_MAX - 1] + "…"


def message(db: Session, now: datetime, settings: Any) -> str:
    """The executive report (owner, 2026-12-27). OWNER_REPORT=legacy: the long report (detail) instead."""
    from app import alerts

    if not alerts.executive(settings):
        return detail(db, now, settings)
    return render(collect(db, now, settings), now)


async def tick(db: Session, now: datetime, settings: Any) -> str:
    """From the daily-report job (every 10 minutes): once a day from REPORT_HOUR UTC (LEGACY_REPORT_HOUR with OWNER_REPORT=legacy), send the
    report to the owner. The day it was sent is kept in the radar's own state (ExSetting radar.state), never in the AI editor's tables."""
    import asyncio

    from app import alerts
    from app.radar import memory

    today = now.date().isoformat()
    if now.hour < (REPORT_HOUR if alerts.executive(settings) else LEGACY_REPORT_HOUR):
        return ""
    st, s = memory._state(db, now)
    if s.get("ops_report_sent") == today:
        return ""
    text = await asyncio.to_thread(message, db, now, settings)
    st, s = memory._state(db, now)
    s["ops_report_sent"] = today
    memory._save(st, s, now)
    db.commit()
    await alerts.notify_owner(db, f"ops:report:{today}", text, settings=settings, now=now, cooldown=False)
    return "sent"
