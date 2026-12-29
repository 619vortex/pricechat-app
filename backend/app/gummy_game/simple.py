"""Simple mode for both bears (owner, 2026-12-17: "80% entertainment, 20% strategy ... A new player should understand the entire game within five
seconds"). Behind GAME_SIMPLE (off | live). Off: the game exactly as before. Live:

- the group's buttons are Feed · Play · Wash · Hug (the one he wants most is green), then only what's needed (Tidy, Fix, Cure) and ☰ More;
- menus show names only; popups say only what he did (no XP, no numbers, no timers); a tap during somebody's rest is a joke and a hint;
- the caption is three short lines at most: his thought, the last thing that happened, and sometimes a call to help or the week's rivalry;
- the picture has no need bars; the chat gets at most three big moments a day, each with the picture; no ticker, no daily result post.

Everything underneath (needs, XP, cooldowns, goals, achievements, the League's scoring, rewards, safety switches) is computed and stored as
before. Service, pet, care, chat, league, menu and goals read the switch through g["simple"] (set by service.load) or mode()."""

from __future__ import annotations

import html
import re
from typing import Any

from app.gummy_game import characters, engine

LAST_SECONDS = 1800  # line 2 of the caption: the last thing that happened, this long
BIG_PER_DAY = 3  # big moments a day in each group (situation results, level-ups, evolutions, the weekly trophy)
ALWAYS = ("critical", "death")  # safety-relevant alerts are never held back by the cap (they count towards it)


def mode(settings: Any = None) -> str:
    if settings is None or not hasattr(settings, "game_simple"):
        try:
            from app.config.settings import get_settings

            settings = get_settings()
        except Exception:  # noqa: BLE001 - a preview tool without the whole app: off
            return "off"
    return "live" if str(getattr(settings, "game_simple", "off") or "off") == "live" else "off"


def on(g: dict[str, Any] | None) -> bool:
    return bool((g or {}).get("simple"))


def _who() -> str:
    return characters.current().key


# --- words ---------------------------------------------------------------------------------------------------------------------------------------

MAIN = (("feed", "🍽 Feed"), ("play", "🎾 Play"), ("wash", "🧼 Wash"), ("hug", "🫂 Hug"))
MENU_TITLE = {"feed": "🍽 What's {me} having?", "play": "🎾 What shall {me} play?", "wash": "🧼 How shall we wash {me}?",
              "tidy": "🧹 What shall we tidy for {me}?"}
TIDY_LABEL = {"clean": "🧹 Pick up rubbish", "water": "💧 Water the plant", "fix": "🔧 Fix {thing}"}

# Hug (the care option "cuddle"): the first is levels_words' own line; they take turns
HUG = {"gummy": ("{n} cuddled GUMMY. He will say he allowed it. He is holding on very tight.",
                 "{n} hugged GUMMY. He announced it to the whole ward. Twice.",
                 "{n} hugged GUMMY. He's asked for it to be framed."),
       "baked": ("{n} cuddled BAKED. He fell asleep mid-hug. That is a compliment.",
                 "{n} hugged BAKED. He hugged back with one arm. The other was busy with a snack.",
                 "{n} hugged BAKED. “Five more minutes,” he says. It's been an hour.")}

HOW = {"gummy": "🍬 Tap Feed, Play, Wash or Hug. Green is what he wants most. Look after him together and he grows up. Loudly.",
       "baked": "💚 Tap Feed, Play, Wash or Hug. Green is what he wants most. Look after him together and he grows up. Slowly."}

