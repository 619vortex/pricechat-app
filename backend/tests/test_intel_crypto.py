"""Crypto discovery (2026-12-19). No network: every source here is a fake."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from app.datasources import licence, registry
from app.intel import crypto as C
from app.intel import official as OF
from app.intel import wirejobs as WJ
from app.models.exchange import ExSetting
from app.models.investigations import InvDraft

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
BACK = timedelta(hours=72)
ON = SimpleNamespace(intel_wire="shadow", is_production=False, confirmed_data_sources="SEC EDGAR,exchange announcements", intel_enabled=True)


def ms(t: datetime) -> str:
    return str(int(t.timestamp() * 1000))


class Web:
    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers, self.calls = answers, []

    def _get(self, url: str) -> Any:
        self.calls.append(url)
        for k, v in self.answers.items():
            if k in url:
                if isinstance(v, Exception):
                    raise v
                return v
        raise OSError("not here")

    def json(self, url: str) -> Any:
        return self._get(url)

    def text(self, url: str) -> str:
        return self._get(url)

    def post(self, url: str, body: dict[str, Any]) -> Any:
        return self._get(url)


def kucoin(*titles: str, at: datetime = NOW - timedelta(minutes=4)) -> dict[str, Any]:
    return {"code": "200000", "data": {"items": [{"annTitle": t, "annUrl": f"https://www.kucoin.com/a/{i}", "cTime": ms(at)} for i, t in enumerate(titles)]}}


def test_exchange_notices_are_told_by_template_and_only_spot_markets_count() -> None:
    web = Web({"new-listings": kucoin("Power Protocol (POWER) Listed on KuCoin", "KuCoin Futures Will Launch the COIN-Margined BTC Contract (BTC)", "Spot copy trading adds (ABC)"),
               "delistings": kucoin("KuCoin Will Delist ABC, DEF on December 30"),
               "upbit": {"data": {"notices": [{"id": 1, "title": "아하토큰(AHT) 거래지원 종료 안내 (1/18 15:00)", "listed_at": "2026-12-19T20:58:00+09:00"}]}}})
    finds, errors = C.exchange_finds(web, NOW, BACK)
    assert sorted(f["text"] for f in finds) == ["KuCoin lists POWER.", "KuCoin to delist ABC and DEF.", "Upbit to delist AHT on January 18."]
    assert {"ex:okx", "ex:bybit", "ex:binance", "ex:bitget"} <= set(errors)  # the ones that are down are named, the others still told
    assert all(f["licences"] == ["exchange_announcements"] and f["key"].endswith(";") for f in finds)


def test_an_old_notice_is_not_news() -> None:
    assert C.exchange_finds(Web({"new-listings": kucoin("Power Protocol (POWER) Listed on KuCoin", at=NOW - timedelta(days=9))}), NOW, BACK)[0] == []


def test_only_incidents_the_network_itself_calls_major_count() -> None:
    def inc(i: str, name: str, impact: str, at: str = "2026-12-19T11:00:00Z") -> dict[str, Any]:
        return {"id": i, "name": name, "impact": impact, "status": "investigating", "created_at": at, "shortlink": f"https://s.example/{i}", "incident_updates": [{"created_at": at, "status": "investigating", "body": "Blocks have stopped."}]}

    web = Web({"status.base.org": {"incidents": [inc("1", "Base Mainnet withdrawal delays", "major"), inc("2", "Slow page", "minor"), inc("3", "Base Sepolia testnet halt", "critical"),
                                                 inc("4", "Old outage", "critical", "2026-01-01T00:00:00Z")]}})
    items, errors = C.incidents(web, NOW, BACK, set())
    assert [i["url"] for i in items] == ["https://s.example/1"] and "Blocks have stopped." in items[0]["document"] and "st:solana" in errors
    assert C.incidents(web, NOW, BACK, {"https://s.example/1"})[0] == []


def vote(**k: Any) -> dict[str, Any]:
    return {"id": "x", "title": "[ARFC] Raise the cap", "body": "Raise it.", "end": int((NOW - timedelta(hours=1)).timestamp()), "scores_state": "final", "choices": ["For", "Against"], "scores": [90.0, 10.0],
            "scores_total": 100.0, "quorum": 50, "link": "https://snapshot.box/#/1", "space": {"id": "aavedao.eth"}, **k}


@pytest.mark.parametrize("bad", [{"scores_state": "pending"}, {"quorum": 500}, {"space": {"id": "copy.eth"}}, {"scores_total": 0}])
def test_a_vote_counts_once_it_is_final_with_its_quorum(bad: dict[str, Any]) -> None:
    got = C.votes(Web({"snapshot": {"data": {"proposals": [vote()]}}}), NOW, BACK, set())
    assert '"For" won with 90.0%' in got[0]["document"] and "preliminary vote" in got[0]["document"] and got[0]["title"] == "Aave DAO vote: Raise the cap"
    assert C.votes(Web({"snapshot": {"data": {"proposals": [vote(**bad)]}}}), NOW, BACK, set()) == []


def test_a_filing_that_only_mentions_crypto_is_left_out() -> None:
    hit = {"_id": "0001-26-1:ex99.htm", "_source": {"ciks": ["0000000007"], "display_names": ["Acme Corp  (ACME)  (CIK 0000000007)"], "items": ["8.01"], "form": "8-K", "file_type": "EX-99.1"}}
    subs = {"filings": {"recent": {"accessionNumber": ["0001-26-1"], "acceptanceDateTime": ["2026-12-19T11:00:00.000Z"]}}}
    about = Web({"efts.sec.gov": {"hits": {"hits": [hit]}}, "Archives": "<p>" + "Acme bought bitcoin today. " * 10 + "</p>", "submissions": subs})
    got = C.filings(about, NOW, BACK, set())
    assert len(got) == 1 and got[0]["ticker"] == "ACME" and got[0]["name"] == "Acme Corp" and got[0]["feed"].key == "8k:ACME" and got[0]["at"].hour == 11
    once = Web({"efts.sec.gov": {"hits": {"hits": [hit]}}, "Archives": "<p>Acme makes chairs. Risks include bitcoin.</p>", "submissions": subs})
    assert C.filings(once, NOW, BACK, set()) == []


def test_sanctions_count_only_with_a_crypto_address() -> None:
    web = Web({"recent-actions/20261218_33": "<main>Digital Currency Address - XBT bc1q; Digital Currency Address - ETH 0x1 " + "x" * 1500 + "</main>", "recent-actions/20261218": "<main>Somebody else</main>",
               "recent-actions": '<a href="/recent-actions/20261218">Iran Designations</a><a href="/recent-actions/20261218_33">Cyber-related Designations</a>'})
    got = C.sanctions(web, NOW, BACK, set())
    assert [g["title"] for g in got] == ["Cyber-related Designations"] and "2 digital currency addresses (XBT, ETH)" in got[0]["document"]


def test_difficulty_is_told_only_at_a_change() -> None:
    t = int((NOW - timedelta(hours=2)).timestamp())
    web = Web({"mempool": [[t, 979776, 134.7e12, 0.93], [t - 1_200_000, 977760, 145.1e12, 1.01]]})
    assert C.difficulty_finds(web, NOW, BACK)[0]["text"] == "Bitcoin mining difficulty falls 7.2% to 134.7 trillion at block 979,776."
    assert C.difficulty_finds(Web({"mempool": [[t, 979777, 134.7e12, 0.93], [t - 1_200_000, 977760, 145.1e12, 1.01]]}), NOW, BACK) == []  # not a retarget block: the data is off


class Search:
    def __init__(self, hits: list[dict[str, str]], pages: dict[str, str]) -> None:
        self.hits, self.pages, self.asked = hits, pages, []

    def search(self, q: str) -> list[dict[str, str]]:
        return self.hits

    def rest(self) -> None:
        pass

    def read(self, urls: list[str], timeout: int) -> list[dict[str, str]]:
        self.asked += urls
        return [{"url": u, "text": self.pages[u]} for u in urls if u in self.pages]


def test_a_news_site_found_by_search_is_a_lead_and_never_a_document() -> None:
    tether, news = "https://tether.io/news/x", "https://cointelegraph.com/news/x"
    s = Search([{"url": tether, "title": "Tether stablecoin news"}, {"url": news, "title": "Stablecoin scoop"}, {"url": "https://www.chainalysis.com/blog/tag/stolen-funds/", "title": "Stolen crypto"}, {"url": "https://tether.io.evil.example/x", "title": "stablecoin"}],
               {tether: "December 18, 2026 Tether stablecoin support ends. " + "word " * 200})
    st: dict[str, Any] = {}
    got = C.leads(s, st, NOW, BACK, set())
    assert [g["url"] for g in got] == [tether] and s.asked == [tether]  # the news page isn't even opened
    assert {x["url"]: x["why"] for x in st["leads"]}[news] == "not an institution's own page: a lead only" and len(st["leads"]) == 4
    assert C.leads(s, st, NOW, BACK, set()) == []  # the same pages are not read again


@pytest.mark.parametrize(("text", "day"), [("Published December 18, 2026", 18), ("18 Dec 2026", 18), ("2026-12-17", 17), ("no date", None), ("February 31, 2026", None)])
def test_page_day(text: str, day: int | None) -> None:
    d = C.page_day(text)
    assert (d.day if d else None) == day


def test_a_firms_own_finding_must_be_told_as_its_own() -> None:
    f = OF.Feed("halborn", "Halborn", "https://h.example", "crypto_research", "", topic="crypto", says=True)
    doc = "The Hylo protocol lost 3 million dollars in December. " * 10
    it = {"feed": f, "at": NOW, "title": "The Hylo hack", "url": "https://h.example/1", "document": doc}
    said: list[str] = []

    def ask(system: str, user: str, schema: dict[str, Any]) -> Any:
        if "supported" in schema["properties"]:
            return {"supported": True, "why": ""}
        said.append(system)
        return {"caption": "Hylo protocol lost 3 million dollars in December." if len(said) == 1 else "Hylo protocol lost 3 million dollars in December, Halborn says.", "importance": 7}

    got = OF.caption(it, OF.read_document(None, it), ask)
    assert got["text"].endswith("Halborn says.") and any("must say" in p for p in got["problems"]) and "crypto news" in said[0]


def test_a_page_drawn_by_script_is_judged_from_its_feed_summary_and_never_called_unimportant_unread() -> None:
    """Chainalysis, 17 December: its page gave 116 characters, the model was never asked, and the record theft of $10 billion
    was left out as "not important enough"."""
    f = OF.Feed("chainalysis", "Chainalysis", "https://c.example/feed", "crypto_research", "", topic="crypto", says=True)
    summary = "Crypto theft hit a record $10 billion in 2026. Losses more than doubled year over year, fueled by major nation-state hacks. " * 2
    it = {"feed": f, "at": NOW, "title": "Crypto Theft Tops $10 Billion", "url": "https://c.example/1", "summary": summary}
    asked: list[str] = []

    def ask(system: str, user: str, schema: dict[str, Any]) -> Any:
        asked.append(user)
        if "supported" in schema["properties"]:
            return {"supported": True, "why": ""}
        return {"caption": "Crypto theft hit a record $10 billion in 2026, Chainalysis says.", "importance": 7}

    got = OF.caption(it, "Chainalysis in Action: a sidebar teaser.", ask)
    assert asked and got["importance"] == 7 and got["text"].endswith("Chainalysis says.")
    bare = OF.caption({**it, "summary": ""}, "Chainalysis in Action: a sidebar teaser.", ask)
    assert bare["importance"] is None and bare["problems"] == ["the document could not be read: 40 characters"]


class Router:
    def change(self, coin: str, start: datetime, end: datetime, **k: Any) -> dict[str, Any] | None:
        return {"venue": "gmx", "pct": 1.234} if coin == "BTC" else None

    def confirm(self, *a: Any) -> dict[str, Any] | None:
        return {"venue": "coinbase"}


def test_the_market_is_a_note_for_the_desk() -> None:
    r = C.reaction(Router(), {"text": "Bitcoin Core fixes a bug.", "at": NOW - timedelta(hours=1)}, NOW)
    assert r and r["coin"] == "BTC" and r["pct"] == 1.23 and r["confirmed_by"] == "coinbase"
    assert C.reaction(Router(), {"text": "Bitcoin and Ethereum rise.", "at": NOW - timedelta(hours=1)}, NOW) is None


def test_every_crypto_source_has_a_licence_row() -> None:
    for f in C.BY_KEY.values():
        assert licence.licence_class(f.licence) != "unknown", f.key
    for k in ("okx", "binance", "kraken", "defillama"):
        assert k in registry.INTERNAL_BLOCKED  # OpenTape lists them, their terms still refuse


def test_a_pass_stores_the_news_once_and_publishes_nothing(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(WJ, "_LOCAL", {})
    monkeypatch.setattr(WJ, "LANES", {"crypto": {"exchanges": 60, "votes": 60, "leads": 60}})
    web = Web({"new-listings": kucoin("Power Protocol (POWER) Listed on KuCoin"), "snapshot": {"data": {"proposals": [vote(body="Raise the cap on the market. " * 20)]}}})

    def ask(system: str, user: str, schema: dict[str, Any]) -> Any:
        return {"supported": True, "why": ""} if "supported" in schema["properties"] else {"caption": "Aave DAO votes to raise the cap, with 90.0% of votes for.", "importance": 7}

    for k in range(2):
        WJ.run("crypto", db, ON, ask=ask, make_fetch=lambda: web, now=NOW + timedelta(minutes=2 * k))
    drafts = list(db.scalars(select(InvDraft).order_by(InvDraft.id)))
    assert [d.headline for d in drafts] == ["KuCoin lists POWER.", "Aave DAO votes to raise the cap, with 90.0% of votes for."]
    assert drafts[0].licence == "publishable" and drafts[1].licence == "blocked" and {d.review for d in drafts} == {"pending"}
    st = db.get(ExSetting, "intel.wire_crypto").value
    assert st["lanes"]["leads"]["fails"] == 0 and st.get("leads") is None  # no search engine on this machine: nothing happens
