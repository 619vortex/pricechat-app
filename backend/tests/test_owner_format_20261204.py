"""Owner, 2026-12-04 (second message): "Approve the described visual format. Before deployment: keep the local AI writer ... Fix headline
accuracy using source facts, event dates and publication dates. Retry incorrect headlines, then skip if necessary. Allow straightforward
factual headlines ... Add a reusable library of permitted flags, company logos, public-domain photos and maps. Build a simple factual
headline fallback for when the GPU is offline. Preserve source attribution where required, without displaying large article previews."
"""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from typing import Any

import httpx
import pytest
from PIL import Image

from app.newsdesk import clean, emblems, network

WED = datetime(2026, 12, 2, 16, tzinfo=timezone.utc)
THU = datetime(2026, 12, 3, 16, tzinfo=timezone.utc)


def _ev(title: str, summary: str = "", when: datetime = WED, **kw: Any) -> Any:
    return NS(kind="news", title=title, headline="", summary=summary, facts=kw.pop("facts", {}), released_at=when, created_at=None, label="",
              slot="slot", id=1, sources=[], **kw)


# --- the caption: headline, the source, @thepricechat ------------------------------------------------------------------------

def test_telegram_caption_is_the_headline_then_the_linked_source_and_the_handle() -> None:
    c = NS(headline="Microsoft Outlook outage could cost up to $500M in credits")
    links = [NS(kind="article", name="Bloomberg", url="https://www.bloomberg.com/a"), NS(kind="article", name="CNBC", url="https://cnbc.com/b")]
    html, plain, checked = clean.headline_caption(c, links)
    head, footer = html.split("\n\n")
    assert head == "Microsoft Outlook outage could cost up to $500M in credits"
    assert footer == '<a href="https://www.bloomberg.com/a">Bloomberg</a> · <a href="https://t.me/thepricechat">@thepricechat</a>'
    assert "CNBC" not in html  # one source, one short line
    assert plain.endswith("Source: Bloomberg · @thepricechat") and checked.endswith("Source: Bloomberg")


def test_x_names_the_source_without_a_link_so_no_article_card_is_drawn() -> None:
    c = NS(headline="Bitcoin drops 23% in November as US spot funds bleed $6.2B")
    x = clean.headline_x(c, [NS(kind="article", name="Unchained", url="https://unchainedcrypto.com/x")])
    assert x == "Bitcoin drops 23% in November as US spot funds bleed $6.2B\n\nSource: Unchained"
    assert "http" not in x


def test_a_label_is_bold_and_only_earned_by_a_fresh_breaking_post() -> None:
    c = NS(headline="Exchange halts withdrawals")
    html, _, _ = clean.headline_caption(c, [], prefix="BREAKING:")
    assert html.startswith("<b>BREAKING:</b> Exchange halts withdrawals")
    slot = NS(facts={}, kind="news", label="\U0001f6a8 BREAKING", slot="slot")
    assert clean.prefix_for(slot) == ""


# --- accuracy: figures keep their limits, what is to come stays to come ----------------------------------------------------

@pytest.mark.parametrize("headline,ok", [
    ("Iran threatens oil infrastructure, sending crude up 5%", False),
    ("Iran threat sends crude nearly 5% higher", True),
    ("Crude climbs nearly 5% as Iran threatens oil infrastructure", True),  # the outlet's own words are fine: they are accurate
])
def test_a_figure_keeps_its_limit(headline: str, ok: bool) -> None:
    ev = _ev("Crude climbs nearly 5% as Iran threatens oil infrastructure across Persian Gulf")
    assert (network.headline_problems(headline, ev, []) == []) is ok


def test_up_to_needs_a_hedge_and_more_than_100_dead_stays_more_than() -> None:
    assert clean.dropped_qualifier("Outage costs Microsoft $500M", "Microsoft Outlook outage seen costing up to $500M")
    assert not clean.dropped_qualifier("Outage could cost Microsoft $500M", "Microsoft Outlook outage seen costing up to $500M")
    assert clean.dropped_qualifier("100 dead off West Africa", "More than 100 people died off West Africa")
    assert not clean.dropped_qualifier("Over 100 dead off West Africa", "More than 100 people died off West Africa")


