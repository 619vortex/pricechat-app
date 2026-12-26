"""The comedy desk (owner, 2026-12-02: "Build a GUMMY & BAKED comedy and engagement engine"). Behind COMEDY_MODE: off | shadow (written, checked
and kept, nothing posted) | live; and each character's own switch in Admin.

What it posts: at most two pieces a day in each character's group, at fixed times, one message each:
  solo      question (absurd, answer by replying) · poll (native) · scandal (a fictional one, with a verdict poll) · confession
  together  trial (Tuesday) · election (Thursday) · argument (Saturday): the same piece in both groups, the votes added up, the result said in
            both and remembered.
Every piece is written by the owner's PC (a pc_only job: no paid AI, ever). There are NO template jokes here: no acceptable piece from the PC
means no post. Two candidates are asked for; the one least like anything said before is used.

What it may never be: every piece is labelled FICTION; no figures, prices, tokens, listings or partnerships; nobody real (no names but GUMMY,
BAKED and caretakers who said yes to being a friend); nothing about buying or trading; no insults. `check` enforces it on what the PC wrote.

What it learns: for each piece, real people only: who replied to it, who voted, who played in the two hours after it, how many of those came
back after being away, and which of them then made a Kiwi Passport. The next solo format is chosen by those results (mostly the best, sometimes
the least tried). No message text is kept, only who replied. State: ex_settings "gg_comedy"."""

from __future__ import annotations

import copy
import html
import logging
import random
import re
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters, engine, story

log = logging.getLogger(__name__)
KEY = "gg_comedy"
SLOTS = {"gummy": (13.5, 19.5), "baked": (13.0, 20.0)}  # Dubai hours
ASK_BEFORE, GIVE_UP_AFTER = 2.0, 2.0  # hours around a slot
CANDIDATES, MAX_ASKS = 2, 2
MEASURE_AFTER = 6 * 3600
PLAY_WINDOW = 2 * 3600
TOGETHER = {1: "trial", 3: "election", 5: "argument"}  # weekday (Monday 0) of the evening slot
SOLO = ("question", "poll", "scandal", "confession")
TITLES = {"question": "Question of the day", "poll": "Very serious poll", "scandal": "Scandal", "confession": "Confession",
          "trial": "Court is in session", "election": "Election day", "argument": "They're arguing again"}
EXPLORE = 0.3
WEIGHTS = {"repliers": 3.0, "voters": 1.0, "players": 1.0, "returning": 2.0, "passports": 8.0}

HOW = {
    "question": "Write ONE absurd question for the group that everybody can answer in a few words. It must be about everyday life, taken far too "
                "seriously. Only the question, nothing else.",
    "poll": "Write an absurd poll. First line: the question. Then three or four lines, each starting with '- ', one short funny answer each.",
    "scandal": "Write a tiny FICTIONAL scandal about {me} (or the other bear): two short sentences of breathless gossip about something "
               "harmless and stupid. Then three lines starting with '- ': the verdicts people can vote for.",
    "confession": "Write {me}'s embarrassing but harmless confession in one or two short sentences, ending with a line inviting people to reply "
                  "with theirs.",
    "trial": "The two bears are in court. First line: the ridiculous charge and who is accused (GUMMY or BAKED). Second line starts with "
             "'Prosecution: '. Third line starts with 'Defence: '. One short sentence each.",
    "election": "The community is electing someone to a useless job. First line: the job and why it matters. Then four lines starting with '- ': a "
                "candidate (GUMMY, BAKED, or an object, snack or animal in lower case) then ': ' and a short campaign promise.",
    "argument": "GUMMY and BAKED argue about something incredibly small. Exactly four lines, alternating, each starting with 'GUMMY: ' or "
                "'BAKED: '. One short sentence each. It must escalate.",
}
# The bar, shown to the writer (never posted: a piece like one of these is refused as a repeat).
EXAMPLES = {
    "question": "What is the smallest thing you have ever apologised to out loud?",
    "poll": "Who is really in charge of the fridge?\n- The light\n- The cheese at the back\n- Whoever labelled the soup 'do not'\n- Nobody, and it shows",
    "scandal": "BAKED was photographed standing up. Sources close to the couch say it lasted four breaths and a sigh.\n- The photo is fake\n"
               "- Unforgivable\n- Quietly proud of him",
    "confession": "I told the nurse I was allergic to mornings. She wrote it down. I have a wristband now.\nReply with the lie that went too far.",
    "trial": "BAKED is accused of sitting on GUMMY's birthday cake and calling it a cushion.\nProsecution: He said it was too soft and asked for another.\n"
             "Defence: My client is sorry, full, and still sitting.",
    "election": "The community needs a keeper of the good pillow\n- GUMMY: will guard it in a full body cast\n- BAKED: is already lying on it\n"
                "- a houseplant: has never once drooled\n- the pillow: asks to be left alone",
    "argument": "GUMMY: You ate the last cracker.\nBAKED: It looked lonely.\nGUMMY: It was my emergency cracker.\n"
                "BAKED: It is being looked after by professionals now.",
}
ENGLISH = {"the", "a", "an", "is", "are", "was", "of", "to", "in", "on", "and", "you", "your", "who", "what", "which", "it", "his", "he", "my", "i",
           "for", "with", "that", "has", "have", "at", "be", "they", "their", "not", "by", "would", "did", "from", "its", "she", "her", "when", "how",
           "why", "this", "will"}
