"""2026-12-04 feed recovery: parse_feed reads Atom and RSS 1.0 (RDF), not only RSS 2.0 (ten official feeds had returned 0 items since
11-29), and an official (tier 0) source's item is stored without a market keyword (no Fed, SEC, CFTC or White House Actions item had been
stored in 7 days while those feeds were live)."""

from datetime import timedelta, timezone

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.brand_manager.discovery import parse_feed
from app.db.base import utcnow
from app.models.newsdesk import NdStory
from app.newsdesk import engine
from tests.test_newsdesk import Web, rss

ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xml:lang="en-GB" xmlns="http://www.w3.org/2005/Atom">
  <id>tag:www.gov.uk,2005:/government/organisations/hm-treasury</id>
  <link rel="self" type="application/atom+xml" href="https://www.gov.uk/government/organisations/hm-treasury.atom"/>
  <title>HM Treasury - Activity on GOV.UK</title>
  <updated>2026-12-03T11:02:03Z</updated>
  <entry>
    <id>https://www.gov.uk/government/news/a#2026-12-03T11:02:03Z</id>
    <updated>2026-12-03T11:02:03Z</updated>
    <link rel="self" href="https://www.gov.uk/api/a.json"/>
    <link rel="alternate" type="text/html" href="https://www.gov.uk/government/news/a"/>
    <title>Chancellor sets out new fiscal rules</title>
    <summary>The Chancellor has &lt;b&gt;today&lt;/b&gt; set out the rules.</summary>
  </entry>
  <entry xml:lang="en">
    <title type="html">Bitcoin Optech Newsletter #433</title>
    <link href="https://bitcoinops.org/en/newsletters/2026/11/27/" rel="alternate" type="text/html"/>
    <published>2026-11-27T00:00:00+00:00</published>
    <updated>2026-11-28T00:00:00+00:00</updated>
    <content type="html">&lt;p&gt;This week's newsletter describes a vulnerability.&lt;/p&gt;</content>
  </entry>
  <entry><title>No link, skipped</title><updated>2026-12-03T11:02:03Z</updated></entry>
</feed>"""

RDF = """<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
 xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel rdf:about="https://www.rba.gov.au/rss/rss-cb-media-releases.xml">
  <title>Reserve Bank of Australia | Media Releases</title><link>https://www.rba.gov.au/rss/index.html</link>
  <items><rdf:Seq><rdf:li rdf:resource="https://www.rba.gov.au/media-releases/2026/mr-26-31.html"/></rdf:Seq></items>
  <dc:date>2026-11-06T10:45+11:00</dc:date>
</channel>
<item rdf:about="https://www.rba.gov.au/media-releases/2026/mr-26-31.html">
  <title>Designation of Prosegur Australia</title>
  <link>https://www.rba.gov.au/media-releases/2026/mr-26-31.html</link>
  <description>Media release number 2026-31.</description>
  <dc:date>2026-11-06T10:45+11:00</dc:date>
</item>
<item rdf:about="https://www.bankofcanada.ca/2026/12/finalists/"><title>Governor's Challenge finalists</title>
  <dc:date>2026-12-01</dc:date></item>
