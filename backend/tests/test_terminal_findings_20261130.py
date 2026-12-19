"""Terminal original findings (owner, 2026-11-30): unexplained moves ("no confirmed catalyst identified"), records, anomalies, divergences,
narratives from clusters of primary announcements, flow, Growth originals mirrored read-only, the internal Community Radar, approval to the
Telegram channel only, the originality score, and the licence pause on market posts built on uncleared data."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models.benchmark import EdSignal, TbPost
from app.models.findings import TmFinding
from app.models.newsdesk import NdEvent, NdStory
from app.terminal import findings

NOW = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)


def sig(db: Session, kind: str, title: str, at: datetime, key: str, **facts: Any) -> EdSignal:
    s = EdSignal(key=key, kind=kind, source="hyperliquid" if kind in ("market", "anomaly", "record", "cross") else facts.get("exchange", "sec"),
                 title=title, at=at, tier=0, facts=facts)
    db.add(s)
    db.commit()
    return s


def story(db: Session, title: str, at: datetime, tier: int = 1, link: str | None = None) -> None:
    db.add(NdStory(link=link or f"https://x.test/{abs(hash(title))}", title=title, source="Reuters", summary="", tier=tier, category="markets",
                   published_at=at))
    db.commit()


def btc_move(db: Session, kind: str = "market", at: datetime = NOW - timedelta(minutes=40), **kw: Any) -> EdSignal:
    facts = {"asset": "BTC", "name": "Bitcoin", "cls": "crypto", "window": "1h", "pct": -3.1, "line": 1.4, "ratio": 2.2, "price": 61000.0,
             "isolated": False, "extreme": False, **kw}
    return sig(db, kind, "Bitcoin -3.10% in an hour", at, f"{kind}:BTC:1h:down:{at:%Y%m%d%H%M}", **facts)


def rows(db: Session, **where: Any) -> list[TmFinding]:
    q = select(TmFinding)
    for k, v in where.items():
        q = q.where(getattr(TmFinding, k) == v)
    return list(db.scalars(q))


# --- unexplained moves ---------------------------------------------------------------------------------------------------------------


def test_a_move_no_story_explains_is_an_unexplained_finding(db: Session) -> None:
    btc_move(db)
    story(db, "Gold steadies as traders await jobs data", NOW - timedelta(minutes=50))  # another asset: not a catalyst for Bitcoin
    out = findings.tick(db, NOW, growth_flow=False)
    assert out["signals"]["unexplained"] == 1
    f = rows(db, kind="unexplained")[0]
    assert f.status == "pending" and f.cleared and f.sources == ["hyperliquid"]
    assert "no confirmed catalyst identified" in f.headline
    assert "No confirmed catalyst identified in the news we track" in f.body
    assert "nobody knows" not in (f.headline + f.body).lower() and "unknown reason" not in (f.headline + f.body).lower()
    assert findings.tick(db, NOW + timedelta(minutes=5), growth_flow=False)["signals"]["unexplained"] == 0  # judged once


def test_a_story_naming_the_asset_or_class_or_an_official_macro_release_explains_it(db: Session) -> None:
    btc_move(db)
    story(db, "Bitcoin slides as ETF outflows mount", NOW - timedelta(minutes=70))  # within an hour before the move
    findings.tick(db, NOW, growth_flow=False)
    assert rows(db, kind="unexplained") == [] and rows(db, status="explained")[0].facts["catalyst"]["matched"] == "bitcoin"
    db.query(TmFinding).delete()
    db.query(NdStory).delete()
    db.query(EdSignal).delete()
    db.commit()
    eth = sig(db, "market", "Ether -2.9% in an hour", NOW - timedelta(minutes=40), "market:ETH:x", asset="ETH", name="Ether", cls="crypto", window="1h",
              pct=-2.9, ratio=2.0)
    story(db, "Fed's Powell signals no rate cut in December", NOW - timedelta(minutes=30), tier=0)
    findings.tick(db, NOW, growth_flow=False)
    assert rows(db, kind="unexplained") == []
    assert eth.id


def test_a_move_waits_for_outlets_before_it_can_be_unexplained(db: Session) -> None:
    btc_move(db, at=NOW - timedelta(minutes=10))
    findings.tick(db, NOW, growth_flow=False)
    assert rows(db) == []


def test_an_explained_anomaly_is_still_ours_and_credits_the_catalyst(db: Session) -> None:
    btc_move(db, kind="anomaly", isolated=True, ratio=3.0)
    story(db, "Bitcoin drops after exchange hack", NOW - timedelta(minutes=20))
    findings.tick(db, NOW, growth_flow=False)
    f = rows(db, kind="anomaly", status="pending")[0]
    assert "while the rest of its market stayed calm" in f.body and "Reported around the move: Bitcoin drops after exchange hack (Reuters)" in f.body


# --- records, divergences, narratives -----------------------------------------------------------------------------------------------


def test_records_and_divergences_come_from_the_signals(db: Session) -> None:
    sig(db, "record", "Silver at its highest since 3 March 2025", NOW - timedelta(hours=1), "record:SILVER:high:x", asset="SILVER", name="Silver",
        statement="Silver is trading above every daily close since 3 March 2025", days_back=272)
    sig(db, "cross", "Bitcoin and S&P 500 split in an hour: Bitcoin -2.00%, S&P 500 +1.10%", NOW - timedelta(hours=1), "cross:div:BTC:SPX:x",
        pattern="divergence", window="1h", assets=[{"asset": "BTC", "pct": -2.0}, {"asset": "SPX", "pct": 1.1}])
    out = findings.tick(db, NOW, growth_flow=False)["signals"]
    assert (out["record"], out["divergence"]) == (1, 1)
    assert rows(db, kind="record")[0].body == "Silver is trading above every daily close since 3 March 2025."


def test_narratives_from_clusters_of_primary_announcements(db: Session) -> None:
    sig(db, "exchange", "Binance will list Zeta (ZETA)", NOW - timedelta(hours=20), "bn:1", exchange="Binance", type="listing")
    sig(db, "exchange", "Upbit KRW market: ZETA", NOW - timedelta(hours=5), "up:1", exchange="Upbit", type="listing", tickers=["ZETA"])
    for i, (ex, t) in enumerate((("OKX", "AAA"), ("Bybit", "BBB"), ("OKX", "CCC"))):
        sig(db, "exchange", f"{ex} will delist {t}", NOW - timedelta(hours=i + 1), f"dl:{i}", exchange=ex, type="delisting")
    for i, co in enumerate(("Coinbase", "MicroStrategy", "Marathon")):
        sig(db, "filing", f"{co} files 8-K", NOW - timedelta(hours=i + 2), f"sec:{i}", name=co, company=co, items=["2.02"])
    out = findings.tick(db, NOW, growth_flow=False)["narratives"]
    assert out == {"multi_listing": 1, "delisting_wave": 1, "filing_theme": 1}
    heads = sorted(f.headline for f in rows(db, kind="narrative"))
    assert any(h.startswith("ZETA listed by 2 exchanges") for h in heads)
    assert any(h.startswith("Delisting wave: 3 delisting notices from 2 exchanges") for h in heads)
    assert any(h == "3 watched companies filed 8-K item 2.02 in 48 hours" for h in heads)


# --- flow, originals, radar ----------------------------------------------------------------------------------------------------------


def test_liquidation_imbalance_is_internal_because_the_feeds_are_not_cleared(db: Session) -> None:
    from app.models.tradingos import TsLiquidation

    t = int((NOW - timedelta(minutes=20)).timestamp() * 1000)
    db.add_all([TsLiquidation(venue="okx", coin="BTC", t=t + i, side="long", px=60000, qty=1, usd=1_500_000) for i in range(4)]
               + [TsLiquidation(venue="okx", coin="BTC", t=t + 9, side="short", px=60000, qty=1, usd=300_000)])
    db.commit()
    findings.flow(db, NOW, growth=False)
    f = rows(db, kind="flow")[0]
    assert f.status == "internal" and not f.cleared and "were longs" in f.headline


def test_growth_originals_are_mirrored_read_only(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.models.market_memory import GrDraft

    monkeypatch.setattr(get_settings(), "confirmed_data_sources", "hyperliquid,SEC EDGAR")
    d = GrDraft(finding_key="k1", format="extremes", detector="rarity", status="pending", text="Ether's 30-day move is its rarest since 2023.",
                original_text="t", writer="template", finding={"headline": "Ether's rarest 30-day move since 2023", "subject": "ETH"},
                sources=[{"name": "hyperliquid"}], calculation="c", score=0.8)
    db.add(d)
    db.commit()
    findings.tick(db, NOW, growth_flow=False)
    f = rows(db, kind="original")[0]
    assert f.cleared and f.status == "pending" and f.headline.startswith("Ether's rarest")
    db.refresh(d)
    assert d.status == "pending"  # the X experiment's draft is never changed


def test_growth_originals_from_an_unconfirmed_source_are_internal(db: Session) -> None:
    """2026-12-17: one licence gate. Hyperliquid isn't in confirmed_data_sources by default, so its drafts are mirrored as internal (they
    could never be approved), not as pending findings that wait for an approval that can't succeed."""
    from app.models.market_memory import GrDraft

    db.add(GrDraft(finding_key="k2", format="extremes", detector="rarity", status="pending", text="Ether's 30-day move is its rarest since 2023.",
                   original_text="t", writer="template", finding={"headline": "Ether's rarest 30-day move since 2023", "subject": "ETH"},
                   sources=[{"name": "hyperliquid"}], calculation="c", score=0.8))
    db.commit()
    findings.tick(db, NOW, growth_flow=False)
    f = rows(db, kind="original")[0]
    assert not f.cleared and f.status == "internal"


