"""Owner, 2026-12-04: "Restore professional image selection for Trending, Pulse and Findings using the existing image pipeline", with
"Verify that every published post actually displays a relevant image. A link alone does not qualify." and the mandatory NO IMAGE = NO
PUBLICATION.

One pipeline (app/newsdesk/lanepictures.for_story) for every lane: a V4 chart for a market move from Hyperliquid's own candles, else the
Visual Editor's licensed photograph, else held: an article's link preview never counts (owner, 2026-12-04). Nothing real is called here."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.newsdesk import lanepictures as lp
from app.newsdesk import preview, visual

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
PHOTO = b"\xff\xd8 licensed photo"


class Candles:
    """Hyperliquid's candleSnapshot, 15-minute closes from `start` to `end` along a straight line."""

    def __init__(self, first: float, last: float, n: int = 40) -> None:
        self.first, self.last, self.n = first, last, n
        self.asked: list[Any] = []

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        self.asked.append((coin, interval, start, end))
        step = (end - start).total_seconds() / max(1, self.n)
        out = []
        for i in range(self.n):
            t0 = start.timestamp() + i * step
            px = self.first + (self.last - self.first) * (i + 1) / self.n
            out.append({"t": int(t0 * 1000), "T": int((t0 + step) * 1000) - 1, "o": px, "c": px, "h": px, "l": px, "n": 5})
        return out


def _photo(monkeypatch: pytest.MonkeyPatch, image: bytes = PHOTO, seen: list[Any] | None = None) -> None:
    async def for_event(ev: Any, **kw: Any) -> tuple[bytes, dict[str, Any]]:
        if seen is not None:
            seen.append((ev.title, ev.summary, kw.get("platform"), kw.get("style"), (ev.facts or {}).get(visual.PIN_KEY)))
        if image:
            return image, {"kind": "photo", "credit_line": "Photo: Jane Doe / CC BY-SA 4.0", "url": "https://upload.wikimedia.org/x.jpg",
                           "library": "nvidia"}
        return b"", {"kind": "text", "why": "no photograph shows this story's subject"}

    monkeypatch.setattr(visual, "for_event", for_event)


def _preview(monkeypatch: pytest.MonkeyPatch, works: bool) -> list[Any]:
    looked: list[Any] = []

    async def first_working(urls: Any, transport: Any = None, **k: Any) -> Any:
        looked.append(list(urls))
        if works:
            return preview.Preview(urls[0], True, "", "https://www.bbc.co.uk/x.jpg", 1200, 675, "BBC", "x"), []
        return None, [preview.Preview(urls[0], False, "the article offers no preview picture")]

    monkeypatch.setattr(preview, "first_working", first_working)
    return looked


# --- what counts as a market move ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("title,want", [
    ("Bitcoin plunges 12% as quantum encryption fears spread", ("BTC", False)),
    ("Gold climbs to a record as the dollar slides", ("GOLD", True)),
    ("Nvidia shares tumble after Senate hearing", ("NVDA", False)),
    ("Oil prices jump 4% after tanker attack", ("WTI", True)),
    ("Senate grills Jensen Huang over chip exports", None),  # no move: a photo of the person, never a chart
    ("Exchange regulators in Asia warn retail investors as bitcoin slips", None),  # bitcoin is not the subject
    ("India's central bank raises rates by 50 basis points", None),
])
def test_a_move_is_the_instrument_as_the_subject_with_a_move_verb(title: str, want: Any) -> None:
    assert lp.move_of(title) == want


# --- the V4 chart ------------------------------------------------------------------------------------------------------------------------


def test_a_move_gets_the_v4_card_from_hyperliquid_candles() -> None:
    r = Candles(60000.0, 52300.0)
    got = lp.chart("BTC", False, NOW, reader=r)
    assert got is not None
    png, meta = got
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and meta["kind"] == "chart" and meta["layout"] == "move" and meta["pct"] < -12
    assert r.asked[0][0] == "BTC" and r.asked[0][1] == "15m" and r.asked[0][3] - r.asked[0][2] == timedelta(hours=24)


def test_no_chart_that_contradicts_the_words() -> None:
    """The headline says it fell; Hyperliquid shows it rose over the window: no chart (the story's photograph instead)."""
    assert lp.chart("BTC", False, NOW, reader=Candles(50000.0, 53000.0)) is None


def test_no_chart_from_too_few_candles_or_an_unknown_instrument() -> None:
    assert lp.chart("BTC", True, NOW, reader=Candles(1.0, 2.0, n=3)) is None
    assert lp.chart("DOGE", True, NOW, reader=Candles(1.0, 2.0)) is None