def test_a_listing_still_to_come_is_never_written_as_done_until_its_day() -> None:
    summary = "Superplanet starts trading on Nasdaq as SUPA on Thursday with 2,155 bitcoin, no debt."
    title = "Metaplanet's Superplanet to Hit Nasdaq Thursday With 2,155 Bitcoin on Its Books"
    assert network.headline_problems("Superplanet debuts on Nasdaq with 2,155 BTC", _ev(title, summary, WED), [])
    assert not network.headline_problems("Superplanet set to list on Nasdaq Thursday with 2,155 BTC", _ev(title, summary, WED), [])
    assert not network.headline_problems("Superplanet debuts on Nasdaq with 2,155 BTC", _ev(title, summary, THU), [])  # Thursday itself


def test_resembling_the_outlet_is_never_a_reason_to_skip() -> None:
    title = "Cerebras stock soars 19% on Nvidia AI inference partnership"
    assert network.headline_problems("Cerebras shares jump 19% after Nvidia partnership", _ev(title), []) == []
    assert network.headline_problems(title, _ev(title), []) == []
    assert not hasattr(clean, "copied_headline")


def test_the_writer_is_told_when_the_post_goes_out_and_when_the_reporting_was_published() -> None:
    ev = _ev("Superplanet to hit Nasdaq Thursday", "It starts trading on Thursday.", facts={"published_at": "2026-12-02T09:15:00+00:00"})
    told = network.reporting(ev, [])
    assert "This post goes out on Wednesday 02 December 2026, 16:00 UTC" in told
    assert "published 2026-12-02 09:15 UTC" in told
    assert "never write it as done" in network.MODEL_PROMPT


def test_a_feed_footer_is_not_reporting() -> None:
    ev = _ev("Bitcoin rebound on thin ice", "Bitcoin fell about 23% in November. The post Spot Bitcoin ETFs Bleed a Record Sum appeared first on Unchained .")
    assert "appeared first" not in network.reporting(ev, [])


# --- the GPU PC offline: a simple factual headline -------------------------------------------------------------------------

def test_with_no_local_or_model_copy_the_desk_writes_a_factual_sentence_case_headline() -> None:
    ev = _ev("Metaplanet’s Superplanet to Hit Nasdaq Thursday With 2,155 Bitcoin on Its Books",
             "Metaplanet has closed its 2,100 BTC investment in Super League, which is now Superplanet and starts trading on Nasdaq as SUPA on "
             "Thursday with 2,155 bitcoin, no debt.")
    c = network.desk_copy(ev)
    assert c.headline.startswith("Metaplanet’s Superplanet to hit Nasdaq Thursday with 2,155")
    assert network.headline_problems(c.headline, ev, []) == []


async def test_a_refused_local_draft_falls_back_to_the_desks_factual_headline() -> None:
    ev = _ev("Metaplanet’s Superplanet to Hit Nasdaq Thursday With 2,155 Bitcoin on Its Books",
             "Superplanet starts trading on Nasdaq as SUPA on Thursday with 2,155 bitcoin, no debt.",
             facts={"local_copy": {"headline": "Superplanet debuts on Nasdaq with 2,155 BTC"}})
    c = await network._write(None, ev, [])
    assert c.writer != "local"
    assert "debuts" not in c.headline and "Thursday" in c.headline
    assert any("still to come" in r for r in c.rejected)


# --- the emblem library ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,kind,name", [
    ("FAA chief tells US lawmakers ground stop caused by bad installation", "seal", "the FAA"),
    ("Senate Democrats move to curb Iran war funds", "seal", "the Senate"),
    ("Trump-backed World Liberty faces OCC review over USD1 depeg", "seal", "the OCC"),
    ("Binance uses bitcoin to serve North Korean hackers", "logo", "Binance"),
    ("Russia strikes key Ukrainian bridge in major daytime attack", "map", "Ukraine"),
    ("Russian attack hits UK ambassador's residence in Kyiv", "map", "Ukraine"),
    ("Migrant boat from Senegal capsizes off Mauritania, killing at least 10", "map", "Mauritania"),
    ("Ukraine drones hit Russian refinery, sparking a blaze", "map", "Russia"),
    ("Japan's parliament approves stimulus package", "flag", "Japan"),
    ("RUSSIA POUNDS UKRAINE WITH WAVES OF DRONES, KILLS AT LEAST 17", "map", "Ukraine"),
])
def test_the_emblem_is_the_thing_the_story_is_about(text: str, kind: str, name: str) -> None:
    e = emblems.choose(text)
    assert e is not None and (e.kind, e.name) == (kind, name)


def test_no_emblem_when_the_story_names_nothing_in_the_library() -> None:
    assert emblems.choose("Bitcoin targets $100K as traders pile in") is None


