"""GUMMY and BAKED as cozy pixel art (PREVIEW behind GUMMY_ART_STYLE=pixel; the default, classic, is art.py and the live game still draws
with it). Nothing here changes the game's state or its captions.

One true pixel grid of 160 x 160, only ever scaled up with nearest neighbour (x3 = 480 px):

- the scene (160 x 140): the bear's room as the community keeps it (pixel_room.py: rubbish, flies, mouse, the plant, what's broken,
  decorations; night, morning and evening light, rain, the boss) and the bear (pixel_bear.py: five stages, six branches, every outfit);
- the HUD (160 x 20) under it: hunger, happiness, hygiene and affection, each an icon and a coloured bar; a low need flashes red.

The inputs are the live art's (art.gif / pet.look(): stage, condition, kiwi, outfit, visitor, branch, reaction, marks, home.code()) plus
the four needs. Every condition, illness, reaction and action is a short script of beats (a pose, effects and how long it is held),
written separately for each bear: GUMMY is quick and theatrical (big gestures, tears, triumph poses, faints), BAKED is slow and lazy
(half-closed eyes, slumps, eats lying back, plays by barely moving, sleeps anywhere, rolls his eyes). Output: an animated GIF.
"""

from __future__ import annotations

import io
import math
import os
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any, Callable

import numpy as np
from PIL import Image

from app.gummy_game import pixel_bear as B
from app.gummy_game import pixel_room as R
from app.gummy_game.pixel_bear import Pose
from app.gummy_game import pixel_levels as L
from app.gummy_game.pixel_kit import (BLUE, BROWN, BROWN_D, GOLD, GOLD_D, GREEN, GREY, GREY_D, INK, ORANGE, PINK, PURPLE, RED, TEAL, WATER, WATER_D,
                                      WHITE, YEL, Col, Pen, dark, mix, new, spr, word)

G = 160
SH = R.SH
SCALE = 3
NEEDS = (("food", "hunger"), ("happy", "happiness"), ("hygiene", "hygiene"), ("affection", "affection"))
FOODS = ("pizza", "taco", "sushi", "donut", "banana", "cheese", "broccoli", "noodles", "pickle", "cake", "egg", "kiwi")
ILLNESS_MARKS = "szhnw"
ACTIONS = ("idle", "eat", "play", "wash", "sleep", "clean", "cure", "recover", "full")


def style(settings: Any = None) -> str:
    """GUMMY_ART_STYLE: classic (art.py, the live game) or pixel (this preview)."""
    if settings is None:
        try:
            from app.config.settings import get_settings

            settings = get_settings()
        except Exception:  # noqa: BLE001 - a preview tool must not need the whole app
            return os.environ.get("GUMMY_ART_STYLE", "classic")
    return getattr(settings, "gummy_art_style", "classic") or os.environ.get("GUMMY_ART_STYLE", "classic") or "classic"


# ---------------------------------------------------------------------------------------------------------------- scripts

Pt = Any  # a point: (x, y) in the scene, or (name, dx, dy) on the bear: mouth, head, top, belly, chest, eye, hand0, hand1


@dataclass
class Beat:
    pose: Pose
    ms: int = 120
    at: str = "seat"  # seat | floor | bed | couch (lying along it)
    dx: float = 0
    dy: float = 0
    fx: list[tuple[Any, ...]] = field(default_factory=list)  # (kind, point, *args): drawn over everything
    under: list[tuple[Any, ...]] = field(default_factory=list)  # drawn before the bear (a tub, a cake)
    trash: int | None = None  # rubbish left on the floor (cleaning)
    swept: int = 0  # BAKED: rubbish under the rug
    blanket: bool = False
    night: bool = False


@dataclass
class Scene:
    who: str = "gummy"
    stage: int = 2
    cond: str = "ok"
    outfit: str = ""
    branch: str = ""
    react: str = ""
    food: str = "donut"
    marks: str = ""
    home: dict[str, Any] = field(default_factory=lambda: R.parse("0001000"))
    kiwi: bool = False
    visitor: bool = False
    needs: dict[str, float] = field(default_factory=lambda: {"food": 80, "happy": 80, "hygiene": 80, "affection": 80})
    lv: dict[str, Any] | None = None  # the shared level (levels.parse), drawn by pixel_levels
    opt: str = ""  # the care menu choice of this reaction (care.py): its own sparkle


def _loop(n: int, ms: int, fn: Callable[[int], Beat]) -> list[Beat]:
    out = []
    for i in range(n):
        b = fn(i)
        b.ms = b.ms if b.ms != 120 else ms
        out.append(b)
    return out


def _gp(**kw: Any) -> Pose:
    """GUMMY at rest: upright, big bright eyes, arms ready."""
    base = {"eyes": "open", "mouth": "smile", "arms": (14.0, 14.0)}
    base.update(kw)
    return Pose(**base)


def _bp(**kw: Any) -> Pose:
    """BAKED at rest: slumped to one side, heavy lids, a smirk, hands on his belly."""
    base = {"eyes": "open", "mouth": "smirk", "brows": "flat", "arms": (26.0, 22.0), "hx": 5, "hy": 3,
            "ears": (2, 0), "tilt": 10}
    base.update(kw)
    return Pose(**base)


# --- conditions


def _idle(sc: Scene) -> list[Beat]:
    g = sc.who == "gummy"
    c = sc.cond
    if c == "dead":
        bob = (0, 1, 2, 1, 0, -1, -2, -1)
        if g:  # an upright little angel with a gold halo
            return _loop(8, 180, lambda i: Beat(Pose(eyes="x", mouth="wavy", dead=True, blush=0, lift=4 + bob[i], arms=(30, 30), legs="none"),
                                                fx=[("halo", ("top", 0, -3))]))
        # BAKED's ghost still lounges: a minty wisp floating over his couch, an arm dangling, a smirk and a bagel for a halo
        return _loop(8, 240, lambda i: Beat(Pose(eyes="x", mouth="smirk", dead=True, blush=0, lift=bob[i], arms=(20, ("belly", 2, 0)), lie=90,
                                                 legs="none"), at="couch", fx=[("bagel", ("top", 4, -4), i)]))
    if c in ("sleeping",):
        return _sleep(sc)
    if c == "napping":
        return _nap(sc)
    if c == "sick":
        return _ill(sc)
    if g:
        if c == "happy":
            lifts = [0, 0, 5, 10, 13, 13, 10, 5, 0, 0, 0, 0]
            return _loop(12, 80, lambda i: Beat(_gp(eyes="happy", mouth="grin", blush=2, arms=(150, 150) if lifts[i] else (60, 60),
                                                    lift=lifts[i], sx=1.12 if i in (1, 9) else 1, sy=0.9 if i in (1, 9) else 1),
                                                fx=[("spark", ("head", -18, -6 + (i % 3))), ("spark", ("head", 18, 4 - (i % 2)))] if i % 4 < 2 else
                                                [("heart", ("head", 16, -14 - i % 4))]))
        if c == "hungry":
            return _loop(12, 110, lambda i: Beat(_gp(eyes="teary", mouth="wail", brows="up", tears=2, arms=(("belly", -6, 0), ("belly", 6, 0)),
                                                     hx=(-1, 1)[i % 2] if i % 6 < 3 else 0),
                                                 fx=[("think", ("head", -30, -24), sc.food or "donut"), ("rumble", ("belly", 0, 0), i)]))
        if c == "sad":
            return _loop(12, 120, lambda i: Beat(_gp(eyes="teary", mouth="wail", brows="up", tears=2, arms=(("chest", -1, 2), ("chest", 1, 2)), hy=1,
                                                     hx=-1 if i % 4 < 2 else 0), fx=[("puddle_tears", ("belly", 0, 18), i)]))
        if c == "boss":
            return _loop(8, 100, lambda i: Beat(_gp(eyes="open", mouth="grin" if i % 4 < 2 else "frown", brows="down",
                                                    arms=(130 + (i % 2) * 10, 130 + ((i + 1) % 2) * 10), shake=(-1, 1)[i % 2]),
                                                fx=[("text", ("head", 22, -20), "!", RED)] if i % 4 < 2 else []))
        # ok: breathing, a blink, and every loop a little pose for an audience that isn't there
        def ok(i: int) -> Beat:
            if 6 <= i <= 10:
                return Beat(_gp(eyes="sparkle" if i in (7, 8) else "open", mouth="grin", brows="raised", arms=(("hip", 2, 0), 150 + (i % 2) * 14), hx=1),
                            fx=[("spark", ("head", 20, -10))] if i in (7, 8, 9) else [])
            return Beat(_gp(eyes="closed" if i == 13 else "open", sy=0.97 if i % 8 >= 4 else 1.0, hy=1 if i % 8 >= 4 else 0))
        return _loop(16, 110, ok)
    # BAKED
    if c == "happy":
        return _loop(10, 210, lambda i: Beat(_bp(eyes="happy", mouth="smile", brows="", arms=(("belly", -5, -1), 100 + (i % 2) * 20)),
                                             fx=[("heart", ("head", 14, -12 - i))] if i < 6 else []))
    if c == "hungry":
        return _loop(10, 220, lambda i: Beat(_bp(eyes="open", mouth="drool" if i % 4 < 2 else "open", arms=(("belly", -5, 0), ("mouth", 2, 2))),
                                             fx=[("think", ("head", -30, -24), sc.food or "pizza"), ("rumble", ("belly", 0, 0), i)]))
    if c == "sad":
        return _loop(10, 240, lambda i: Beat(_bp(eyes="open", mouth="flat", brows="up", tears=1 if i > 4 else 0, hy=3, sy=0.95, hx=3),
                                             fx=[("raincloud", ("top", 0, -14), i)]))
    if c == "boss":
        return _loop(6, 260, lambda i: Beat(_bp(eyes="side" if i < 3 else "roll", mouth="flat", brows="one", arms=(("chest", 6, 2), ("chest", -6, 3)), hx=0, hy=0)))

    def bok(i: int) -> Beat:
        if i in (3, 4):
            return Beat(_bp(eyes="closed"), ms=320)
        if i in (5, 6):
            return Beat(_bp(eyes="side", brows="one"))
        if i in (7, 8):
            return Beat(_bp(arms=(("belly", -5, -1), ("belly", 4, -4 if i == 7 else 0))))
        if i == 9:
            return Beat(_bp(eyes="closed", mouth="yawn", hy=0), ms=420)
        return Beat(_bp())
    return _loop(10, 220, bok)