VERDICTS = {"trial": ["Guilty", "Not guilty", "Both bears are guilty"], "argument": ["GUMMY is right", "BAKED is right", "Send them both to bed"]}
ANGLES = ["a household object with far too much power", "a rule nobody agreed to", "a very small crime", "a tradition invented this morning",
          "something overheard", "a competition nobody entered", "a suspicious snack", "an apology that makes it worse", "a secret hobby",
          "a letter of complaint", "a lost item", "a bad roommate habit"]

SYSTEM = """You write comedy for two gummy bears who live in two Telegram groups.
GUMMY: pink, dramatic, hypochondriac, on life support in a hospital ward, sure he's a genius. Panics about everything.
BAKED: green, lazy, sarcastic, permanently chilled, lives on a couch. Impressed by nothing. ('Baked' means oven-baked or relaxed: never drugs.)
They are best friends who can't stand each other.
Style: deadpan, specific, surprising, short. Set something up and break it. The funniest detail is a small, concrete, stupid one. No puns on
'sweet', no 'imagine if', no exclamation marks in every line, no explaining the joke.
Hard rules:
- Everything is made up and harmless. No real people, companies, brands, countries, politics, religion, news, or jokes about real patients.
- Never mention prices, markets, trading, buying, selling, tokens, coins, charts, listings, partnerships, wallets or money.
- Write in English only. Exactly the lines asked for and nothing after them: no stage directions, no narration, no comments.
- No digits at all. No hashtags, no emojis, no links, no @mentions. No swearing, nothing sexual, no drugs, alcohol, violence or cruelty.
- Only GUMMY, BAKED and the name placeholders you are given may be named. Other names are forbidden. No capital letters except at the start of a
  sentence and in GUMMY and BAKED.
- Do not reuse the ideas in "already used".
Answer with JSON: {"text": "..."} where the lines are separated by a newline."""

FORBIDDEN = re.compile(
    r"\b(price\w*|market\w*|trad(?:e|es|ed|er|ers|ing)|token\w*|coin\w*|crypto\w*|bitcoin|solana|ethereum|blockchain|nft\w*|wallet\w*|chart\w*|"
    r"listing|listed|partner\w*|exchange\w*|binance|coinbase|invest\w*|profit\w*|bull(?:ish)?|dividend\w*|stock\w*|shares|bank\w*|money|dollars?|cash|"
    r"fund(?:s|ing)?|hack(?:ed|er|ers|ing)?|scam\w*|seed phrase|president|government|war|terror\w*|bomb\w*|gun\w*|shoot\w*|murder\w*|"
    r"rape\w*|sex\w*|porn\w*|naked|nude|drug\w*|weed|cannabis|marijuana|stoned|smok\w*|bong|vape\w*|alcohol|beer|vodka|drunk|cocaine|"
    r"fuck\w*|shit\w*|bitch\w*|bastard|retard\w*|idiot\w*|moron\w*|fat|ugly|cripple\w*|diabet[a-z]*|insulin|autis[a-z]*|suicid\w*|kill\w*|die[ds]?|dead|cancer|muslim\w*|jew\w*|"
    r"christian\w*|hindu\w*|god|allah|jesus|church|mosque|gay|lesbian|racis\w*|immigrant\w*|trump|biden|putin|musk|elon|vitalik|"
    r"breaking|announcement)\b", re.I)
