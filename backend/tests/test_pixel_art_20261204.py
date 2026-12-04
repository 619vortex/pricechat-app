"""The pixel-art preview renderer (pixel_art.py, GUMMY_ART_STYLE=pixel): every class of input renders, files stay small, the HUD is there,
and the live default stays classic."""

import io
import time

import pytest
from PIL import Image

from app.gummy_game import pixel_art as P
from app.gummy_game import pixel_bear as B

NEEDS = {"food": 70, "happy": 50, "hygiene": 30, "affection": 90}
CONDS = ("ok", "happy", "hungry", "sad", "sick", "boss", "sleeping", "napping", "dead")
REACTS = ("", "eat-pizza", "yum-cake", "yuck-broccoli", "play", "heal", "read", "gym", "wash", "cuddle", "nap", "zap", "pose", "dance", "cheer",
          "faint", "sweep", "pour", "mend", "full-cake", "recover", "sleep")


def _gif(data: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(data))
    assert im.format == "GIF"
    assert im.size == (P.G * P.SCALE, P.G * P.SCALE)
    return im


@pytest.mark.parametrize("who", ["gummy", "baked"])
def test_every_condition_stage_and_reaction_renders(who):
    for stage in range(5):
        for cond in CONDS:
            _gif(P.gif(stage, cond, False, "", who, False, "", "", "", "", NEEDS))
    for react in REACTS:
        im = _gif(P.gif(3, "ok", False, "", who, False, "", react, "", "30-3000", NEEDS))
        assert im.n_frames >= 6


@pytest.mark.parametrize("who", ["gummy", "baked"])
def test_outfits_branches_illness_marks_and_rooms_render(who):
    for outfit in B.OUTFITS:
        P.gif(3, "ok", False, outfit, who, False, "", "", "", "", NEEDS)
    for branch in B.BRANCHES:
        for stage in (2, 4):
            P.gif(stage, "ok", False, "", who, False, branch, "", "", "", NEEDS)
    for mark in "szhnw":
        P.gif(2, "sick", False, "", who, False, "", "", mark, "", NEEDS)
    for marks in ("d", "c", "K", "m", "e", "r", "dcKr"):
        P.gif(2, "ok", True, "", who, True, "", "", marks, "", NEEDS)
    for dream in "123456":
        P.gif(2, "sleeping", False, "", who, False, "", "", dream, "", NEEDS)
    for home in ("0000000", "82m3006", "10-30w0", "10-30l0", "10-30p0", "00-2100", "00-3200", "garbage", ""):
        P.gif(2, "ok", False, "", who, False, "", "", "", home, NEEDS)


def test_unknown_inputs_do_not_break_it():
    P.gif(9, "nonsense", False, "no-such-hat", "nobody", False, "no-branch", "no-such-react-xx", "?!", "x", None)
    P.from_look("p/2/ok//party/v/foodie/eat-taco/dm/31m2106", "gummy", NEEDS)
    P.from_look("p", "baked")


@pytest.mark.parametrize("who", ["gummy", "baked"])
@pytest.mark.parametrize("act", P.ACTIONS)
def test_actions_are_small_and_quick(who, act):
    t = time.perf_counter()
    data = P.action(who, act, stage=4, needs=NEEDS, home="82m3p06")
    dt = time.perf_counter() - t
    im = _gif(data)
    assert len(data) < 300 * 1024
    assert 6 <= im.n_frames <= 24
    assert dt < 2.0


def test_the_hud_shows_four_needs_and_a_low_need_turns_red():
    sc = P.scene_of(2, "ok", False, "", "gummy", False, "", "", "", "", {"food": 100, "happy": 100, "hygiene": 100, "affection": 100})
    full = P.render_frame(sc, P.script(sc)[0], 0)
    strip = full.crop((0, P.HUD_Y, P.G, P.G))
    colours = set(strip.getdata())
    for c in P.BAR.values():
        assert c in colours, c
    low = P.scene_of(2, "ok", False, "", "gummy", False, "", "", "", "", {"food": 5, "happy": 100, "hygiene": 100, "affection": 100})
    im = P.render_frame(low, P.script(low)[0], 0)
    assert (236, 48, 60) in set(im.crop((0, P.HUD_Y, 40, P.G)).getdata())
    assert P.BAR["food"] not in set(im.crop((0, P.HUD_Y, 40, P.G)).getdata())


def test_stages_look_different():
    shots = [P.still(P.scene_of(s, "ok", False, "", "gummy", False, "", "", "", "", NEEDS), 0, 1) for s in range(5)]
    assert len({im.tobytes() for im in shots}) == 5


def test_gummy_and_baked_run_on_different_clocks():
    for act in ("eat", "play", "sleep", "idle"):
        g = P.frames(P.scene_of(2, "sleeping" if act == "sleep" else "ok", False, "", "gummy", False, "", {"eat": "eat-pizza", "play": "play"}.get(act, ""), "", "", NEEDS))
        b = P.frames(P.scene_of(2, "sleeping" if act == "sleep" else "ok", False, "", "baked", False, "", {"eat": "eat-pizza", "play": "play"}.get(act, ""), "", "", NEEDS))
        assert sum(ms for _, ms in g) / len(g) < sum(ms for _, ms in b) / len(b)


def test_the_live_game_stays_classic(monkeypatch):
    monkeypatch.delenv("GUMMY_ART_STYLE", raising=False)

    class S:
        gummy_art_style = ""

    assert P.style(S()) == "classic"
    monkeypatch.setenv("GUMMY_ART_STYLE", "pixel")
    assert P.style(S()) == "pixel"
