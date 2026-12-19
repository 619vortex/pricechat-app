"""The care menus (owner, 2026-12-05): the group's main row stays Feed · Play · Wash · Tidy (+ ❓ How to play), and each opens a few choices on
the same shared game message. Each choice shows what it does and the shared XP it earns now; after one pick (or MENU_SECONDS) the main
row is back. Wash and Tidy only offer what he needs. Behind BEAR_LEVELS_MODE with levels.py.

Every choice runs through an existing kind of care (ACTION), so cooldowns, personal points, the League, missions and the Passport work as
before; only its effects, picture and line are its own. Numbers are the same for both bears (the words are in levels_words.py)."""

from __future__ import annotations

import math
from typing import Any

from app.gummy_game import characters, engine, levels
from app.gummy_game import levels_words as LW

MENU_SECONDS = 45
GUARD_SECONDS = 15  # somebody else's menu this new can't be closed or swapped by another person (they'd lose their place)
MESSY_SECONDS = 2 * 3600  # brushing teeth is offered this long after a treat or feast
ICON = {"food": "🍔", "happy": "😊", "hygiene": "🧼", "affection": "💗"}

# key: menu, unlock level, the care it is, its own rest for the person (minutes, on top of the care's), effects
OPTIONS: dict[str, dict[str, Any]] = {
    "snack": {"menu": "feed", "lv": 1, "action": "feed", "rest": 0, "e": {"food": 12, "happy": 4}},
    "meal": {"menu": "feed", "lv": 1, "action": "feed", "rest": 0, "e": {"food": 30, "hygiene": -3}},
    "healthy": {"menu": "feed", "lv": 1, "action": "feed", "rest": 0, "e": {"food": 20, "happy": -2, "health": 6}},
    "treat": {"menu": "feed", "lv": 1, "action": "feed", "rest": 0, "e": {"food": 16, "happy": 10, "hygiene": -8}, "messy": True},
    "fav": {"menu": "feed", "lv": 3, "action": "feed", "rest": 0, "e": {"food": 22, "happy": 8, "affection": 3}},
    "feast": {"menu": "feed", "lv": 9, "action": "feed", "rest": 60, "e": {"food": 40, "happy": 6, "hygiene": -10}, "messy": True},
    "cuddle": {"menu": "play", "lv": 1, "action": "cuddle", "rest": 0, "e": {"affection": 18, "happy": 4}},
    "ball": {"menu": "play", "lv": 1, "action": "slap", "rest": 0, "e": {"happy": 14, "affection": 6, "food": -4, "hygiene": -3}},
    "puzzle": {"menu": "play", "lv": 1, "action": "educate", "rest": 0, "e": {"happy": 8, "affection": 4, "iq": 3}},
    "dance": {"menu": "play", "lv": 1, "action": "exercise", "rest": 0, "e": {"happy": 12, "food": -6, "hygiene": -6, "health": 4}},
    "special": {"menu": "play", "lv": 5, "action": "slap", "rest": 30, "e": {"happy": 18, "affection": 10, "food": -5, "hygiene": -5}},
    "adventure": {"menu": "play", "lv": 13, "action": "slap", "rest": 60, "e": {"happy": 22, "affection": 12, "food": -10, "hygiene": -10}},
    "wipe": {"menu": "wash", "lv": 1, "action": "wash", "rest": 0, "e": {"hygiene": 15}, "below": 90},
    "bath": {"menu": "wash", "lv": 1, "action": "wash", "rest": 0, "e": {"hygiene": 40, "happy": 3}, "below": 60},
    "teeth": {"menu": "wash", "lv": 1, "action": "wash", "rest": 0, "e": {"hygiene": 12, "happy": 2}, "after_treat": True},
    "spa": {"menu": "wash", "lv": 7, "action": "wash", "rest": 0, "e": {"hygiene": 35, "happy": 6, "affection": 6}, "below": 70},
}
# each bear loves one game and dislikes another, the same amount (mood)
LIKES = {"gummy": {"dance": 4, "puzzle": -4}, "baked": {"puzzle": 4, "dance": -4}}
MENUS = ("feed", "play", "wash", "tidy")
MAIN = {"feed": "feed", "slap": "play", "wash": "wash"}  # the main row's care buttons -> the menu each opens