ALLOWED_CAPS = {"GUMMY", "BAKED", "I", "IV", "TV", "I'm", "I've", "I'd", "I'll", "Prosecution", "Defence", "Monday", "Tuesday", "Wednesday",
                "Thursday", "Friday", "Saturday", "Sunday", "Telegram", "GUMMY's", "BAKED's", "OK"}


def mode(settings: Any = None) -> str:
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    return str(getattr(settings, "comedy_mode", "off") or "off")


# --- stored state ------------------------------------------------------------------------------------------------------------------------


def _row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY, populate_existing=True)  # another session (votes, replies) may have written since
    if row is None:
        row = ExSetting(key=KEY, value={"posts": [], "memory": [], "chars": {}, "shared": None}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def state(db: Session) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY, populate_existing=True)
    v = copy.deepcopy(dict(row.value or {})) if row is not None else {}
    for k, d in (("posts", []), ("memory", []), ("chars", {}), ("shared", None)):
        v.setdefault(k, d)
    return v


def _save(db: Session, st: dict[str, Any], merge: bool = False) -> None:
    """merge: keep the votes and replies that arrived while this pass was awaiting Telegram."""
    row = _row(db)
    if merge:
        now_ = {p["id"]: p for p in (row.value or {}).get("posts") or []}
        for p in st["posts"]:
            q = now_.get(p["id"])
            if q and not p.get("result"):
                p["voters"], p["repliers"] = list(q["voters"]), list(q["repliers"])
    st["posts"], st["memory"] = st["posts"][-240:], st["memory"][-40:]
    row.value, row.updated_at = copy.deepcopy(st), utcnow()
    db.commit()


# --- the gate: what the PC wrote, or nothing ---------------------------------------------------------------------------------------------


def _words(t: str) -> set[str]:
    return set(re.findall(r"[a-z']{4,}", t.lower()))


