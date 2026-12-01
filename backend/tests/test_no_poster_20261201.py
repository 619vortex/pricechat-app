"""Owner, 2026-12-01 (URGENT): the old black-and-green headline poster went out on Telegram message 252 ("Israeli settlers target
churches in attacks on Palestinian villages") after the visual editor had chosen text only: the branded-card fallback (2026-11-24, on by
default) drew it. Removed from every path; no relevant, licensed, verified photograph -> text only. The story itself passed the
markets-channel filter because its summary said "West Bank" ("bank" counted as a market word)."""

from __future__ import annotations

import importlib
import pathlib
from datetime import datetime, timezone

import pytest

from app.models.newsdesk import NdEvent
from app.newsdesk import tgformat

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
    assert tgformat.market_link(ev) == ""
    assert tgformat.news_problem(None, ev, NOW).startswith("no market link")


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
