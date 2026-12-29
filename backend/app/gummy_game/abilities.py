"""GUMMY's abilities (owner, 2026-12-02), all part of his story (GUMMY_STORY_MODE: shadow logs them, live does them):

- Daily goals: at 07:00 he sets himself two or three goals from his real state; at 21:00 he reports how he did.
- Mission proposals: each morning he proposes one ridiculous community mission. It is only a PROPOSAL: it waits in Admin › GUMMY Brain and
  becomes the next day's mission only if an admin approves it.
- Celebrating evolutions: when a FRIEND's Kiwi Passport ranks up (friends consented), he cheers in the ticker. Nobody else is named.
- Free-game challenges: once a day he challenges the chat to beat him at a free game (his own guess in Price Chat Predictions, or a game
  challenge). Free only: no stakes, no prizes, nothing to buy.
- Shareable cards: a picture of today's adventure (/api/earn/gummy/card.png), forwardable from Telegram.
- Friend invites: the card and his 21:00 message carry "Be GUMMY's friend" (a Kiwi Passport is needed: that's the point).
Everything he says comes from real game, Passport or wallet data; templates only here (the PC writes his diary and money report).
"""

from __future__ import annotations

import io
import logging
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.gummy_game import characters, engine

log = logging.getLogger(__name__)

GOALS = [
    {"key": "mood60", "text": "keep my mood above 60", "check": lambda g, d: g["stats"]["happy"] >= 60},
    {"key": "alive", "text": "not die today", "check": lambda g, d: g["deaths"] == d.get("deaths_at_start", g["deaths"])},
    {"key": "iq", "text": "get smarter (two lessons at least)", "check": lambda g, d: g["stats"]["iq"] >= d.get("iq_at_start", 0) + 4},
    {"key": "fed", "text": "eat like a king (food above 70 tonight)", "check": lambda g, d: g["stats"]["food"] >= 70},
    {"key": "healthy", "text": "stay healthy (health above 60 tonight)", "check": lambda g, d: g["stats"]["health"] >= 60},
]
MISSIONS = [
    {"text": "Teach GUMMY {goal} lessons so he can pass his driving test", "action": "educate", "goal": 20},
    {"text": "Feed GUMMY {goal} snacks before he files a complaint", "action": "feed", "goal": 35},
    {"text": "Get GUMMY to the gym {goal} times so he fits in his costume", "action": "exercise", "goal": 20},
    {"text": "Slap GUMMY {goal} times until he stops talking about his portfolio", "action": "slap", "goal": 40},
    {"text": "Gather {goal} caretakers for GUMMY's imaginary birthday", "action": "*people", "goal": 12},
]
CHALLENGES = [
    "🎲 GUMMY challenges you: he says Bitcoin closes {dir} today. He's wrong about everything. Beat him in Price Chat Predictions (free).",
    "🎲 GUMMY bets his imaginary yacht you can't keep his mood above 70 till sunset. Free to try.",
    "🎲 GUMMY challenges the ward: get him a group hug before 6 pm. He's not crying, you're crying.",
]


def _words(name: str) -> Any:
    return getattr(characters.abilities_words(), name)


def set_goals(st: dict[str, Any], g: dict[str, Any], rnd: engine.Rnd) -> str:
    picks: list[dict[str, Any]] = []
    while len(picks) < 3:
        x = rnd.pick(_words("GOALS"))
        if x not in picks:
            picks.append(x)
    st["goals"] = {"keys": [x["key"] for x in picks], "deaths_at_start": g["deaths"], "iq_at_start": g["stats"]["iq"], "result": None}
    return "🎯 Today's goals: " + "; ".join(x["text"] for x in picks) + "."


def judge_goals(st: dict[str, Any], g: dict[str, Any]) -> str | None:
    gl = st.get("goals") or {}
    if not gl.get("keys") or gl.get("result") is not None:
        return None
    done = [k for k in gl["keys"] if next(x for x in _words("GOALS") if x["key"] == k)["check"](g, gl)]
    gl["result"] = len(done)
    verdict = {3: "Flawless. Unbearable about it.", 2: "Two out of three. He's calling it a win.", 1: "One goal. He blames the nurses.",
               0: "Zero goals. He's 'pivoting'."}[len(done)]
    return f"🎯 Goals: {len(done)}/{len(gl['keys'])}. {verdict}"


def propose_mission(st: dict[str, Any], rnd: engine.Rnd, crowd: float | None = None) -> str:
    m = rnd.pick(_words("MISSIONS"))
    goal = engine.scaled(m["goal"], "people" if m["action"] == "*people" else "care", crowd)
    prop = {"text": m["text"].format(goal=goal), "action": m["action"], "goal": goal, "status": "proposed", "at": time.time()}
    st["proposals"] = (st.get("proposals", []) + [prop])[-20:]
    return f"📜 {characters.current().name} proposes a mission for tomorrow: \"{prop['text']}\" (the nurses have to approve it)."