# a tap he doesn't need: a refusal in character (no mechanics words)
REFUSE = {
    "feed": {"gummy": "He's full. He lay down like a beached jelly and asked for a priest.",
             "baked": "He's full. He pointed at the food, then at the fridge. A whole sentence, for him."},
    "play": {"gummy": "GUMMY has had all the fun he can take. He's signing autographs instead.",
             "baked": "BAKED has had enough fun for one day. Possibly a week."},
    "wash": {"gummy": "GUMMY is spotless. He's admiring his reflection.", "baked": "BAKED is clean enough. His words."},
    "hug": {"gummy": "GUMMY has been hugged to capacity. He's accepting written fan mail only.",
            "baked": "BAKED is all hugged out. He's saving the rest for the couch."},
}
LATER = {"gummy": "GUMMY is saving that one for a special occasion.", "baked": "BAKED says maybe later. Much later."}

# a tap during this person's own rest: a joke, then what else they could do
REST = {"gummy": ("GUMMY is still recovering from your last visit. Emotionally.", "GUMMY needs a moment. He's telling the plant all about you.",
                  "GUMMY is overwhelmed by your kindness. Give him a second to compose himself."),
        "baked": ("BAKED is still processing your last visit. Slowly.", "BAKED needs a breather. From breathing.",
                  "BAKED says one thing at a time. That was the thing.")}
KINDS = (("Feed", "feed"), ("Play", "slap"), ("Wash", "wash"), ("Hug", "cuddle"))
KIND_OF = {"feed": "feed", "slap": "slap", "educate": "slap", "exercise": "slap", "wash": "wash", "cuddle": "cuddle"}
TRY = "Try {a} or {b}."
TRY_ONE = "Try {a}."
TRY_NONE = "Let someone else have a go!"
GUARD = "{name} is choosing {what} right now. Pick one of those too!"
DRESS_WAIT = "He just got changed. Give him a moment to admire himself."
NURSE = "🏥 You're nursing him. A few different people have to help, so bring a friend!"
NURSE_AGAIN = "🏥 You're already nursing him. Someone else has to help now!"

# line 3 of the caption, only sometimes
ILL = "🤒 He's ill. Feed, Play or Wash him better!"
ILL_CURE = "🤒 He's ill. Look after him and tap 💊 Cure!"
CRITICAL = "🏥 He's seriously ill. Nurse him back together!"
BROKEN = "{e} {thing} broke! Tap Fix."
WEEK = {
    "gummy": {"monday": "🏆 New week! GUMMY has already written his trophy speech.",
              "me": "🏆 This week: GUMMY is ahead, and has told everyone twice.",
              "other": "🏆 This week: BAKED is ahead. GUMMY has demanded a recount.",
              "level": "🏆 This week: neck and neck. GUMMY is pretending to be calm."},
    "baked": {"monday": "🏆 New week. BAKED is warming up. By lying down.",
              "me": "🏆 This week: BAKED is ahead. He's not sure how. Neither is GUMMY.",
              "other": "🏆 This week: GUMMY is ahead. BAKED is pacing himself. Horizontally.",
              "level": "🏆 This week: all square. BAKED is calling it a win."},
}
# the weekly trophy, one picture post in each group the night the week ends
TROPHY_WIN = {"gummy": "🏆 GUMMY WINS THE WEEK! “{quote}”", "baked": "🏆 BAKED wins the week. “{quote}”"}
TROPHY_LOSE = {"gummy": "🏆 BAKED wins the week. GUMMY says: “{quote}”", "baked": "🏆 GUMMY wins the week. BAKED says: “{quote}”"}
TROPHY_SHARED = "🏆 A perfect tie! GUMMY and BAKED share the trophy this week."
# the night tips were really sent: a short thank-you with the tips line
THANKS = {"gummy": "🙏 <b>Thank you, caretakers!</b> GUMMY says he couldn't have done it without you. He's right.",
          "baked": "🙏 <b>Thank you, caretakers!</b> BAKED appreciates you. He'd get up to say so, but you know."}


# --- what happened last (line 2) -----------------------------------------------------------------------------------------------------------------


def say(g: dict[str, Any], line: str, now: float) -> None:
    """The caption's second line: the newest thing that happened (a tap, a visit, a story line), for LAST_SECONDS."""
    if line:
        g["simple_last"] = {"t": str(line)[:180], "at": now}
        g["rev"] = int(g.get("rev") or 0) + 1