def test_every_library_file_is_a_commons_file_title() -> None:
    for e in (*emblems.FLAGS, *emblems.MAPS, *emblems.ORGS, *emblems.LOGOS):
        assert e.file.startswith("File:") and e.kind in emblems.KIND_LABEL


def _commons(licence: str, restrictions: str = "") -> httpx.MockTransport:
    buf = io.BytesIO()
    Image.new("RGB", (900, 600), (0, 90, 60)).save(buf, "PNG")

    def handler(request: httpx.Request) -> httpx.Response:
        if "api.php" in str(request.url):
            page = {"title": "File:Flag of Senegal.svg", "imageinfo": [{
                "thumburl": "https://upload.wikimedia.org/flag.png", "descriptionurl": "https://commons.wikimedia.org/wiki/File:Flag_of_Senegal.svg",
                "width": 900, "height": 600, "mime": "image/svg+xml",
                "extmetadata": {"LicenseShortName": {"value": licence}, "Artist": {"value": "Someone"}, "Restrictions": {"value": restrictions}}}]}
            return httpx.Response(200, json={"query": {"pages": {"1": page}}})
        return httpx.Response(200, content=buf.getvalue(), headers={"content-type": "image/png"})
    return httpx.MockTransport(handler)


@pytest.mark.real_emblem
async def test_an_emblem_is_drawn_whole_in_the_frame_with_its_credit() -> None:
    emblems._cache.clear()
    e = emblems.choose("Senegal's president announces a new cabinet")
    got = await emblems.picture(e, "telegram", transport=_commons("Public domain"))
    assert got is not None
    data, meta = got
    img = Image.open(io.BytesIO(data))
    assert img.size == (1280, 1024)
    assert meta["layout"] == "emblem" and meta["kind"] == "photo" and meta["library"] == "emblem:flag:Senegal"
    assert meta["credit_line"] == "Flag: Wikimedia Commons (public domain)"


@pytest.mark.real_emblem
async def test_an_emblem_whose_licence_no_longer_passes_is_never_used() -> None:
    emblems._cache.clear()
    e = emblems.choose("Senegal's president announces a new cabinet")
    assert await emblems.picture(e, "telegram", transport=_commons("All rights reserved")) is None
    emblems._cache.clear()
    assert await emblems.picture(e, "telegram", transport=_commons("Public domain", "trademarked")) is None
    emblems._cache.clear()


@pytest.mark.real_emblem
async def test_a_war_story_without_an_event_photo_gets_the_map_of_where_it_happened(monkeypatch: pytest.MonkeyPatch) -> None:
    """Before 2026-12-04 such a story went without a picture, and so was skipped: now the locator map of the place it happened."""
    from app.newsdesk import photos
    from tests.test_newsdesk_visual_editor_20261119 import AT, KNESSET, ev, photo_like

    async def discover(client: Any, queries: list[str], terms: list[str], **kw: Any) -> list[Any]:
        return [KNESSET]  # the Knesset is not the strike: refused

    async def fetch(client: Any, p: Any, min_width: int = 0, colour: bool = True) -> Image.Image:
        return photo_like()

    monkeypatch.setattr(photos, "discover", discover)
    monkeypatch.setattr(photos, "fetch", fetch)
    emblems._cache.clear()
    data, meta = await clean.picture(ev("Israeli air strike kills senior Hamas commander in Gaza"), now=AT, transport=_commons("Public domain"))
    emblems._cache.clear()
    assert data and meta["layout"] == "emblem" and meta["emblem"] == "map" and meta["subject"] == "Palestine"


@pytest.mark.parametrize(("a", "b", "same"), [
    ("Five reported dead in serious incident at Russian nuclear centre", "Emergency at Russian nuclear research center kills 5", True),  # TG 280/281
    ("Bus crash kills 10 in India", "Ten killed as bus plunges into gorge in India", True),
    ("Russian strike kills 5 in Kharkiv apartment block", "Five dead as Russian drones hit Odesa port", False),
    ("Earthquake kills 12 in eastern Turkey", "Flooding kills 12 in Turkey's Black Sea region", False),
])
def test_one_deadly_incident_told_in_other_words_is_one_story(a: str, b: str, same: bool) -> None:
    from app.newsdesk import quality

    assert quality.same_toll(a, b) is same and quality.same_incident(a, b, 0.5) is same
    assert quality.same_incident(a, b, 72) is False or not same  # two days later it may be a new development


