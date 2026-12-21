"""The wire picture of a case's draft (2026-12-19): what each kind of case shows, and that no picture can fail a draft. No network."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy.orm import Session

from app.intel import newsvisuals as V
from app.intel import wirepic as WP
from app.models.investigations import InvCase, InvDraft

NOW = datetime(2026, 12, 18, 21, 0, tzinfo=timezone.utc)
MS = {"5m": 5, "15m": 15, "1h": 60, "4h": 240}


class Ctx:
    """A market with a candle for every slot, one photograph, and a live board of `coins` markets on each side."""

    def __init__(self, *, photo: bool = True, coins: int = 20, broken: bool = False, spike: bool = False) -> None:
        self.has_photo, self.n, self.broken, self.spike, self.asked, self.photos = photo, coins, broken, spike, [], []
        self.fetch = SimpleNamespace(post=self._post)

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        self.asked.append((coin, interval))
        if self.broken:
            raise OSError("unreachable")
        step, out = MS[interval] * 60_000, []
        t = -(-int(start.timestamp() * 1000) // step) * step
        while t <= end.timestamp() * 1000 + 5 * step:  # a careless source: it answers past the end too
            out.append({"t": t, "o": 100.0, "h": 101.0, "l": 99.0, "c": 105.0 if self.spike else 100.5, "v": 5.0, "n": 3})
            t += step
        return out

    def _post(self, url: str, body: dict[str, Any]) -> Any:
        if self.broken:
            raise OSError("unreachable")
        names = [f"xyz:T{i}" for i in range(self.n - 1)] + ["xyz:SUI"] if body.get("dex") else ["BTC", "ETH", *(f"C{i}" for i in range(self.n - 2))]
        return [{"universe": [{"name": x} for x in names]},
                [{"markPx": 95.0, "prevDayPx": 100.0, "dayNtlVlm": 1e9 / (i + 1), "openInterest": 1, "funding": 0} for i in range(len(names))]]

    def photo(self, key: str, used: set[str]) -> Any:
        self.photos.append(key)
        url = f"https://upload.wikimedia.org/{key}.jpg"
        if not self.has_photo or url in used:
            return None
        return Image.effect_noise((1600, 1067), 60).convert("RGB"), {"url": url, "licence": "CC BY 2.0", "credit": "Photo: A / Wikimedia Commons (CC BY 2.0)",
                                                                     "photo": {"provider": "wikimedia"}}


def _case(db: Session, **t: Any) -> InvCase:
    c = InvCase(key=f"t:{uuid4()}", trigger=t, question="q", status="open", opened_at=NOW)
    db.add(c)
    db.flush()
    return c


def _move(hours: float, coin: str = "BTC") -> dict[str, Any]:
    return {"kind": "move", "coin": coin, "name": "Bitcoin", "start": (NOW - timedelta(hours=hours)).isoformat(), "t_move": NOW.isoformat()}


@pytest.mark.parametrize(("hours", "interval"), [(1, "5m"), (4, "15m"), (24, "1h")])
def test_a_move_is_its_own_candles_short_ones_for_a_short_move(db: Session, hours: int, interval: str, monkeypatch: pytest.MonkeyPatch) -> None:
    drawn: list[Any] = []
    real = V.candles
    monkeypatch.setattr(V, "candles", lambda rows, **k: drawn.append((rows, k)) or real(rows, **k))
    ctx = Ctx()
    png, meta = WP.picture(db, _case(db, **_move(hours)), "Bitcoin falls", ctx, NOW)
    assert png and meta["kind"] == "candles" and ctx.asked == [("BTC", interval)]
    rows, k = drawn[0]
    assert k["venue"] == "Hyperliquid" and rows[0].t <= NOW - timedelta(hours=hours) and all(r.t < NOW for r in rows)  # nothing after the event


def test_candles_that_cannot_be_read_or_are_impossible_mean_text_only(db: Session) -> None:
    for ctx, why in ((Ctx(broken=True), "could not be read"), (Ctx(spike=True), "impossible candle")):
        png, meta = WP.picture(db, _case(db, **_move(1)), "Bitcoin falls", ctx, NOW)
        assert png is None and meta["kind"] == "none" and why in meta["refused"][0]


def test_a_release_shows_its_institution_with_its_credit(db: Session) -> None:
    ctx = Ctx()
    png, meta = WP.picture(db, _case(db, kind="release", cal="fed", cls="rates_us"), "Fed raises rates", ctx, NOW)
    assert png and meta["kind"] == "photo" and ctx.photos == ["fed"] and "CC BY 2.0" in meta["credit"]
    png, meta = WP.picture(db, _case(db, kind="release", cal="bls", cls="rates_us"), "Inflation at 3.7%", ctx, NOW)
    assert png is None and meta["kind"] == "none"  # no library subject for it: never a stand-in


def test_a_photograph_another_case_used_is_not_repeated_but_a_case_keeps_its_own(db: Session) -> None:
    a, b = _case(db, kind="release", cal="ecb", n=1), _case(db, kind="release", cal="ecb", n=2)
    _, meta = WP.picture(db, a, "ECB raises rates", Ctx(), NOW)
    db.add(InvDraft(case_id=a.id, headline="h", body="b", x_text="", writer="template", numbers=[], verified=True, problems=[], originality=0, band="",
                    licence="blocked", blocked_by=[], chart_meta=meta, review="pending", created_at=NOW))
    db.flush()
    assert WP.picture(db, a, "ECB raises rates", Ctx(), NOW)[1]["kind"] == "photo"
    assert WP.picture(db, b, "ECB raises rates", Ctx(), NOW)[1]["kind"] == "none"


def test_a_filing_shows_the_company_never_a_coin_with_the_same_ticker(db: Session) -> None:
    assert WP.picture(db, _case(db, kind="filing", ticker="AAPL", name="Apple Inc."), "Apple files", Ctx(), NOW)[1]["kind"] == "photo"
    assert WP.picture(db, _case(db, kind="filing", ticker="MU", name="Micron"), "Micron files", Ctx(), NOW)[1]["kind"] == "logo"
    assert V.logo("SUI") is not None  # the coin's mark exists, and Sun Communities trades under the same letters
    assert WP.picture(db, _case(db, kind="filing", ticker="SUI", name="Sun Communities"), "Sun files", Ctx(), NOW)[1]["kind"] == "none"
    ctx = Ctx()
    WP.picture(db, _case(db, kind="filing", ticker="APLE", name="Apple Hospitality REIT"), "Apple Hospitality files", ctx, NOW)
    assert ctx.photos == []


def test_a_day_across_markets_is_the_live_board_and_an_old_or_one_hour_event_is_not(db: Session) -> None:
    t = {"kind": "cross", "assets": [{"asset": "BTC", "pct": -5.0}, {"asset": "ETH", "pct": -4.0}], "window": "24h"}
    assert WP.picture(db, _case(db, **t, at=NOW.isoformat()), "Crypto falls", Ctx(), NOW)[1]["kind"] == "heatmap"
    old = {**t, "at": (NOW - timedelta(hours=5)).isoformat()}
    assert WP.picture(db, _case(db, **old), "Crypto falls", Ctx(), NOW)[1]["kind"] == "candles"  # the board is today's, not that hour's
    assert WP.picture(db, _case(db, **{**t, "window": "1h"}, at=NOW.isoformat()), "Crypto falls", Ctx(), NOW)[1]["kind"] == "candles"
    assert WP.picture(db, _case(db, **t, at=NOW.isoformat(), n=2), "Crypto falls", Ctx(coins=5), NOW)[1]["kind"] == "candles"


def test_a_stock_board_drops_a_company_that_would_wear_a_coins_mark(db: Session) -> None:
    ev = WP.M.Event("market_wide", "h", symbols=("xyz:T0",), start=NOW - timedelta(days=1), end=NOW)
    tiles = [x[0] for x in WP._board(Ctx(), {"window": "24h"}, ev, NOW)[0].data["tiles"]]
    assert "T0" in tiles and "SUI" not in tiles