def _who() -> str:
    return characters.current().key


def effects(key: str, g: dict[str, Any] | None = None) -> dict[str, float]:
    """What the choice does. His like adds to it only without G2's equal rules (g["equal"]): then his taste is the ♥ and the words."""
    e = dict(OPTIONS[key]["e"])
    like = 0 if g is not None and g.get("equal") else LIKES[_who()].get(key, 0)
    if like:
        e["happy"] = e.get("happy", 0) + like
    return e


def _after(g: dict[str, Any], key: str) -> dict[str, float]:
    after = dict(g["stats"])
    for k, v in effects(key, g).items():
        if k in after:
            after[k] = max(0.0, min(100.0, float(after[k]) + v))
    return after


def preview(g: dict[str, Any], key: str) -> float:
    """The shared XP this choice would earn now."""
    return levels.care_xp(g["stats"], _after(g, key))


def helps(g: dict[str, Any], key: str) -> bool:
    """Would this choice give him anything he needs right now? (Its XP can still be 0 if it costs as much as it gives.)"""
    return levels.helps(g["stats"], _after(g, key))


def offered(g: dict[str, Any], key: str, now: float) -> bool:
    """Does Wash offer it right now (what he needs)?"""
    o, st = OPTIONS[key], g["stats"]
    if "below" in o and float(st.get("hygiene", 100)) >= o["below"]:
        return False
    if o.get("after_treat") and now - float(g["levels"].get("messy_at") or 0) > MESSY_SECONDS:
        return False
    return True


def choices(g: dict[str, Any], menu: str, now: float) -> tuple[list[str], list[str]]:
    """(the choices it has now, the ones still locked)"""
    lv = levels.level(g)
    keys = [k for k, o in OPTIONS.items() if o["menu"] == menu]
    return [k for k in keys if OPTIONS[k]["lv"] <= lv and offered(g, k, now)], [k for k in keys if OPTIONS[k]["lv"] > lv]


def closed_reason(g: dict[str, Any], menu: str, now: float) -> str | None:
    """Why a main button doesn't open (he doesn't need it); None when it opens. Feed's "full" is the pet's own (pet.full)."""
    st = g["stats"]
    if menu == "play" and float(st.get("happy", 0)) >= levels.FULL and float(st.get("affection", 0)) >= levels.FULL:
        return LW.PLAYED_OUT[_who()]
    if menu == "wash" and not choices(g, "wash", now)[0]:
        return LW.SPOTLESS[_who()]
    if menu == "tidy":
        from app.gummy_game import home

        if not home.on(g) or not home.todo(g):
            return LW.ROOM_CLEAN
    return None


def open_menu(g: dict[str, Any], menu: str, now: float, uid: str = "", name: str = "") -> None:
    g["levels"]["menu"] = {"m": menu, "until": now + MENU_SECONDS, "at": now, "uid": uid, "name": name}


def guarded(g: dict[str, Any], uid: str, now: float) -> str | None:
    """Someone else opened a menu a moment ago: closing it or opening another would pull it away from them. Their name and the seconds left,
    as a popup; None when this person may change the menu."""
    m = (g.get("levels") or {}).get("menu")
    if not m or not menu_open(g, now) or not m.get("uid") or m["uid"] == uid:
        return None
    left = GUARD_SECONDS - (now - float(m.get("at") or 0))
    if left <= 0:
        return None
    return LW.GUARD.format(name=m.get("name") or "Someone", what=LW.MENU_WORD[m["m"]], s=max(1, math.ceil(left)))


def close(g: dict[str, Any]) -> None:
    if g.get("levels"):
        g["levels"]["menu"] = None


def menu_open(g: dict[str, Any], now: float) -> str:
    m = (g.get("levels") or {}).get("menu")
    return m["m"] if m and now < float(m.get("until") or 0) and not g.get("dead") else ""