@pytest.mark.parametrize(("headline", "where"), [
    ("Journalists identify one of the pilots killed in Ukraine's drone attack on the port of Ust-Luga", None),  # QA 12-04: was Ukraine
    ("Russia's gasoline output fell by a quarter in November as Ukrainian drone attacks bring back shortages", "Russia"),  # QA 12-04
    ("Russia strikes key Ukrainian bridge", "Ukraine"),
    ("Ukraine's drone attack on Russia's Ryazan refinery sparks fire", "Russia"),
    ("Iran launches drone attacks against US military base in Bahrain", "Bahrain"),
    ("Israel strikes Lebanon", "Lebanon"),
    ("Boat capsizes off Mauritania, killing 40 migrants from Senegal", "Mauritania"),
])
def test_the_map_shows_where_it_happened_never_the_country_acting(headline: str, where: str | None) -> None:
    e = emblems.choose(headline, "", event_class="conflict")
    assert (e.name if e is not None else None) == where


def test_freshness_counts_from_the_first_report_not_the_newest_article() -> None:
    """QA 2026-12-04: post 281 (Sarov) was JUST IN at 09:28 from NBC's 09:18 article, but The Moscow Times had it at 07:42."""
    from types import SimpleNamespace

    from app.newsdesk import events, wire

    now = datetime(2026, 12, 4, 9, 28, tzinfo=timezone.utc)
    nbc = SimpleNamespace(published_at=datetime(2026, 12, 4, 9, 18, tzinfo=timezone.utc))
    mt = SimpleNamespace(published_at=datetime(2026, 12, 4, 7, 42, tzinfo=timezone.utc))
    old = SimpleNamespace(published_at=datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc))  # 3 days earlier: another story
    first = events._first_report(nbc, [mt, old], now)
    assert first == "2026-12-04T07:42:00+00:00"
    ev = SimpleNamespace(facts={"published_at": "2026-12-04T09:18:00+00:00", "first_reported_at": first}, first_seen=now, released_at=now)
    assert round(events._age(ev, now)) == 106 and round(wire.age_at_release(ev)) == 106


@pytest.mark.parametrize(("headline", "worth"), [
    ("Billionaire investor Warren Buffett dies at 96", True),  # QA 12-04: 16 outlets, never posted ("not market chaos")
    ("United Fidelity Bank fails in biggest US bank collapse since 2024", True),
    ("Regulators seize United Fidelity Bank", True),
    ("10-year crosses the 5% line on a busy day for data and crude", True),
    ("Iran's currency hits grim new milestone of 3 million rials to the dollar", True),
    ("A look at Warren Buffett's legacy as he dies at age 96", False),  # a feature
    ("Five lessons for investors from Buffett", False),
    ("Taylor Swift's cat dies", False),
    ("Hippo escapes zoo in Kenya", False),
])
def test_broad_significance_replaces_the_market_chaos_filter(headline: str, worth: bool) -> None:
    from types import SimpleNamespace

    from app.newsdesk import events

    story = SimpleNamespace(title=headline, summary="", tier=1)
    assert (events._broad_significance(story, outlets=3, official=False) is not None) is worth


@pytest.mark.parametrize(("title", "refused"), [
    ("MIDDLE EAST LATEST: IRGC SAYS THREE OIL TANKERS HIT NAVAL MINES IN STRAIT OF HORMUZ", False),  # #1850 emptied the 12:00 UTC slot
    ("Ukraine war live: Russia strikes Kyiv overnight, killing four", False),
    ("Middle East latest", True),
    ("Podcast: what the Fed did", True),
])
def test_a_live_blog_label_in_front_of_one_event_is_that_event(title: str, refused: bool) -> None:
    from app.newsdesk import tgformat

    t = tgformat.live_event(title)
    assert (not t or bool(tgformat.ROUNDUP.search(t))) is refused


def test_a_slot_whose_story_telegram_refused_or_held_is_refilled() -> None:
    from types import SimpleNamespace

    from app.newsdesk import events

    assert events.refused_by_checks(SimpleNamespace(tg_status="held", x_status="dry_run"))  # QA 12-04: X posted it, the channel didn't
    assert events.refused_by_checks(SimpleNamespace(tg_status="skipped", x_status="pending"))
    assert not events.refused_by_checks(SimpleNamespace(tg_status="failed", x_status="skipped"))  # a fault: the next story would hit it too
    assert not events.refused_by_checks(SimpleNamespace(tg_status="delivered", x_status="skipped"))