def last_line(g: dict[str, Any], now: float) -> str:
    x = g.get("simple_last") or {}
    return str(x.get("t") or "") if now - float(x.get("at") or 0) < LAST_SECONDS else ""


# --- popups --------------------------------------------------------------------------------------------------------------------------------------


def rest_text(p: dict[str, Any] | None, action: str, now: float, n: int = 0) -> str:
    """A tap during this person's own rest: a joke in his voice, and the other kinds of care that are ready for them (no timers)."""
    jokes = REST[_who()]
    resting = KIND_OF.get(action)
    ready = [label for label, a in KINDS if a != resting and not engine.waiting(p, a, now)]
    hint = TRY.format(a=ready[0], b=ready[1]) if len(ready) >= 2 else TRY_ONE.format(a=ready[0]) if ready else TRY_NONE
    return f"{jokes[n % len(jokes)]} {hint}"


def refuse(kind: str) -> str:
    return REFUSE.get(kind, REFUSE["play"])[_who()]


COUNT = re.compile(r" ?\(\d+/\d+\)")


def scrub(text: str) -> str:
    """Counts like "(1/2)" out of a line (repairs, nursing)."""
    return COUNT.sub("", text)


def is_level_line(line: str) -> str | None:
    """'level' or 'evo' for the shared levels' own announcements (levels_words.LEVEL_UP / EVOLVED), else None."""
    from app.gummy_game import levels_words as LW

    for who in ("gummy", "baked"):
        if line.startswith(LW.LEVEL_UP[who].split("{", 1)[0]):
            return "level"
        if line.startswith(LW.EVOLVED[who].split("{", 1)[0]):
            return "evo"
    return None


def kind(line: str, v: dict[str, Any]) -> str | None:
    """Which big moment a line is (None: not one simple mode posts)."""
    lv = is_level_line(line)
    if lv:
        return lv
    sit = ((v.get("game") or {}).get("situation") or {})
    if sit.get("said") and line == sit["said"]:
        return "situation"
    if line.startswith("🏥"):
        return "critical"
    if line.startswith("💀"):
        return "death"
    if line.startswith("🏆"):
        return "trophy"
    return None


# --- the caption ---------------------------------------------------------------------------------------------------------------------------------


def week_line(g: dict[str, Any], now: float) -> str:
    """The weekly rivalry in his voice, no numbers: a new week on Monday, else who's ahead (days won so far, league.tick keeps them)."""
    x = g.get("league_today") or {}
    day = engine.day_key(now)
    if x.get("day") != day:
        return ""
    words = WEEK[_who()]
    if (day + 3) % 7 == 0:
        return words["monday"]
    w = x.get("week") or {}
    a, b = int(w.get("gummy") or 0), int(w.get("baked") or 0)
    if not w or a + b == 0:
        return ""
    if a == b:
        return words["level"]
    leader = "gummy" if a > b else "baked"
    return words["me" if leader == _who() else "other"]


def call(g: dict[str, Any], now: float) -> str:
    """Line 3: what the group should do together right now, without counts; else the week's rivalry."""
    from app.gummy_game import home, pet

    if g.get("dead"):
        return ""
    p = g["pet"]
    if p.get("critical"):
        return CRITICAL
    if p.get("ill"):
        return ILL_CURE if pet.cure_action(g) else ILL
    if home.on(g) and g["home"].get("broken"):
        e, thing = home.BREAKS[g["home"]["broken"]["kind"]]
        return BROKEN.format(e=e, thing=thing[0].upper() + thing[1:])
    return week_line(g, now)


