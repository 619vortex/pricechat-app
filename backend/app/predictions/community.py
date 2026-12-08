"""Predictions as a Telegram community game (2026-11-29, owner): entry announcements, the live player list, milestones, a 30-minute
reminder, the split at the lock, results with winners / XP / streaks, and a weekly leaderboard. Short messages, never repeated.

Privacy: a player who chose "🕶 Stay anonymous" (pred_tg_users.anonymous) is never named in the group: not in entries, the player list,
winners, streaks or boards; they're counted. Website votes are counted, never named (those players never saw the notice). Higher /
Lower choices are never shown before the lock.

No spam, no repeats:
- every group message is recorded on the call (q.evidence["community"]) before it is sent, so a restart can't send it twice;
- entries that arrive close together become one message ("🎯 @a, @b and 3 others entered…"), at least ENTRY_GAP apart, at most
  MAX_ENTRY_MESSAGES per post; after that entries are only counted on the post. Each player is announced once per call
  (pred_votes.announced_at); a changed call is never announced;
- a milestone (10 / 25 / 50 players) rides on the next entry message when there is one, else goes alone, once;
- transient messages (entries, milestones, the reminder, the lock) are left to the main chat's tidy-up (Trading OS deletes bot
  messages after a few minutes); results and the weekly board are kept (autodelete.keep).
"""

from __future__ import annotations

import html
import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.predictions import PredQuestion, PredTgUser, PredVote
from app.predictions import rules, service

log = logging.getLogger(__name__)

ENTRY_GAP = timedelta(minutes=3)
MAX_ENTRY_MESSAGES = 6
MILESTONES = (10, 25, 50)  # unique players on the day's post (owner, 2026-12-01)
REMIND_BEFORE = timedelta(minutes=30)
NAMES_IN_POST = 20
WEEKLY_BOARD_AT = (6, 12)  # Sunday 12:00 UTC (owner, 2026-12-01; was Monday): the week so far, Monday to Saturday settled


def e(s: Any) -> str:
    return html.escape(str(s or ""), quote=False)


# --- names and players ---------------------------------------------------------------------------------------------------------------


def tg_user(db: Session, tg_user_id: int | None) -> PredTgUser | None:
    return db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == tg_user_id)) if tg_user_id else None


def public_name(db: Session, tg_user_id: int | None) -> str | None:
    """How a Telegram player is named in the group: @username, else first name; None when anonymous or unknown."""
    tu = tg_user(db, tg_user_id)
    if tu is None or tu.anonymous or tu.is_bot:
        return None
    if tu.username:
        return "@" + tu.username
    return (tu.first_name or "").strip() or None


def players(db: Session, qs: list[PredQuestion]) -> dict[str, Any]:
    """Distinct people across these calls: {"total", "names" (public, entry order), "anonymous", "web"}."""
    seen: dict[str, str | None] = {}
    anon = web = 0
    rows = db.scalars(select(PredVote).where(PredVote.question_id.in_([q.id for q in qs] or [0]), PredVote.status == "counted")
                      .order_by(PredVote.voted_at, PredVote.id))
    for v in rows:
        key = f"m:{v.member_id}" if v.member_id else f"t:{v.tg_user_id}" if v.tg_user_id else v.voter_key
        if key in seen:
            continue
        name = public_name(db, v.tg_user_id) if v.tg_user_id else None
        seen[key] = name
        if name is None:
            if v.tg_user_id:
                anon += 1
            else:
                web += 1
    names = [n for n in seen.values() if n]
    return {"total": len(seen), "names": names, "anonymous": anon, "web": web}


def players_line(db: Session, qs: list[PredQuestion], limit: int = NAMES_IN_POST) -> str:
    """For the post: "👥 18 players: @a, @b, Jo +11 more · 2 anonymous" (no choices, ever)."""
    p = players(db, qs)
    if not p["total"]:
        return "👥 No players yet: be the first."
    shown = p["names"][:limit]
    extra = len(p["names"]) - len(shown)
    parts = [", ".join(e(n) for n in shown)] if shown else []
    if extra > 0:
        parts.append(f"+{extra} more")
    hidden = p["anonymous"] + p["web"]
    tail = f" · {hidden} anonymous" if hidden else ""
    return f"👥 <b>{p['total']}</b> player{'s' if p['total'] != 1 else ''}" + (": " + " ".join(parts) if parts else "") + tail


