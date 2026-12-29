"""/cool, the Deep Dive (owner, 2026-12-22): the numbers, an AI brief, and the fact check that decides whether the brief is shown."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.tradingos import coolcmd
from app.tradingos.coolcmd import Brief

FACTS = {"asset": "$NVDA", "price": "134.09", "change_24h": "-7.2%", "expected_move_next_day": "±4.8%",
         "support": ["132.90"], "revenue": "$115.8 billion", "revenue_change_vs_year_ago": "up 103% on a year earlier",
         "insiders_sold_this_year": "$1.50B", "trend_strength": "ADX 35, a strong trend, sellers ahead (+DI 22 / −DI 30)"}


def brief(story: str, headline: str = "Strong company, weak chart", watch: str = "Watch 132.90.") -> Brief:
    return Brief(headline=headline, story=story, watch=watch)


def test_a_brief_quoting_the_facts_passes():
    assert coolcmd.check(brief("Revenue was $115.8 billion, up 103%, yet the stock fell 7.2% with ADX 35 and insiders sold $1.50B."), FACTS) is None


@pytest.mark.parametrize("story,why", [
    ("Revenue rose over 100% this year.", "a number not in the data (100)"),
    ("The price could reach 150 soon.", "a number not in the data (150)"),
    ("You should buy the dip at 132.90.", "advice or a price call"),
    ("The next target is 138.35.", "advice or a price call"),
])
def test_invented_numbers_advice_and_targets_are_withheld(story, why):
    assert coolcmd.check(brief(story), FACTS) == why


def test_timeframes_and_years_are_not_numbers_to_check():
    assert coolcmd.check(brief("On the 4H chart in 2026 the 10b5-1 sales were few; ADX 35."), FACTS) is None


class FakeBackend:
    name, paid = "router", False

    def __init__(self, drafts):
        self.drafts, self.prompts = list(drafts), []

    async def complete(self, call, run_id=None):
        self.prompts.append(call.prompt)
        return SimpleNamespace(text=self.drafts.pop(0).model_dump_json(), model="qwen-test", tokens_in=1, tokens_out=1)


def run_brief(monkeypatch, backend, why=None):
    from app.committee import llm

    async def choose(db, provider=None, gate=None, **k):
        return backend, why
    monkeypatch.setattr(llm, "choose", choose)
    return asyncio.run(coolcmd.write_brief(None, FACTS))


def test_a_failed_draft_gets_one_rewrite_told_what_was_wrong(monkeypatch):
    b = FakeBackend([brief("Revenue rose over 100%."), brief("Revenue rose 103% to $115.8 billion.")])
    got, note = run_brief(monkeypatch, b)
    assert got is not None and "103%" in got.story and note.startswith("AI brief by qwen-test")
    assert "rejected: it contained a number not in the data (100)" in b.prompts[1]


def test_two_failed_drafts_mean_no_brief_and_the_card_says_why(monkeypatch):
    got, note = run_brief(monkeypatch, FakeBackend([brief("Up 100%."), brief("Up 200%.")]))
    assert got is None and note == "the AI's brief was withheld: a number not in the data (200)"
    text = coolcmd.card("NVDA", "NVIDIA CORP", "<b>$NVDA</b>", {"rows": ["Insiders this year: sold $1.50B"]}, got, note)
    assert "🤖" not in text and "Insiders this year" in text and "withheld" in text


def test_no_model_means_the_numbers_only(monkeypatch):
    from app.committee import llm

    got, note = run_brief(monkeypatch, llm.Backend(), "no model backend available")
    assert got is None and note == "no AI model available right now (no model backend available)"


def test_only_the_owner_can_use_it_while_it_is_tested(monkeypatch):
    monkeypatch.setattr(coolcmd, "is_owner", lambda db, uid: uid == 1)
    client = SimpleNamespace()
    assert asyncio.run(coolcmd.command(None, client, 5, 2, ["NVDA"])) == coolcmd.NOT_YET
    assert asyncio.run(coolcmd.command(None, client, 5, 1, [])) == coolcmd.USAGE


def test_the_bot_routes_cool_and_limits_it():
    from app.tradingos import bot

    assert "/cool" in bot.PUBLIC and "/cool" in bot.THROTTLED and "/cool" not in bot.HELP