def caption(g: dict[str, Any], now: float, first: str, cake: str) -> str:
    """At most three lines: his thought (or the situation), the last thing that happened, and sometimes a call to help or the week."""
    from app.gummy_game import care, levels, situations

    if levels.on(g) and not g["dead"] and care.menu_open(g, now):
        return f"<b>{html.escape(MENU_TITLE[care.menu_open(g, now)].format(me=characters.current().name), quote=False)}</b>"
    sit = situations.caption(g, now)
    if sit:
        return "\n".join(x for x in (*sit, call(g, now)) if x)
    last = last_line(g, now)
    return "\n".join(x for x in (first + cake, html.escape(last, quote=False) if last else "", call(g, now)) if x)


# --- the buttons ---------------------------------------------------------------------------------------------------------------------------------


def want(g: dict[str, Any], now: float) -> str:
    """pet.need's button, with Hug apart from Play: feed | play | wash | hug | tidy | cure | ""."""
    from app.gummy_game import pet

    w = pet.need(g, now)[0]
    if w == "slap":
        st = g["stats"]
        return "hug" if float(st["affection"]) + 10 < float(st["happy"]) + 5 else "play"
    return w


def buttons(g: dict[str, Any], now: float, prefix: str) -> list[list[dict[str, str]]]:
    """Feed · Play · Wash · Hug, then only what's needed and ☰ More (situation votes on top while one is open)."""
    from app.gummy_game import care, home, levels, pet, situations

    if levels.on(g) and care.menu_open(g, now):
        return keyboard(g, care.menu_open(g, now), now, prefix)
    w = want(g, now)
    data = {"feed": "o:feed", "play": "o:play", "wash": "o:wash", "hug": "hug"}
    if not levels.on(g):  # no care menus: the main buttons care straight away
        data = {"feed": "feed", "play": "slap", "wash": "wash", "hug": "hug"}
    row = [{"text": label, "callback_data": prefix + data[k], **({"style": "success"} if k == w else {})} for k, label in MAIN]
    rows = [*situations.buttons(g, now, prefix), row]
    if pet.egg_ready(g, now):
        n = len([x for x in g["pet"]["votes"] if now - x[2] <= pet.GEN_WINDOW])
        rows.append([{"text": f"🥚 New egg {n}/{pet.GEN_VOTES}", "callback_data": prefix + "egg", "style": "primary"}])
    extra = []
    if home.on(g) and home.tidy_as(g):
        extra.append({"text": "🧹 Tidy", "callback_data": prefix + "tidy", **({"style": "success"} if w == "tidy" else {})})
    if home.on(g) and g["home"].get("broken"):
        extra.append({"text": "🔧 Fix", "callback_data": prefix + "fix", "style": "danger"})
    if pet.cure_action(g):
        extra.append({"text": "💊 Cure", "callback_data": prefix + "cure", **({"style": "success"} if w == "cure" else {})})
    rows.append([*extra, {"text": "☰ More", "callback_data": prefix + "menu"}])
    return rows


def keyboard(g: dict[str, Any], menu: str, now: float, prefix: str) -> list[list[dict[str, str]]]:
    """An open care menu: names only, two a row, what's locked hidden, then ↩ Back."""
    from app.gummy_game import levels_words as LW

    who = _who()
    b: list[dict[str, str]] = []
    if menu == "tidy":
        from app.gummy_game import home

        h = g["home"]
        for c in home.todo(g):
            thing = home.BREAKS[h["broken"]["kind"]][1] if c == "fix" and h.get("broken") else ""
            b.append({"text": TIDY_LABEL[c].format(thing=thing), "callback_data": prefix + c})
    else:
        for k in choices(g, menu, now):
            em, name, _, _ = LW.OPTIONS[k][who]
            b.append({"text": f"{em} {name}", "callback_data": prefix + "x:" + k})
    rows = [b[i:i + 2] for i in range(0, len(b), 2)]
    rows.append([{"text": "↩ Back", "callback_data": prefix + "o:back"}])
    return rows


def choices(g: dict[str, Any], menu: str, now: float) -> list[str]:
    """What a menu offers now (unlocked, offered); the cuddle is Hug's own button."""
    from app.gummy_game import care

    return [k for k in care.choices(g, menu, now)[0] if k != "cuddle"]
