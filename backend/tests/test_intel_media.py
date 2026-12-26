"""The wire's picture choice and its plain renderers (owner, 2026-12-19)."""

import io
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from app.intel import media as M
from app.intel import newsvisuals as V

T0 = datetime(2026, 12, 4, 20, tzinfo=timezone.utc)


def ev(type_="move", **k):
    return M.Event(type_, k.pop("headline", "Bitcoin falls below $42,000"), **k)


def candles_offer(n=40, sym="BTC", step=5):
    return M.Offer("candles", sym, data={"times": [T0 + timedelta(minutes=step * i) for i in range(n)]})


def photo(subject="Bank of Japan", **k):
    return M.Offer("photo", subject, **{"licence": "CC BY-SA 4.0", "url": f"u/{subject}", **k})


MOVE = {"symbols": ("BTC",), "start": T0 + timedelta(minutes=60), "end": T0 + timedelta(minutes=120)}


def test_each_event_type_gets_its_own_picture():
    assert M.choose(ev(**MOVE), [candles_offer()]).kind == "candles"
    assert M.choose(ev("market_wide"), [candles_offer(), M.Offer("heatmap", data={"count": 22})]).kind == "heatmap"
    assert M.choose(ev("official", subjects=("Bank of Japan",)), [photo()]).kind == "photo"
    assert M.choose(ev("liquidation"), [M.Offer("liquidations", data={"times": [T0 + timedelta(minutes=i) for i in range(60)]})]).kind == "liquidations"
    assert M.choose(ev("notice", subjects=("Binance",)), [photo("Binance")]).kind == "none"


@pytest.mark.parametrize("offer, why", [
    (candles_offer(sym="ETH"), "not of the market that moved"),
    (candles_offer(n=8), "8 candles"),
    (candles_offer(n=200), "200 candles"),
    (candles_offer(n=22), "don't cover the move"),
])
def test_candles_must_be_the_market_dense_and_cover_the_move(offer, why):
    c = M.choose(ev(**MOVE), [offer])
    assert c.kind == "none" and why in c.refused[0]


@pytest.mark.parametrize("offer, why", [
    (photo(licence=""), "licence not verified"),
    (photo("Bank of England"), "not what the story is about"),
    (photo(provider="flux"), "AI picture"),
    (photo(clear=False), "not recognisable"),
])
def test_a_photograph_must_be_licensed_real_clear_and_of_the_subject(offer, why):
    c = M.choose(ev("official", subjects=("Bank of Japan",)), [offer])
    assert c.kind == "none" and why in c.refused[0]


def test_a_photograph_is_not_repeated_and_the_next_subject_is_tried():
    e = ev("official", subjects=("Christine Lagarde", "European Central Bank"))
    both = [photo("European Central Bank"), photo("Christine Lagarde", person=True)]
    assert M.choose(e, both).offer.subject == "Christine Lagarde"  # the event's order, not the offers'
    c = M.choose(e, both, used=["u/Christine Lagarde"])
    assert c.offer.subject == "European Central Bank" and "used recently" in c.refused[0]


def test_no_person_in_a_story_about_wrongdoing():
    e = ev("official", headline="SEC charges fund manager with fraud", subjects=("Paul Atkins",))
    assert M.choose(e, [photo("Paul Atkins", person=True)]).kind == "none"


def test_a_company_without_a_photograph_gets_its_logo():
    e = ev("corporate", subjects=("Micron",))
    c = M.choose(e, [M.Offer("logo", "Micron", licence="public domain"), photo("Micron", clear=False)])
    assert c.kind == "logo" and c.refused


def test_short_moves_get_short_candles():
    h = timedelta(hours=1)
    assert [M.interval_for(T0, T0 + k * h) for k in (1, 10, 40, 200)] == [5, 15, 60, 240]


def rows(n=40, **k):
    return [V.Candle(T0 + timedelta(minutes=5 * i), 100 + i, 103 + i, 98 + i, 101 + i, k.get("v", 5)) for i in range(n)]


def size(png):
    return Image.open(io.BytesIO(png)).size


def test_every_renderer_fills_the_frame():
    tiles = [("BTC", 9, -13.9), ("ETH", 5, -12.3), ("UNLISTED", 1, 2.0)]
    bars = [(T0 + timedelta(minutes=i), 1e6 * i, 2e6) for i in range(20)]
    for png in (V.candles(rows(), name="x", interval="5m", venue="v"), V.heatmap(tiles, title="t", note="n"),
                V.liquidations(bars, title="t", note="n"), V.photo(Image.new("RGB", (2000, 1500), (90, 120, 160)), "Photo: A / B (CC0)"),
                V.logo_card(Image.new("RGBA", (400, 100), (0, 0, 200, 255)), bg=(255, 255, 255))):
        assert size(png) == (V.W, V.H)


def test_impossible_market_data_is_refused_not_drawn():
    bad = rows()
    bad[3] = V.Candle(bad[3].t, 100, 99, 98, 101, 1)  # the high is under the close
    with pytest.raises(V.VisualError):
        V.candles(bad, name="x", interval="5m", venue="v")
    with pytest.raises(V.VisualError):
        V.candles(list(reversed(rows())), name="x", interval="5m", venue="v")
    with pytest.raises(V.VisualError):
        V.heatmap([("A", 0, 1.0), ("B", 1, 1.0)], title="t", note="n")
    with pytest.raises(V.VisualError):
        V.liquidations([(T0, -1, 0), (T0, 1, 0)], title="t", note="n")


def test_treemap_areas_follow_the_weights_and_stay_inside():
    vals = [50, 20, 15, 10, 5]
    got = V._treemap([float(v) for v in vals], 0, 0, 1000, 600)
    for v, (x, y, w, h) in zip(vals, got):
        assert w * h == pytest.approx(v / 100 * 600_000, rel=1e-6)
        assert x >= -1e-6 and y >= -1e-6 and x + w <= 1000 + 1e-6 and y + h <= 600 + 1e-6


def test_heat_colour_has_the_sign_of_the_move():
    r, g, _ = V.heat(-10, 10)
    assert r > g
    r, g, _ = V.heat(10, 10)
    assert g > r