def rest_left(p: dict[str, Any], key: str, now: float) -> float:
    r = OPTIONS[key]["rest"] * 60
    return max(0.0, r - (now - float((p.get("last") or {}).get("x:" + key) or 0))) if r else 0.0


def _fx(e: dict[str, float]) -> str:
    return " ".join(f"{ICON[k]}{'+' if v > 0 else '−'}{abs(v):g}" for k, v in e.items() if k in ICON)


def keyboard(g: dict[str, Any], menu: str, now: float, prefix: str) -> list[list[dict[str, str]]]:
    """The open menu: one choice a row (what it does, the XP now), the locked ones with their level, then ↩ Back."""
    who = _who()
    rows: list[list[dict[str, str]]] = []
    if menu == "tidy":
        from app.gummy_game import home

        h = g["home"]
        for c in home.todo(g):
            thing = home.BREAKS[h["broken"]["kind"]][1] if c == "fix" and h.get("broken") else ""
            label = LW.TIDY_LABEL[c].format(k=h.get("trash", 0), thing=thing)
            rows.append([{"text": f"{label} · +{levels.TIDY_XP[c]} XP", "callback_data": prefix + c}])
    else:
        have, locked = choices(g, menu, now)
        for k in have:
            em, name, _, _ = LW.OPTIONS[k][who]
            x = preview(g, k)
            heart = " ♥" if LIKES[who].get(k, 0) > 0 else ""
            tail = f"{int(x)} XP" if helps(g, k) else LW.NOT_NEEDED
            rows.append([{"text": f"{em} {name}{heart} · {_fx(effects(k, g))} · {tail}", "callback_data": prefix + "x:" + k,
                          **({"style": "success"} if x and x == max(preview(g, j) for j in have) else {})}])
        for k in locked[:1]:  # the next thing to look forward to, not a wall of locks
            em, name, _, _ = LW.OPTIONS[k][who]
            rows.append([{"text": f"🔒 {name} · level {OPTIONS[k]['lv']}", "callback_data": prefix + "x:" + k}])
    rows.append([{"text": "↩ Back", "callback_data": prefix + "o:back"}])
    return rows


def main_row(row: list[dict[str, str]], prefix: str) -> list[dict[str, str]]:
    """The main row's care buttons open their menus instead of caring straight away."""
    out = []
    for b in row:
        a = b["callback_data"][len(prefix):]
        if a in MAIN:
            b = {**b, "callback_data": prefix + "o:" + MAIN[a]}
            if a == "feed":
                b["text"] = "🍽 Feed" if not b["text"].startswith("⏳") else b["text"]
        elif a in ("tidy", "clean", "water"):
            b = {**b, "callback_data": prefix + "o:tidy"}
        out.append(b)
    return out


def caption_first(g: dict[str, Any], now: float) -> str:
    """The caption's first line while a menu is open."""
    m = menu_open(g, now)
    me = characters.current().name
    return f"<b>{LW.MENU_TITLE[m].format(me=me)}</b>: {LW.MENU_HINT}" if m else ""


def after(g: dict[str, Any], key: str, name: str, now: float, out: dict[str, Any]) -> None:
    """pet.after_act for a menu choice: its picture (reaction + its own sparkle), its line, the messy mark for brushing teeth."""
    from app.gummy_game import pet

    em, label, react, line = LW.OPTIONS[key][_who()]
    p = g["pet"]
    p["react"] = {"k": f"{react}+{key}", "until": now + pet.REACT_SECONDS}
    if OPTIONS[key].get("messy"):
        g["levels"]["messy_at"] = now
    elif key == "teeth":
        g["levels"]["messy_at"] = 0
    if key == "cuddle" and g.get("simple"):  # simple mode's Hug: its lines take turns
        from app.gummy_game import simple

        hugs = simple.HUG[_who()]
        line = hugs[(int(p["care"].get("cuddle") or 1) - 1) % len(hugs)]
    said = line.format(n=name)
    if engine.is_night(now):
        said += " (In his sleep.)"
    pet._replace_line(g, out, said)


def wait_text(key: str, left: float) -> str:
    return LW.RESTING.format(name=LW.OPTIONS[key][_who()][1], m=math.ceil(left / 60))
