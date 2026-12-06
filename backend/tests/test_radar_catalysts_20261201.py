"""Intelligence Radar R8, the Catalyst Radar (owner, 2026-12-01 overnight): an upcoming financial events calendar from official sources
(the Fed's FOMC calendar and the BEA's release dates, parsed from snapshots of the real pages taken 2026-12-01), regulatory and promised
deadlines from the claim tracker, dated exchange events, reported earnings dates; linked to narratives; expectations against outcomes."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.radar import RdCatalyst, RdClaim, RdItem, RdNarrative
from app.radar import catalysts
from tests.test_radar_claims_20261201 import closes, days
from tests.test_radar_memory_20261201 import NOW

FIX = Path(__file__).parent / "fixtures"
FOMC = (FIX / "official_fomc_20261201.html").read_text(encoding="utf-8")
BEA = json.loads((FIX / "official_bea_release_dates_20261201.json").read_text())
D = timezone.utc


def test_the_feds_calendar_is_read_as_published() -> None:
    f = catalysts.parse_fomc(FOMC)
    dates = [c["at"].date().isoformat() for c in f]
    assert dates[:8] == ["2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09"]
    dec = next(c for c in f if c["at"].date().isoformat() == "2026-12-09")
    assert dec["title"] == "FOMC decision (December 8-9, 2026) with projections" and dec["at"].hour == 19 and dec["official"]
    assert "2027-01-27" in dates and "2027-01-26" not in dates  # the 2028 note is not a 2027 meeting
    assert next(c for c in f if c["at"].year == 2028)["title"].endswith("(tentative)")
    assert next(c for c in f if c["at"].date().isoformat() == "2027-11-17")["title"].startswith("FOMC monetary policy strategy meeting")


def test_the_beas_market_moving_releases_only() -> None:
    b = catalysts.parse_bea(BEA)
    assert {c["title"] for c in b} == {"BEA: Gross Domestic Product", "BEA: Personal Income and Outlays", "BEA: U.S. International Trade in Goods and Services"}
    gdp = [c["at"] for c in b if c["title"] == "BEA: Gross Domestic Product" and c["at"].year == 2026]
    assert gdp[0] == datetime(2026, 1, 22, 13, 30, tzinfo=D) and all(c["official"] and c["source"] == "BEA" for c in b)


def _client() -> httpx.AsyncClient:
    def handler(r: httpx.Request) -> httpx.Response:
        if "federalreserve" in str(r.url):
            return httpx.Response(200, text=FOMC)
        if "bea.gov" in str(r.url):
            return httpx.Response(200, json=BEA)
        return httpx.Response(404)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_refresh_stores_the_official_calendar_and_says_which_sources_answered(db: Session) -> None:
    async def go() -> dict[str, Any]:
        async with _client() as c:
            return await catalysts.refresh(db, NOW, c)
    out = asyncio.run(go())
    assert out["sources"]["Federal Reserve"]["ok"] and out["sources"]["BEA"]["ok"] and out["stored"] > 0
    assert db.scalar(select(RdCatalyst).where(RdCatalyst.kind == "central_bank")).source == "Federal Reserve"

    def down(r: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    async def go2() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(down)) as c:
            return await catalysts.refresh(db, NOW, c)
    bad = asyncio.run(go2())
    assert not bad["sources"]["Federal Reserve"]["ok"] and "503" in bad["sources"]["Federal Reserve"]["error"]


def test_deadlines_exchange_events_and_reported_earnings_join_the_calendar(db: Session) -> None:
    db.add(RdClaim(key="c1", kind="prediction", speaker="SEC", speaker_key="inst:SEC", claim="SEC to decide on the Solana ETF by January 15", subject=["asset:SOL", "theme:ETF"],
                   made_at=NOW - timedelta(days=2), deadline=NOW + timedelta(days=20), source={"name": "Reuters", "url": "https://news.test/sec"}, status="open",
                   resolution={}, evidence=[]))
    db.add(RdItem(key="sig:1", kind="signal", lane="exchange", source="binance", tier=0, title="Binance will delist XYZ on 2099-01-01", at=NOW, entities=["asset:XYZ"], facts={}))
    soon = NOW + timedelta(days=10)
    db.add(RdItem(key="n:1", kind="news", source="CNBC", tier=1, title=f"Nvidia to report quarterly earnings on {soon:%B} {soon.day}", at=NOW,
                  entities=["company:Nvidia", "theme:Earnings"], facts={}))
    db.add(RdItem(key="sig:2", kind="signal", lane="exchange", source="upbit", tier=0, title=f"Upbit will list ABC on {(NOW + timedelta(days=3)).date().isoformat()}", at=NOW,
                  entities=["asset:ABC", "theme:Listings"], facts={}))
    db.commit()
    catalysts.tick(db, NOW)
    rows = {c.key: c for c in db.scalars(select(RdCatalyst))}
    reg = rows["claim:" + str(db.scalar(select(RdClaim.id)))]
    assert reg.kind == "regulatory" and not reg.official and reg.source == "claim by SEC"
    assert any(k.startswith("exch:") and rows[k].title.startswith("Upbit will list ABC") for k in rows)
    assert not any("2099" in c.title for c in rows.values())  # too far ahead: ignored
    earn = next(c for c in rows.values() if c.kind == "earnings")
    assert earn.title == "Nvidia earnings (reported by CNBC)" and "not official" in earn.source


def test_a_catalyst_links_to_narratives_and_compares_expectations_with_what_followed(db: Session) -> None:
    at = NOW + timedelta(hours=30)
    catalysts.store(db, [{"key": "fomc:test", "kind": "central_bank", "title": "FOMC decision", "at": at, "source": "Federal Reserve", "official": True,
                          "entities": ["inst:Fed", "theme:Rates"]}], NOW)
    db.add(RdNarrative(key="inst:Fed|theme:Rates", title="The next Fed move", entities=["inst:Fed", "theme:Rates"], first_at=NOW, discovered_at=NOW, latest_at=NOW,
                       latest={}, evidence=[], stats={}, competitor={}, thread_ids=[], state="active"))
    db.add(RdClaim(key="p1", kind="prediction", speaker="Goldman Sachs", speaker_key="company:Goldman", claim="The Fed will cut by 25bp this week", subject=["inst:Fed"],
                   made_at=NOW - timedelta(days=1), deadline=at, source={"name": "Bloomberg"}, status="open", resolution={}, evidence=[]))
    db.commit()
    catalysts.tick(db, NOW)
    c = db.scalar(select(RdCatalyst))
    assert c.narrative_ids and c.expectation["narratives"] == ["The next Fed move"] and c.expectation["claims"][0]["speaker"] == "Goldman Sachs"
    closes(db, "SPX", days(at - timedelta(days=3), [6000, 6000, 6000, 6060, 6100]))
    db.add(RdItem(key="r", kind="news", source="Reuters", tier=1, title="Fed cuts rates by 25 basis points", at=at + timedelta(hours=1), entities=["inst:Fed", "theme:Rates"], facts={}))
    db.commit()
    catalysts.tick(db, at + timedelta(hours=25))
    db.refresh(c)
    assert c.status == "done" and c.outcome["reports"][0]["source"] == "Reuters" and c.outcome["moves_pct"]["SPX"] == 1.67  # the day before to the day after
    assert c.outcome["expectations"][0]["claim"].startswith("The Fed will cut")


def test_the_api(client: TestClient, db: Session) -> None:
    catalysts.store(db, [{"key": "fomc:t", "kind": "central_bank", "title": "FOMC decision", "at": NOW + timedelta(hours=10), "source": "Federal Reserve",
                          "official": True, "entities": ["inst:Fed"]}], NOW)
    r = client.get("/api/terminal/radar/catalysts").json()
    assert r["upcoming"][0]["title"] == "FOMC decision" and r["next_48h"] and r["upcoming"][0]["entities"][0]["name"] == "Federal Reserve"


# ------------------------------------------------------------------ quality pass (owner, 2026-12-01): more permitted official sources

TREASURY = json.loads((FIX / "official_treasury_upcoming_20261201.json").read_text(encoding="utf-8"))  # TreasuryDirect, saved 2026-12-01


def test_treasury_coupon_auctions_only_with_their_official_close_time() -> None:
    t = catalysts.parse_treasury(TREASURY)
    titles = [c["title"] for c in t]
    assert titles == ["US Treasury 3-year note auction", "US Treasury 10-year note auction (reopening)", "US Treasury 30-year bond auction (reopening)"]
    ten = t[1]
    assert ten["at"] == datetime(2026, 12, 8, 18, 0, tzinfo=D) and ten["official"] and ten["source"] == "US Treasury"  # 1:00 PM New York


def test_a_results_date_is_read_from_the_companys_own_filing() -> None:
    # TEST FIXTURE: made-up press release text in a company's 8-K exhibit
    html = ("<p>SANTA CLARA, Calif.&nbsp;-- NVIDIA will report its financial results for the fourth quarter and fiscal 2027 on "
            "<b>Wednesday, February 24, 2027</b>, after the market closes.</p>")
    assert catalysts.parse_announcement(html) == datetime(2027, 2, 24, 21, tzinfo=D)
    assert catalysts.parse_announcement("<p>NVIDIA reported record revenue for the third quarter.</p>") is None


def test_an_official_date_is_never_overwritten_by_a_news_report(db: Session) -> None:
    official = {"key": "earn:company:Nvidia:2027-02-24", "kind": "earnings", "title": "Nvidia results (date from its own SEC filing)",
                "at": datetime(2027, 2, 24, 21, tzinfo=D), "source": "SEC EDGAR (company filing)", "official": True, "entities": ["company:Nvidia"]}
    catalysts.store(db, [official], NOW)
    catalysts.store(db, [{**official, "title": "Nvidia earnings (reported by Reuters)", "source": "Reuters (reported, not official)", "official": False}], NOW)
    c = db.scalar(select(RdCatalyst).where(RdCatalyst.key == official["key"]))
    assert c.official and c.source == "SEC EDGAR (company filing)"