def _sleep(sc: Scene) -> list[Beat]:
    dream = next((m for m in sc.marks if m in "123456"), "")
    if sc.who == "gummy":  # in bed, the blanket to his chin, a satin mask with eyelashes, and an arm flung out in a dramatic dream
        def g(i: int) -> Beat:
            fx = [("z", ("head", 14 + k * 4, -10 - ((i + k * 4) % 12)), 1 + k % 2) for k in range(3) if (i + k * 4) % 12 < 10]
            if dream:
                fx.append(("dream", ("head", 30, -34), dream))
            return Beat(_gp(eyes="mask", mouth="o" if i % 6 < 3 else "small", arms=(None, None), blush=1), at="bed", blanket=True, fx=fx, night=True)
        return _loop(12, 160, g)

    def b(i: int) -> Beat:  # BAKED: sprawled along the couch, an arm hanging off, a snot bubble, drool
        r = (1, 2, 3, 4, 4, 3, 2, 1)[i % 8]
        fx = [("nosebubble", ("mouth", 3, -8), r), ("z", ("head", 4 + i % 3, -14 - (i % 6) * 2), 2 if i % 6 < 3 else 1)]
        if dream:
            fx.append(("dream", ("head", 22, -30), dream))
        return Beat(_bp(eyes="closed", mouth="drool", arms=(80, ("belly", 3, 0)), hx=0, hy=0, tilt=0, lie=90, sx=0.9, sy=1.2), at="couch", fx=fx,
                    night=sc.cond == "sleeping" or sc.react == "sleep")
    return _loop(8, 260, b)


