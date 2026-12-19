"""Fixes from the 2026-12-01 production publishing audit (7 days of News Desk posts checked against their stored sources)."""

from __future__ import annotations

from app.newsdesk import checks, clean, newsworthy, preview, quality


def test_a_vehicle_crash_is_an_accident_not_a_market_crash_an_outage_or_a_war() -> None:
    cairo = "At least 30 killed as fuel tanker crash ignites large fire on Cairo highway"  # TG86 went out as "a market shock (crash)"
    drone = "FAA probes Amazon delivery drone crash in Michigan near Detroit"  # TG76 went out as "exceptional: FAA outage"
    for h in (cairo, drone):
        ev = newsworthy.event_of(h, "")
        assert ev.family == "accident" and ev.kin() == "disaster"
        assert not newsworthy.qualify(h, "").ok
    assert not newsworthy.exceptional(drone, outlets=2).ok
    # the real things still pass
    assert newsworthy.exceptional("FAA outage grounds flights across the US", outlets=2).ok
    assert newsworthy.event_of("Bitcoin crashes 12% as liquidations top $1 billion", "").family == "market"


def test_a_podcast_episode_title_listing_three_stories_is_a_round_up() -> None:
    t = "Iranian drone attack hits Kuwait, Hatta opens hydroelectric plant and Abu Dhabi menus to add calorie counts"  # TG94
    assert quality.is_roundup(t) and quality.is_roundup("BREAKING: " + t)
    # one story with two verbs, and Title Case headlines, are left alone
    assert not quality.is_roundup("Fed holds rates steady and signals two cuts next year")
    assert not quality.is_roundup("Apple Beats Estimates, Raises Guidance and Tim Cook Says China Grew")


def test_a_sentence_that_ends_mid_thought_never_goes_out() -> None:
    bad = "Vance says the strike was an attack both U.S. intelligence and Trump say did not.\n\nSource: CNA · @thepricechat"  # TG88
    assert checks.dangling(bad) == "say did not"
    r = checks.check_post(bad, source_text="an attack both U.S. intelligence and Trump say did not happen", source_names=["CNA"])
    assert not r.ok and any(c["check"] == "complete" and not c["passed"] for c in r.checks)
    for fine in ("Fed holds rates steady, Powell said.", "Bitcoin ETF outflows top $1B as investors cash in.", "Gold hits a record above $4,000."):
        assert checks.dangling(fine) == "", fine


def test_a_chief_executives_portrait_never_illustrates_a_charge_or_crime_story() -> None:
    assert clean.ACCUSATION.search("Saudi national charged in OpenAI bugging case")  # TG81 carried Sam Altman's portrait
    assert not clean.ACCUSATION.search("OpenAI launches a new model for developers")


def test_an_article_preview_must_tell_the_same_story() -> None:
    # TG85: a Tether-fees post showed Bitcoin Magazine's "Bithumb Hack Exposed Passports" preview
    assert not preview.same_story("Bithumb Hack Exposed Passports And Wallet Addresses", "Tether cuts fees on USDT transfers")
    assert preview.same_story("Tether slashes USDT transfer fees | Bitcoin Magazine", "Tether cuts fees on USDT transfers")
    assert preview.same_story("", "anything")