@pytest.mark.usefixtures("all_consented")  # COMMUNITY_AI_REUSE on (off by default: tests/test_community_ai_consent_20261203.py)
def test_community_radar_is_internal_and_never_publishable(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.models.community import CommunityTopic

    db.add(CommunityTopic(name="Hyperliquid airdrop rumours", first_seen_at=NOW - timedelta(days=2), last_seen_at=NOW - timedelta(hours=1),
                          count_24h=40, count_prev_24h=6, participant_count=12))
    db.commit()
    findings.tick(db, NOW, growth_flow=False)
    f = rows(db, kind="radar")[0]
    assert f.status == "internal" and not f.cleared
    monkeypatch.setattr(get_settings(), "terminal_findings_publish", "telegram")
    out = asyncio.run(findings.approve(db, get_settings(), object(), f.id, "owner", now=NOW))
    assert out["ok"] is False


# --- approval and publication --------------------------------------------------------------------------------------------------------


@pytest.fixture
def channel(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    from app.members import telegram_missions
    from app.newsdesk import telegram as tgl

    sent: list[dict[str, Any]] = []

    async def rights(client: Any, handle: str) -> tuple[dict[str, Any], str]:
        return {"bot": "@b"}, ""

    async def send(db: Any, s: Any, client: Any, message: dict[str, Any], handle: str, r: Any, now: datetime) -> Any:
        sent.append(message)
        return SimpleNamespace(message_id=321, id=1)

    monkeypatch.setattr(tgl, "bot_rights", rights)
    monkeypatch.setattr(tgl, "send", send)
    monkeypatch.setattr(telegram_missions, "channel_handle", lambda db: "@Pricechatupdates")
    return sent


class _Falling:
    """Hyperliquid's candles for the hours around the move: Bitcoin falling into the signal (61,000 at the end)."""

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        step, n = (end - start).total_seconds() / 24, 24
        return [{"t": int((start.timestamp() + i * step) * 1000), "T": int((start.timestamp() + (i + 1) * step) * 1000) - 1,
                 "o": 63000.0 - 2000.0 * i / n, "c": 63000.0 - 2000.0 * (i + 1) / n} for i in range(n)]


def _no_photo(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.newsdesk import visual

    async def for_event(ev: Any, **kw: Any) -> tuple[bytes, dict[str, Any]]:
        return b"", {"kind": "text", "why": "no photograph"}

    monkeypatch.setattr(visual, "for_event", for_event)


def test_approval_rechecks_then_the_finding_goes_with_its_own_v4_chart(db: Session, channel: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> None:
    """Owner, 2026-12-04: no image, no publication, and "Restore professional image selection for ... Findings using the existing image
    pipeline": a finding's own measured move is drawn as the Price Chat Terminal V4 card from Hyperliquid's candles (app/newsdesk/lanepictures)."""
    from app.newsdesk import lanepictures

    btc_move(db)
    findings.tick(db, NOW, growth_flow=False)
    f = rows(db, kind="unexplained")[0]
    monkeypatch.setattr(get_settings(), "terminal_findings_publish", "off")
    assert "off" in asyncio.run(findings.approve(db, get_settings(), object(), f.id, "owner", now=NOW))["why"]
    monkeypatch.setattr(get_settings(), "terminal_findings_publish", "telegram")
    held = asyncio.run(findings.approve(db, get_settings(), object(), f.id, "owner", now=NOW + timedelta(minutes=1)))
    assert held["ok"] is False and "redistribution rights: hyperliquid" in held["why"]  # owner, 2026-11-30: not until the rights are confirmed
    monkeypatch.setattr(get_settings(), "confirmed_data_sources", "hyperliquid,SEC EDGAR,exchange announcements")
    monkeypatch.setattr(lanepictures, "default_reader", lambda: _Falling())
    out = asyncio.run(findings.approve(db, get_settings(), object(), f.id, "owner", now=NOW + timedelta(minutes=2)))
    assert out["ok"] is True and len(channel) == 1
    sent = channel[0]
    assert sent["card"][:4] == b"\x89PNG" and "Chart: Hyperliquid" in sent["plain"]
    db.refresh(f)
    assert f.status == "published" and f.facts["picture"]["kind"] == "chart"


def test_a_finding_without_a_chart_or_photo_is_never_sent(db: Session, channel: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> None:
    btc_move(db)
    findings.tick(db, NOW, growth_flow=False)
    f = rows(db, kind="unexplained")[0]
    monkeypatch.setattr(get_settings(), "terminal_findings_publish", "telegram")
    monkeypatch.setattr(get_settings(), "confirmed_data_sources", "hyperliquid,SEC EDGAR,exchange announcements")
    _no_photo(monkeypatch)  # and conftest's candles are empty: no chart either
    out = asyncio.run(findings.approve(db, get_settings(), object(), f.id, "owner", now=NOW + timedelta(minutes=2)))
    # owner, 2026-12-04 (mandatory): no image, no publication. Never sent as words alone, never a headline card (12-01)
    assert out["ok"] is False and "no picture" in out["why"] and channel == []
    db.refresh(f)
    assert f.status != "published" and not f.message_id


def test_a_catalyst_reported_before_approval_stops_the_post(db: Session, channel: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "terminal_findings_publish", "telegram")
    btc_move(db)
    findings.tick(db, NOW, growth_flow=False)
    f = rows(db, kind="unexplained")[0]
    story(db, "Bitcoin falls as miners sell", NOW + timedelta(minutes=5))
    out = asyncio.run(findings.approve(db, get_settings(), object(), f.id, "owner", now=NOW + timedelta(minutes=10)))
    assert out["ok"] is False and "catalyst has been reported since" in out["why"] and channel == []
    db.refresh(f)
    assert f.status == "expired"


# --- originality score, licence pause, digest ----------------------------------------------------------------------------------------


def test_originality_score_is_separate_and_settles_after_a_day(db: Session) -> None:
    for i, (subj, head) in enumerate((("SILVER", "Silver at its highest since March"), ("BTC", "Bitcoin fell 3%: no confirmed catalyst identified"))):
        db.add(TmFinding(key=f"k{i}", kind="record", subject=subj, headline=head, body="", facts={}, sources=["hyperliquid"], cleared=True,
                         status="published", found_at=NOW - timedelta(days=2), decided_at=NOW - timedelta(days=2), message_id=10 + i))
    db.add(TbPost(source="WatcherGuru", message_id=1, text="JUST IN: Bitcoin falls 3%", headline="Bitcoin falls 3%", posted_at=NOW - timedelta(days=2, hours=1)))
    db.commit()
    assert findings.settle_exclusive(db, NOW) == 2
    o = findings.originality(db, NOW, 7)
    assert (o["published"], o["settled"], o["exclusive"], o["score"]) == (2, 2, 1, 0.5)


def test_uncleared_market_posts_are_held_by_the_licence_pause(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.newsdesk import events

    monkeypatch.setattr(events, "market_paused", lambda db: False)
    yahoo = NdEvent(key="move:SI=F:1h:up:x", kind="market", title="SILVER UP 3%", headline="SILVER UP 3%", topic="move", category="commodities",
                    facts={"symbol": "SI=F", "two_sources": True})
    lane = NdEvent(key="lane:x", kind="market", title="Gold up", headline="Gold up", topic="move", category="commodities", facts={"symbol": "GOLD", "lane": True})
    monkeypatch.setattr(get_settings(), "terminal_uncleared_market_data", "paused")
    assert events.held_market(db, yahoo).startswith("licence pause")
    assert not events.held_market(db, lane).startswith("licence pause")
    monkeypatch.setattr(get_settings(), "terminal_uncleared_market_data", "live")
    assert events.held_market(db, yahoo) == ""


def test_the_owner_gets_a_daily_digest(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import alerts

    got: list[str] = []

    async def notify(db: Any, key: str, text: str, **kw: Any) -> bool:
        got.append(text)
        return True

    monkeypatch.setattr(alerts, "notify_owner", notify)
    btc_move(db)
    findings.tick(db, NOW, growth_flow=False)
    assert asyncio.run(findings.daily_digest(db, get_settings(), NOW)) is True
    assert "ready for approval: 1" in got[0] and "no confirmed catalyst identified" in got[0] and "Terminal › Findings" in got[0]
    assert asyncio.run(findings.daily_digest(db, get_settings(), NOW.replace(hour=5))) is False  # before 07:00 UTC


# --- series, rights, the X version, Week in Numbers (owner, 2026-11-30) -------------------------------------------------------------------


def test_official_findings_are_a_numbered_series_with_an_x_version_but_need_a_picture_to_go_out(db: Session, channel: list[dict[str, Any]],
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "terminal_findings_publish", "telegram")
    for day, t in ((0, "ZETA"), (1, "OMEGA")):
        sig(db, "exchange", f"Binance will list {t} ({t})", NOW - timedelta(hours=20 + day), f"bn:{t}", exchange="Binance", type="listing")
        sig(db, "exchange", f"Upbit KRW market: {t}", NOW - timedelta(hours=5 + day), f"up:{t}", exchange="Upbit", type="listing", tickers=[t])
    findings.tick(db, NOW, growth_flow=False)
    a, b = sorted(rows(db, kind="narrative"), key=lambda f: f.subject)
    view = findings.out(a)
    assert view["series"] == "Listing Watch" and view["publishable"] and view["rights_missing"] == []
    assert view["x_text"].startswith("🏷️ Listing Watch: ") and view["x_text"].endswith("Follow @pricechat for every Listing Watch.")
    assert len(view["x_text"]) <= 280
    for f in (a, b):  # owner, 2026-12-04: no image, no publication; a finding has no picture of its own yet
        out = asyncio.run(findings.approve(db, get_settings(), object(), f.id, "owner", now=NOW))
        assert out["ok"] is False and "no picture" in out["why"]
    assert channel == []


def test_week_in_numbers_on_sunday_from_official_announcements(db: Session) -> None:
    sunday = datetime(2026, 12, 6, 18, 30, tzinfo=timezone.utc)
    sig(db, "exchange", "Binance will list Zeta (ZETA)", sunday - timedelta(days=2), "bn:w", exchange="Binance", type="listing")
    sig(db, "exchange", "OKX will delist AAA", sunday - timedelta(days=1), "dl:w", exchange="OKX", type="delisting")
    sig(db, "filing", "Coinbase files 8-K", sunday - timedelta(days=3), "sec:w", name="Coinbase", company="Coinbase", items=["8.01"])
    assert findings.weekly(db, sunday - timedelta(days=1)) == 0  # Saturday: nothing
    assert findings.weekly(db, sunday) == 1 and findings.weekly(db, sunday + timedelta(hours=2)) == 0  # once a week
    w = rows(db, kind="weekly")[0]
    assert w.headline == "The week in numbers: 1 listings, 1 delistings, 1 8-K filings" and findings.out(w)["publishable"]


import pytest as _pytest_reads


@_pytest_reads.fixture(autouse=True)
def _preview_reads_on(monkeypatch):
    """These tests measure against the Telegram benchmark desks (stored tb_posts). Production keeps the reads paused
    (TELEGRAM_PREVIEW_READS=off, owner 2026-12-03); the paused behaviour is tested in test_coverage_restore_20261203.py."""
    from app.terminal import benchmark as _bench

    monkeypatch.setattr(_bench, "reads_on", lambda settings=None: True)


def test_discovery_originals_route_to_price_updates_only_with_their_own_flag(db: Session, channel: list[dict[str, Any]],
                                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """Originals discovery (2026-12-17): its drafts are mirrored as pending originals with their fact check and routing; approving one
    posts nothing while ORIGINALS_PRICE_UPDATES is off (the default), and with it on goes out with the draft's own data chart."""
    from datetime import date

    from app.growth import discovery, primary
    from app.growth.detectors import compare
    from app.growth.memory import Memory
    from app.models.market_memory import GrDraft

    def months(n: int, f: Any) -> list[tuple[date, float]]:
        return [(date(1990 + i // 12, i % 12 + 1, 1), float(f(i))) for i in range(n)]

    data = {"fred:CPIAUCSL": months(443, lambda i: 100 * 1.02 ** (i / 12))}
    data |= {f"fred:{sid}": months(443, lambda i: 1.0) for sid in primary.EVERYDAY}
    f = compare.real_price(Memory.from_points(data), date(2026, 12, 17))[0]
    c = discovery.evaluate(f, now=NOW, settings=SimpleNamespace(confirmed_data_sources="bls"))
    c["fact_check"] = {"ok": True, "numbers": []}
    c["routing"] = discovery.routing(c, SimpleNamespace(confirmed_data_sources="bls"))
    from app.growth import drafts

    d = drafts.create(db, f, use_writer=False, verification={"ok": True, "by": "discovery", "fact_check": c["fact_check"], "routing": c["routing"]})
    assert d is not None
    monkeypatch.setattr(get_settings(), "confirmed_data_sources", "bls,SEC EDGAR")
    findings.tick(db, NOW, growth_flow=False)
    r = rows(db, kind="original")[0]
    assert r.status == "pending" and r.facts["discovery"] is True and r.facts["fact_check_ok"]
    monkeypatch.setattr(get_settings(), "terminal_findings_publish", "telegram")
    out = asyncio.run(findings.approve(db, get_settings(), object(), r.id, "owner", now=NOW))
    assert out["ok"] is False and "ORIGINALS_PRICE_UPDATES" in out["why"] and channel == []
    monkeypatch.setattr(get_settings(), "originals_price_updates", "approved")
    out = asyncio.run(findings.approve(db, get_settings(), object(), r.id, "owner", now=NOW))
    assert out["ok"] is True and channel[0]["card"][:4] == b"\x89PNG" and "Chart: Price Chat" in channel[0]["plain"]
    db.refresh(d)
    assert d.status == "pending"  # the Growth draft itself is never changed by the mirror
