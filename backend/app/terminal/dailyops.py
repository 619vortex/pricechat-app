"""The owner's daily intelligence and performance report (owner, 2026-12-01: "Give me a daily consolidated intelligence and performance
report with actual examples"). One Telegram message a day, sent right after the AI editor's report (edreport.tick, REPORT_HOUR UTC), about
the last 24 hours:

- Intelligence Radar: the top items by value to traders (radar.top via the briefing), with their sources;
- Research Desk: what Terminal discovered, in sentences (research.discoveries);
- Viral Radar: what it read, the strongest posts, and X spending against its own cap;
- pictures: every published picture's automated audit (licence, credit, subject), with a flagged example;
- Kiwi Reconnect: the drafts (shadow) or tags (live), with replies and returns;
- production: jobs failing, the slowest jobs, the database size.

Read only: each section is built on its own, so one failing (a mode off, a table missing) never stops the others. Examples, not counts
alone. Kept under Telegram's 4,096 characters.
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


def message(db: Session, now: datetime, settings: Any) -> str:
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


REPORT_HOUR = 8  # UTC, the hour the AI editor's report goes out (edreport.REPORT_HOUR); this one follows it


async def tick(db: Session, now: datetime, settings: Any) -> str:
    """From the radar job (every 5 minutes): once a day from REPORT_HOUR UTC, send the consolidated report to the owner. The day it was sent
    is kept in the radar's own state (ExSetting radar.state), never in the AI editor's tables."""
    import asyncio

    from app import alerts
    from app.radar import memory

    today = now.date().isoformat()
    if now.hour < REPORT_HOUR:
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