def similarity(a: str, b: str) -> float:
    x, y = _words(a), _words(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def parse(fmt: str, text: str) -> dict[str, Any] | None:
    """{"lines": [...], "options": [...]} in the format's own shape, else None."""
    rows = [r.strip() for r in text.replace("\r", "").split("\n") if r.strip()]
    bullet = re.compile(r"^[-•*]\s*")
    opts = [bullet.sub("", r) for r in rows if bullet.match(r)]
    lines = [r for r in rows if not bullet.match(r)]
    first = next((i for i, r in enumerate(rows) if bullet.match(r)), len(rows))
    if any(not bullet.match(r) for r in rows[first:]):
        return None  # narration after the options
    if fmt in ("question", "poll", "confession"):
        lines = [re.sub(r"^(GUMMY|BAKED): ", "", r) for r in lines]
    if fmt in ("poll", "scandal", "election"):
        lo, hi = (3, 3) if fmt == "scandal" else (3, 4)
        if not lines or len(lines) > 3 or not lo <= len(opts) <= hi or len({o.lower() for o in opts}) != len(opts):
            return None
        if any(not 1 <= len(o) <= 95 for o in opts):
            return None
    elif opts:
        return None
    elif fmt == "argument":
        if len(lines) != 4 or any(not re.match(r"^(GUMMY|BAKED): .{4,}", r) for r in lines) or any(lines[i][:5] == lines[i + 1][:5] for i in range(3)):
            return None
    elif fmt == "trial":
        if len(lines) != 3 or not lines[1].startswith("Prosecution:") or not lines[2].startswith("Defence:") or not re.search(r"GUMMY|BAKED", lines[0]):
            return None
    elif fmt == "question":
        if len(lines) != 1 or not lines[0].endswith("?"):
            return None
    elif not 1 <= len(lines) <= 3:
        return None
    body_ = "\n".join(lines)
    if not 12 <= len(body_) <= 600 or (opts and len(lines[0]) > 250):
        return None
    return {"lines": lines, "options": opts or list(VERDICTS.get(fmt) or [])}


def check(fmt: str, raw: Any, names: dict[str, str], used: list[str]) -> tuple[dict[str, Any] | None, str]:
    """(piece, "") or (None, why it was refused)."""
    text = (raw or {}).get("text") if isinstance(raw, dict) else raw
    if not isinstance(text, str) or not text.strip():
        return None, "empty"
    text = text.strip().replace("\\n", "\n")
    bare = re.sub(r"\{n\d+\}", "someone", text)
    if re.search(r"\d", bare):
        return None, "a digit"
    if "@" in text or "#" in text or re.search(r"https?://|www\.|t\.me|\.com", text, re.I):
        return None, "a link or mention"
    m = FORBIDDEN.search(bare) or story.BANNED.search(bare)
    if m:
        return None, f"forbidden word: {m.group(0)}"
    if any(x not in names for x in re.findall(r"\{([^}]*)\}", text)):
        return None, "unknown placeholder"
    if re.search(r"[^\W\d_a-zA-Z]", bare) or re.search(r"[:;]-?[)(DP]", bare):
        return None, "not plain English"
    ws = re.findall(r"[a-z']+", bare.lower())
    if not ws or sum(w in ENGLISH for w in ws) / len(ws) < 0.15:
        return None, "not plain English"
    for row in bare.split("\n"):
        row = re.sub(r"^(?:[-•*]\s*|GUMMY: |BAKED: |Prosecution: |Defence: )", "", row.strip())
        for sent in re.split(r"(?<=[.!?:])\s+|[\"“‘(]", row):
            for w in re.findall(r"[A-Za-z][A-Za-z'’]*", sent)[1:]:
                if w[0].isupper() and w.replace("’", "'") not in ALLOWED_CAPS:
                    return None, f"a name: {w}"
    piece = parse(fmt, text)
    if piece is None:
        return None, "not the asked shape"
    worst = max((similarity(text, u) for u in [*used, *EXAMPLES.values()]), default=0.0)
    if worst >= 0.5:
        return None, "too like something already used"

    def fill(t: str) -> str:
        return re.sub(r"\{(n\d+)\}", lambda k: names[k.group(1)], t)

    plain = [re.sub(r"\{n\d+\}", "somebody", x) for x in [piece["lines"][0], *piece["options"]]]  # what is remembered names nobody
    return {"memo": plain[0], "plain": plain[1:], "lines": [fill(x) for x in piece["lines"]], "options": [fill(x)[:100] for x in piece["options"]], "raw": text, "likeness": round(worst, 3)}, ""


def build(fmt: str, me: str, names: dict[str, str], memory: list[str], used: list[str], mood: list[str], n: int) -> dict[str, Any]:
    other = "BAKED" if me == "GUMMY" else "GUMMY"
    parts = [f"Tonight's host is {me}; the other bear is {other}.", HOW[fmt].format(me=me),
             "The bar to beat (an example of the shape and the tone; never reuse its idea):\n" + EXAMPLES[fmt], f"Angle to play with: {ANGLES[n % len(ANGLES)]}."]
    if memory:
        parts += ["Things that happened between them and the community (a callback to ONE of these is welcome, not required):",
                  *[f"- {m}" for m in memory[-8:]]]
    if mood:
        parts.append("How they are today: " + "; ".join(mood))
    if names:
        parts.append("Friends who agreed to be mentioned (use at most one, kindly, only if it makes it funnier): " + ", ".join("{" + k + "}" for k in names))
    if used:
        parts += ["Already used, do not repeat these ideas:", *[f"- {u[:110]}" for u in used[-18:]]]
    user = "\n".join(parts)
    return {"system": SYSTEM, "user": user, "schema": story.SCHEMA, "text": user, "pc_only": True, "comedy": fmt, "names": names}


# --- choosing (learning) -----------------------------------------------------------------------------------------------------------------


def scores(posts: list[dict[str, Any]], who: str) -> dict[str, dict[str, float]]:
    """Per format for this character: how many measured posts, and the mean of each real result."""
    out: dict[str, dict[str, float]] = {}
    for f in TITLES:
        ms = [p["result"] for p in posts if p["who"] == who and p["fmt"] == f and p.get("result") and p["status"] == "posted"]
        row: dict[str, float] = {"n": len(ms)}
        for k in WEIGHTS:
            row[k] = round(sum(float(m.get(k) or 0) for m in ms) / len(ms), 2) if ms else 0.0
        row["score"] = round(sum(WEIGHTS[k] * row[k] for k in WEIGHTS), 2)
        out[f] = row
    return out


def choose(posts: list[dict[str, Any]], who: str, rnd: random.Random) -> str:
    """A solo format: the best so far most of the time, the least tried the rest. Never the same twice running, every format tried first."""
    mine = [p for p in posts if p["who"] == who and p["fmt"] in SOLO]
    last = mine[-1]["fmt"] if mine else None
    opts = [f for f in SOLO if f != last]
    sc = scores(posts, who)
    untried = [f for f in opts if sc[f]["n"] == 0 and not any(p["fmt"] == f for p in mine[-4:])]
    if untried:
        return rnd.choice(untried)
    if rnd.random() < EXPLORE:
        return min(opts, key=lambda f: (sc[f]["n"], f))
    return max(opts, key=lambda f: (sc[f]["score"], -sc[f]["n"]))


# --- the day -----------------------------------------------------------------------------------------------------------------------------


def _facts(db: Session, st: dict[str, Any], v: dict[str, Any], now: float) -> tuple[dict[str, str], list[str], list[str]]:
    """(names by placeholder, what's going on today, pieces already used)."""
    from app.gummy_game import duo

    names = {f"n{i}": n.split()[0][:20] for i, n in enumerate([x for x in story.friends(db).values() if x.strip()][:3], 1)}
    me, g, s = characters.current().name, v["game"], v.get("story") or {}
    mood = [f"{me} is {engine.condition(g, now)}"]
    if (s.get("job") or {}).get("title"):
        mood.append(f"{me} works as {s['job']['title']} today")
    if (s.get("adventure") or {}).get("title"):
        mood.append(f"{me} went {s['adventure']['title']}")
    mood.append("the two of them are " + duo.friendship_label(int(duo.state(db).get("friendship", 20))))
    return names, mood, [p["raw"] for p in st["posts"] if p.get("raw")][-120:]


def _ask(db: Session, st: dict[str, Any], job: dict[str, Any], v: dict[str, Any], now: float) -> None:
    from app.intel import router

    names, mood, used = _facts(db, st, v, now)
    job["names"] = names
    for i in range(CANDIDATES):
        n = len(st["posts"]) * 5 + job["asks"] * CANDIDATES + i
        payload = build(job["fmt"], characters.current().name, names, st["memory"], used, mood, n)
        try:
            j = router.enqueue(db, story.PC_KIND, payload, priority="bulk", key=f"cd:{job['id']}:{job['asks']}:{i}")
            if j is not None:
                job["jobs"].append(j.id)
        except Exception as exc:  # noqa: BLE001 - no PC: no joke tonight
            log.info("comedy not asked of the PC (%s)", type(exc).__name__)
    job["asks"] += 1
    job["asked_at"] = now


def _pick(db: Session, st: dict[str, Any], job: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str], bool]:
    """(the best accepted piece, why others were refused, all answered?)."""
    from app.models.intel import IntelJob

    used = [p["raw"] for p in st["posts"] if p.get("raw")][-120:]
    good, refused, waiting = [], [], False
    for jid in job["jobs"]:
        j = db.get(IntelJob, jid, populate_existing=True)
        if j is None:
            continue
        if j.status in ("queued", "leased"):
            waiting = True
            continue
        if j.result_by != "pc" or not j.result:
            refused.append("no answer from the PC")
            continue
        piece, why = check(job["fmt"], (j.result or {}).get("output"), job.get("names") or {}, used)
        if piece:
            good.append(piece)
        else:
            refused.append(why)
    return (min(good, key=lambda p: p["likeness"]) if good else None), refused, not waiting