def test_the_first_report_of_why_a_posted_move_happened_is_not_a_repeat() -> None:
    """QA 2026-12-04: on 12-03 seven reports of the cause of Bitcoin's fall were folded into post 265, a bare price alert."""
    from app.newsdesk import newsworthy

    alert = ["Bitcoin plunges 13.3% in 24 hours to $51,900."]
    assert newsworthy.explains_move("Bitcoin Plunges 10% as NSA, Big Tech Urge Quantum-Proof Encryption", alert)
    assert not newsworthy.explains_move("Bitcoin plunges 12% in 24 hours to $52,248", alert)  # the move again
    assert not newsworthy.explains_move("Bitcoin falls 5% on Thursday", alert)  # a day is not a cause
    assert not newsworthy.explains_move("Bitcoin crashes as quantum fears spread", ["Bitcoin plunges 10% as NSA warns on encryption"])  # told


@pytest.mark.parametrize(("title", "ok"), [
    ("Billionaire investor Warren Buffett dies at 96", True),
    ("United Fidelity Bank fails in biggest US bank collapse since 2024", True),
    ("Donald Trump-backed WLFI loses nearly half a billion dollars in market value as USD1 breaks peg", True),
    ("10-year crosses the 5% line on a busy day for data and crude", True),
    ("Iran's currency hits grim new milestone of 3 million rials to the dollar", True),
    ("IRGC says three oil tankers hit naval mines in Strait of Hormuz", True),
    ("Taylor Swift's cat dies", False),
    ("Russia launches first legal bitcoin trading on Moscow Exchange", False),
])
def test_the_why_care_gate_takes_the_stories_the_qa_found_missing(title: str, ok: bool) -> None:
    """QA 2026-12-04: each of these was refused as having "no concrete consequence" (or as diplomacy talk) by the last gate."""
    from app.newsdesk import newsworthy

    assert newsworthy.qualify(title, "", outlets=3).ok is ok


def test_the_channel_caption_is_one_headline_and_just_in_only_from_the_first_report() -> None:
    """Telegram 282 (12-04): a copied description under the headline, and JUST IN on a story first reported 115 minutes earlier."""
    from datetime import datetime, timedelta, timezone

    from app.models.newsdesk import NdEvent
    from app.newsdesk import tgformat

    now = datetime(2026, 12, 4, 13, 56, tzinfo=timezone.utc)
    head = "U.S. unexpectedly lost 6,000 jobs in November even as unemployment rate dropped to 4%"
    msg = {"headline": head, "summary": "The data isn't likely to sway the Fed from a 25-basis-point move next week, economists said."}
    old = NdEvent(key="j", kind="news", title=head, headline=head, first_seen=now - timedelta(minutes=18), sources=[{"name": "CoinDesk", "url": "https://x.example/a"}],
                  facts={"first_reported_at": (now - timedelta(minutes=115)).isoformat()})
    _, plain = tgformat.compose(msg, old, now)
    assert "sway the Fed" not in plain and not plain.startswith("JUST IN") and "@thepricechat" in plain
    assert "Source: CoinDesk" in plain and "https://" not in plain
    fresh = NdEvent(key="k", kind="news", title=head, headline=head, first_seen=now - timedelta(minutes=5),
                    facts={"first_reported_at": (now - timedelta(minutes=12)).isoformat()})
    assert tgformat.compose(msg, fresh, now)[1].startswith("JUST IN")


def test_a_preview_before_a_data_release_is_not_its_first_report() -> None:
    """Telegram 282 (12-04): the jobs report, out at 13:30 UTC and posted at 13:56, was dated 115 minutes old from an earlier preview."""
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app.newsdesk import events

    now = datetime(2026, 12, 4, 13, 50, tzinfo=timezone.utc)
    lead = SimpleNamespace(title="U.S. unexpectedly lost 6,000 jobs in November even as unemployment rate dropped to 4%",
                           published_at=datetime(2026, 12, 4, 13, 38, tzinfo=timezone.utc))
    preview = SimpleNamespace(title="November jobs report: economists expect 50,000 new jobs", published_at=datetime(2026, 12, 4, 11, 55, tzinfo=timezone.utc))
    same = SimpleNamespace(title="US economy sheds 6,000 jobs in November", published_at=datetime(2026, 12, 4, 13, 33, tzinfo=timezone.utc))
    assert events._first_report(lead, [preview, same], now) == same.published_at.isoformat()