def apply_approved_mission(st: dict[str, Any], g: dict[str, Any]) -> str | None:
    """Live, at the start of his day: yesterday's APPROVED proposal becomes today's mission."""
    ok = [p for p in st.get("proposals", []) if p.get("status") == "approved"]
    if not ok:
        return None
    p = ok[0]
    p["status"] = "used"
    g["mission"] = {"day": engine.day_key(time.time()), "key": characters.current().key, "action": p["action"], "goal": p["goal"], "text": p["text"],
                    "progress": 0, "people": [], "done": False}
    return f"📜 Today's mission was {characters.current().name}'s idea: {p['text']}."


def challenge(st: dict[str, Any], rnd: engine.Rnd) -> str:
    line = rnd.pick(_words("CHALLENGES")).format(dir=rnd.pick(["up", "down"]))
    st["challenge"] = {"text": line, "at": time.time()}
    return line


def celebrate_evolutions(db: Session, st: dict[str, Any]) -> list[str]:
    """Friends whose Kiwi ranked up since the last look (consenting friends only)."""
    from app.members.xp import rank_for
    from app.models.members import Member

    GgPlayer = characters.player_model()

    seen = st.setdefault("friend_ranks", {})
    out = []
    for r in db.scalars(select(GgPlayer).where(GgPlayer.member_id.is_not(None))):
        if not (r.data or {}).get("friend"):
            continue
        m = db.get(Member, r.member_id)
        if m is None or m.status != "active":
            continue
        key, lvl = str(m.id), int(m.rank_level or 1)
        before = seen.get(key)
        seen[key] = lvl
        if before is not None and lvl > before:
            out.append(f"🎉 {characters.current().name} celebrates: {r.name} reached the rank {rank_for(db, m.rank_score).name}! He's pretending he isn't jealous.")
    return out


# --- shareable card ---------------------------------------------------------------------------------------------------------------


def card_png(st: dict[str, Any], g: dict[str, Any]) -> bytes:
    """Today's adventure as a picture to forward: GUMMY in his outfit, the job, the adventure, the latest diary line."""
    from PIL import Image, ImageDraw, ImageFont

    from app.gummy_game import sprite

    s = 2
    w, h = 960 * s, 540 * s
    c = characters.current()
    baked = c.key == "baked"
    img = Image.new("RGB", (w, h), (236, 250, 232) if baked else (255, 236, 244))
    d = ImageDraw.Draw(img)
    for y in range(h):
        k = y / h
        d.line([(0, y), (w, y)], fill=(int(236 - 50 * k), int(250 - 15 * k), int(232 - 50 * k)) if baked else (255, int(236 - 40 * k), int(244 - 30 * k)))

    def f(size: int) -> Any:
        return ImageFont.load_default(size=size * s)

    pal = sprite.palette(c.key)
    flat = [v for rgb in pal for v in rgb] + [0] * (768 - 3 * len(pal))
    im = Image.new("P", (sprite.N, sprite.N))
    im.putpalette(flat)
    fr = sprite.frame(g["stage"], "happy", 0, False, str(g.get("outfit") or (st.get("job") or {}).get("outfit") or ""), who=c.key)
    im.putdata([v for row in fr for v in row])
    pic = im.resize((sprite.N * 7 * s, sprite.N * 7 * s), Image.NEAREST).convert("RGB")
    img.paste(pic, (w - pic.width - 40 * s, (h - pic.height) // 2))
    x, ink, pink = 48 * s, (40, 20, 40), ((30, 130, 60) if baked else (220, 30, 90))
    d.text((x, 40 * s), f"{c.name}'S DAY", fill=pink, font=f(34))
    job = (st.get("job") or {}).get("title")
    adv = (st.get("adventure") or {}).get("title")
    y = 96 * s
    if job:
        d.text((x, y), f"Job: {job}", fill=ink, font=f(30))
        y += 46 * s
    if adv:
        d.text((x, y), f"Adventure: {adv}", fill=ink, font=f(30))
        y += 46 * s
    diary = (st.get("diary") or [""])[-1]
    words, line, lines = diary.split(), "", []
    for wd in words:
        if d.textlength(line + " " + wd, font=f(24)) > (w - pic.width - 140 * s) and line:
            lines.append(line)
            line = wd
        else:
            line = (line + " " + wd).strip()
    if line:
        lines.append(line)
    for ln in lines[:5]:
        d.text((x, y + 10 * s), ln, fill=(90, 50, 80), font=f(24))
        y += 34 * s
    d.text((x, h - 70 * s), f"Keep him {'warm' if baked else 'alive'} in the {c.name} Telegram · Be his friend with a free Price Chat Passport", fill=pink, font=f(20))
    d.text((x, h - 40 * s), "pricechat.live" + c.site_path, fill=ink, font=f(20))
    out = img.resize((960, 540), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()