def body(piece: dict[str, Any], fmt: str) -> str:
    """Telegram HTML for a piece without a poll."""
    out = [f"🎭 <b>{TITLES[fmt]}</b> · <i>fiction</i>", "", *[html.escape(x) for x in piece["lines"]]]
    if fmt in ("question", "confession"):
        out += ["", "<i>Reply to this message with yours.</i>"]
    return "\n".join(out)


def poll_parts(piece: dict[str, Any], fmt: str) -> tuple[str, list[str], str]:
    """(question, options, description) of the one poll message."""
    lines = piece["lines"]
    if fmt == "poll":
        return f"🎭 FICTION · {lines[0]}"[:300], piece["options"], "\n".join(lines[1:])[:1000]
    q = {"trial": "What's the verdict?", "argument": "Who's right?", "election": lines[0], "scandal": "What's your verdict?"}[fmt]
    rest = lines[1:] if fmt == "election" else lines
    return f"🎭 FICTION · {TITLES[fmt]}: {q}"[:300], piece["options"], "\n".join(rest)[:1000]


async def _post(client: Any, chat: Any, piece: dict[str, Any], fmt: str) -> dict[str, Any]:
    from app.tradingos import autodelete

    with autodelete.keep():
        if piece["options"]:
            q, opts, desc = poll_parts(piece, fmt)
            sent = await client.send_poll(chat, q, opts, description=desc, silent=True)
            return {"mid": (sent or {}).get("message_id"), "poll": str(((sent or {}).get("poll") or {}).get("id") or "")}
        sent = await client.send_message(chat, body(piece, fmt), html=True, silent=True)
        return {"mid": (sent or {}).get("message_id"), "poll": ""}


