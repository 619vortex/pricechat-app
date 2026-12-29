"""The pixel picture in the live game (owner, 2026-12-04: "i approve deploy"), behind GUMMY_ART_STYLE: classic stays the default and one
variable switches back. In pixel mode the look carries the four needs (food, happy, hygiene, affection) in four steps each."""
from __future__ import annotations

from typing import Any

import pytest

from app.gummy_game import characters, service

LOOK = "p/2/ok//-/-/-//-/3001000"


def _game(**stats: float) -> dict[str, Any]:
    return {"stats": {"food": 50, "happy": 50, "hygiene": 50, "affection": 50, **stats}}


def test_needs_code_has_four_steps_each() -> None:
    assert service.needs_code(_game(food=0, happy=24.9, hygiene=25, affection=100)) == "0013"
    assert service.needs_code({"stats": {}}) == "2222"


def test_classic_is_the_default_and_draws_the_classic_art(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr("app.gummy_game.art.gif", lambda *a, **k: calls.append("classic") or b"GIF")
    with characters.use("gummy"):
        assert service._gif(LOOK) == b"GIF"
    assert calls == ["classic"]
    assert not service._pixel()


def test_a_needs_segment_draws_the_pixel_picture_with_the_needs(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake(*a: Any) -> bytes:
        seen["args"] = a
        return b"PIX"

    monkeypatch.setattr("app.gummy_game.pixel_art.gif", fake)
    with characters.use("baked"):
        assert service._gif(LOOK + "/n0123") == b"PIX"
    a = seen["args"]
    assert a[4] == "baked" and a[9] == "3001000"
    assert a[10] == {"food": 12.0, "happy": 37.0, "hygiene": 62.0, "affection": 87.0}


def test_the_real_pixel_renderer_draws_a_look_with_needs() -> None:
    with characters.use("gummy"):
        out = service._gif(LOOK + "/n0033")
    assert out[:3] == b"GIF" and len(out) < 300_000
