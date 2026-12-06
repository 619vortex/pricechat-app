"""Recovery batch 7 (owner QA 2026-12-04): the defects the 7-day replay found in editorial selection, freshness and pictures."""
from datetime import datetime, timedelta, timezone

import pytest

from app.newsdesk import editorial, emblems, importance, network, photography, quality

BUFFETT = [
    "Warren Buffett, the billionaire sage of investing, dies at 96",
    "Warren Buffett, legendary investor and Berkshire Hathaway chairman, dies at 96",
    "Warren Buffett, the Oracle of Omaha, has died at age 96",
]


@pytest.mark.parametrize("title", BUFFETT)
def test_an_aside_after_a_name_is_not_a_round_up(title):
    assert not quality.is_roundup(title)
    assert importance.judge(title, outlets=3).tier != importance.NOISE


def test_a_real_round_up_is_still_one():
    assert quality.is_roundup("Bitcoin slides to two-week low, Nvidia earnings beat estimates, Oil jumps on Iran supply fears")


def test_trump_backed_is_a_description_not_a_plan():
    d = importance.judge("Donald Trump-backed WLFI loses nearly half a billion dollars as USD1 breaks peg", outlets=2)
    assert d.tier in (importance.SIGNIFICANT, importance.MAJOR), d


def test_a_yield_rising_past_a_level_crosses_it():
    assert importance._hard("US 10-Year Yield Rises Past 5% for First Time Since 2007")[1] == "a market threshold"


@pytest.mark.parametrize("title", ["Bitcoin hits 34-month low after AI encryption call", "Bitcoin at two-year low over AI encryption fears"])
def test_a_multi_year_low_on_a_major_asset_is_an_event(title):
    assert importance._hard(title)[1] == "a market threshold"


def test_a_move_explained_by_a_statement_is_still_the_move():
    s = importance.structure("Bitcoin Plunges 10% as NSA, Big Tech Urge Quantum-Proof Encryption")
    assert not s.claimed
    assert importance.judge("Bitcoin Plunges 10% as NSA, Big Tech Urge Quantum-Proof Encryption", outlets=2).tier != importance.NOISE


def test_no_threat_to_the_environment_is_not_a_plan_for_thursday():
    src = ("Five reported dead in serious incident at Russian nuclear centre. Officials said there was no threat to the environment or "
           "public. A serious emergency incident occurred on Thursday at the site.")
    friday = datetime(2026, 12, 4, 9, tzinfo=timezone.utc)
    assert network.future_as_done("Five reported dead in serious incident at Russian nuclear centre", src, friday) == ""


def test_a_listing_set_for_tomorrow_is_still_caught():
    wed = datetime(2026, 12, 2, 9, tzinfo=timezone.utc)
    assert network.future_as_done("Superplanet debuts on Nasdaq", "Superplanet is set to debut on Nasdaq on Thursday.", wed)


def _cov(eid, subjects, typ="news", hours=3):
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    return editorial.Covered(event_id=eid, at=now - timedelta(hours=hours), sig={"subjects": subjects, "type": typ, "event": eid}), now


def test_one_shared_ordinary_word_is_not_the_same_story():
    c, now = _cov(1571, ["buffett", "warren"])
    v = editorial.judge({"subjects": ["nvidia", "trump", "warren"], "type": "news", "event": 1664}, [c], now)
    assert v.ok, v


def test_two_shared_names_are_still_the_same_story():
    c, now = _cov(1571, ["buffett", "warren"])
    v = editorial.judge({"subjects": ["buffett", "warren", "berkshire"], "type": "news", "event": 1700}, [c], now)
    assert not v.ok


def test_a_hack_follow_up_on_one_company_is_still_a_repeat():
    c, now = _cov(1, ["bybit"], typ="incident")
    assert not editorial.judge({"subjects": ["bybit"], "type": "incident", "event": 2}, [c], now).ok


def test_an_outlook_is_not_microsoft():
    s = photography.subject_of("Salesforce slides 13% on weak revenue outlook")
    assert s is None or s.key != "microsoft"


def test_the_country_that_kills_is_not_where_it_happened():
    e = emblems.choose("Russia kills Ukrainian civilians in shopping mall and opera attacks", event_class="conflict")
    assert e is None or "Russia" not in e.name


def test_a_company_story_takes_no_flag_from_background_in_its_summary():
    e = emblems.choose("Norse Atlantic files for bankruptcy", "The airline blamed fuel costs since the war in Iran.")
    assert e is None or "Iran" not in e.name


def test_a_released_story_is_not_delivered_once_it_is_hours_old():
    from types import SimpleNamespace

    from app.newsdesk import events

    now = datetime(2026, 12, 4, 17, 5, tzinfo=timezone.utc)
    old = SimpleNamespace(kind="news", facts={"first_reported_at": (now - timedelta(minutes=701)).isoformat()}, first_seen=now, headline="",
                          title="Iran claims sea mines struck oil tankers in Strait of Hormuz", topic="", sources=[])
    assert "no longer news" in events.too_old_to_deliver(old, now)
    fresh = SimpleNamespace(**{**old.__dict__, "facts": {"first_reported_at": (now - timedelta(minutes=50)).isoformat()}})
    assert events.too_old_to_deliver(fresh, now) == ""
    market = SimpleNamespace(**{**old.__dict__, "kind": "market"})
    assert events.too_old_to_deliver(market, now) == ""