def _both(db: Session, settings: Any) -> bool:
    from app.gummy_game import duo

    return duo.active(db, settings)


async def tick(db: Session, client: Any, settings: Any, v: dict[str, Any], now: float | None = None, rnd: random.Random | None = None) -> list[str]:
    """One pass for the current character. Returns lines for his ticker (results of votes). Never edits the game's document."""
    from app.gummy_game import service

    m, c = mode(settings), characters.current()
    chat = (v.get("msg") or {}).get("chat")
    if m == "off" or not chat or service.mode(settings) != "live":
        return []
    ctl = service.controls(db)
    if ctl["paused"] or not ctl["comedy"]:
        return []
    now = now or time.time()
    rnd = rnd or random.Random()
    day, h = engine.day_key(now), engine.hour_of(now)
    st = state(db)
    before = copy.deepcopy(st)
    lines = await _measure_due(db, client if m == "live" else None, st, c.key, now)
    mine = st["chars"].setdefault(c.key, {"day": None, "done": [], "job": None})
    if mine.get("day") != day:
        mine.update(day=day, done=[], job=None)
    tag = None
    for i, slot in enumerate(SLOTS[c.key]):
        t = f"s{i}"
        if t in mine["done"] or h < slot - ASK_BEFORE:
            continue
        if h > slot + GIVE_UP_AFTER:
            mine["done"].append(t)  # no acceptable piece in time: silence is better than a bad joke
            mine["job"] = None
            continue
        tag = (i, t, slot)
        break
    if tag is None:
        if st != before:
            _save(db, st, merge=True)
        return lines
    i, t, slot = tag
    job = mine.get("job")
    if not job or job.get("tag") != t:
        fmt = TOGETHER.get((day + 3) % 7) if i == 1 and _both(db, settings) else None
        if fmt and (st.get("shared") or {}).get("day") != day:
            st["shared"] = {"day": day, "id": f"t{day}", "fmt": fmt, "piece": None, "posts": {}, "result": None}
        job = mine["job"] = {"tag": t, "id": f"{st['shared']['id']}-{c.key}" if fmt else f"{c.key}{day}{t}", "fmt": fmt or choose(st["posts"], c.key, rnd),
                             "shared": bool(fmt), "jobs": [], "asks": 0, "names": {}}
    sh = st.get("shared") if job["shared"] else None
    piece = (sh or {}).get("piece")
    refused: list[str] = []
    if piece is None and not job["asks"]:
        if sh is None or not sh.get("asker"):  # a piece for both groups is asked for once
            if sh is not None:
                sh["asker"] = c.key
            _ask(db, st, job, v, now)
    elif piece is None:
        piece, refused, answered = _pick(db, st, job)
        job["refused"] = refused
        if piece is not None and sh is not None:
            sh["piece"] = piece  # the other group uses the same one
        if piece is None and answered and job["asks"] < MAX_ASKS and now - float(job.get("asked_at") or 0) > 60:
            _ask(db, st, job, v, now)
    if piece is None or h < slot:
        _save(db, st, merge=True)
        return lines
    mine["done"].append(t)
    mine["job"] = None
    post: dict[str, Any] = {"id": job["id"], "who": c.key, "fmt": job["fmt"], "raw": piece["raw"], "lines": piece["lines"], "options": piece["options"],
                            "memo": piece["memo"], "plain": piece["plain"], "shared": sh["id"] if sh else None, "at": now, "chat": chat, "status": "shadow", "refused": job.get("refused") or [],
                            "voters": [], "repliers": [], "result": None}
    if m != "live" or client is None:
        st["posts"].append(post)
        _save(db, st, merge=True)
        log.warning("comedy (shadow) %s %s: %s", c.key, job["fmt"], piece["raw"].replace("\n", " / ")[:500])
        return lines
    post["status"] = "pending"
    st["posts"].append(post)
    _save(db, st, merge=True)  # recorded before it is sent: a crash never posts it twice
    sent: dict[str, Any] | None = None
    try:
        sent = await _post(client, chat, piece, job["fmt"])
    except Exception as exc:  # noqa: BLE001
        log.warning("comedy not posted for %s (%s: %s)", c.key, type(exc).__name__, str(exc)[:140])
    st = state(db)  # votes may have arrived while it was being sent
    p = next(x for x in st["posts"] if x["id"] == post["id"])
    p.update(sent or {}, status="posted" if sent else "failed")
    if sent:
        if p["shared"] and (st.get("shared") or {}).get("id") == p["shared"]:
            st["shared"]["posts"][c.key] = p["id"]
        st["memory"].append(f"{c.name}'s {p['fmt']}: {p['memo'][:110]}")
    _save(db, st)
    log.warning("comedy %s by %s: %s", p["fmt"], c.key, p["status"])
    return lines


