"""Owner, 2026-12-01 (URGENT): the old black-and-green headline poster went out on Telegram message 252 ("Israeli settlers target
churches in attacks on Palestinian villages") after the visual editor had chosen text only: the branded-card fallback (2026-11-24, on by
default) drew it. Removed from every path; no relevant, licensed, verified photograph -> text only. The story itself passed the
markets-channel filter because its summary said "West Bank" ("bank" counted as a market word)."""

from __future__ import annotations

import importlib
import pathlib
from datetime import datetime, timezone
from typing import Any

import pytest

from app.models.newsdesk import NdEvent
from app.newsdesk import tgformat
from tests.test_newsdesk_breaking_e2e import live  # noqa: F401 - the fixture

APP = pathlib.Path(__file__).resolve().parents[1] / "app"
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("module", ["app.newsdesk.card", "app.newsdesk.newscard"])
def test_the_headline_poster_code_is_gone(module: str) -> None:
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module)


def test_no_publishing_path_draws_a_headline_poster() -> None:
    banned = ("newscard", "card.render(", "import brief, card", "card_fallback", '"branded card"', '_template("outage"')
    hits = [f"{p.relative_to(APP)}: {b}" for p in APP.rglob("*.py") for b in banned if b in p.read_text(encoding="utf-8")]
    assert hits == []


def _ev(headline: str, summary: str, category: str = "politics") -> NdEvent:
    return NdEvent(key="k", kind="news", title=headline, headline=headline, summary=summary, topic="world", category=category, status="released",
                   virality=50.0, label="", parts={}, evidence="two outlets", facts={"major": "significant (score 61)"}, sources=[], first_seen=NOW)


def test_message_252_has_no_market_link() -> None:
    ev = _ev("Israeli settlers target churches in attacks on Palestinian villages",
             "US ambassador to Israel condemns attacks on churches in Taybeh and Aboud near Ramallah in the occupied West Bank.")  # production
    assert tgformat.market_link(ev) == ""  # "West Bank" is not a market (the 12-01 fix stands)
    assert tgformat.news_problem(None, ev, NOW) == ""  # owner 2026-12-03: in the channel's news scope (geopolitics) without a market link


@pytest.mark.parametrize("summary", [
    "Hamas and Israel agreed a prisoner exchange on Monday.",
    "An exchange of fire was reported along the border.",
    "The UN relief fund appealed for $40 million for refugees.",
    "A food bank in Gaza City ran out of flour.",
])
def test_place_names_and_non_financial_uses_are_not_market_links(summary: str) -> None:
    assert tgformat.market_link(_ev("Clashes continue in the region", summary)) == ""


@pytest.mark.parametrize("headline", [
    "Houthis strike tanker in the Red Sea as oil prices jump",
    "Bank of Japan raises rates for the first time since 1990",
    "West Bank violence: Israeli shekel falls 2% against the dollar",
    "US imposes new sanctions on Iranian oil exports",
])
def test_real_market_links_still_count(headline: str) -> None:
    assert tgformat.market_link(_ev(headline, "")) != ""


async def test_no_photo_and_no_article_preview_is_held_never_text_only(client: Any, db: Any, live: dict[str, Any],  # noqa: F811
                                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """The visual format with market-first not live (production today): no licensed photo and no working article preview used to hold
    the post for the owner (2026-11-23); 2026-12-01 it went as text only. Owner, 2026-12-04 (mandatory): no image, no publication: held."""
    from datetime import timedelta

    from sqlalchemy import select

    from app.config.settings import get_settings
    from app.newsdesk import events, network, photos, preview
    from app.newsdesk import telegram as lane
    from tests.test_newsdesk_breaking_e2e import BETWEEN, _both_report, _desk_tick
    from tests.test_newsdesk_wire_e2e import TextTg

    monkeypatch.setattr(network, "DEFAULT_STYLE", "wire")
    monkeypatch.setattr(events, "DEFAULT_SCHEDULE", "slots")
    monkeypatch.setattr(lane, "FORMAT", "visual")
    events._alerted.clear()

    async def nothing(*a: Any, **k: Any) -> Any:
        return []

    async def no_preview(*a: Any, **k: Any) -> Any:
        return None, []

    monkeypatch.setattr(photos, "discover", nothing)
    monkeypatch.setattr(preview, "first_working", no_preview)
    _both_report(live)
    await _desk_tick(db)
    ev = db.scalars(select(NdEvent).where(NdEvent.status == "released")).one()
    tg = TextTg()
    out = await lane.tick(db, get_settings(), tg, BETWEEN + timedelta(seconds=30))
    assert not out.get("sent") and tg.sent == [], out
    db.expire_all()
    ev = db.get(NdEvent, ev.id)
    assert ev.tg_status == "held" and ev.facts["visual"]["kind"] == "held" and "no picture" in (ev.tg_note or "")