</rdf:RDF>"""

RSS2 = """<?xml version="1.0" encoding="utf-8" ?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>FRB</title>
<item>
  <title>Bowman, Modernizing Banking Supervision</title>
  <atom:link rel="self" href="https://example.test/self"/>
  <link><![CDATA[https://www.federalreserve.gov/newsevents/speech/bowman20261125a.htm]]></link>
  <description><![CDATA[Speech at the meeting]]></description>
  <pubDate><![CDATA[Wed, 25 Nov 2026 12:25:00 GMT]]></pubDate>
  <dc:date>2020-01-01T00:00:00Z</dc:date>
</item>
</channel></rss>"""


def test_atom_entries_are_read() -> None:
    items = parse_feed(ATOM, "HM Treasury")
    assert [i["title"] for i in items] == ["Chancellor sets out new fiscal rules", "Bitcoin Optech Newsletter #433"]
    first, second = items
    assert first["link"] == "https://www.gov.uk/government/news/a"  # rel="alternate", not the rel="self" link before it
    assert first["summary"] == "The Chancellor has today set out the rules."
    assert first["at"].isoformat() == "2026-12-03T11:02:03+00:00"
    assert second["link"] == "https://bitcoinops.org/en/newsletters/2026/11/27/"  # a link with no text, only href
    assert second["at"].isoformat() == "2026-11-27T00:00:00+00:00"  # published before updated
    assert second["summary"] == "This week's newsletter describes a vulnerability."
    assert all(i["source"] == "HM Treasury" for i in items)


def test_rss_1_rdf_items_are_read() -> None:
    items = parse_feed(RDF, "RBA")
    assert len(items) == 2
    rba, boc = items
    assert rba["title"] == "Designation of Prosegur Australia"
    assert rba["link"] == "https://www.rba.gov.au/media-releases/2026/mr-26-31.html"
    assert rba["summary"] == "Media release number 2026-31."
    assert rba["at"].astimezone(timezone.utc).isoformat() == "2026-11-05T23:45:00+00:00"
    assert boc["link"] == "https://www.bankofcanada.ca/2026/12/finalists/"  # no <link>: the rdf:about address
    assert boc["at"].isoformat() == "2026-12-01T00:00:00+00:00"  # a bare date counts as UTC


def test_rss_2_still_reads_as_before() -> None:
    (item,) = parse_feed(RSS2, "Fed Speeches")
    assert item["title"] == "Bowman, Modernizing Banking Supervision"
    assert item["link"] == "https://www.federalreserve.gov/newsevents/speech/bowman20261125a.htm"
    assert item["summary"] == "Speech at the meeting"
    assert item["at"].isoformat() == "2026-11-25T12:25:00+00:00"  # pubDate wins over dc:date


def test_bad_input_is_still_refused() -> None:
    assert parse_feed("not xml", "x") == []
    assert parse_feed('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>', "x") == []


OFFICIAL = {"name": "Federal Reserve", "url": "https://fed.test/press.xml", "tier": 0, "category": "economics"}
OFFICIAL_NO_CATEGORY = {"name": "SEC", "url": "https://sec.test/press.rss", "tier": 0, "category": None}
OUTLET = {"name": "Some Outlet", "url": "https://outlet.test/rss", "tier": 1, "category": "economics"}
DULL = "Board announces approval of application by Example Holdings"


@pytest.mark.asyncio
async def test_an_official_item_without_a_market_keyword_is_stored(db: Session) -> None:
    now = utcnow()
    s = engine.settings_row(db)
    s.feeds = [OFFICIAL, OFFICIAL_NO_CATEGORY, OUTLET]
    s.state = {"extra_feeds": False}
    web = Web()
    web.feeds[OFFICIAL["url"]] = rss([(DULL, "https://fed.test/a", now - timedelta(minutes=30))])
    web.feeds[OFFICIAL_NO_CATEGORY["url"]] = rss([("Commission names new director of examinations", "https://sec.test/b", now - timedelta(minutes=20))])
    web.feeds[OUTLET["url"]] = rss([(DULL, "https://outlet.test/c", now - timedelta(minutes=10))])
    async with httpx.AsyncClient(transport=web.transport) as client:
        out = await engine.collect(db, s, client, now)
    rows = {r.link: r for r in db.scalars(select(NdStory))}
    assert rows["https://fed.test/a"].category == "economics" and rows["https://fed.test/a"].tier == 0
    assert rows["https://sec.test/b"].category == "economics"  # no feed category: economics
    assert "https://outlet.test/c" not in rows  # a newsroom's item still needs a market keyword
    assert out["new_stories"] == 2


def test_official_source_is_tier_zero_only() -> None:
    assert engine.official_source(OFFICIAL)
    assert not engine.official_source(OUTLET)
    assert not engine.official_source({"name": "x"})
    assert not engine.official_source({"tier": "nonsense"})