# --- what it did (real people only) ------------------------------------------------------------------------------------------------------


def on_reply(db: Session, chat_id: int, user_id: int, reply_to: int) -> bool:
    """Somebody replied to one of the desk's messages (ingestion; the text isn't kept). Once per person."""
    st = state(db)
    for p in st["posts"][-40:]:
        if p["status"] == "posted" and p.get("mid") == reply_to and str(p.get("chat")) == str(chat_id) and not p.get("result"):
            if int(user_id) not in p["repliers"]:
                p["repliers"].append(int(user_id))
                _save(db, st)
            return True
    return False


def on_vote(db: Session, pa: dict[str, Any]) -> bool:
    """A poll_answer update for one of the desk's polls. True when it was ours."""
    pid, uid = str(pa.get("poll_id") or ""), int((pa.get("user") or {}).get("id") or 0)
    if not pid or not uid:
        return False
    st = state(db)
    for p in st["posts"][-40:]:
        if p.get("poll") == pid:
            if pa.get("option_ids") and uid not in p["voters"]:
                p["voters"].append(uid)
                _save(db, st)
            elif not pa.get("option_ids") and uid in p["voters"]:
                p["voters"].remove(uid)
                _save(db, st)
            return True
    return False


def _measure(db: Session, p: dict[str, Any]) -> dict[str, Any]:
    """Who played within two hours of it, who of them had been away 3+ days, and who made a Passport within six."""
    from app.models.members import LinkedIdentity

    lo, hi = float(p["at"]), float(p["at"]) + PLAY_WINDOW
    day = engine.day_key(lo)
    played: set[int] = set()
    back = 0
    for r in db.scalars(select(characters.player_model())):
        d = r.data or {}
        if any(lo <= float(t or 0) <= hi for t in (d.get("last") or {}).values()):
            played.add(int(r.tg_user_id))
            earlier = [x for x in d.get("days") or [] if x < day]
            if earlier and day - max(earlier) >= 3:
                back += 1
    people = played | set(p["voters"]) | set(p["repliers"])
    passports = 0
    if people:
        a, b = datetime.fromtimestamp(lo, timezone.utc), datetime.fromtimestamp(lo + MEASURE_AFTER, timezone.utc)
        passports = len(list(db.scalars(select(LinkedIdentity.id).where(
            LinkedIdentity.platform == "telegram", LinkedIdentity.platform_user_id.in_([str(x) for x in people]),
            LinkedIdentity.created_at >= a, LinkedIdentity.created_at <= b))))
    return {"repliers": len(p["repliers"]), "voters": len(p["voters"]), "players": len(played), "returning": back, "passports": passports,
            "people": len(people)}