def _nap(sc: Scene) -> list[Beat]:
    if sc.who == "gummy":  # dozes off sitting up, jolts awake, insists he wasn't asleep, dozes again
        def g(i: int) -> Beat:
            if i in (8, 9):
                return Beat(_gp(eyes="wide", mouth="o", brows="raised", arms=(60, 60)), fx=[("text", ("head", 18, -18), "!", WHITE)])
            nod = min(i, 7) if i < 8 else i - 9
            return Beat(_gp(eyes="closed", mouth="small", hy=min(3, nod // 2), hx=1 if nod > 3 else 0),
                        fx=[("z", ("head", 15, -12 - (i % 4) * 2), 1)])
        return _loop(14, 150, g)
    return _loop(8, 280, lambda i: Beat(_bp(eyes="closed", mouth="yawn" if i % 4 < 2 else "o", hx=4, hy=-1, ears=(2, 0)),
                                        fx=[("nosebubble", ("mouth", 4, -7), (1, 2, 3, 2)[i % 4]), ("z", ("head", 14, -16 - i), 1)]))


# --- illness: each one drawn so nobody can miss it


def _ill(sc: Scene) -> list[Beat]:
    g = sc.who == "gummy"
    mark = next((m for m in sc.marks if m in ILLNESS_MARKS), "")
    if mark == "n":  # the sniffles: a red nose, a build-up, ACHOO, a tissue
        if g:
            def gn(i: int) -> Beat:
                if i < 5:
                    return Beat(_gp(eyes="half" if i < 3 else "closed", mouth="o" if i < 3 else "big", brows="up", hy=-i * 0.6, hx=-i * 0.4,
                                    extra=("rednose",), arms=(30, 30)), fx=[("text", ("head", 16, -18), "AH" if i < 4 else "AH!", WHITE)])
                if i in (5, 6):
                    return Beat(_gp(eyes="strain", mouth="big", hy=3, hx=2, extra=("rednose",), arms=(70, 70), sx=1.08, sy=0.94),
                                fx=[("text", ("head", -4, -26), "ACHOO!", YEL), ("spray", ("mouth", 6, 0), i)], ms=140)
                return Beat(_gp(eyes="teary", mouth="frown", brows="up", tears=1, extra=("rednose",), arms=(("mouth", 0, -2), 20)),
                            fx=[("tissue", ("hand0", 0, -2))])
            return _loop(12, 120, gn)

        def bn(i: int) -> Beat:  # BAKED blows his nose on a cushion
            if i == 3:
                return Beat(_bp(eyes="closed", mouth="o", extra=("rednose",)), fx=[("text", ("head", 14, -16), "CHOO", WHITE)], ms=260)
            if i >= 5:
                return Beat(_bp(eyes="closed" if i % 2 else "open", mouth="flat", extra=("rednose",), arms=(("mouth", -3, 0), ("mouth", 3, 0))),
                            fx=[("cushion", ("mouth", 0, 2))])
            return Beat(_bp(extra=("rednose",), mouth="flat"), fx=[("drip", ("mouth", -1, -1), i)])
        return _loop(9, 230, bn)
    if mark == "s":  # sticky fever: flushed, thermometer, ice pack, honey dripping off him
        if g:
            return _loop(10, 130, lambda i: Beat(_gp(eyes="half", mouth="wavy", brows="up", flush=True, sweat=True, arms=(8, 8), sy=0.96,
                                                     hx=(-1, 0, 1, 0)[i % 4]),
                                                 fx=[("thermo", ("mouth", 3, 0)), ("icepack", ("top", 3, 1)), ("honey", ("belly", 0, 0), i),
                                                     ("heat", ("top", 0, -6), i)]))
        return _loop(8, 240, lambda i: Beat(_bp(eyes="open", mouth="flat", flush=True, sweat=i % 4 < 2),
                                            fx=[("thermo", ("mouth", 3, 0)), ("icepack", ("top", 2, 1)), ("honey", ("belly", 0, 0), i),
                                                ("heat", ("top", 0, -6), i)]))
    if mark == "z":  # sugar crash
        if g:
            return _loop(10, 80, lambda i: Beat(_gp(eyes="spiral", mouth="grin" if i < 5 else "wavy", shake=(-2, 2)[i % 2], arms=(150, ("mouth", 3, 2)),
                                                    brows="raised"), fx=[("lolly", ("hand1", 0, -3)), ("swirl", ("head", 0, 0), i), ("wrappers", (0, 0))]))
        return _loop(6, 320, lambda i: Beat(_bp(eyes="spiral", mouth="flat"), fx=[("lolly", ("belly", 7, -4)), ("wrappers", (0, 0))]))
    if mark == "h":  # hiccups
        if g:
            hop = [0, 0, 0, 7, 3, 0, 0, 0, 0, 7, 3, 0]
            return _loop(12, 110, lambda i: Beat(_gp(eyes="wide" if hop[i] else "teary", mouth="o" if hop[i] else "wail", brows="up", tears=0 if hop[i] else 1,
                                                     lift=hop[i], arms=(120, 120) if hop[i] else (("chest", -3, 0), ("chest", 3, 0))),
                                                 fx=[("text", ("head", 16, -18), "HIC!", WHITE), ("bubble", ("mouth", 8, -6), 3)] if hop[i] else []))
        hop = [0, 0, 0, 2, 0, 0, 0, 0]
        return _loop(8, 230, lambda i: Beat(_bp(eyes="open", mouth="o" if hop[i] else "flat", lift=hop[i], brows="one" if hop[i] else "flat"),
                                            fx=[("text", ("head", 14, -14), "hic", WHITE), ("bubble", ("mouth", 7, -5), 2)] if hop[i] else []))
    if mark == "w":  # the wobbles
        if g:
            return _loop(8, 110, lambda i: Beat(_gp(eyes="spiral", mouth="wavy", brows="up", hx=(-5, -3, 3, 5, 5, 3, -3, -5)[i], sx=(1.1, 1, 0.92, 1)[i % 4],
                                                    sy=(0.92, 1, 1.08, 1)[i % 4], arms=(100 + 30 * (i % 2), 130 - 30 * (i % 2))),
                                                fx=[("dizzy", ("top", 0, -4), i), ("wobble", ("belly", 0, -4), i)]))
        return _loop(8, 240, lambda i: Beat(_bp(eyes="happy", mouth="smile", hx=(-3, -1, 1, 3, 3, 1, -1, -3)[i], sx=(1.06, 1, 0.95, 1)[i % 4],
                                                arms=(110, 110)), fx=[("dizzy", ("top", 0, -4), i), ("wobble", ("belly", 0, -4), i)] +
                                            ([("note", ("head", 16, -14 - i % 4))] if i % 4 < 2 else [])))
    # a plain fever
    if g:
        return _loop(8, 140, lambda i: Beat(_gp(eyes="half", mouth="wavy", brows="up", flush=True, sweat=True, arms=(8, 8), sy=0.96),
                                            fx=[("thermo", ("mouth", 3, 0)), ("icepack", ("top", 3, 1)), ("heat", ("top", 0, -6), i)]))
    return _loop(6, 260, lambda i: Beat(_bp(eyes="half", mouth="flat", flush=True), fx=[("thermo", ("mouth", 3, 0)), ("icepack", ("top", 2, 1))]))


# --- actions


def _eat(sc: Scene, yum: bool = False) -> list[Beat]:
    food = sc.food if sc.food in FOODS else "donut"
    if sc.who == "gummy":  # holds it up like a trophy, chomps it in three bites, swoons
        def g(i: int) -> Beat:
            if i < 3:
                return Beat(_gp(eyes="sparkle", mouth="grin", brows="raised", arms=(160, 20), lift=2 if i == 1 else 0),
                            fx=[("food", ("hand0", 0, -6), food, 0), ("spark", ("hand0", 8, -12))])
            # bites: both paws hold it under his chin like a hamster, so nothing ever covers his face
            if i < 5:
                return Beat(_gp(eyes="happy", mouth="big", arms=(("mouth", -10, 14), ("mouth", 10, 14))), fx=[("food", ("mouth", 0, 9), food, 0)])
            if i < 11:
                bites = (i - 5) // 2 + 1
                return Beat(_gp(eyes="happy", mouth="chew", blush=2, arms=(("mouth", -10, 15), ("mouth", 10, 15)), sx=1.03 if i % 2 else 1),
                            fx=[("food", ("mouth", 0, 10), food, bites), ("crumbs", ("mouth", 0, 12), i)])
            return Beat(_gp(eyes="heart" if yum or i > 11 else "happy", mouth="smile", blush=2, arms=(150, ("belly", 4, 0))),
                        fx=[("heart", ("head", -16 + (i - 11) * 2, -14 - (i - 11) * 3)), ("heart", ("head", 16, -10 - (i - 11) * 3))])
        out = _loop(15, 100, g)
        out[-1].ms = 500
        return out

    def b(i: int) -> Beat:  # BAKED: stretched out on the couch; someone drops it in; he chews about four times and pats his belly
        lie = _bp(arms=(70, ("belly", 2, -2)), hx=0, hy=0, tilt=0, lie=90, ears=(0, 0), sx=0.9, sy=1.2)
        if i < 4:
            return Beat(replace(lie, mouth="open" if i >= 1 else "smirk", eyes="open" if i < 3 else "closed", look=0), at="couch",
                        fx=[("food", ("mouth", 0, -34 + i * 9), food, 0)])
        if i == 4:
            return Beat(replace(lie, mouth="puff", eyes="closed"), at="couch", fx=[("text", ("head", 16, -14), "GULP", WHITE)])
        if i < 9:
            return Beat(replace(lie, eyes="closed", mouth="chew"), at="couch", fx=[("crumbs", ("mouth", 4, 6), i)])
        return Beat(replace(lie, eyes="happy" if yum else "open", mouth="smile" if yum else "smirk", arms=(70, ("belly", 2, -4 if i % 2 else 0))),
                    at="couch", fx=[("heart", ("head", 14, -14))] if yum or i == 10 else [])
    return _loop(11, 200, b)


def _yuck(sc: Scene) -> list[Beat]:
    food = sc.food if sc.food in FOODS else "broccoli"
    if sc.who == "gummy":  # one bite, horror, spits, faints backwards
        def g(i: int) -> Beat:
            if i < 2:
                return Beat(_gp(eyes="open", mouth="chew", arms=(("mouth", -2, 3), 20)), fx=[("food", ("mouth", -4, 2), food, 1)])
            if i < 5:
                return Beat(_gp(eyes="wide", mouth="tongue", brows="up", tint=(170, 220, 130), arms=(140, 140), shake=(-1, 1)[i % 2]),
                            fx=[("food", (30, 120), food, 1), ("stink", ("head", 0, -16), i)])
            return Beat(_gp(eyes="x", mouth="tongue", tint=(170, 220, 130), arms=(90, 90), lie=90 if i > 6 else 0, hx=-i), dy=0,
                        fx=[("food", (30, 120), food, 1), ("spark", ("head", 0, -12))])
        return _loop(10, 110, g)
    return _loop(6, 260, lambda i: Beat(_bp(eyes="roll" if i >= 2 else "side", mouth="tongue" if i < 3 else "flat", brows="one",
                                            arms=(("belly", -5, 0), ("mouth", 10 + i * 2, 4))),
                                        fx=[("food", ("mouth", 10 + i * 3, 4), food, 0)]))


def _play(sc: Scene) -> list[Beat]:
    if sc.who == "gummy":  # crouch, leap, catch, land, take a bow (confetti)
        lift = [0, 0, 4, 11, 16, 18, 16, 10, 3, 0, 0, 0, 0, 0, 0, 0]

        def g(i: int) -> Beat:
            if i < 2:
                return Beat(_gp(eyes="open", mouth="o", brows="raised", sx=1.12, sy=0.88, arms=(40, 40), legs="stand"), at="floor",
                            fx=[("ball", (24 + i * 18, 70 - i * 8))])
            if i < 9:
                return Beat(_gp(eyes="happy" if i > 4 else "open", mouth="grin", arms=(165, 165), lift=lift[i], legs="stand", sy=1.06 if lift[i] > 8 else 1),
                            at="floor", fx=[("ball", ("top", 0, -6))] if i >= 4 else [("ball", (60 + i * 6, 52 - i * 2))])
            if i == 9:
                return Beat(_gp(eyes="happy", mouth="grin", sx=1.14, sy=0.86, arms=(100, 100), legs="stand"), at="floor", fx=[("ball", ("hand1", 2, -4))])
            return Beat(_gp(eyes="sparkle", mouth="grin", brows="raised", arms=(("hip", 2, 0), 165), legs="stand", blush=2), at="floor",
                        fx=[("ball", ("hand1", 0, -6)), ("confetti", (80, 30), i), ("spark", ("head", -20, -10))])
        out = _loop(16, 80, g)
        out[-1].ms = 400
        return out

    def b(i: int) -> Beat:  # BAKED: a ball bonks off his belly; his eyes follow it; one finger flicks it back
        path = [(8, 64), (30, 70), (50, 86), (64, 92), (78, 76), (92, 66), (104, 60), (110, 64)]
        if i < 3:
            return Beat(_bp(look=-1), fx=[("ball", path[i])])
        if i == 3:
            return Beat(_bp(eyes="closed", mouth="o", belly=1.12, sx=1.06), fx=[("ball", ("belly", -4, -4)), ("text", ("belly", -16, -18), "BONK", WHITE)])
        if i < 7:
            return Beat(_bp(look=1, brows="one"), fx=[("ball", path[i + 1])])
        if i < 9:
            return Beat(_bp(look=1, arms=(("belly", -5, -1), 60)), fx=[("ball", (114, 48 - (i - 7) * 10))])
        return Beat(_bp(eyes="happy", mouth="smile", arms=(("belly", -5, -1), 110)), fx=[("text", ("head", 14, -16), "YAY", WHITE)] if i == 9 else [])
    return _loop(11, 190, b)


def _wash(sc: Scene) -> list[Beat]:
    if sc.who == "gummy":  # a bubble bath with clawed feet: scrubbing his back, singing, the duck bobbing
        def g(i: int) -> Beat:
            scrub = (150, 120)[i % 2]
            fx = [("bubble", (52 + (i * 7 + k * 23) % 56, 104 - ((i * 4 + k * 9) % 40)), 1 + (k + i) % 3) for k in range(6)]
            fx += [("brush", ("hand1", 0, 0))]
            if i % 4 < 2:
                fx.append(("note", ("head", -18, -12 - (i % 4) * 3)))
            return Beat(_gp(eyes="happy", mouth="grin" if i % 4 < 2 else "o", blush=2, arms=(("head", -9, 6), scrub), hx=(-1, 1)[i % 2]),
                        at="floor", dy=-10, under=[("tub_back",)], fx=[("tub", (80, 132), i)] + fx)
        return _loop(14, 110, g)

    def b(i: int) -> Beat:  # BAKED doesn't get up: a sponge scrubs him where he lies; foam piles up; a bubble pops on his nose
        foam = min(i, 6)
        fx = [("foam", ("top", 0, 3), foam), ("foam", ("belly", 0, -2), foam // 2)]
        if i < 8:
            fx.append(("sponge", ("head", (-10, 0, 10, 0)[i % 4], -6 + (i % 2) * 4)))
        if 8 <= i < 10:
            fx.append(("bubble", ("mouth", 0, -6), 3 if i == 8 else 0))
        return Beat(_bp(eyes="roll" if 3 <= i <= 5 else "closed" if i >= 8 else "open", mouth="flat", brows="one"),
                    fx=fx + [("bubble", (60 + (k * 31 + i * 5) % 44, 70 - (i * 3 + k * 11) % 24), 1 + k % 2) for k in range(4)])
    return _loop(11, 220, b)


def _clean(sc: Scene) -> list[Beat]:
    n = max(3, sc.home["trash"])
    if sc.who == "gummy":  # an apron, a broom, sweeping like it's a dance number; every bit of rubbish gone; a bow
        def g(i: int) -> Beat:
            left = max(0, n - (i * n) // 11)
            x = (-34, -20, -6, 8, 22, 34, 22, 8, -6, -20, -34, 0, 0, 0)[i]
            if i >= 11:
                return Beat(_gp(eyes="sparkle", mouth="grin", brows="raised", arms=(("hip", 2, 0), 150), legs="stand", blush=2), at="floor", trash=0,
                            fx=[("broom", ("hand1", 0, 0), 0), ("spark", (40 + i * 6, 118)), ("spark", (120 - i * 5, 110))])
            return Beat(_gp(eyes="happy", mouth="grin", arms=(("belly", -4, 4), ("belly", 6, 8)), legs="stand", hx=(-1, 1)[i % 2]),
                        at="floor", dx=x, trash=left, fx=[("broom", ("hand1", 0, 0), (i % 2) * 2 - 1), ("dust", ("hand1", 4, 26), i)])
        out = _loop(14, 100, g)
        out[-1].ms = 500
        return out

    def b(i: int) -> Beat:  # BAKED: from the couch, a broom with a long handle, everything goes under the rug
        swept = min(n, (i * n) // 8)
        return Beat(_bp(eyes="open" if i < 9 else "happy", mouth="smirk", arms=(("belly", -5, -1), ("belly", 12, 6))),
                    trash=n - swept, swept=swept, fx=[("broom", ("hand1", 0, 0), (i % 2) * 2 - 1, True)] if i < 9 else
                    [("text", ("head", 14, -16), "DONE", WHITE)])
    return _loop(11, 230, b)


def _cure(sc: Scene) -> list[Beat]:
    if sc.who == "gummy":  # the spoon, the gulp, the shock, then he LIVES
        def g(i: int) -> Beat:
            if i < 3:
                return Beat(_gp(eyes="half", mouth="wavy", brows="up", flush=True, arms=(("head", -6, 2), 20)), fx=[("spoon", ("mouth", 14 - i * 4, -2))])
            if i < 5:
                return Beat(_gp(eyes="closed", mouth="puff", brows="up", flush=i == 3, arms=(30, 30)), fx=[("text", ("head", 14, -16), "GULP", WHITE)])
            if i < 7:
                return Beat(_gp(eyes="wide", mouth="o", brows="raised", arms=(60, 60), sx=0.94, sy=1.06), fx=[("burst", ("head", 0, 0), i)])
            return Beat(_gp(eyes="sparkle", mouth="grin", brows="raised", arms=(165, 165), lift=(10, 14, 14, 10, 6, 2, 0, 0)[i - 7], blush=2),
                        fx=[("cross", ("head", -22, -4 - (i - 7) * 2)), ("cross", ("head", 22, -10 - (i - 7) * 2)), ("confetti", (80, 30), i)])
        out = _loop(15, 100, g)
        out[-1].ms = 500
        return out

    def b(i: int) -> Beat:
        if i < 3:
            return Beat(_bp(eyes="half", mouth="flat", flush=True), fx=[("spoon", ("mouth", 16 - i * 5, -2))])
        if i == 3:
            return Beat(_bp(eyes="closed", mouth="puff"), fx=[("text", ("head", 14, -16), "GULP", WHITE)])
        if i < 6:
            return Beat(_bp(eyes="open", mouth="flat", brows="one"), fx=[("text", ("head", 14, -16), "MEH", WHITE)] if i == 4 else [])
        return Beat(_bp(eyes="happy", mouth="smirk", arms=(("belly", -5, -1), 150)), fx=[("thumb", ("hand1", 0, -2)), ("cross", ("head", 16, -12 - (i - 6) * 2))])
    return _loop(9, 240, b)


def _recover(sc: Scene) -> list[Beat]:
    if sc.who == "gummy":  # wrapped in a blanket, an ice pack, soup, a brave little smile, then a sparkle of the old GUMMY
        def g(i: int) -> Beat:
            brave = i >= 8
            return Beat(_gp(eyes="sparkle" if i in (10, 11) else "half" if not brave else "open", mouth="smile" if brave else "small", brows="up" if not brave else "",
                            arms=(("chest", -2, 4), ("chest", 3, 4)), extra=("shawl",)),
                        fx=[("icepack", ("top", 3, 1)), ("mug", ("chest", 0, 3)), ("steam", ("chest", 0, -4), i), ("bandage", ("head", -6, 2))] +
                        ([("spark", ("head", 18, -10))] if i in (10, 11) else []))
        return _loop(12, 160, g)
    return _loop(8, 280, lambda i: Beat(_bp(eyes="closed" if i % 4 else "open", mouth="o" if i % 4 == 2 else "smirk", hx=4, hy=-1),
                                        fx=[("icepack", ("top", 2, 1)), ("juice", ("mouth", 5, 2)), ("bandage", ("belly", 4, -2))]))


def _full(sc: Scene) -> list[Beat]:
    food = sc.food if sc.food in FOODS else "cake"
    if sc.who == "gummy":  # a round belly, a hand up: NO. Turns his head away, cheeks puffed.
        def g(i: int) -> Beat:
            off = max(0, 30 - i * 6)
            if i < 4:
                return Beat(_gp(eyes="wide", mouth="puff", belly=1.4, sx=1.12, arms=(("belly", -6, 0), ("belly", 6, 0))),
                            fx=[("food", ("head", 24 + off, 4), food, 0)])
            return Beat(_gp(eyes="closed", mouth="puff", brows="down", belly=1.4, sx=1.12, hx=-3, arms=(("belly", -6, 0), 95)),
                        fx=[("food", ("head", 26, 4), food, 0), ("text", ("head", 6, -24), "NO!", RED), ("sweat", ("head", -14, -6))])
        return _loop(10, 120, g)

    def b(i: int) -> Beat:  # BAKED: belly up, one finger pushes the plate away, a burp
        if i < 5:
            return Beat(_bp(eyes="closed", mouth="flat", belly=1.5, sx=1.1, arms=(("belly", -6, -2), ("belly", 10 + i * 2, -2))),
                        fx=[("food", ("belly", 20 + i * 3, -6), food, 0)])
        return Beat(_bp(eyes="open", mouth="burp" if i in (6, 7) else "smirk", belly=1.5, sx=1.1),
                    fx=[("food", ("belly", 34, -6), food, 0)] + ([("burp", ("mouth", 8, -4), i)] if i in (6, 7, 8) else []))
    return _loop(10, 230, b)


def _misc(sc: Scene, react: str) -> list[Beat]:
    """The live game's other reactions, a short loop each, different per bear."""
    g = sc.who == "gummy"
    if react in ("cuddle",):
        if g:
            return _loop(8, 120, lambda i: Beat(_gp(eyes="happy", mouth="smile", blush=2, arms=(("chest", -2, 2), ("chest", 2, 2)), hx=(-1, 1)[i // 2 % 2]),
                                                fx=[("pillow", ("chest", 0, 2)), ("heart", ("head", (-16, 16)[i % 2], -12 - i))]))
        return _loop(6, 260, lambda i: Beat(_bp(eyes="closed", mouth="smile", arms=(("chest", -2, 3), ("chest", 2, 3))),
                                            fx=[("pillow", ("chest", 0, 3)), ("heart", ("head", 14, -12 - i))]))
    if react == "read":
        if g:
            return _loop(8, 140, lambda i: Beat(_gp(eyes="wide" if i in (5, 6) else "open", mouth="o", brows="raised", arms=(("chest", -4, 6), ("chest", 4, 6))),
                                                fx=[("book", ("chest", 0, 6))] + ([("text", ("head", 16, -18), "!", YEL)] if i in (5, 6) else [])))
        return _loop(6, 280, lambda i: Beat(_bp(eyes="closed" if i > 2 else "open", mouth="smirk", arms=(("belly", -3, -6), ("belly", 3, -6))),
                                            fx=[("book", ("top", 0, 2))] if i > 2 else [("book", ("belly", 0, -8))]))
    if react == "gym":
        if g:
            up = [0, 1, 1, 0]
            return _loop(8, 120, lambda i: Beat(_gp(eyes="strain", mouth="grin", brows="down", arms=(165, 165) if up[i % 4] else (95, 95), sweat=True),
                                                fx=[("dumbbell", ("top", 0, -4) if up[i % 4] else ("hand0", 10, 0))]))
        return _loop(6, 300, lambda i: Beat(_bp(eyes="open", mouth="flat", brows="one", arms=(("belly", -5, 0), 60 if i % 3 == 2 else 30)),
                                            fx=[("remote", ("hand1", 0, 0))]))
    if react == "zap":
        if g:
            return _loop(6, 70, lambda i: Beat(_gp(eyes="wide", mouth="big", arms=(150, 150), shake=(-2, 2)[i % 2], tint=(255, 250, 200) if i % 2 else None),
                                               fx=[("bolt", ("top", -10, -6)), ("bolt", ("top", 12, -4))]))
        return _loop(6, 220, lambda i: Beat(_bp(eyes="open", mouth="flat", brows="one", tint=(255, 250, 200) if i == 1 else None),
                                            fx=[("bolt", ("top", 0, -6))] if i < 2 else [("smoke", ("top", 0, -4), i)]))
    if react in ("pose", "dance", "cheer"):
        if g:
            return _loop(8, 100, lambda i: Beat(_gp(eyes="sparkle", mouth="grin", brows="raised", blush=2,
                                                    arms=((150, 20), (20, 150), (("hip", 2, 0), 160), (160, ("hip", 2, 0)))[i // 2 % 4],
                                                    hx=(-2, 2)[i // 2 % 2], lift=3 if react == "cheer" and i % 2 else 0),
                                                fx=[("spark", ("head", (-18, 18)[i % 2], -8)), ("note", ("head", 18, -16))] if react == "dance" else
                                                [("spark", ("head", (-18, 18)[i % 2], -8))]))
        return _loop(6, 260, lambda i: Beat(_bp(eyes="closed", mouth="smile", arms=(("belly", -5, -1), (100, 120)[i % 2]), hx=(1, 3)[i % 2]),
                                            fx=[("note", ("head", 14, -14 - i))] if i % 2 else []))
    if react == "faint":
        if g:  # back of the hand to the forehead, a wobble, and down he goes
            return _loop(8, 120, lambda i: Beat(_gp(eyes="closed" if i > 1 else "teary", mouth="wail" if i < 3 else "wavy", brows="up",
                                                    arms=(("head", -6, 2), 120) if i < 4 else (150, 150), lie=90 if i >= 4 else 0, hx=-i if i < 4 else 0),
                                                fx=[("spark", ("head", 0, -12))] if i >= 4 else []))
        return _nap(sc)
    if react == "pour":
        x, y = R.LAYOUT[sc.who]["plant"]
        if g:
            return _loop(8, 120, lambda i: Beat(_gp(eyes="happy", mouth="smile", arms=(("chest", 6, 4), 100), legs="stand"), at="floor", dx=x - 102,
                                                fx=[("can", (x - 12, y - 30)), ("pour", (x - 4, y - 26), i)]))
        return _loop(6, 260, lambda i: Beat(_bp(), fx=[("can", (x + 4, y - 30)), ("pour", (x + 2, y - 26), i)]))
    if react == "mend":
        return _loop(8, 120 if g else 240, lambda i: Beat((_gp(eyes="strain", mouth="grin", brows="down", arms=(("belly", -4, 0), 140 - 50 * (i % 2)))
                                                         if g else _bp(eyes="open", mouth="flat", arms=(("belly", -5, 0), 60 + 20 * (i % 2)))),
                                                        fx=[("hammer", ("hand1", 0, 0), i % 2)] + ([("text", ("head", 14, -16), "TAP", WHITE)] if i % 2 else [])))
    return _idle(replace(sc, react=""))


def script(sc: Scene) -> list[Beat]:
    react = sc.react
    if sc.cond == "dead":
        return _idle(sc)
    if react in ("eat", "yum"):
        return _eat(sc, yum=react == "yum")
    if react == "yuck":
        return _yuck(sc)
    if react == "play":
        return _play(sc)
    if react == "wash":
        return _wash(sc)
    if react in ("sweep", "clean"):
        return _clean(sc)
    if react in ("heal", "cure"):
        return _cure(sc)
    if react == "recover":
        return _recover(sc)
    if react == "full":
        return _full(sc)
    if react == "nap":
        return _nap(sc)
    if react == "sleep":
        return _sleep(sc)
    if react:
        return _misc(sc, react)
    return _idle(sc)


# ---------------------------------------------------------------------------------------------------------------- effects and props

FOOD_ART: dict[str, tuple[list[str], dict[str, Col]]] = {
    "pizza": (["ccccccccccccc", "cCcCcCcCcCcCc", "yyyyyyyyyyyyy", "yrryyyyyyrryy", ".rryyyyyyrry.", ".yyyyrryyyyy.", "..yyyrryyyy..", "..yyyyyyyyy..",
               "...yyrryyy...", "....yrryy....", ".....yyy.....", "......y......"],
              {"c": (226, 150, 70), "C": (190, 110, 40), "y": (255, 214, 96), "r": RED}),
    "donut": (["....ppppp....", "..ppwppppyp..", ".pyppppppbpp.", "ppppp...ppwpp", "pbpp.....pppp", "ddpp.....ppdd", "ddddd...ddddd", ".ddddddddddd.",
               "..dddDDDddd..", "....DDDDD...."],
              {"p": (255, 130, 180), "d": (226, 160, 88), "D": (190, 120, 60), "w": WHITE, "y": YEL, "b": BLUE}),
    "taco": (["..g.r.g.r.g..", ".grgrgrgrgrg.", "grgrgrgrgrgrg", "yyyyyyyyyyyyy", "yYyyyyyyyyyYy", ".yyyyyyyyyyy.", "..yYyyyyyYy..", "...yyyyyyy...",
              ".....yyy....."],
             {"g": (110, 200, 80), "r": RED, "y": (246, 196, 90), "Y": (214, 150, 60)}),
    "sushi": (["..ooookkooo.", ".oOooOkkoOoo", "ooooOokkoooO", "oOoooOkkOooo", "wwwwwwkkwwww", "wwwwwwkkwwww", "wwwwwwkkwwww", ".wwwwwkkwww."],
              {"o": (255, 140, 100), "O": (255, 208, 186), "w": WHITE, "k": (40, 60, 50)}),
    "banana": (["..........bb", ".........yyb", "........yyy.", "y......yyyy.", "yy....yyyyY.", ".yyyyyyyyY..", "..YyyyyyY...", "...YYYYY...."],
               {"y": (255, 226, 80), "Y": (226, 180, 40), "b": BROWN}),
    "cheese": ([".........yy", "......yyyyy", "...yyyyhyyy", "yyyyyyyyyyy", "yyhhyyyyyhy", "yyhhyyhyyyy", "yyyyyyyyyyy", "yyyyhyyyyyy", "YYYYYYYYYYY"],
               {"y": (255, 206, 72), "h": (226, 160, 40), "Y": (214, 140, 30)}),
    "broccoli": (["..gg..gg...", ".gGgggGggg.", "ggggGggggGg", "gGggggggggg", "ggggGgggGgg", ".gggggggg..", "...gsssg...", "....sss....", "....sss....",
                  "...sssss..."],
                 {"g": (60, 156, 76), "G": (130, 210, 120), "s": (170, 220, 120)}),
    "noodles": ([".......k...k", "......k...k.", ".y.yy.k..k..", "y.y.yyk.yk.y", "yyyyyyyyyyyy", "rrrrrrrrrrrr", "rwwrrrrrrrrr", "rrrrrrrrrrrr",
                 ".rrrrrrrrrr.", "..rrrrrrrr..", "...RRRRRR..."],
                {"y": (255, 222, 130), "r": RED, "R": (170, 30, 50), "w": WHITE, "k": BROWN}),
    "pickle": (["..gggggggg..", ".gGgggGgggg.", "ggggGgggGggg", "gGggggggggGg", ".gggGgggggg.", "..gggggggg.."], {"g": (110, 170, 60), "G": (60, 110, 30)}),
    "cake": ([".....r.....", "....rrr....", "ppppppppppp", "pwpppppppwp", "ppppppppppp", "ccccccccccc", "rrrrrrrrrrr", "ccccccccccc", "ccccccccccc",
              "CCCCCCCCCCC"],
             {"r": RED, "p": (255, 150, 200), "w": WHITE, "c": (255, 226, 170), "C": (226, 180, 120)}),
    "egg": (["...wwwww....", ".wwwwwwwww..", "wwwwyyywwww.", "wwwyyYyyywww", "wwwyyyyyywww", ".wwwyyyywwww", "..wwwwwwwww.", "...wwwwww..."],
            {"w": WHITE, "y": (255, 190, 50), "Y": (255, 240, 190)}),
    "kiwi": (["...bbbbb...", ".bbgggggbb.", ".bgggggggb.", "bggkgggkggb", "bgggwwwgggb", "bggkwwwkggb", "bgggwwwgggb", "bggkgggkggb", ".bgggggggb.",
              ".bbgggggbb.", "...bbbbb..."],
             {"b": (122, 84, 52), "g": (150, 206, 80), "w": (240, 248, 214), "k": INK}),
}


def _food_sprite(food: str, bites: int) -> Image.Image:
    rows, pal = FOOD_ART.get(food, FOOD_ART["donut"])
    rows = list(rows)
    w = max(len(r) for r in rows)
    for k in range(min(bites, 3)):  # bites out of the top right, one after another
        cx, cy = w - 1 - k * 4, k * 3
        rows = ["".join("." if (x - cx) ** 2 + (y - cy) ** 2 <= 9 else ch for x, ch in enumerate(r)) for y, r in enumerate(rows)]
    if bites >= 4:
        return new(1, 1)
    return spr(rows, pal, INK)


SPR: dict[str, tuple[list[str], dict[str, Col]]] = {
    "heart": ([".xx.xx.", "xwxxxxx", "xxxxxxx", ".xxxxx.", "..xxx..", "...x..."], {"x": (255, 90, 140), "w": WHITE}),
    "spark": (["...x...", "...x...", ".x.w.x.", "xxwwwxx", ".x.w.x.", "...x...", "...x..."], {"x": (255, 230, 120), "w": WHITE}),
    "cross": ([".xx.", "xxxx", "xxxx", ".xx."], {"x": (60, 210, 140)}),
    "note": (["..xxx", "..x.x", "..x.x", "xxx.x", "xxx.."], {"x": PURPLE}),
    "ball": (["...rrrrr...", "..rwwrrrr..", ".rwwrrrrrr.", "rrrrrrrrrrr", "wwwwwwwwwww", "wwwwwwwwwww", "bbbbbbbbbbb", ".bbbbbbbbb.", ".bbbbbbbbb.",
              "..bbbbbbb..", "...bbbbb..."], {"r": RED, "w": WHITE, "b": BLUE}),
    "thermo": (["gwwwwwwwwrr", "gwwwwwwwrrr", "gwwwwwwwwrr"], {"w": (240, 244, 255), "r": RED, "g": GREY}),
    "icepack": (["....cc......", "..bbbbbbbb..", ".bwwbbbbbbb.", "bbwbbbbbbbbb", "bbbbbbwbbbbb", ".bbbbbbbbbb.", "..bbbbbbbb.."],
                {"b": (130, 200, 255), "w": WHITE, "c": (90, 130, 220)}),
    "tissue": (["..ww....", ".wwww...", "wwwwwww.", "wwwwwwww", "wwwwwww.", ".wwwww..", "..ww...."], {"w": WHITE}),
    "spoon": (["............ggg.", "sssssssssssgrrrg", "sssssssssssgrrrg", "............ggg."], {"s": (190, 196, 214), "g": GREY_D, "r": (200, 60, 120)}),
    "lolly": (["..ppp..", ".pwwpp.", "pwppwpp", "ppwwppp", ".pppwp.", "..ppp..", "...s...", "...s...", "...s...", "...s..."],
              {"p": (255, 110, 170), "w": WHITE, "s": (240, 240, 240)}),
    "mug": (["wwwwww.", "wrrrrww", "wrwwrw.w", "wrrrrww", "wrrrrw.", ".wwww.."], {"w": WHITE, "r": (236, 120, 92)}),
    "book": (["bbbbbbbbbbb", "bwwwwbwwwwb", "bwggwbwggwb", "bwwwwbwwwwb", "bbbbbbbbbbb"], {"b": PURPLE, "w": WHITE, "g": GREY}),
    "dumbbell": (["kk.......kk", "kkgggggggkk", "kk.......kk"], {"k": (60, 56, 80), "g": GREY}),
    "remote": (["kkk", "krk", "kgk", "kkk", "kkk"], {"k": (50, 46, 60), "r": RED, "g": GREEN}),
    "bolt": (["..yy", ".yy.", "yyyy", "..yy", ".yy.", ".y.."], {"y": YEL}),
    "hammer": (["gggg", "gggg", ".bb.", ".b..", ".b..", ".b.."], {"g": GREY_D, "b": BROWN}),
    "can": (["..gggggg..", "ggggggggs.", "ggwgggggs.", "gggggggg..", ".gggggg..."], {"g": (90, 170, 230), "w": WHITE, "s": (60, 120, 190)}),
    "pillow": (["pppppppp", "ppwppppp", "pppprppp", "ppprrrpp", "pppprppp", "pppppppp"], {"p": (255, 180, 210), "w": WHITE, "r": RED}),
    "cushion": (["tttttt", "twtttt", "tttttt", "tttttt"], {"t": (72, 190, 188), "w": WHITE}),
    "juice": (["...k", "..k.", ".k..", "oooo", "owwo", "oooo", "oooo"], {"o": (255, 170, 60), "w": WHITE, "k": (240, 240, 240)}),
    "bandage": (["ppppppp", "pwpwpwp", "ppppppp"], {"p": (255, 214, 180), "w": (230, 180, 150)}),
    "thumb": ([".ww", ".ww", "www", "www"], {"w": WHITE}),
    "sponge": (["yyyyyy", "yoyyoy", "yyyyyy", "ggggggg"], {"y": (255, 226, 90), "o": (226, 180, 40), "g": (90, 190, 120)}),
    "sweat": ([".b.", "bbb", "bwb", ".b."], {"b": (150, 210, 255), "w": WHITE}),
}


ZBIG = ["xxxxxx", "xxxxxs", "...xs.", "..xs..", ".xs...", "xxxxxx", "sssssx"]
ZSMALL = ["xxxx", "..xs", ".xs.", "xxxx"]


def _point(pt: Pt, pts: dict[str, Any], ox: float, oy: float) -> tuple[float, float]:
    if isinstance(pt[0], str):
        name, dx, dy = pt
        if name.startswith("hand"):
            x, y = pts["hands"][int(name[-1])]
        else:
            x, y = pts[name]
        return x + ox + dx, y + oy + dy
    return pt


def _put(p: Pen, name: str, x: float, y: float) -> None:
    rows, pal = SPR[name]
    s = spr(rows, pal, INK)
    p.paste(s, x - s.width // 2, y - s.height // 2)


WRAPPER = ("x.........x", "xx.xxxxx.xx", "xxxxwwxsxxx", "xxxxxsxsxxx", "xx.xxxxx.xx", "x.........x")  # an empty sweet wrapper, twisted ends


def _fx(p: Pen, fx: tuple[Any, ...], pts: dict[str, Any], ox: float, oy: float, f: int, who: str) -> None:
    kind = fx[0]
    if kind in ("tub_back", "tub"):
        x, y = (80, 132) if len(fx) < 2 else fx[1]
        _tub(p, x, y, kind == "tub")
        return
    if kind == "wrappers":
        for x, y, c in ((44, 122, PINK), (116, 127, TEAL), (72, 133, YEL), (100, 135, PINK)):
            s = spr(WRAPPER, {"x": c, "s": mix(c, INK, 0.35), "w": WHITE}, (40, 24, 40))
            p.paste(s, x - s.width // 2, y - s.height // 2)
        return
    x, y = _point(fx[1], pts, ox, oy)
    a = fx[2:]
    if kind == "food":
        s = _food_sprite(a[0], a[1])
        p.paste(s, x - s.width // 2, y - s.height // 2)
    elif kind in SPR:
        _put(p, kind, x, y)
    elif kind == "z":
        rows = ZBIG if a and a[0] > 1 else ZSMALL
        s = spr(rows, {"x": (236, 240, 255), "s": (170, 180, 230)}, (52, 54, 112))
        p.paste(s, x, y)
    elif kind == "text":
        s = word(a[0], a[1], INK)
        p.paste(s, x - s.width // 2, y)
    elif kind == "halo":
        p.ell(x, y, 8, 2.5, (255, 220, 90))
        p.rect(x - 5, y, x + 5, y, (255, 250, 200))
    elif kind == "bagel":  # BAKED's halo: a glowing, slightly tilted bagel with sesame seeds
        o = (0, 0, 1, 1)[(a[0] // 2) % 4] if a else 0
        p.ell(x, y + o, 11.5, 5.5, (255, 244, 190), ang=-10)
        p.ell(x, y + o, 9.5, 4.2, (150, 90, 30), ang=-10)
        p.ell(x, y + o, 8.5, 3.3, (240, 178, 88), ang=-10)
        p.ell(x - 1, y + o - 1, 6, 1.6, (255, 214, 140), ang=-10)
        p.ell(x, y + o + 0.5, 3.4, 1.2, (130, 76, 30), ang=-10)
        for dx, dy in ((-6, 0), (-3, -2), (2, -2), (6, -1), (4, 2), (-4, 2)):
            p.px(x + dx, y + o + dy, (255, 248, 224))
        if a and a[0] % 4 < 2:
            p.px(x + 10, y + o - 4, (255, 250, 210))
            p.px(x - 11, y + o + 1, (255, 250, 210))
    elif kind == "bubble":
        r = a[0]
        if r <= 0:  # pop
            for k in range(6):
                t = k * math.pi / 3
                p.px(x + 4 * math.cos(t), y + 4 * math.sin(t), WHITE)
            return
        for t in range(0, 360, 20 if r > 2 else 45):
            q = math.radians(t)
            p.px(x + r * math.cos(q), y + r * math.sin(q), (200, 236, 255))
        p.px(x - r * 0.4, y - r * 0.5, WHITE)
    elif kind == "nosebubble":
        r = a[0]
        p.ell(x, y, r + 1, r + 1, (120, 200, 230))
        p.ell(x, y, r, r, (200, 240, 255))
        p.px(x - r * 0.4, y - r * 0.4, WHITE)
    elif kind == "think":
        y = max(y, 10)
        x = max(11, min(G - 12, x))
        p.box(x - 9, y - 8, x + 9, y + 7, WHITE, INK)
        p.px(x + 9, y + 10, INK)
        p.rect(x + 11, y + 12, x + 12, y + 13, INK)
        s = _food_sprite(a[0], 0)
        p.paste(s, x - s.width // 2, y - s.height // 2)
    elif kind == "dream":
        p.ell(x, y, 13, 9, INK)
        p.ell(x, y, 12, 8, WHITE)
        p.ell(x - 13, y + 10, 2.5, 2.5, INK)
        p.ell(x - 13, y + 10, 1.5, 1.5, WHITE)
        p.px(x - 17, y + 15, INK)
        m = a[0]
        if m == "1":
            s = _food_sprite("cake", 0)
            p.paste(s, x - s.width // 2, y - s.height // 2)
        elif m == "2":
            B._star(p, x, y, 5, YEL, GOLD_D)
        elif m == "3":
            _put(p, "heart", x, y)
        elif m == "4":
            _put(p, "book", x, y)
        elif m == "5":
            p.rect(x - 2, y - 5, x + 1, y + 2, RED)
            p.rect(x - 2, y + 2, x + 4, y + 4, RED)
            p.rect(x - 2, y - 5, x + 1, y - 4, WHITE)
        else:
            for k in range(-8, 9):
                p.px(x + k, y + 2 * math.sin(k * 0.8 + f), WATER_D)
                p.px(x + k, y + 1 + 2 * math.sin(k * 0.8 + f), WATER)
    elif kind == "rumble":
        if a[0] % 2 == 0:
            for s in (-1, 1):
                p.line([(x + s * 18, y - 3), (x + s * 21, y - 1), (x + s * 18, y + 1), (x + s * 21, y + 3)], WHITE)
    elif kind == "crumbs":
        for k in range(5):
            t = (a[0] * 2 + k * 3) % 10
            p.px(x - 6 + (k * 5) % 13, y + t, (226, 160, 88) if k % 2 else (255, 214, 120))
    elif kind == "spray":
        for k in range(8):
            ang = math.radians(-40 + k * 11)
            d = 6 + (a[0] - 5) * 6 + k % 3
            p.px(x + d * math.cos(ang), y + d * math.sin(ang), (190, 230, 255))
            p.px(x + d * math.cos(ang) + 1, y + d * math.sin(ang), (150, 210, 255))
    elif kind == "drip":
        p.rect(x, y, x, y + 1 + a[0] % 4, (170, 220, 120))
    elif kind == "honey":
        for k, dx in enumerate((-14, -6, 8, 15)):
            ln = 3 + (a[0] + k * 2) % 6
            p.rect(x + dx, y - 4, x + dx + 1, y - 4 + ln, (255, 190, 50))
            p.px(x + dx, y - 4 + ln + 1, (255, 210, 90))
    elif kind == "heat":
        for k in (-6, 0, 6):
            o = (a[0] + k) % 3
            p.line([(x + k, y - o), (x + k + 1, y - 2 - o), (x + k, y - 4 - o)], (255, 150, 130))
    elif kind == "swirl":
        for k in range(10):
            t = k * 0.6 + a[0] * 0.8
            r = 18 + k * 0.6
            p.px(x + r * math.cos(t), y - 6 + r * 0.4 * math.sin(t), (255, 170, 220) if k % 2 else WHITE)
    elif kind == "dizzy":  # stars going round his head
        for k in range(3):  # big, dark-edged stars with a white glint, so they read on a phone
            t = a[0] * 0.8 + k * 2.1
            sx, sy = x + 17 * math.cos(t), y - 2 + 4 * math.sin(t)
            B._star(p, sx, sy, 5.2, (60, 30, 20), None)
            B._star(p, sx, sy, 4.2, YEL if k != 1 else WHITE, (190, 120, 20))
            p.px(sx - 1, sy - 1, WHITE if k != 1 else YEL)
    elif kind == "wobble":  # jelly wobble lines either side
        for sgn in (-1, 1):
            o = (a[0] % 2) * sgn
            for k in range(3):
                p.line([(x + sgn * (26 + k * 3) + o, y - 6 + k * 2), (x + sgn * (27 + k * 3) + o, y + k * 2), (x + sgn * (26 + k * 3) + o, y + 6 + k * 2)],
                       WHITE)
    elif kind == "stink":
        for k in (-6, 0, 6):
            o = (a[0] + k) % 3
            p.line([(x + k, y - o), (x + k + 1, y - 2 - o), (x + k, y - 4 - o), (x + k + 1, y - 6 - o)], (150, 200, 80))
    elif kind == "raincloud":
        for dx, r in ((-5, 4), (0, 5), (5, 4)):
            p.ell(x + dx, y, r + 1, r * 0.8 + 1, (90, 96, 120))
            p.ell(x + dx, y, r, r * 0.8, (150, 156, 180))
        for k in range(4):
            yy = y + 5 + (a[0] * 2 + k * 3) % 10
            p.rect(x - 6 + k * 4, yy, x - 6 + k * 4, yy + 1, WATER)
    elif kind == "puddle_tears":
        r = 4 + min(a[0], 10)
        p.ell(x, y, r, 1.5, WATER)
        p.px(x - 2, y - 1, WHITE)
    elif kind == "confetti":
        for k in range(14):
            cx = (k * 23 + a[0] * 3) % 150 + 5
            cy = (k * 17 + a[0] * 7) % 110
            p.rect(cx, cy, cx + 2, cy + 1 + (k % 2), (RED, TEAL, YEL, PURPLE, GREEN, PINK)[k % 6])
    elif kind == "burst":
        for k in range(8):
            t = k * math.pi / 4
            d = 14 + (a[0] - 5) * 5
            p.line([(x + (d - 4) * math.cos(t), y + (d - 4) * math.sin(t)), (x + d * math.cos(t), y + d * math.sin(t))], YEL)
    elif kind == "steam":
        for k in (-2, 2):
            o = (a[0] + (k > 0)) % 4
            p.line([(x + k, y - o), (x + k + 1, y - 2 - o), (x + k, y - 4 - o)], (236, 236, 246))
    elif kind == "burp":
        r = 3 + (a[0] - 6) * 2
        p.ell(x, y, r + 1, r, (170, 200, 140))
        p.ell(x, y, r, r - 1, (210, 236, 180))
        s = word("B", INK)
        p.paste(s, x - 1, y - 2)
    elif kind == "foam":
        n = a[0]
        for k in range(n):
            p.ell(x - 8 + (k * 5) % 17, y - 1 - (k // 3) * 2, 3, 2.5, (220, 236, 255))
            p.ell(x - 8 + (k * 5) % 17, y - 1.5 - (k // 3) * 2, 2.4, 1.8, WHITE)
    elif kind == "broom":
        _broom(p, x, y, a[0], bool(a[1]) if len(a) > 1 else False)
    elif kind == "dust":
        k = a[0] % 3
        for dx, dy, r in ((-4, 0, 3), (3, -1, 2.5), (0, -3, 2)):
            p.ell(x + dx + k, y + dy, r + k * 0.4, r * 0.7 + k * 0.3, (226, 214, 200))
    elif kind == "pour":
        for k in range(4):
            yy = y + (a[0] * 2 + k * 3) % 12
            p.rect(x + k % 2, yy, x + k % 2, yy + 1, WATER)
    elif kind == "smoke":
        o = a[0] % 3
        p.ell(x, y - o * 2, 3 + o, 2 + o, (150, 146, 160))


def _tub(p: Pen, x: float, y: float, front: bool) -> None:
    """A clawfoot tub: the back rim (behind him) and the front with bubbles over the top (in front of him)."""
    if not front:
        p.ell(x, y - 26, 32, 5, (180, 186, 210))
        p.ell(x, y - 26, 30, 4, (120, 180, 230))
        return
    p.box(x - 32, y - 24, x + 32, y - 4, (246, 246, 252), (110, 110, 150), WHITE, (200, 204, 226))
    p.rect(x - 32, y - 26, x + 32, y - 24, (226, 230, 244))
    for dx in (-24, 24):
        p.rect(x + dx - 2, y - 4, x + dx + 2, y, GOLD)
        p.rect(x + dx - 3, y, x + dx + 3, y + 1, GOLD_D)
    for k in range(13):
        bx = x - 30 + k * 5
        p.ell(bx, y - 26 - (k % 3), 4, 3, (210, 234, 255))
        p.ell(bx - 0.5, y - 26.5 - (k % 3), 3, 2, WHITE)
    # a rubber duck
    p.ell(x + 22, y - 30, 3.5, 2.5, (230, 170, 20))
    p.ell(x + 22, y - 30, 3, 2, YEL)
    p.ell(x + 24, y - 33, 2, 2, YEL)
    p.px(x + 25, y - 33, INK)
    p.rect(x + 26, y - 32, x + 27, y - 32, ORANGE)


def _broom(p: Pen, x: float, y: float, tilt: int, long: bool) -> None:
    if long:  # BAKED's: from the couch, all the way to the floor
        bx, by = x + 18 + tilt * 4, y + 30
    else:
        bx, by = x + tilt * 4, y + 24
    p.line([(x, y - (0 if long else 8)), (bx, by)], BROWN_D, 3)
    p.line([(x, y - (0 if long else 8)), (bx, by)], (196, 130, 70))
    p.poly([(bx - 5, by), (bx + 5, by), (bx + 8, by + 10), (bx - 8, by + 10)], (246, 206, 96), (130, 90, 20))
    p.rect(bx - 5, by, bx + 5, by + 2, RED)
    for k in range(-7, 8, 2):
        p.px(bx + k, by + 9, (200, 150, 50))


def _cake(p: Pen, f: int) -> None:
    x, y = 20, 132
    p.box(x - 12, y - 12, x + 12, y, (255, 150, 200), (150, 50, 100), (255, 200, 226), (226, 110, 160))
    p.rect(x - 11, y - 12, x + 11, y - 9, WHITE)
    for k in range(-10, 11, 4):
        p.px(x + k, y - 8, WHITE)
    for k, c in ((-6, TEAL), (0, YEL), (6, PURPLE)):
        p.rect(x + k, y - 18, x + k + 1, y - 13, c)
        fl = (f + k) % 3
        p.px(x + k, y - 19 - (fl == 0), ORANGE)
        p.px(x + k + (fl == 1), y - 20, YEL)


def _boss(p: Pen, f: int) -> None:
    """A boss in the shadows on the wall: a big dark shape with yellow eyes and teeth."""
    o = (0, 1, 2, 1)[(f // 2) % 4]
    x, y = 132, 30 + o
    p.ell(x, y, 22, 24, (50, 16, 46))
    for k in range(4):
        p.ell(x - 15 + k * 10, y + 22, 6, 7, (50, 16, 46))
    for s in (-1, 1):
        p.poly([(x + s * 4, y - 2), (x + s * 13, y - 8), (x + s * 11, y + 2)], (255, 226, 80))
    for k in range(6):
        p.poly([(x - 9 + k * 3, y + 9), (x - 7 + k * 3, y + 9), (x - 8 + k * 3, y + 12)], (255, 240, 240))


# ---------------------------------------------------------------------------------------------------------------- the HUD

HUD_Y = SH
HUD_BG: Col = (44, 28, 54)
BAR: dict[str, Col] = {"food": (255, 150, 60), "happy": (255, 210, 64), "hygiene": (90, 184, 255), "affection": (255, 104, 168)}
ICON: dict[str, tuple[list[str], dict[str, Col]]] = {
    "food": (["..ooooo..", ".oyyyyyo.", "oyYyyYyyo", "ooooooooo", "ogggggggo", "obbbbbbbo", "ooooooooo", ".oyyyyyo.", "..ooooo.."],
             {"o": (90, 40, 20), "y": (246, 180, 80), "Y": (255, 240, 200), "g": (110, 200, 80), "b": (150, 80, 40)}),
    "happy": (["..ooooo..", ".oyyyyyo.", "oyyyyyyyo", "oyoyyyoyo", "oyyyyyyyo", "oyoyyyoyo", "oyyoooyyo", ".oyyyyyo.", "..ooooo.."],
              {"o": (120, 70, 10), "y": (255, 210, 60)}),
    "hygiene": (["....o....", "...obo...", "..obbbo..", ".obbbbbo.", "obwbbbbbo", "obwbbbbbo", "obbbbbbbo", ".obbbbbo.", "..ooooo.."],
                {"o": (20, 60, 130), "b": (110, 196, 255), "w": WHITE}),
    "affection": ([".oo...oo.", "owpo.oppo", "opppopppo", "opppppppo", "opppppppo", ".opppppo.", "..opppo..", "...opo...", "....o...."],
                  {"o": (110, 20, 60), "p": (255, 104, 168), "w": WHITE}),
}


def hud(im: Image.Image, needs: dict[str, float], f: int) -> None:
    p = Pen(im)
    p.rect(0, HUD_Y, G - 1, G - 1, HUD_BG)
    p.rect(0, HUD_Y, G - 1, HUD_Y, (110, 76, 120))
    p.rect(0, HUD_Y + 1, G - 1, HUD_Y + 1, (70, 46, 84))
    flash = f % 2 == 1
    for i, (key, _label) in enumerate(NEEDS):
        v = max(0.0, min(100.0, float(needs.get(key, 100))))
        low = v < 25
        x = 3 + i * 40
        y = HUD_Y + 5
        rows, pal = ICON[key]
        s = spr(rows, pal)
        p.paste(s, x + (1 if low and flash else 0), y)
        bx, bw = x + 11, 25
        p.rect(bx, y + 1, bx + bw, y + 7, (20, 12, 24))
        p.rect(bx + 1, y + 2, bx + bw - 1, y + 6, (70, 52, 80))
        n = round((bw - 1) * v / 100)
        c = ((255, 230, 230) if flash else (236, 48, 60)) if low else BAR[key]
        if n > 0:
            p.rect(bx + 1, y + 2, bx + n, y + 6, c)
            p.rect(bx + 1, y + 2, bx + n, y + 2, mix(c, WHITE, 0.5))
            p.rect(bx + 1, y + 6, bx + n, y + 6, dark(c, 0.75))
        for q in (1, 2, 3):
            p.px(bx + round(bw * q / 4), y + 6, (20, 12, 24))


# ---------------------------------------------------------------------------------------------------------------- light


@lru_cache(maxsize=32)
def _grade(who: str, mode: str, lamp: bool) -> np.ndarray:
    """A multiplier per pixel for the scene: night (with the lamp's warm pool in flat steps), evening, morning, the boss, or none."""
    yy, xx = np.mgrid[0:SH, 0:G].astype(np.float32)
    k = np.ones((SH, G, 3), np.float32)
    if mode == "night":
        night = np.array((0.50, 0.54, 0.82), np.float32)
        warm = np.array((1.06, 0.96, 0.78), np.float32)
        lx, ly, rr = R.lamp_pool(who)
        d = np.hypot(xx - lx, (yy - ly) * 1.1)
        pool = np.clip(1 - d / rr, 0, 1) ** 1.4 if lamp else np.zeros_like(d)
        if who == "baked":  # the telly's blue glow
            tv = np.clip(1 - np.hypot(xx - 144, (yy - 92) * 1.2) / 40, 0, 1) ** 1.6 * 0.6
            pool = np.maximum(pool, tv)
            warm_tv = np.array((0.80, 0.92, 1.10), np.float32)
        q = np.floor(pool * 5 + 0.5 + (((xx.astype(int) + yy.astype(int)) % 2) - 0.5) * 0.35) / 5
        k = night * (1 - q[..., None]) + warm * q[..., None]
        if who == "baked":
            tvq = np.floor(tv * 4 + 0.5) / 4
            k = np.where((tvq > q)[..., None], night * (1 - tvq[..., None]) + warm_tv * tvq[..., None], k)
    elif mode == "boss":
        k[:] = (0.78, 0.48, 0.56)
    elif mode == "e":
        k[:] = (1.04, 0.88, 0.86)
    elif mode == "m":
        k[:] = (1.03, 1.0, 0.9)
    return k


# ---------------------------------------------------------------------------------------------------------------- frames


def _anchor(who: str, at: str) -> tuple[float, float]:
    if at == "floor":
        return R.LAYOUT[who]["floor"]
    if at == "bed":
        return 80, 124
    if at == "couch":
        return 80, 104
    return R.LAYOUT[who]["seat"]


def render_frame(sc: Scene, beat: Beat, f: int) -> Image.Image:
    who = sc.who
    marks = sc.marks
    night = sc.cond == "sleeping" or beat.night
    boss = sc.cond == "boss" and not sc.react
    st = dict(sc.home, night=night, boss=boss, sky="m" if "m" in marks else "e" if "e" in marks else "", rain="r" in marks)
    im = R.base(who).copy()
    im = im.crop((0, 0, G, G)) if im.height != G else im
    canvas = Image.new("RGBA", (G, G), (0, 0, 0, 255))
    canvas.paste(im, (0, 0))
    im = canvas
    p = Pen(im)
    lamp_on = R.back(im, who, st, f)
    if boss:
        _boss(p, f)
    if beat.swept:  # BAKED's rug, with everything swept under it
        for k in range(beat.swept):
            x = 52 + (k * 13) % 56
            p.ell(x, 122 - (k // 4), 4, 2.5, (196, 120, 50))
            p.ell(x, 121.5 - (k // 4), 3.5, 2, (246, 186, 90))
    for u in beat.under:
        _fx(p, u, {}, 0, 0, f, who)
    if "c" in marks and not night:
        _cake(p, f)
    if sc.visitor and not night:
        other = "baked" if who == "gummy" else "gummy"
        vp = Pose(eyes="happy", mouth="smile", arms=(20, 150 if f % 4 < 2 else 120)) if other == "gummy" else Pose(eyes="happy", mouth="smirk", arms=(20, 110))
        vs, _ = B.draw(other, 0, "", vp, f)
        vx, vy = (48, 138) if who == "gummy" else (126, 138)
        im.paste(vs, (int(vx - B.CX), int(vy - B.GY)), vs)
    # the bear
    pose = beat.pose
    if "d" in marks and not pose.dead:
        pose = replace(pose, extra=tuple(pose.extra) + ("dirty",))
    outfit = sc.outfit if not pose.dead else ""
    if beat.at == "bed" and outfit not in ("nightcap", "crown", "flower", "party", "wizard", "chefhat", "champ_laurel"):
        outfit = ""
    spr_, pts = B.draw(who, sc.stage, sc.branch, pose, f, outfit, crown="K" in marks)
    ax, ay = _anchor(who, beat.at)
    ax, ay = ax + beat.dx, ay + beat.dy
    if pts.get("scene"):  # drawn in place on the couch
        ox, oy = beat.dx, beat.dy
    elif pose.lie or beat.at == "couch":
        bb = spr_.getbbox() or (0, 0, spr_.width, spr_.height)
        ox, oy = ax - (bb[0] + bb[2]) / 2, ay - bb[3]
    else:
        ox, oy = ax - B.CX, ay - B.GY
    ox, oy = int(round(ox)), int(round(oy))
    if not pose.dead and beat.at not in ("bed",) and not pts.get("scene"):  # a soft shadow under him
        sw = int((B.GEOM[who][sc.stage][2]) * B.K * (1.6 if not pose.lie else 2.6))
        sy = int(ay) + 1 if not pose.lie else int(ay)
        if beat.at == "floor" or who == "baked":
            for x in range(int(ax) - sw, int(ax) + sw + 1):
                if 0 <= x < G and 0 <= sy < SH:
                    r, g, b, _ = im.getpixel((x, sy))
                    im.putpixel((x, sy), (r * 4 // 5, g * 4 // 5, b * 4 // 5, 255))
    if beat.at == "bed":  # under the covers: nothing of him below the blanket
        cut = max(0, 100 - oy)
        if cut < spr_.height:
            spr_ = spr_.copy()
            spr_.paste((0, 0, 0, 0), (0, cut, spr_.width, spr_.height))
    if sc.lv:
        L.room(p, who, sc.lv["lv"], f)  # what his levels put in the room, behind him
    im.paste(spr_, (ox, oy), spr_)
    if "dirty" in pose.extra:
        _dirty(p, pts, ox, oy, f)
    if who == "gummy" and beat.at in ("seat", "bed"):
        R.bed_front(im, f, beat.blanket)
    R.front(im, who, st, f, beat.trash)
    # light
    mode = "night" if night else "boss" if boss else st["sky"] or ""
    if mode:
        a = np.asarray(im.convert("RGB")).astype(np.float32)
        a[:SH] *= _grade(who, mode, lamp_on)
        im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).convert("RGBA")
        p = Pen(im)
        if night and st["decor"] >= 1:
            R.decor(p, who, 1, f, True)
    for fx in beat.fx:
        _fx(p, fx, pts, ox, oy, f, who)
    if sc.lv and not pose.dead:
        L.on_bear(p, who, sc.lv["lv"], f, pts, ox, oy)
    if sc.opt:
        L.sparkle(p, sc.opt, f, pts, ox, oy)
    if sc.kiwi:
        _kiwi(p)
    hud(im, sc.needs, f)
    if sc.lv:
        L.strip(im, sc.lv, f)
        if sc.lv.get("moment"):
            kind, n = sc.lv["moment"]
            L.banner(im, kind, n, f, sc.lv["lv"] >= 18)
    return im.convert("RGB")


def _dirty(p: Pen, pts: dict[str, Any], ox: float, oy: float, f: int) -> None:
    """Needs a bath: mud smudges, stink lines and two flies circling his head."""
    bx, by = pts["belly"]
    hx, hy = pts["head"]
    for dx, dy, r in ((-6, -2, 2.5), (5, 4, 2), (-2, 8, 1.6)):
        p.ell(bx + ox + dx, by + oy + dy, r, r * 0.7, (130, 96, 60))
    p.ell(hx + ox + 6, hy + oy + 8, 1.6, 1.2, (130, 96, 60))
    for k in (-8, 8):
        o = (f + k) % 3
        x, y = hx + ox + k, hy + oy - 4
        p.line([(x, y - o), (x + 1, y - 2 - o), (x, y - 4 - o), (x + 1, y - 6 - o)], (150, 196, 80))
    for k in range(2):
        a = f * 1.1 + k * math.pi
        x, y = hx + ox + 14 * math.cos(a), hy + oy + 4 + 6 * math.sin(a)
        p.rect(x, y, x + 1, y + 1, (30, 30, 40))
        p.px(x, y - 1, (220, 236, 255))


def _kiwi(p: Pen) -> None:
    x, y = 148, 12
    p.ell(x, y, 9, 9, WHITE)
    p.ell(x, y, 8, 8, (122, 84, 52))
    p.ell(x, y, 6.5, 6.5, (150, 206, 80))
    p.ell(x, y, 2.5, 2.5, (240, 248, 214))
    for k in range(8):
        t = k * math.pi / 4
        p.px(x + 4.2 * math.cos(t), y + 4.2 * math.sin(t), INK)


# ---------------------------------------------------------------------------------------------------------------- public


def scene_of(stage: int, cond: str, kiwi: bool, outfit: str, who: str, visitor: bool, branch: str, react: str, marks: str, home: str = "",
             needs: dict[str, float] | None = None, lv: dict[str, Any] | None = None) -> Scene:
    react, _, opt = (react or "").partition("+")
    if lv and lv.get("moment") and not react and cond not in ("dead", "sleeping"):  # a level-up: he celebrates (the victory dance from level 6)
        react = ("dance" if lv["lv"] >= 6 else "cheer") if who == "gummy" else ("pose" if lv["lv"] >= 6 else "cheer")
    react, _, food = react.partition("-")
    sc = Scene(who=who if who in ("gummy", "baked") else "gummy", stage=max(0, min(4, int(stage))), cond=cond or "ok",
               outfit=outfit if outfit in B.OUTFITS else "", branch=branch if branch in B.BRANCHES else "", react=react, food=food or "donut",
               marks=marks or "", home=R.parse(home) if home else R.parse("0001000"), kiwi=bool(kiwi), visitor=bool(visitor))
    if needs:
        sc.needs = {k: float(needs.get(k, 100)) for k, _ in NEEDS}
    sc.lv, sc.opt = lv, opt
    return sc


def frames(sc: Scene) -> list[tuple[Image.Image, int]]:
    beats = script(sc)
    return [(render_frame(sc, b, i), max(40, b.ms)) for i, b in enumerate(beats)]


def encode(fs: list[tuple[Image.Image, int]], scale: int = SCALE) -> bytes:
    """One palette for the loop; after the first frame, pixels that did not change are transparent (small files)."""
    sheet = Image.new("RGB", (G * len(fs), G))
    for i, (im, _) in enumerate(fs):
        sheet.paste(im, (i * G, 0))
    pal = sheet.quantize(colors=255, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    idx = [np.asarray(im.quantize(palette=pal, dither=Image.Dither.NONE)) for im, _ in fs]
    clear = 255
    out = []
    for i, q in enumerate(idx):
        d = q if i == 0 else np.where(q == idx[i - 1], clear, q).astype(np.uint8)
        big = np.ascontiguousarray(d.repeat(scale, 0).repeat(scale, 1))
        im = Image.frombytes("P", (big.shape[1], big.shape[0]), big.tobytes())
        im.putpalette(pal.getpalette())
        out.append(im)
    buf = io.BytesIO()
    out[0].save(buf, "GIF", save_all=True, append_images=out[1:], duration=[ms for _, ms in fs], loop=0, disposal=1, transparency=clear,
                optimize=False)
    return buf.getvalue()


def gif(stage: int, cond: str, kiwi: bool, outfit: str, who: str, visitor: bool, branch: str, react: str, marks: str, home: str = "",
        needs: dict[str, float] | None = None, lv: dict[str, Any] | None = None) -> bytes:
    """The same inputs as art.gif, plus the four needs (0-100): food, happy, hygiene, affection; lv: the shared level (levels.parse)."""
    return encode(frames(scene_of(stage, cond, kiwi, outfit, who, visitor, branch, react, marks, home, needs, lv)))


def from_look(look: str, who: str, needs: dict[str, float] | None = None) -> bytes:
    """pet.look(): p/stage/condition/kiwi/outfit/visitor/branch/reaction/marks[/room]."""
    parts = (look.split("/") + [""] * 10)[:10]
    _, stage, cond, kiwi, outfit, vis, branch, react, marks, room = parts
    return gif(int(stage or 0), cond, kiwi == "k", outfit, who, vis == "v", branch, react, marks, room, needs)


def action(who: str, name: str, stage: int = 2, needs: dict[str, float] | None = None, home: str = "3001000", food: str = "pizza",
           outfit: str = "", branch: str = "", marks: str = "") -> bytes:
    """A preview of one action: idle, eat, play, wash, sleep, clean, cure, recover, full."""
    react = {"idle": "", "eat": f"eat-{food}", "clean": "sweep", "cure": "heal", "sleep": "", "full": f"full-{food}"}.get(name, name)
    cond = "sleeping" if name == "sleep" else "sick" if name == "cure" else "ok"
    return gif(stage, cond, False, outfit, who, False, branch, react, marks, home, needs)


def still(sc: Scene, f: int = 0, scale: int = SCALE) -> Image.Image:
    beats = script(sc)
    im = render_frame(sc, beats[f % len(beats)], f)
    return im.resize((G * scale, G * scale), Image.NEAREST)