async def test_for_story_a_move_is_a_chart_before_any_photograph(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    _photo(monkeypatch, seen=seen)
    pic = await lp.for_story("Bitcoin plunges 12% in 24 hours", platform="x", now=NOW, reader=Candles(60000.0, 52300.0))
    assert pic.kind == "chart" and pic.image[:4] == b"\x89PNG" and "Hyperliquid" in pic.credit and seen == []


async def test_a_chart_that_does_not_fit_falls_back_to_the_photograph(monkeypatch: pytest.MonkeyPatch) -> None:
    _photo(monkeypatch)
    pic = await lp.for_story("Bitcoin plunges 12% in 24 hours", platform="x", now=NOW, reader=Candles(50000.0, 53000.0))
    assert pic.kind == "photo" and pic.image == PHOTO


# --- photographs, previews, holds -----------------------------------------------------------------------------------------------------


async def test_a_story_gets_the_visual_editors_licensed_photograph(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    _photo(monkeypatch, seen=seen)
    pic = await lp.for_story("Senate grills Jensen Huang over chip exports", "Nvidia's chief", [{"name": "Reuters", "url": "https://reuters.test/1"}],
                             "stocks", platform="telegram", now=NOW, pin={"pinned": None, "rejected": ["https://upload.wikimedia.org/old.jpg"]})
    assert pic.ok and pic.kind == "photo" and pic.credit.startswith("Photo:") and pic.preview == ""
    title, summary, platform, style, pin = seen[0]
    assert (title, summary, platform, style) == ("Senate grills Jensen Huang over chip exports", "Nvidia's chief", "telegram", "clean")
    assert pin["rejected"] == ["https://upload.wikimedia.org/old.jpg"]  # the owner's Regenerate choice reaches the Visual Editor


async def test_telegram_never_falls_back_to_the_articles_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    """Owner, 2026-12-04: "Article previews are NOT acceptable as images." A working article preview is not even looked at: held."""
    _photo(monkeypatch, b"")
    looked = _preview(monkeypatch, True)
    pic = await lp.for_story("Syria's navy chief killed during Saudi exercise", sources=[{"name": "BBC", "url": "https://www.bbc.co.uk/news/1"}],
                             platform="telegram", now=NOW)
    assert not pic.ok and pic.kind == "held" and pic.preview == "" and pic.image == b"" and looked == []
    assert "article previews are not pictures" in pic.why


async def test_on_x_a_link_alone_never_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    _photo(monkeypatch, b"")
    looked = _preview(monkeypatch, True)
    pic = await lp.for_story("Syria's navy chief killed during Saudi exercise", sources=[{"name": "BBC", "url": "https://www.bbc.co.uk/news/1"}],
                             platform="x", now=NOW)
    assert not pic.ok and pic.kind == "held" and "article previews are not pictures" in pic.why and looked == []


async def test_nothing_at_all_is_held_with_every_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    _photo(monkeypatch, b"")
    _preview(monkeypatch, False)
    pic = await lp.for_story("A story with no picture anywhere", sources=[{"name": "X", "url": "https://x.test/1"}], platform="telegram", now=NOW)
    assert not pic.ok and pic.kind == "held" and "no photograph" in pic.why and "no standalone picture to upload" in pic.why


async def test_the_picture_step_failing_is_a_hold_never_a_crash_and_nothing_is_stored(monkeypatch: pytest.MonkeyPatch, db: Any) -> None:
    from app.models.newsdesk import NdEvent

    async def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("Commons down")

    monkeypatch.setattr(visual, "for_event", boom)
    pic = await lp.for_story("Exchange halts withdrawals", platform="x", db=db, now=NOW)
    assert not pic.ok and "RuntimeError" in pic.why and db.query(NdEvent).count() == 0


async def test_simulate_writes_the_picture_and_sends_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    _photo(monkeypatch)
    kind, credit, where, why = await lp.simulate("Senate grills Jensen Huang over chip exports", platform="telegram", out_dir=str(tmp_path), now=NOW)
    assert kind == "photo" and credit.startswith("Photo:") and where.endswith("-photo.png") and open(where, "rb").read() == PHOTO
    _photo(monkeypatch, b"")
    _preview(monkeypatch, False)
    assert (await lp.simulate("Nothing to show", platform="x", now=NOW))[0:3] == ("held", "", "")


# --- the lanes ---------------------------------------------------------------------------------------------------------------------------


@pytest.mark.real_trending_picture  # conftest otherwise gives every trend a made-up photo
async def test_trending_uses_the_shared_pipeline_for_x(monkeypatch: pytest.MonkeyPatch, db: Any) -> None:
    from app.models.trending import TtPost
    from app.trending import engine

    asked: list[Any] = []

    async def for_story(title: str, summary: str = "", sources: Any = None, category: str = "news", facts: Any = None, **kw: Any) -> lp.LanePicture:
        asked.append((title, kw["platform"], sources))
        return lp.LanePicture(b"", "held", "", "", "no photograph; X needs an uploaded picture: a link alone does not count", {"kind": "held"})

    monkeypatch.setattr(lp, "for_story", for_story)
    post = TtPost(id=7, topic_id=1, category="crypto", status="queued", text="Bybaz halts withdrawals", sources=[{"name": "CoinDesk", "url": "https://coindesk.test/1"}],
                  checks=[], metrics={})
    image, meta = await engine.picture_for(db, post, None, NOW)
    assert image == b"" and "link alone" in meta["why"]
    assert asked == [("Bybaz halts withdrawals", "x", [{"name": "CoinDesk", "url": "https://coindesk.test/1"}])]


async def test_pulse_queues_with_the_pipelines_picture_and_approval_refuses_without_one(monkeypatch: pytest.MonkeyPatch, db: Any) -> None:
    from app.models.pulse import PlCandidate
    from app.pulse import draft

    _photo(monkeypatch)
    c = PlCandidate(id=3, key="manual:x", origin="manual", title="Senate grills Jensen Huang over chip exports", summary="", category="stocks",
                    sources=[], first_seen=NOW, last_seen=NOW)
    png, meta = await draft.fetch_picture("Nvidia's chief faced senators on chip exports.", c, now=NOW)
    assert png == PHOTO and meta["kind"] == "photo" and meta["subject"] == "nvidia" and meta["credit"].startswith("Photo:")
    _photo(monkeypatch, b"")
    _preview(monkeypatch, False)
    png, meta = await draft.fetch_picture("Nothing to show.", c, now=NOW)
    assert png is None and meta["kind"] == "held" and "preview" not in meta
    assert await draft.still_licensed({"kind": "chart", "instrument": "BTC"}) is False  # a chart is redrawn at approval, never reused


def _finding(kind: str = "unexplained", **facts: Any) -> Any:
    from app.models.findings import TmFinding

    return TmFinding(id=11, key="sig:x", kind=kind, subject=str(facts.get("asset") or "BTC"), headline="Bitcoin fell 4.1% in the last hour: no confirmed catalyst identified",
                     body="Bitcoin fell 4.1% in the last hour on Hyperliquid.", facts=facts, sources=["hyperliquid"])


def test_a_findings_own_move_is_its_chart_window() -> None:
    from app.terminal import findings

    at = NOW - timedelta(hours=2)
    got = findings.move_of(_finding(asset="BTC", pct=-4.1, window="1h", signal_at=at.isoformat()), NOW)
    assert got == ("BTC", False, at + timedelta(minutes=15), 3.0)
    assert findings.move_of(_finding("flow", asset="ETH", sides={"long": 1}), NOW) == ("ETH", None, NOW, 24.0)
    assert findings.move_of(_finding("narrative", asset="listings"), NOW) is None


async def test_a_finding_gets_its_v4_chart(monkeypatch: pytest.MonkeyPatch, db: Any) -> None:
    from app.terminal import findings

    seen: list[Any] = []
    _photo(monkeypatch, seen=seen)
    r = _finding(asset="BTC", pct=-4.1, window="1h", signal_at=(NOW - timedelta(hours=1)).isoformat())
    pic = await findings.picture(db, r, NOW, reader=Candles(64000.0, 61400.0))
    assert pic.kind == "chart" and pic.image[:4] == b"\x89PNG" and seen == []


async def test_a_finding_with_nothing_is_never_sent(monkeypatch: pytest.MonkeyPatch, db: Any) -> None:
    from app.terminal import findings

    _photo(monkeypatch, b"")
    r = _finding("narrative", asset="listings")
    r.headline = "Three exchanges list the same token within six hours"
    pic = await findings.picture(db, r, NOW, reader=Candles(1.0, 2.0))
    assert not pic.ok and pic.kind == "held"  # findings carry no article: no preview either


def test_no_drawn_poster_or_template_is_reachable_from_the_lane_pipeline() -> None:
    import inspect

    src = inspect.getsource(lp)
    for banned in ("graphic(", "artwork(", "design.card", "newscard", "illustration_for", "cinematic_for"):
        assert banned not in src


def test_the_module_never_downloads_and_reuploads_a_publishers_image() -> None:
    import inspect

    src = inspect.getsource(lp)
    assert "fetch_image" not in src and "download" not in src and "httpx" not in src  # Telegram shows the preview's picture itself