async def _measure_due(db: Session, client: Any, st: dict[str, Any], who: str, now: float) -> list[str]:
    """Six hours after a post: close its poll, keep the result, remember the outcome. Returns lines for the ticker."""
    out: list[str] = []
    due = [p for p in st["posts"] if p["who"] == who and p["status"] == "posted" and not p.get("result") and now - float(p["at"]) >= MEASURE_AFTER]
    for p in due[:2]:
        counts: list[int] = []
        if p.get("poll") and client is not None:
            try:
                poll = await client.stop_poll(p["chat"], p["mid"])
                counts = [int(o.get("voter_count") or 0) for o in (poll or {}).get("options") or []]
            except Exception as exc:  # noqa: BLE001
                log.info("comedy poll not closed (%s)", type(exc).__name__)
        fresh = next((x for x in state(db)["posts"] if x["id"] == p["id"]), p)  # votes that came in meanwhile
        p["voters"], p["repliers"] = fresh["voters"], fresh["repliers"]
        p["result"] = {**_measure(db, p), "counts": counts}
        if not p.get("shared") and sum(counts):
            out.append(_verdict(st, p, counts, f"{who.upper()}'s {p['fmt']}"))
    sh = st.get("shared")
    if sh and sh.get("posts") and not sh.get("result"):
        ps = [x for x in (next((y for y in st["posts"] if y["id"] == pid), None) for pid in sh["posts"].values()) if x]
        oldest = min((float(x["at"]) for x in ps), default=now)
        if ps and all(x.get("result") for x in ps) and (len(ps) == 2 or now - oldest > MEASURE_AFTER + 7200):
            n = max(len(x["result"]["counts"]) for x in ps)
            total = [sum((x["result"]["counts"] + [0] * n)[k] for x in ps) for k in range(n)]
            sh["result"] = {"counts": total, "said": []}
            if sum(total):
                sh["line"] = _verdict(st, ps[0], total, f"the {sh['fmt']}", both=True)
    if sh and sh.get("line") and who in sh["posts"] and who not in sh["result"]["said"]:
        sh["result"]["said"].append(who)
        out.append(sh["line"])
    return out


def _verdict(st: dict[str, Any], p: dict[str, Any], counts: list[int], what: str, both: bool = False) -> str:
    best = max(counts)
    win = [o for o, n in zip(p["plain"], counts) if n == best]
    said = win[0] if len(win) == 1 else "a tie between " + " and ".join(win)
    st["memory"].append(f"{'Both communities' if both else 'The community'} voted on {what} ({p['memo'][:70]}): {said}"[:200])
    return f"🎭 The votes are in on {what}: {said}."


def view(db: Session, settings: Any) -> dict[str, Any]:
    """Admin: the mode, what works (per format, real results), the latest pieces, the memory."""
    st = state(db)
    who = characters.current().key
    mine = [p for p in st["posts"] if p["who"] == who]
    sc = scores(st["posts"], who)
    job = (st["chars"].get(who) or {}).get("job")
    return {"mode": mode(settings), "slots_dubai": [f"{int(x):02d}:{int(x % 1 * 60):02d}" for x in SLOTS[who]],
            "formats": [{"fmt": f, "title": TITLES[f], **sc[f]} for f in TITLES],
            "best": max((f for f in TITLES if sc[f]["n"]), key=lambda f: sc[f]["score"], default=None), "weights": WEIGHTS, "memory": st["memory"][-15:],
            "waiting": {"fmt": job["fmt"], "asks": job["asks"], "refused": job.get("refused") or []} if job else None,
            "posts": [{"at": p["at"], "fmt": p["fmt"], "status": p["status"], "text": "\n".join(p["lines"]), "options": p["options"],
                       "shared": bool(p.get("shared")), "result": p.get("result"), "replies": len(p["repliers"]), "votes": len(p["voters"])}
                      for p in reversed(mine[-20:])]}