PRIVACY_NOTE = "Entering shows your name here (never your call). 🕶 keeps you anonymous."


# --- state on the call ---------------------------------------------------------------------------------------------------------------


def state(q: PredQuestion) -> dict[str, Any]:
    return dict((q.evidence or {}).get("community") or {})


def save(db: Session, q: PredQuestion, st: dict[str, Any]) -> None:
    q.evidence = {**(q.evidence or {}), "community": st}
    db.commit()


def asset_word(q: PredQuestion) -> str:
    return service.name(q.asset) + ("" if q.kind == "daily" else " weekly")


def join_words(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


# --- the group post a call lives on ----------------------------------------------------------------------------------------------------


def posts(db: Session, settings: Any, now: datetime) -> list[dict[str, Any]]:
    """The group posts open or recently active: [{"anchor": q (state lives here), "items": [qs], "chat", "message_id"}]. A call with its
    own group post, or the consolidated post (the Bitcoin daily call carries it, with its featured calls)."""
    from app.predictions import telegram as tg

    group = str(tg.group_chat(settings) or "")
    if not group or tg.mode(settings) != "live":
        return []
    out = []
    recent = now.date() - timedelta(days=8)
    for q in db.scalars(select(PredQuestion).where(PredQuestion.settle_day >= recent, PredQuestion.qtype != "battle")):  # battles: battle_results
        if q.tg_chat == group and q.tg_message_id:
            out.append({"anchor": q, "items": [q], "chat": group, "message_id": int(q.tg_message_id)})
        dg = dict((q.evidence or {}).get("digest") or {}).get(group)
        if dg and dg.get("message_id"):
            items = [x for x in (db.get(PredQuestion, i) for i in [q.id, *[int(f) for f in dg.get("featured") or []]]) if x is not None]
            out.append({"anchor": q, "items": items, "chat": group, "message_id": int(dg["message_id"]), "digest": True})
    return out


def post_url(group: str, message_id: int) -> str | None:
    g = str(group).lstrip("@")
    return f"https://t.me/{g}/{message_id}" if g and not g.lstrip("-").isdigit() else None


# --- sending ---------------------------------------------------------------------------------------------------------------------


async def _send(client: Any, chat: str, text: str, keep: bool = False, buttons: Any = None) -> int | None:
    from app.tradingos import autodelete

    try:
        if keep:
            with autodelete.keep():
                r = await client.send_message(chat, text, buttons=buttons, html=True, silent=True)
        else:
            r = await client.send_message(chat, text, buttons=buttons, html=True, silent=True)
        return int((r or {}).get("message_id") or 0) or None
    except Exception as exc:  # noqa: BLE001 - the game goes on without the message
        log.warning("predictions: community message not sent (%s)", type(exc).__name__)
        return None


def _button(post: dict[str, Any], label: str = "🎯 Make my call") -> list[list[dict[str, str]]] | None:
    url = post_url(post["chat"], post["message_id"])
    return [[{"text": label, "url": url}]] if url else None


# --- entries and milestones ------------------------------------------------------------------------------------------------------


async def announce_entries(db: Session, client: Any, settings: Any, now: datetime) -> int:
    """New first entries on open calls: one combined message per post, ENTRY_GAP apart, at most MAX_ENTRY_MESSAGES; milestones once."""
    sent = 0
    for post in posts(db, settings, now):
        open_items = [q for q in post["items"] if q.status == "open"]
        if not open_items:
            continue
        a = post["anchor"]
        st = state(a)
        key = f"entries:{post['message_id']}"
        info = dict(st.get(key) or {})
        last = datetime.fromisoformat(info["last"]) if info.get("last") else None
        new = list(db.scalars(select(PredVote).where(PredVote.question_id.in_([q.id for q in open_items]), PredVote.status == "counted",
                                                     PredVote.announced_at.is_(None)).order_by(PredVote.voted_at, PredVote.id)))
        p = players(db, post["items"])
        hit = [m for m in MILESTONES if p["total"] >= m and str(m) not in (info.get("milestones") or [])]
        if not new and not hit:
            continue
        if last is not None and now - last < ENTRY_GAP:
            continue  # gather more first
        by_person: dict[str, list[str]] = {}
        for v in new:
            name = public_name(db, v.tg_user_id) if v.tg_user_id and v.via == "telegram" else None
            if name:
                q = next(x for x in open_items if x.id == v.question_id)
                words = by_person.setdefault(name, [])
                if asset_word(q) not in words:
                    words.append(asset_word(q))
            v.announced_at = now
        db.commit()
        lines: list[str] = []
        capped = int(info.get("count") or 0) >= MAX_ENTRY_MESSAGES
        if by_person and not capped:
            names = list(by_person)
            what = sorted({w for ws in by_person.values() for w in ws}, key=lambda w: (w != "Bitcoin", w))
            who = join_words([e(n) for n in names[:3]] + ([f"{len(names) - 3} others"] if len(names) > 3 else []))
            verb = "has" if len(names) == 1 else "have"
            lines.append(f"🎯 {who} {verb} entered today's {join_words(what)} prediction{'s' if len(what) > 1 else ''}!")
        if hit:
            m = max(hit)
            lines.append(f"🔥 <b>{m} players</b> are in{' on today’s calls' if post.get('digest') else ''}!")
            info["milestones"] = sorted({*(info.get("milestones") or []), *[str(x) for x in hit]}, key=int)
        if not lines:
            st[key] = info
            save(db, a, st)
            continue
        info.update(last=now.isoformat(), count=int(info.get("count") or 0) + (1 if by_person and not capped else 0))
        st[key] = info
        save(db, a, st)  # recorded before sending: never twice
        if await _send(client, post["chat"], "\n".join(lines), buttons=_button(post)):
            sent += 1
    return sent


# --- the 30-minute reminder and the lock --------------------------------------------------------------------------------------------


async def remind_group(db: Session, client: Any, settings: Any, now: datetime) -> int:
    """Once per post, 30 minutes before its first open call locks: "⏳ 30 minutes left · 18 players in"."""
    n = 0
    for post in posts(db, settings, now):
        open_items = [q for q in post["items"] if q.status == "open"]
        if not open_items:
            continue
        lock = min(service._aware(q.locks_at) for q in open_items)  # type: ignore[type-var]
        if not (lock - REMIND_BEFORE <= now < lock):
            continue
        a = post["anchor"]
        st = state(a)
        key = f"reminded:{post['message_id']}"
        if st.get(key):
            continue
        st[key] = now.isoformat()
        save(db, a, st)
        p = players(db, post["items"])
        what = join_words(sorted({asset_word(q) for q in open_items}, key=lambda w: (w != "Bitcoin", w)))
        if await _send(client, post["chat"], f"⏳ <b>30 minutes left</b> on today's {what} prediction · {p['total']} player{'s' if p['total'] != 1 else ''} in",
                       buttons=_button(post)):
            n += 1
    return n


async def announce_lock(db: Session, client: Any, settings: Any, q: PredQuestion, now: datetime) -> bool:
    """When a call shown in the group locks: the split, once ("🔒 Bitcoin locked · 18 players · ▲ Higher 61% · ▼ Lower 39%")."""
    post = next((p for p in posts(db, settings, now) if q in p["items"]), None)
    if post is None:
        return False
    st = state(q)
    if st.get("lock_sent"):
        return False
    st["lock_sent"] = now.isoformat()
    save(db, q, st)
    t = service.tallies(db, q)
    total = sum(t.values())
    if not total:
        return False
    split = " · ".join(f"{'▲ ' if o['key'] == 'up' else '▼ ' if o['key'] == 'down' else ''}{e(o['label'])} {t.get(str(o['key']), 0) / total:.0%}"
                       for o in q.options)
    return bool(await _send(client, post["chat"], f"🔒 <b>{e(asset_word(q))} locked</b> · {total} player{'s' if total != 1 else ''}\n{split}"))


# --- results ---------------------------------------------------------------------------------------------------------------------


def _reward_words(q: PredQuestion) -> str:
    if q.asset == "BTC":
        xp = rules.XP[f"predictions.{q.kind}_play"] + rules.XP[f"predictions.{q.kind}_right"]
        return f"+{xp} XP"
    return f"+{rules.POINTS['daily_right' if q.kind == 'daily' else 'weekly_right']} pts"


async def announce_result(db: Session, client: Any, settings: Any, q: PredQuestion, now: datetime) -> bool:
    """Once per settled call shown in the group: outcome, how many called it, the public winners and notable streaks. Kept in the chat."""
    from app.predictions import telegram as tg

    post = next((p for p in posts(db, settings, now) if q in p["items"]), None)
    if post is None or q.status != "settled":
        return False
    st = state(q)
    if st.get("result_sent"):
        return False
    st["result_sent"] = now.isoformat()
    save(db, q, st)
    votes = list(db.scalars(select(PredVote).where(PredVote.question_id == q.id, PredVote.status == "counted").order_by(PredVote.voted_at)))
    head = tg.result_line(db, q)
    lines = [head]
    if q.outcome != "tie":
        winners = [v for v in votes if v.option == q.outcome]
        names = [n for n in (public_name(db, v.tg_user_id) for v in winners if v.tg_user_id) if n]
        if winners:
            shown = ", ".join(e(n) for n in names[:8]) + (f" +{len(winners) - len(names[:8])} more" if len(winners) > len(names[:8]) else "")
            lines.append(f"🏆 {_reward_words(q)} to {shown or f'{len(winners)} players'}")
        streaks = []
        for v in winners:
            cur, _best, _start = service.right_streak(service._settled_votes(db, v.voter_key))
            n = public_name(db, v.tg_user_id) if v.tg_user_id else None
            if cur >= 3 and n:
                streaks.append((cur, n))
        if streaks:
            streaks.sort(reverse=True)
            lines.append("🔥 " + " · ".join(f"{e(n)} {c} in a row" for c, n in streaks[:3]))
    return bool(await _send(client, post["chat"], "\n".join(lines), keep=True))


async def announce_results(db: Session, client: Any, settings: Any, now: datetime) -> int:
    """Owner, 2026-12-01: ONE results message per group post, once all its calls have settled (or were cancelled): each market's outcome
    in one line, how many calls were right, the players who got every call right, and the longest winning streaks. Anonymous players are
    counted, never named. Kept in the chat.

        🏁 Results · Mon 30 Nov
        Bitcoin ▲ · Silver ▼ · Nvidia ▲ · 14 of 22 calls right
        🏆 All right: @ann, @bob, Jo +2 more
        🔥 Streaks: @kim 7 in a row · @lee 5 · @max 3
    """
    from app.predictions import telegram as tg

    n = 0
    for post in posts(db, settings, now):
        items = post["items"]
        if not items or any(q.status not in ("settled", "void") for q in items) or all(q.status == "void" for q in items):
            continue
        if post["anchor"].settle_day < now.date() - timedelta(days=1):
            continue  # only yesterday's and today's posts: never a burst of old results (e.g. right after this was deployed)
        a = post["anchor"]
        st = state(a)
        key = f"results:{post['message_id']}"
        if st.get(key) or any(state(q).get("result_sent") for q in items):  # already announced (or under the old per-call messages)
            continue
        st[key] = now.isoformat()
        save(db, a, st)  # recorded before sending: never twice
        settled = [q for q in items if q.status == "settled"]
        votes = list(db.scalars(select(PredVote).where(PredVote.question_id.in_([q.id for q in settled]), PredVote.status == "counted")))
        by_q = {q.id: q for q in settled}
        right = [v for v in votes if by_q[v.question_id].outcome not in (None, "tie") and v.option == by_q[v.question_id].outcome]
        decided = [v for v in votes if by_q[v.question_id].outcome not in (None, "tie")]
        outcome = " · ".join(f"{e(tg.mark(q))} {tg._arrow(q, q.outcome) if q.status == 'settled' else 'cancelled'}" for q in items)
        lines = [f"🏁 <b>Results · {tg.cards.day_label(post['anchor'].settle_day)}</b>",
                 outcome + (f" · {len(right)} of {len(decided)} calls right" if decided else "")]
        players_votes: dict[str, list[PredVote]] = {}
        for v in decided:
            players_votes.setdefault(v.voter_key, []).append(v)
        perfect = [vs[0] for vs in players_votes.values() if vs and all(x in right for x in vs)]
        names = [nm for nm in (public_name(db, v.tg_user_id) for v in perfect if v.tg_user_id) if nm]
        if perfect:
            shown = ", ".join(e(x) for x in names[:6])
            more = len(perfect) - len(names[:6])
            lines.append("🏆 All right: " + (shown + (f" +{more} more" if more > 0 else "") if shown else f"{len(perfect)} players"))
        streaks = []
        for vk, vs in players_votes.items():
            cur, _best, _start = service.right_streak(service._settled_votes(db, vk))
            nm = public_name(db, vs[0].tg_user_id) if vs[0].tg_user_id else None
            if cur >= 3 and nm:
                streaks.append((cur, nm))
        if streaks:
            streaks.sort(reverse=True)
            lines.append("🔥 Streaks: " + " · ".join(f"{e(nm)} {c}" + (" in a row" if i == 0 else "") for i, (c, nm) in enumerate(streaks[:3])))
        try:
            from app.predictions import progress

            # one per person, the rarest; First Call (every newcomer) stays in their own /stats, not in the group
            order = [b["name"] for b in rules.BADGES]
            best: dict[str, str] = {}
            for tg_id, _key, name in progress.earned_on(db, settled):
                who = public_name(db, tg_id) if tg_id else None
                if who and name != "First Call" and (who not in best or order.index(name) > order.index(best[who])):
                    best[who] = name
            new = list(best.items())
            if new:
                lines.append("🏅 New: " + " · ".join(f"{e(who)} {e(name)}" for who, name in new[:3]) + (f" +{len(new) - 3} more" if len(new) > 3 else ""))
        except Exception:  # noqa: BLE001 - the results go out without the line
            db.rollback()
        if await _send(client, post["chat"], "\n".join(lines), keep=True):
            n += 1
    return n


# --- the weekly leaderboard ------------------------------------------------------------------------------------------------------


def board_name(db: Session, r: dict[str, Any]) -> str:
    """A board row's public name: a Telegram player's own choice decides (anonymous stays anonymous even with a Passport)."""
    if r.get("tg_user_id"):
        return public_name(db, r["tg_user_id"]) or "Anonymous"
    return r["name"] if r.get("member_id") else "Anonymous"


async def weekly_board(db: Session, client: Any, settings: Any, now: datetime) -> bool:
    """Sunday 12:00 UTC, once a week (owner, 2026-12-01: "a weekly community leaderboard every Sunday", replacing Monday's): this week's
    top five on points so far, the best accuracy, the longest winning streaks and the biggest climbers since last week's final board.
    Anonymous players are counted, never named. One message a week, kept in the chat."""
    from app.predictions import progress
    from app.predictions import telegram as tg

    if now.weekday() != WEEKLY_BOARD_AT[0] or now.hour < WEEKLY_BOARD_AT[1] or tg.mode(settings) != "live":
        return False
    from app.predictions import battles

    if battles.retires_old(settings):  # owner, 2026-12-05: with battles live, the Sunday board is the battle championship so far
        return await battle_week_board(db, client, settings, now)
    group = tg.group_chat(settings)
    anchor = db.scalar(select(PredQuestion).where(PredQuestion.kind == "daily", PredQuestion.asset == "BTC",
                                                  PredQuestion.settle_day <= now.date()).order_by(PredQuestion.settle_day.desc()).limit(1))
    if not group or anchor is None:
        return False
    iso = now.date().isocalendar()
    key = f"weekly_board:{iso[0]}-W{iso[1]:02d}"
    st = state(anchor)
    if st.get(key) or st.get("weekly_board_sunday") == now.date().isoformat():
        return False
    st[key] = now.isoformat()
    st["weekly_board_sunday"] = now.date().isoformat()
    save(db, anchor, st)  # recorded before sending: never twice
    h = progress.weekly_highlights(db, now, assets=tg.markets.public_keys(settings))
    if not h["rows"]:
        return False
    medals = ["🥇", "🥈", "🥉", "4.", "5."]
    lines = [f"🏆 <b>Week {iso[1]} leaderboard</b> · Mon–Sat settled, Sunday's calls still to come"]
    for i, r in enumerate(h["rows"][:5]):
        lines.append(f"{medals[i]} {e(board_name(db, r))} · {r['points']} pts · {r['right']}/{r['decided']}")
    if h["best_accuracy"]:
        r = h["best_accuracy"][0]
        lines.append(f"🎯 Most accurate: {e(board_name(db, r))} {r['accuracy']:.0%} ({r['right']} of {r['decided']})")
    named = [(c, board_name(db, r)) for c, r in h["streaks"]]
    named = [(c, n) for c, n in named if n != "Anonymous"]
    if named:
        lines.append("🔥 Longest streaks: " + " · ".join(f"{e(n)} {c}" + (" in a row" if k == 0 else "") for k, (c, n) in enumerate(named)))
    climbs = [(n, board_name(db, r), r["position"], was) for n, r, was in h["climbers"]]
    climbs = [x for x in climbs if x[1] != "Anonymous"]
    if climbs:
        lines.append("📈 Climbers: " + " · ".join(f"{e(nm)} #{was} → #{pos}" for _n, nm, pos, was in climbs))
    lines.append(f"{h['players']} on the board · /stats for your week, bests and achievements")
    return bool(await _send(client, group, "\n".join(lines), keep=True))


# --- Market Battles: the results message, the weekly champion, the Sunday board ------------------------------------------------------


def battle_recognition(db: Session, q: PredQuestion) -> list[str]:
    """Who called it, named only by their own choice (anonymous players and website votes are counted, never named): the first
    three to make the winning pick (their final pick's time), then the longest current battle streaks among them (3+)."""
    from app.predictions import battles

    votes = list(db.scalars(select(PredVote).where(PredVote.question_id == q.id, PredVote.status == "counted")))
    right = [v for v in votes if service.verdict(v, q)]
    right.sort(key=lambda v: (service._aware(v.changed_at or v.voted_at), v.id))
    lines = []
    names = [n for n in (public_name(db, v.tg_user_id) for v in right if v.tg_user_id) if n]
    if names:
        lines.append("🏆 First to call it: " + ", ".join(e(n) for n in names[:3]) + (f" +{len(right) - 3} more" if len(right) > 3 else ""))
    if q.kind == "battle":
        streaks = []
        for v in right:
            cur, _best = battles.streak(battles.battle_votes(db, v.voter_key))
            n = public_name(db, v.tg_user_id) if v.tg_user_id else None
            if cur >= 3 and n:
                streaks.append((cur, n))
        if streaks:
            streaks.sort(key=lambda x: (-x[0], x[1]))
            lines.append("🔥 " + " · ".join(f"{e(n)} {c}" + (" in a row" if i == 0 else "") for i, (c, n) in enumerate(streaks[:3])))
    return lines


def battle_results_text(db: Session, q: PredQuestion) -> str:
    """The results message: the winner(s), every market's return, how many called it, the XP, voids, who called it first."""
    from app.predictions import battles
    from app.predictions import telegram as tg

    head = f"🏁 <b>Battle results · {tg.cards.day_label(q.ref_day)} → {tg.cards.day_label(q.settle_day)}</b>"
    if q.status == "void":
        return "\n".join([head, f"Void: {e(tg.void_words(q))}", "No XP for this battle; streaks are untouched."])
    res = (q.evidence or {}).get("battle") or {}
    rets = res.get("returns") or {}
    order = (res.get("ranking") or []) + [k for k in (res.get("void") or {})]
    ranked = " · ".join(f"{battles.emoji_of(q, k)} {e(battles.label_of(q, k))} " + (f"{rets[k]:+.2f}%" if k in rets else "void") for k in order)
    t = service.tallies(db, q)
    total = sum(t.values())
    right = sum(t.get(k, 0) for k in res.get("winners") or [])
    xp = rules.XP[f"predictions.{q.kind}_play"] + rules.XP[f"predictions.{q.kind}_right"]
    lines = [head, tg.battle_result_line(db, q), ranked,
             (f"✅ {right:,} of {total:,} player{'s' if total != 1 else ''} called it ({right / total:.0%}) · +{xp} XP each"
              + (" (+4 if under 15% picked it)" if q.kind == "battle" else "")) if total else "No picks this time."]
    for k, why in (res.get("void") or {}).items():
        lines.append(f"<i>{e(battles.label_of(q, k))} void ({e(why)}): its pickers keep their play XP and streak.</i>")
    lines += battle_recognition(db, q)
    if any(o["key"] == "usd" for o in q.options):
        lines.append("<i>💵 US Dollar = euro + yen basket, not the DXY index.</i>")
    return "\n".join(lines)


def battle_results_card(db: Session, settings: Any, q: PredQuestion) -> bytes | None:
    from app.predictions import battle_cards as bc
    from app.predictions import telegram as tg

    if q.status != "settled":
        return None
    res = (q.evidence or {}).get("battle") or {}
    t = service.tallies(db, q)
    w = (q.evidence or {}).get("window") or {}
    label = f"{tg.cards.day_label(q.ref_day)} {tg._ny_time(w.get('start'))} New York close → {tg.cards.day_label(q.settle_day)} {tg._ny_time(w.get('end'))} close"
    return bc.results_card(tg.cards.day_label(q.settle_day), label, res.get("returns") or {}, sum(t.values()),
                           sum(t.get(k, 0) for k in res.get("winners") or []),
                           rules.XP[f"predictions.{q.kind}_play"] + rules.XP[f"predictions.{q.kind}_right"], void=res.get("void") or {},
                           badge=tg.battle_badge(settings), keys=[str(o["key"]) for o in q.options], winners=res.get("winners") or [])


async def battle_results(db: Session, client: Any, settings: Any, now: datetime) -> int:
    """ONE results message per battle, once it has settled (or was voided), in the chat its post went to. Recorded before sending."""
    from app.predictions import battles
    from app.tradingos import autodelete

    n = 0
    target = battles.chat(settings)
    for q in db.scalars(select(PredQuestion).where(PredQuestion.qtype == "battle", PredQuestion.status.in_(("settled", "void")),
                                                  PredQuestion.settle_day >= now.date() - timedelta(days=4))):
        if not q.tg_message_id or q.tg_chat != str(target or ""):
            continue
        st = state(q)
        if st.get("results_sent"):
            continue
        st["results_sent"] = now.isoformat()
        save(db, q, st)
        text = battle_results_text(db, q)
        png = battle_results_card(db, settings, q)
        try:
            with autodelete.keep():
                if png is not None:
                    await client.send_photo(q.tg_chat, png, text, html=True)
                else:
                    await client.send_message(q.tg_chat, text, html=True, silent=True)
            n += 1
        except Exception as exc:  # noqa: BLE001 - the game goes on without the message
            log.warning("battles: results message not sent (%s)", type(exc).__name__)
    return n


def champion_names(db: Session, ch: dict[str, Any]) -> list[str]:
    return [board_name(db, {**r, "name": _member_name(db, r)}) for r in ch["champions"]]


def _member_name(db: Session, r: dict[str, Any]) -> str:
    from app.models.members import Member

    m = db.get(Member, r["member_id"]) if r.get("member_id") else None
    if m is None or m.status != "active" or m.leaderboard_opt_out:
        return "Anonymous"
    return m.username or "Anonymous"


def champion_text(db: Session, ch: dict[str, Any]) -> str:
    monday = date.fromisoformat(ch["week"])
    names = champion_names(db, ch)
    shown = [n for n in names if n != "Anonymous"]
    hidden = len(names) - len(shown)
    who = ", ".join(e(n) for n in shown) + (f" +{hidden} anonymous" if hidden else "")
    top = ch["champions"][0] if ch["champions"] else None
    lines = [f"👑 <b>Week {monday.isocalendar()[1]} champion{'s' if len(names) > 1 else ''}</b>"]
    if top is None:
        lines.append("Nobody called a battle right this week: the crown stays on the shelf.")
    else:
        lines.append(f"{who} · {top['right']} of {ch['battles']} battles right" + (" · co-champions" if len(names) > 1 else ""))
    rest = [r for r in ch["rows"] if r not in ch["champions"]][:3]
    if rest:
        lines.append("Next: " + " · ".join(f"{e(board_name(db, {**r, 'name': _member_name(db, r)}))} {r['right']}" for r in rest))
    lines.append("<i>Most right picks over the Mon–Fri battles; ties go to right picks against the crowd, then accuracy.</i>")
    return "\n".join(lines)


async def battle_champion(db: Session, client: Any, settings: Any, now: datetime) -> bool:
    """Once the week's last battle has settled (Friday's, on Monday): the weekly champion card, once a week, kept in the chat."""
    from app.predictions import battle_cards as bc
    from app.predictions import battles, progress
    from app.predictions import telegram as tg
    from app.tradingos import autodelete

    target = battles.chat(settings)
    if not target:
        return False
    for back in (0, 7):
        monday = progress.monday(now.date()) - timedelta(days=back)
        ch = battles.championship(db, monday)
        qs = battles.week_battles(db, monday)
        if not ch["complete"] or not qs:
            continue
        anchor = qs[-1]
        if anchor.settle_day < now.date() - timedelta(days=3):
            continue  # never an old week right after a deploy
        st = state(anchor)
        if st.get("champion_sent"):
            continue
        st["champion_sent"] = now.isoformat()
        save(db, anchor, st)
        names = champion_names(db, ch)
        table = [(board_name(db, {**r, "name": _member_name(db, r)}), r["right"], r["played"]) for r in ch["rows"][:5]]
        top = ch["champions"][0]["right"] if ch["champions"] else 0
        png = bc.champion_card(f"Week {monday.isocalendar()[1]}", names, top, ch["battles"], table, badge=tg.battle_badge(settings))
        try:
            with autodelete.keep():
                await client.send_photo(target, png, champion_text(db, ch), html=True)
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("battles: champion message not sent (%s)", type(exc).__name__)
    return False


async def battle_week_board(db: Session, client: Any, settings: Any, now: datetime) -> bool:
    """Sunday 12:00 UTC with battles live: the championship so far (Mon-Thu settled, Friday's weekend battle still running), the most
    accurate ranked player and the longest streaks. Once a week, kept."""
    from app.predictions import battles, progress

    target = battles.chat(settings)
    monday = progress.monday(now.date())
    qs = battles.week_battles(db, monday)
    if not target or not qs:
        return False
    anchor = qs[0]
    st = state(anchor)
    if st.get("week_board_sent"):
        return False
    st["week_board_sent"] = now.isoformat()
    save(db, anchor, st)
    ch = battles.championship(db, monday)
    if not ch["rows"]:
        return False
    medals = ["🥇", "🥈", "🥉", "4.", "5."]
    lines = [f"🏆 <b>Week {monday.isocalendar()[1]} battle table</b> · Friday's weekend battle settles Monday"]
    for i, r in enumerate(ch["rows"][:5]):
        lines.append(f"{medals[i]} {e(board_name(db, {**r, 'name': _member_name(db, r)}))} · {r['right']}/{r['played']} right")
    best = []
    for r in ch["rows"]:
        p = battles.player(db, r["voter_key"])
        nm = board_name(db, {**r, "name": _member_name(db, r)})
        if nm != "Anonymous":
            best.append((p, nm))
    ranked = sorted((x for x in best if x[0]["ranked"]), key=lambda x: -(x[0]["accuracy"] or 0))
    if ranked:
        p, nm = ranked[0]
        lines.append(f"🎯 Most accurate: {e(nm)} {p['accuracy']:.0%} ({p['right']} of {p['settled']})")
    streaks = sorted(((p["streak"], nm) for p, nm in best if p["streak"] >= 3), reverse=True)[:3]
    if streaks:
        lines.append("🔥 Streaks: " + " · ".join(f"{e(nm)} {c}" for c, nm in streaks))
    return bool(await _send(client, target, "\n".join(lines), keep=True))


async def tick(db: Session, client: Any, settings: Any, now: datetime) -> dict[str, Any]:
    """The community messages, once a minute (engine.tick). Each part is independent and never raises."""
    from app.predictions import battles

    out: dict[str, Any] = {}
    parts = (("entries", announce_entries), ("reminder", remind_group), ("weekly_board", weekly_board))
    if battles.retires_old(settings):  # owner, 2026-12-06: battles live = no more entry lines or reminders for the old calls
        parts = (("weekly_board", weekly_board),)
    for name, fn in parts:
        try:
            out[name] = await fn(db, client, settings, now)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.warning("predictions: community %s failed (%s)", name, type(exc).__name__)
    return out
