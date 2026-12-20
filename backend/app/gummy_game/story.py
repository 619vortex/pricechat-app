"""GUMMY's life story (owner, 2026-12-02): a personality, a memory, a daily schedule and adventures the community votes on, written by the
owner's PC AI from real game and wallet data. Behind GUMMY_STORY_MODE: off (default) | shadow (everything is decided and written, logged,
nothing is posted or changed) | live.

His day (Dubai time), folded into messages that already exist (the game message, the chat ticker, big moments) plus ONE poll a day:
  07:00 wakes up: his diary line opens the fresh morning game message
  09:00 goes to work (a job, an outfit on his picture). The day's one poll: "where should he go after his shift?" (closes 12:00)
  12:00 the community has decided: the adventure is announced, and plays out in three events through the afternoon (ticker)
  18:00 his money report, from his wallet's real (paper) numbers
  21:00 his favourite caretakers, folded into the daily leaderboard, with the "be GUMMY's friend" button
  23:00 he goes to bed (asleep 00:00-07:00 as always)

Personality: a dramatic, sarcastic, hypochondriac gummy bear on life support who is sure he's a financial genius. He never gives advice,
never tells anyone to buy or sell, never invents a figure: figures and names reach the PC only as placeholders ({v1}, {n1}) and an answer
with any other digit, an @mention, a link or a banned word is refused (the template line is used instead). PC only: the AI job is marked
pc_only, so a PC that's offline costs nothing (no cloud fallback).

Friends: only caretakers who said yes (t.me/<bot>?start=ggfriend; a Kiwi Passport is needed, which is the point: it's free) are remembered by
name and mentioned. /start ggforget forgets them. Nobody else is named in his diary or favourites.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from typing import Any

from sqlalchemy.orm import Session

from app.gummy_game import characters, engine

log = logging.getLogger(__name__)
FRIEND_START, FORGET_START = "ggfriend", "ggforget"
PC_KIND = "growth.write"
SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"], "additionalProperties": False}

PERSONA = """You are GUMMY: a dramatic, sarcastic, hypochondriac pink gummy bear living on life support in a hospital ward, cared for by a
Telegram community. You are completely convinced you are a financial genius. You are not. You are unpredictable: sometimes grandiose,
sometimes tragic, sometimes petty, always funny. Short sentences. Deadpan.
Hard rules:
- Write ONE line, at most 200 characters. No hashtags, no emojis (one is added for you), no @mentions, no links.
- NEVER type a digit. Every number must be one of the given placeholders, copied exactly, e.g. {v1}. Do not invent numbers.
- People: only use the name placeholders given ({n1}...). Never invent or use any other person's name.
- Never give financial advice, never tell anyone to buy, sell, hold or invest, no price predictions, nothing about politics or religion.
- Roast yourself freely; tease friends gently, never insult anyone.
Answer with JSON: {"text": "..."}"""
BANNED = re.compile(r"\b(buy|buying|sell|selling|invest|financial advice|not financial|pump|dump|moon|100x|to the moon|price target|"
                    r"guarantee\w*|airdrop|giveaway|presale|send me|dm me|kill|die\b|suicide)\b", re.I)

JOBS = [
    {"key": "barista", "title": "a barista", "outfit": "apron", "quip": "He's calling it 'liquidity provision'."},
    {"key": "dj", "title": "a DJ", "outfit": "headphones", "quip": "His only track is the heart monitor."},
    {"key": "intern", "title": "an intern at a DEX", "outfit": "tie", "quip": "He's been told not to touch anything."},
    {"key": "lifeguard", "title": "a lifeguard", "outfit": "whistle", "quip": "He can't swim. He's a gummy."},
    {"key": "chef", "title": "a chef", "outfit": "chefhat", "quip": "Everything he cooks is gummy bears."},
    {"key": "analyst", "title": "a meme analyst", "outfit": "", "quip": "His charts are just drawings of himself."},
    {"key": "guard", "title": "a crossing guard", "outfit": "", "quip": "He stops traffic. Mostly by melting on the road."},
]
ADVENTURES = [
    {"key": "gym", "title": "to the gym", "events": [("tried the treadmill. It tried him back.", {"health": 4}),
                                                     ("benched the bar. Just the bar.", {"happy": 3}),
                                                     ("posted a gym selfie. Zero likes. He blames the algorithm.", {"happy": -2})]},
    {"key": "casino", "title": "to the casino", "events": [("walked in with confidence and a coupon.", {"happy": 4}),
                                                           ("lost his shoes. He doesn't have feet.", {"happy": -4}),
                                                           ("left with a free mint. Calls it a 'win'.", {"food": 3})]},
    {"key": "podcast", "title": "to start a podcast", "events": [("bought a microphone with imaginary money.", {"happy": 3}),
                                                                ("recorded episode one. It's two hours of him breathing.", {"iq": 1}),
                                                                ("has zero listeners. Including himself.", {"happy": -3})]},
    {"key": "conference", "title": "to a crypto conference", "events": [("got a lanyard. Won't take it off.", {"happy": 4}),
                                                                        ("asked a speaker for 'alpha'. Was given a pamphlet.", {"iq": 2}),
                                                                        ("ate every free snack in the hall.", {"food": 8})]},
    {"key": "standup", "title": "to try stand-up comedy", "events": [("opened with a joke about gas fees. Silence.", {"happy": -2}),
                                                                     ("got one laugh. It was his own.", {"happy": 2}),
                                                                     ("was booed off the stage by a pigeon.", {"happy": -2})]},
    {"key": "fishing", "title": "whale fishing", "events": [("cast his line into a group chat.", {"happy": 2}),
                                                            ("caught a shrimp. Named it.", {"happy": 4}),
                                                            ("fell in. Gummies float. Barely.", {"health": -3})]},
    {"key": "grandma", "title": "to visit Grandma (a gummy worm)", "events": [("Grandma asked when he'll get a real job.", {"happy": -3}),
                                                                              ("Grandma fed him until he couldn't move.", {"food": 10}),
                                                                              ("Grandma gave him five dollars. Paper. He framed it.", {"happy": 4})]},
    {"key": "yoga", "title": "to a yoga retreat", "events": [("got stuck in downward bear for an hour.", {"health": 2}),
                                                             ("found inner peace. Lost it at the gift shop.", {"happy": -1}),
                                                             ("meditated on his portfolio. Cried a little.", {"happy": -2})]},
]
AMBITIONS = [
    {"key": "iq100", "text": "reach an IQ of a hundred", "done": lambda g, f: g["stats"]["iq"] >= 100},
    {"key": "friends5", "text": "have five real friends", "done": lambda g, f: f >= 5},
    {"key": "evolve", "text": "evolve into something respectable", "done": lambda g, f: g["stage"] >= 2},
    {"key": "noDeath", "text": "survive a whole week without dying", "done": lambda g, f: False},
    {"key": "yacht", "text": "own a yacht (a paper one is fine)", "done": lambda g, f: False},
]
TEMPLATES = {
    "diary": ["Dear diary: survived another night. The nurses say I'm 'stable'. I say I'm 'undervalued'.",
              "Dear diary: I dreamt I was a stablecoin. Woke up still a gummy. Devastating.",
              "Dear diary: today I will be productive. Starting after a nap.",
              "Dear diary: the IV pole and I are not speaking. It knows what it did."],
    "finance": ["Money report: my liquidity is doing liquidity things. I nodded like I understood.",
                "Money report: I checked the numbers twice. They did not improve either time.",
                "Money report: paper gains, paper losses, paper feelings. Mostly feelings."],
    "bed": ["Going to bed. If I don't wake up, tell the IV pole I'm sorry.", "Lights out. Tomorrow I'll be a genius. Again.",
            "Going to sleep. Dreaming of a world without gas fees."],
}


def mode(settings: Any = None) -> str:
    return str(characters.setting(settings, "story_mode", "off"))


def _w(name: str) -> Any:
    """JOBS, ADVENTURES, AMBITIONS, TEMPLATES, PERSONA of the current character (GUMMY's are in this module)."""
    return globals()[name] if characters.current().key == "gummy" else getattr(characters.words(), name)


def _name() -> str:
    return characters.current().name


def _line(key: str, default: str) -> str:
    return default if characters.current().key == "gummy" else characters.words().TEXT.get(key, default)


def _st(v: dict[str, Any]) -> dict[str, Any]:
    return v.setdefault("story", {"day": None, "done": [], "diary": [], "memory": [], "ambition": None, "friends": {}, "jobs": []})


def _new_day(st: dict[str, Any], day: int) -> None:
    if st.get("day") != day:
        st.update(day=day, done=[], job=None, adventure=None, vote=None, pc={})


def remember(st: dict[str, Any], note: str) -> None:
    st["memory"] = (st.get("memory", []) + [note[:120]])[-30:]


# --- writing (the PC AI, grounded) ---------------------------------------------------------------------------------------------------


def build(kind: str, facts: dict[str, Any], numbers: dict[str, float], names: list[str]) -> dict[str, Any]:
    """The PC job: persona + facts; figures as {vN}, friends' names as {nN}."""
    vmap = {f"v{i}": (k, v) for i, (k, v) in enumerate(sorted(numbers.items()), 1)}
    nmap = {f"n{i}": n for i, n in enumerate(names, 1)}
    asks = {"diary": "his diary line for this morning", "finance": "his money report for this evening (his paper liquidity position)",
            "bed": "his good-night line"}
    lines = [f"Write {asks[kind]}.", "Facts (true, use some, invent nothing):", json.dumps(facts, ensure_ascii=False)]
    if vmap:
        lines += ["Number placeholders:"] + [f"{{{p}}} = {k}" for p, (k, _) in vmap.items()]
    if nmap:
        lines += ["Friend name placeholders (they agreed to be mentioned):"] + [f"{{{p}}}" for p in nmap]
    user = "\n".join(lines)
    return {"system": _w("PERSONA"), "user": user, "schema": SCHEMA, "text": user, "pc_only": True, "gummy": kind,
            "vmap": {p: v for p, (_, v) in vmap.items()}, "nmap": nmap}


def fmt_num(v: float) -> str:
    return f"{v:,.2f}" if abs(v) < 100 else f"{v:,.0f}"


def accept(raw: Any, payload: dict[str, Any]) -> str | None:
    """The PC's line, refused unless it keeps every rule; placeholders filled in."""
    text = (raw or {}).get("text") if isinstance(raw, dict) else raw
    if not isinstance(text, str) or not text.strip():
        return None
    text = text.strip().replace("\n", " ")
    vmap, nmap = payload.get("vmap") or {}, payload.get("nmap") or {}
    bare = re.sub(r"\{[vn]\d+\}", "", text)
    if re.search(r"\d", bare) or "@" in text or re.search(r"https?://|www\.", text, re.I) or BANNED.search(bare):
        return None
    if any(m not in vmap and m not in nmap for m in re.findall(r"\{([^}]*)\}", text)):
        return None
    out = re.sub(r"\{(v\d+)\}", lambda m: fmt_num(float(vmap[m.group(1)])), text)
    out = re.sub(r"\{(n\d+)\}", lambda m: nmap[m.group(1)], out)
    return out if 10 <= len(out) <= 220 else None


def _ask(db: Session, st: dict[str, Any], kind: str, facts: dict[str, Any], numbers: dict[str, float], names: list[str], now: float) -> None:
    from app.intel import router

    key = f"{characters.current().prefix}{kind}:{st['day']}"
    if (st.get("pc") or {}).get(kind):
        return
    try:
        payload = build(kind, facts, numbers, names)
        job = router.enqueue(db, PC_KIND, payload, priority="bulk", key=key)
        st.setdefault("pc", {})[kind] = job.id if job is not None else -1
    except Exception as exc:  # noqa: BLE001 - the template line stands
        log.info("%s %s not asked of the PC (%s)", _name(), kind, type(exc).__name__)
        st.setdefault("pc", {})[kind] = -1


def _answer(db: Session, st: dict[str, Any], kind: str, rnd: engine.Rnd) -> tuple[str, str]:
    """(line, who wrote it): an admin's override (GUMMY Brain), else the PC's accepted line, else a template."""
    from app.models.intel import IntelJob

    over = (st.get("overrides") or {}).pop(kind, None)
    if over:
        return str(over)[:220], "admin"
    jid = (st.get("pc") or {}).get(kind)
    if jid and jid > 0:
        job = db.get(IntelJob, jid)
        if job is not None and job.result_by == "pc" and job.result:
            line = accept((job.result or {}).get("output"), job.payload or {})
            if line:
                return line, "pc"
    return rnd.pick(_w("TEMPLATES")[kind]), "template"


# --- the day ---------------------------------------------------------------------------------------------------------------------------


def friends(db: Session) -> dict[str, str]:
    """uid -> name of caretakers who said yes to being GUMMY's friend."""
    from sqlalchemy import select

    return {str(r.tg_user_id): r.name for r in db.scalars(select(characters.player_model())) if (r.data or {}).get("friend")}


def facts_for(db: Session, v: dict[str, Any], st: dict[str, Any], now: float) -> tuple[dict[str, Any], dict[str, float], list[str]]:
    g = v["game"]
    fr = friends(db)
    names = list(fr.values())[:6]
    ambition = st.get("ambition") or {}
    facts = {"stage": engine.RULES["evolutions"][g["stage"]]["name"], "condition": engine.condition(g, now), "job_today": (st.get("job") or {}).get("title"),
             "adventure_today": (st.get("adventure") or {}).get("title"), "ambition": ambition.get("text"),
             "recent_memories": st.get("memory", [])[-5:], "yesterday": st.get("diary", [])[-1:]}
    numbers = {"health": round(g["stats"]["health"]), "food": round(g["stats"]["food"]), "mood": round(g["stats"]["happy"]),
               "iq": round(g["stats"]["iq"]), "times_died": g["deaths"], "times_revived": g["revives"], "days_alive": engine.age_days(g, now) + 1}
    return facts, numbers, names


def _ambition(st: dict[str, Any], g: dict[str, Any], n_friends: int, rnd: engine.Rnd) -> str | None:
    cur = st.get("ambition")
    if cur:
        spec = next((a for a in _w("AMBITIONS") if a["key"] == cur["key"]), None)
        if spec and spec["done"](g, n_friends):
            remember(st, f"achieved his ambition: {cur['text']}")
            cur = None
            st["ambition"] = None
            line = _line("ambition_done", "🌟 Ambition achieved! GUMMY is unbearable about it.")
        else:
            return None
    else:
        line = None
    left = [a for a in _w("AMBITIONS") if a["key"] not in [m for m in st.get("ambitions_done", [])]]
    if not left:
        return line
    a = rnd.pick(left)
    st["ambition"] = {"key": a["key"], "text": a["text"]}
    st.setdefault("ambitions_done", []).append(a["key"]) if line else None
    return (line + " " if line else "") + f"🌟 New ambition: {a['text']}."


async def tick(db: Session, client: Any, settings: Any, v: dict[str, Any], rnd: engine.Rnd, now: float | None = None) -> dict[str, list[str]]:
    """One pass of his day. Returns {"feed": lines for the game message + ticker, "big": big moments}. In shadow nothing is posted and the
    game isn't changed: the lines are only logged and kept in story.shadow_log."""
    out: dict[str, list[str]] = {"feed": [], "big": []}
    m = mode(settings)
    if m == "off":
        return out
    now = now or time.time()
    g = v["game"]
    st = _st(v)
    if st.get("paused"):  # GUMMY Brain's off switch for his story (the game itself carries on)
        return out
    _new_day(st, engine.day_key(now))
    h = engine.hour_of(now)
    done = st["done"]
    live = m == "live"

    def say(line: str, big: bool = False) -> None:
        if live:
            engine._say(g, line)
            out["big" if big else "feed"].append(line)
        else:
            st["shadow_log"] = (st.get("shadow_log", []) + [f"{time.strftime('%H:%M', time.gmtime(now))} {line}"])[-40:]
            log.info("gummy story (shadow): %s", line)

    facts, numbers, names = facts_for(db, v, st, now)
    if 6.5 <= h < 7 and "diary_ask" not in done:
        done.append("diary_ask")
        _ask(db, st, "diary", facts, numbers, names, now)
    if h >= 7 and "diary" not in done and not g["dead"]:
        done.append("diary")
        line, who = _answer(db, st, "diary", rnd)
        st["diary"] = (st.get("diary", []) + [line])[-14:]
        say(f"📔 {line}")
        amb = _ambition(st, g, len(friends(db)), rnd)
        if amb:
            say(amb)
        from app.gummy_game import abilities

        if live:
            used = abilities.apply_approved_mission(st, g)
            if used:
                say(used)
        say(abilities.set_goals(st, g, rnd))
        say(abilities.propose_mission(st, rnd, g.get("crowd")))
    if h >= 9 and "work" not in done:
        done.append("work")
        recent = st.get("jobs", [])[-3:]
        forced = (st.get("overrides") or {}).pop("job", None)
        jobs = _w("JOBS")
        job = next((j for j in jobs if j["key"] == forced), None) or rnd.pick([j for j in jobs if j["key"] not in recent] or jobs)
        st["job"] = job
        st["jobs"] = (recent + [job["key"]])[-6:]
        if live and job["outfit"]:
            g["outfit"] = job["outfit"]
        options = []
        while len(options) < 3:
            a = rnd.pick(_w("ADVENTURES"))
            if a not in options:
                options.append(a)
        say(f"💼 {_name()} started work as {job['title']}. {job['quip']}")
        from app.gummy_game import abilities

        say(abilities.challenge(st, rnd))
        msg = v.get("msg") or {}
        if live and client is not None and msg.get("chat"):
            try:
                sent = await client.send_poll(msg["chat"], f"💼 {_name()} is at work as {job['title']}. Where should he go after his shift?",
                                              [f"Go {a['title']}" for a in options], silent=True)
                st["vote"] = {"mid": (sent or {}).get("message_id"), "chat": msg["chat"], "options": [a["key"] for a in options]}
            except Exception as exc:  # noqa: BLE001 - no poll: he picks himself at noon
                log.info("The vote not posted (%s)", type(exc).__name__)
                st["vote"] = {"mid": None, "options": [a["key"] for a in options]}
        else:
            st["vote"] = {"mid": None, "options": [a["key"] for a in options]}
    if h >= 12 and "vote" not in done and st.get("vote"):
        done.append("vote")
        vote = st["vote"]
        counts = [0] * len(vote["options"])
        if live and client is not None and vote.get("mid"):
            try:
                poll = await client.stop_poll(vote["chat"], vote["mid"])
                counts = [int(o.get("voter_count") or 0) for o in (poll or {}).get("options") or []] or counts
            except Exception as exc:  # noqa: BLE001
                log.info("The vote not closed (%s)", type(exc).__name__)
        best = max(counts) if counts else 0
        winners = [k for k, c in zip(vote["options"], counts) if c == best]
        forced = (st.get("overrides") or {}).pop("adventure", None)
        key = forced if any(a["key"] == forced for a in _w("ADVENTURES")) else rnd.pick(winners)
        adv = next(a for a in _w("ADVENTURES") if a["key"] == key)
        st["adventure"] = adv
        total = sum(counts)
        who = f"{total} vote{'s' if total != 1 else ''}" if total else "nobody voted, so he picked himself"
        say(f"🗳️ {'The ward' if characters.current().key == 'gummy' else characters.words().CROWD} has spoken ({who}): after work {_name()} goes {adv['title']}!", big=bool(total))
        remember(st, f"went {adv['title']}")
    for i, at in enumerate((14.0, 15.5, 17.0)):
        tag = f"event{i}"
        if h >= at and tag not in done and st.get("adventure"):
            done.append(tag)
            text, eff = st["adventure"]["events"][i]
            if live:
                engine._apply(g, eff)
            say(f"🎒 {_name()} {text}")
    if h >= 17.5 and "finance_ask" not in done:
        done.append("finance_ask")
        from app.gummy_game import wallet

        nums = wallet.numbers_for_report(db) if wallet.mode(settings) != "off" else None
        if nums:
            _ask(db, st, "finance", {"position": "paper liquidity in GUMMY's main pool"}, nums, [], now)
    if h >= 18 and "finance" not in done:
        done.append("finance")
        from app.gummy_game import wallet

        if wallet.mode(settings) != "off" and wallet.numbers_for_report(db):
            line, _ = _answer(db, st, "finance", rnd)
            say(f"📈 {line}")
            if live:
                ws = wallet.state(db)
                ws["report"] = line
                wallet._save(db, ws)
    hour_tag = f"cheer{int(h)}"
    if 8 <= h < 23 and hour_tag not in done:
        done.append(hour_tag)
        from app.gummy_game import abilities

        for line in abilities.celebrate_evolutions(db, st):
            say(line)
    if h >= 21 and "goals" not in done:
        done.append("goals")
        from app.gummy_game import abilities

        verdict = abilities.judge_goals(st, g)
        if verdict:
            say(verdict)
    if h >= 23 and "bed" not in done:
        done.append("bed")
        if live:
            g.pop("outfit", None)
        say(f"😴 {rnd.pick(_w("TEMPLATES")["bed"])}")
    return out


def favourites_line(db: Session, ps: dict[str, dict[str, Any]], day: int) -> str | None:
    """21:00: his favourites, consenting friends only, by today's care."""
    fr = friends(db)
    best = sorted(((p["day_points"], fr[k]) for k, p in ps.items() if k in fr and p.get("day") == day and p["day_points"] > 0), reverse=True)[:3]
    if not best:
        return None
    names = ", ".join(n for _, n in best)
    return _line("favourites", "💖 GUMMY's favourites today: {names}. He'd never say it out loud. He just did.").format(names=names)


# --- friends (consent) ---------------------------------------------------------------------------------------------------------------


async def friend_start(db: Session, client: Any, chat_id: int, uid: int, forget: bool = False) -> None:
    """t.me/<bot>?start=ggfriend (or ggforget) in a private chat. Friends need a Kiwi Passport (free): that's the invitation."""
    from sqlalchemy import select

    from app.members import gummy_welcome
    c = characters.current()
    GgPlayer = characters.player_model()
    row = db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == int(uid)))
    if forget:
        if row is not None and (row.data or {}).get("friend"):
            row.data = {**(row.data or {}), "friend": False}
            db.commit()
        await client.send_message(chat_id, _line("forgot", "Done. GUMMY has forgotten you. He's pretending not to be hurt."))
        return
    if gummy_welcome.member_of_tg(db, uid) is None:
        gummy_welcome.event(db, "card", tg_user_id=uid, source="friend")
        db.commit()
        await client.send_message(chat_id, _line("need_passport", "🤝 GUMMY only makes friends with Price Chat Passport members. It's free and takes a minute."),
                                  [[{"text": "Create my free Price Chat Passport", "url": gummy_welcome.join_url("friend")}]])
        return
    await client.send_message(chat_id, _line("offer", "🤝 Be GUMMY's friend? He'll remember you, mention you by name in his "
                                                        "diary and his favourites, and blame you for things. You can stop any time with /start ggforget."),
                              [[{"text": "Yes, be my friend", "callback_data": c.prefix + "friend:yes"}, {"text": "No thanks", "callback_data": c.prefix + "friend:no"}]])


async def friend_answer(db: Session, client: Any, cq: dict[str, Any], yes: bool) -> None:
    from sqlalchemy import select

    from app.members.gummy_welcome import member_of_tg

    GgPlayer = characters.player_model()
    frm = cq.get("from") or {}
    uid = int(frm.get("id") or 0)
    if not yes:
        await client.answer_callback(cq.get("id"), _line("no", "No problem. GUMMY will cry quietly."))
        return
    if member_of_tg(db, uid) is None:
        await client.answer_callback(cq.get("id"), "You need a Price Chat Passport first (free).", alert=True)
        return
    row = db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == uid))
    name = (frm.get("first_name") or frm.get("username") or "friend")[:24]
    if row is None:
        row = GgPlayer(tg_user_id=uid, name=name, data=engine.new_player(name))
        db.add(row)
    row.data = {**(row.data or {}), "friend": True, "friend_since": time.time()}
    db.commit()
    await client.answer_callback(cq.get("id"), _line("yes", "You're GUMMY's friend now. He's already telling everyone."), alert=True)


__all__ = ["tick", "friend_start", "friend_answer", "favourites_line", "accept", "build", "JOBS", "ADVENTURES"]
