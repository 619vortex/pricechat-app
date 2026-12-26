"""Discovery in every company's filings and in futures positioning, and the desk's memory (2026-12-20). No network: filings here are made up."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.intel import desk as D
from app.intel import edgar as E
from app.intel import investigate as INV
from app.intel import newsvisuals as V
from app.intel import official as OF
from app.intel import positioning as P
from app.intel import wire as W
from app.models.investigations import InvCase, InvDraft

NOW = datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)
UNI = {100: (300, "ACME", "ACME HOLDINGS INC"), 200: (2500, "SMOL", "Smol Corp"), 300: (5000, "TINY", "Tiny Co")}
FILED = {"accn": "0001-26-1", "cik": 100, "at": NOW, "folder": "https://www.sec.gov/Archives/edgar/data/100/0001261/", "items": []}


def form(owner: str = "DOE JANE Q", code: str = "P", shares: float = 10_000, price: float = 200, day: str = "2026-12-16", who: str = "<isOfficer>1</isOfficer><officerTitle>Chief Executive Officer</officerTitle>", cik: int = 100) -> str:
    return (f"<ownershipDocument><issuer><issuerCik>{cik:010d}</issuerCik><issuerName>ACME</issuerName><issuerTradingSymbol>ACME</issuerTradingSymbol></issuer><reportingOwner><rptOwnerName>{owner}</rptOwnerName>{who}</reportingOwner>"
            f"<aff10b5One>0</aff10b5One><nonDerivativeTransaction><transactionDate><value>{day}</value></transactionDate><transactionCode>{code}</transactionCode><transactionShares><value>{shares}</value></transactionShares>"
            f"<transactionPricePerShare><value>{price}</value></transactionPricePerShare></nonDerivativeTransaction></ownershipDocument>")


def find(text: str, others: Any = (), history: Any = (), first: date | None = None) -> Any:
    f4 = E.form4(text)
    assert f4
    return E.insider_find(f4, FILED, list(others), list(history), first, UNI)


def test_an_insiders_purchase_is_told_with_how_rare_it_is() -> None:
    f = find(form())
    assert f["text"] == "Acme Holdings chief executive Jane Doe buys $2.0 million of the company's shares."
    f = find(form(), history=[(date(2024, 3, 4), 3e6), (date(2025, 1, 6), 5e5)], first=date(2021, 10, 1))
    assert f["text"].endswith("the largest insider purchase there since March 2024.")
    f = find(form(), history=[(date(2025, 1, 6), 5e5)], first=date(2021, 10, 1))
    assert f["text"].endswith("the most since at least October 2021.")
    assert "since" not in find(form(), history=[(date(2026, 11, 2), 9e6)], first=date(2021, 10, 1))["text"]
    planned = form().replace("<aff10b5One>0</aff10b5One>", "<aff10b5One>true</aff10b5One>")       # a purchase set up months before says so
    assert find(planned, history=[(date(2025, 1, 6), 5e5)], first=date(2021, 10, 1))["text"] == (
        "Acme Holdings chief executive Jane Doe buys $2.0 million of the company's shares under a plan set in advance, the most since at least October 2021.")


def test_what_is_not_a_purchase_by_an_insider_is_left_out() -> None:
    assert find(form(shares=100)) is None  # small
    assert find(form(code="A")) is None and find(form(code="M")) is None  # an award, an option exercised
    assert find(form(code="S")) is None and "sells $120.0 million" in find(form(code="S", shares=600_000))["text"]
    assert find(form(price=0)) is None
    assert find(form(cik=300)) is None  # too small a company
    holder = "<isTenPercentOwner>1</isTenPercentOwner>"
    assert find(form("BIG FUND LP", who=holder)) is None and find(form("BIG FUND LP", who=holder, shares=100_000))["text"].startswith("Big Fund buys $20.0 million more of Acme Holdings. It already held over 10%")


def test_one_buyer_on_two_forms_is_added_up_and_three_buyers_are_a_run() -> None:
    d = date(2026, 12, 15)
    f = find(form(shares=3_000), others=[{"cik": 100, "who": "Jane Doe", "usd": 600_000, "day": d}])
    assert "$1.2 million" in f["text"] and f["evidence"]["people"] == ["Jane Doe"]
    f = find(form(shares=1_000), others=[{"cik": 100, "who": w, "usd": 300_000, "day": d} for w in ("A B", "C D")])
    assert f["text"] == "Three Acme Holdings insiders buy $800,000 of its shares within 14 days."
    assert find(form(shares=1_000), others=[{"cik": 100, "who": w, "usd": 300_000, "day": d - timedelta(days=30)} for w in ("A B", "C D")]) is None


def test_a_stake_belongs_to_the_one_who_has_it_not_to_the_first_name() -> None:
    def person(name: str, pct: float) -> str:
        return f"<reportingPersonInfo><reportingPersonName>{name}</reportingPersonName><percentOfClass>{pct}</percentOfClass></reportingPersonInfo>"

    text = "<issuerCIK>0000000100</issuerCIK>" + person("Old Holder Limited", 0) + person("Cherry Investments S.a r.l.", 11.4) + person("Parent Corp", 11.4)
    assert E.stake(text, FILED, UNI)["text"] == "Cherry Investments reports an 11.4% stake in Acme Holdings."
    got = E.stake(text + "<fundsSource>shares issued under the Agreement and Plan of Merger</fundsSource>", FILED, UNI)
    assert got["text"] == "Cherry Investments reports an 11.4% stake in Acme Holdings, received through a merger."
    assert E.stake("<issuerCIK>0000000100</issuerCIK>" + person("X", 3), FILED, UNI) is None


def test_a_stake_that_moves_is_told_with_both_figures_and_housekeeping_is_not() -> None:
    def filing(*people: tuple[str, float]) -> str:
        return "<issuerCIK>0000000100</issuerCIK>" + "".join(
            f"<reportingPersonInfo><reportingPersonName>{n}</reportingPersonName><percentOfClass>{p}</percentOfClass></reportingPersonInfo>" for n, p in people)

    class Fetch:  # EDGAR: the company's 13D list, newest first, and each filing
        files = {"0001-26-3": filing(("ICAHN ENTERPRISES L.P.", 4.53)), "0001-26-2": filing(("Someone Else LLC", 9.0)), "0001-26-1": filing(("Icahn Enterprises L.P.", 6.28))}

        def text(self, url: str) -> str:
            if "browse-edgar" in url:
                return "".join(f"<entry><accession-number>{a}</accession-number><filing-date>2026-12-1{i}</filing-date></entry>" for i, a in enumerate(self.files))
            return self.files[url.rsplit("/", 1)[1].removesuffix(".txt")]

    f = Fetch()
    now = f.files["0001-26-3"]
    before = E.earlier(f, 100, "0001-26-3", E.holder_name(max(E.holdings(now))[1]))
    assert before == (6.28, "0001-26-1")                                                              # the same holder, not the filing just before
    got = E.moved(now, FILED, UNI, before)
    assert got["text"] == "Icahn Enterprises's stake in Acme Holdings falls below 5%, to 4.53% from 6.28%." and got["evidence"]["crossed"] == [5]
    assert E.moved(filing(("Icahn Enterprises", 7.0)), FILED, UNI, (6.28, "0001-26-1")) is None     # under 2 points, no step crossed
    assert E.moved(filing(("Icahn Enterprises", 9.9)), FILED, UNI, (10.1, "0001-26-1"))["text"].endswith("falls to 9.9%, from 10.1%.")
    assert E.moved(now, FILED, UNI, None) is None                                               # no earlier figure: no story
    assert E.company_name("LAS VEGAS SANDS CORP") == "Las Vegas Sands" and E.company_name("IES HOLDINGS, INC.") == "IES Holdings"


def q(vals: list[float], end: date = date(2026, 9, 30)) -> list[tuple[date, float]]:
    ends = []
    while len(ends) < len(vals):
        ends.append(end)
        end = (end.replace(day=1) - timedelta(days=62)).replace(day=1) - timedelta(days=1)
        end = (end.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1) if end.month in (3, 6, 9, 12) else end
    return list(zip(reversed(ends), vals))


def test_a_quarter_is_news_only_when_it_breaks_the_companys_own_history() -> None:
    from datetime import date as d

    ends = [d(y, m, x) for y in range(2022, 2027) for m, x in ((3, 31), (6, 30), (9, 30), (12, 31))][:19]
    flat = [(e, 1e9) for e in ends]
    assert E.quarter_story("ACME", flat, flat) is None
    loss = [*flat[:-1], (ends[-1], -2e8)]
    assert E.quarter_story("ACME", flat, loss)[0].startswith("ACME reports a quarterly loss of $200 million, its first in at least 4 years.")
    again = [*flat[:15], (ends[15], -1e8), *flat[16:-1], (ends[-1], -2e8)]
    assert E.quarter_story("ACME", flat, again) is None  # it lost money a year ago as well
    fall = [*flat[:-1], (ends[-1], 8e8)]
    assert "revenue falls 20% to $800 million, the first fall in at least" in E.quarter_story("ACME", fall, flat)[0]
    hole = flat[:10] + loss[11:]  # a missing quarter: "first since" can't be claimed across it
    assert E.quarter_story("ACME", flat, hole) is None


def test_the_fourth_quarter_is_the_year_less_nine_months() -> None:
    def row(a: str, b: str, v: float, filed: str = "2026-02-01") -> dict[str, Any]:
        return {"start": a, "end": b, "val": v, "filed": filed}

    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [row("2025-01-01", "2025-03-31", 10), row("2025-04-01", "2025-06-30", 11), row("2025-07-01", "2025-09-30", 12), row("2025-01-01", "2025-09-30", 33),
                                                                   row("2025-01-01", "2025-12-31", 50), row("2025-01-01", "2025-03-31", 9, "2026-04-01")]}}}}}
    assert [v for _, v in E.quarterly(facts, ("Revenues",))] == [9, 11, 12, 17]


def test_a_52_week_year_keeps_its_12_and_16_week_quarters() -> None:
    """Costco reports 12, 12, 12 and 16 weeks: its first nine months are 252 days and its fourth quarter 112. Both were once dropped, and
    the hole left cut the company's history short."""
    def row(a: str, b: str, v: float) -> dict[str, Any]:
        return {"start": a, "end": b, "val": v, "filed": "2026-12-16"}

    rows = [row("2024-09-02", "2024-11-24", 62), row("2024-11-25", "2025-02-16", 63), row("2025-02-17", "2025-05-11", 63),
            row("2024-09-02", "2025-05-11", 188), row("2024-09-02", "2025-08-31", 275),            # 36 weeks, then the 52-week year
            row("2025-09-01", "2025-11-23", 67), row("2025-11-24", "2026-02-15", 70), row("2026-02-16", "2026-05-10", 71),
            row("2025-09-01", "2026-05-10", 208), row("2025-09-01", "2026-08-30", 302), row("2026-08-31", "2026-11-22", 76)]
    q = E.quarterly({"facts": {"us-gaap": {"Revenues": {"units": {"USD": rows}}}}}, ("Revenues",))
    assert [v for _, v in q] == [62, 63, 63, 87, 67, 70, 71, 94, 76]
    assert E._unbroken(q) == q                                                   # 84- and 112-day steps are not holes
    assert E._unbroken(q[:3] + q[5:]) == q[5:]                                   # a missing quarter still is


def test_names_are_written_as_people_write_them() -> None:
    assert E.company_name("KLA CORP") == "KLA" and E.company_name("DELTA AIR LINES, INC.") == "Delta Air Lines" and E.company_name("JPMorgan Chase & Co") == "JPMorgan Chase"
    assert E._person("MUSK ELON R") == "Elon Musk" and E._person("Berkshire Hathaway Inc") == "Berkshire Hathaway Inc"


def test_only_companies_people_know_and_items_that_can_be_news() -> None:
    f = {"cik": 100, "items": ["5.02", "9.01"], "at": NOW}
    assert E.wanted(f, UNI) and not E.wanted({**f, "items": ["5.07"]}, UNI)
    assert not E.wanted({**f, "cik": 200}, UNI) and E.wanted({**f, "cik": 200, "items": ["1.03"]}, UNI) and not E.wanted({**f, "cik": 300, "items": ["1.03"]}, UNI)


def test_positions_are_news_at_an_extreme_or_a_change_of_side() -> None:
    days = [date(2024, 1, 2) + timedelta(days=7 * i) for i in range(150)]
    today = days[-1] + timedelta(days=4)
    up = [(d, 50_000.0 + 1_000 * (i % 7), 300_000.0) for i, d in enumerate(days)]
    assert P.story("gold", "Money managers", up, today) is None
    low = [*up[:-1], (days[-1], 20_000.0, 300_000.0)]
    assert P.story("gold", "Money managers", low, today)[0].startswith("Money managers are the least bullish on gold in records going back to January 2024: 20,000 contracts net long")
    turn = [*up[:-1], (days[-1], -20_000.0, 300_000.0)]
    assert "turn net short on gold for the first time in records" in P.story("gold", "Money managers", turn, today)[0]
    assert P.story("gold", "Money managers", turn, today + timedelta(days=20)) is None  # stale


def test_a_series_is_drawn_and_nonsense_is_refused() -> None:
    rows = [("2025-03-31", 5e6), ("2025-06-30", -2e6), ("2025-09-30", 3e6)]
    for form_ in ("bars", "line"):
        assert V.series(rows, form=form_, title="t", unit="$", note="n").startswith(b"\x89PNG")
    with pytest.raises(V.VisualError):
        V.series(rows[::-1], form="bars", title="t", unit="$", note="n")


# --- the desk ------------------------------------------------------------------------------------------------------------------------


def story(n: int, *, ticker: str = "ACME", text: str = "", usd: float = 2e6) -> dict[str, Any]:
    return {"key": f"insider:{n}", "size": usd, "kind": "insider", "at": NOW, "fresh": False, "major": False, "flag": "", "text": text or f"{ticker} director number{n} buys stock lot{n}.", "sources": ["Form 4, SEC"], "licences": ["sec_edgar"],
            "url": "https://www.sec.gov/x", "trigger": {"kind": "filing", "subject": ticker, "ticker": ticker, "name": ticker, "cls": "stock", "at": NOW.isoformat()}, "evidence": {"usd": usd, "role": "director", "place": 900, "people": ["x"]}}


def test_the_owners_verdicts_change_the_next_decision(db: Session) -> None:
    before = D.judge(db, story(0, ticker="NEXT"), NOW)
    for i in range(6):
        d = W.store(db, story(i, ticker=f"T{i}"), None, NOW)
        assert d and d.chart_meta["desk"]["why"]
        INV.review(db, d.id, "rejected", "too small to matter")
    after = D.judge(db, story(9, ticker="NEXT"), NOW)
    assert after["score"] < before["score"] - 8 and "0 wanted, 6 not" in " ".join(after["why"])
    assert before["score"] - after["score"] <= D.PULL + 1  # learning leans, it never decides alone
    p = D.progress(db, NOW + timedelta(minutes=1))
    assert p["verdicts"] == {"good": 0, "rejected": 6} and p["lessons"][0]["weight"] < 0


def test_the_same_story_in_other_words_is_not_told_twice(db: Session) -> None:
    a = W.store(db, story(1, usd=9e8, text="ACME agrees to buy Bolt for $3.2 billion in cash."), None, NOW)
    b = W.store(db, story(2, text="ACME to buy Bolt in cash for $3.2 billion."), None, NOW)
    assert a and b and b.chart_meta["desk"]["decision"] == "reject" and b.chart_meta["desk"]["copy_of"] == a.id
    c = D.judge(db, story(3, text="ACME chief executive resigns after an audit."), NOW)
    assert "copy_of" not in c and any("already" in w for w in c["why"])


def test_a_restated_year_gives_no_fourth_quarter() -> None:
    """AppLovin's chart showed revenue of minus $488 million: 2023 without the business it sold, less nine months with it."""
    def r(a: str, b: str, v: float, filed: str) -> dict[str, Any]:
        return {"start": a, "end": b, "val": v, "filed": filed}

    rows = [r("2023-01-01", "2023-03-31", 10, "2023-05-01"), r("2023-01-01", "2023-09-30", 33, "2023-11-01"), r("2023-01-01", "2023-12-31", 45, "2024-02-20"), r("2024-01-01", "2024-03-31", 7, "2024-05-01")]
    get = lambda x: E.quarterly({"facts": {"us-gaap": {"Revenues": {"units": {"USD": x}}}}}, ("Revenues",))  # noqa: E731
    assert (date(2023, 12, 31), 12) in get(rows)
    for year in (25, 40):  # below the nine months, and above them: both wrong
        assert [d for d, _ in get([*rows, r("2023-01-01", "2023-12-31", year, "2026-02-20")])] == [date(2023, 3, 31), date(2024, 3, 31)]
    assert (date(2023, 12, 31), 12) in get([*rows, r("2023-01-01", "2023-12-31", 45, "2025-02-20")])  # told again, unchanged


def test_the_press_release_and_the_quarterly_report_are_one_set_of_results(db: Session) -> None:
    """Told twice on 20 December: the first is filed under "8k:MU", the second under "MU"."""
    one = {**story(1, text="Micron Technology reports first-quarter fiscal 2027 revenue of $63.61 billion and GAAP net income of $47.21 billion."), "kind": "official", "size": 8.0}
    one["trigger"] = {**one["trigger"], "subject": "8k:MU", "ticker": "MU"}
    two = {**story(2, text="Micron quarterly revenue reaches $63.6 billion, up from $13.6 billion a year earlier. Net income $47.2 billion."), "kind": "filing"}
    two["trigger"] = {**two["trigger"], "subject": "MU", "ticker": "MU"}
    a = W.store(db, one, None, NOW)
    assert a and D.judge(db, two, NOW).get("copy_of") == a.id
    other = {**two, "trigger": {**two["trigger"], "subject": "AVGO", "ticker": "AVGO"}, "text": "Broadcom annual revenue rises 67% to $106.5 billion. Net income $45.5 billion."}
    assert "copy_of" not in D.judge(db, other, NOW)
    deal = {**one, "text": "Micron agrees to buy Bolt for $3.2 billion in cash."}
    assert "copy_of" not in D.judge(db, deal, NOW)


def test_the_same_notice_about_another_coin_is_another_story(db: Session) -> None:
    def notice(i: int, coin: str) -> dict:
        return {**story(i, text=f"Upbit to delist {coin} on January 18."), "kind": "exchange", "trigger": {"kind": "official", "subject": "ex:upbit", "cls": "crypto", "at": NOW.isoformat()}}

    a = W.store(db, notice(1, "AHT"), None, NOW)
    assert a and "copy_of" not in D.judge(db, notice(2, "CVC"), NOW) and D.judge(db, notice(3, "AHT"), NOW).get("copy_of") == a.id


def test_an_event_of_weeks_ago_is_not_news() -> None:
    """Fox closed its purchase of Roku on 6 November; a filing of 16 December mentioned it and it was rated a top story."""
    at = datetime(2026, 12, 16, 21, tzinfo=timezone.utc)
    src = "As previously disclosed, on November 6, 2026, Fox completed its acquisition of Roku. Net sales for the quarter ended November 30, 2026 rose."
    assert OF.old_event("Fox Corporation completes its acquisition of Roku, Inc. on November 6, 2026.", "", src, at) == "old news: it happened on 6 November 2026"
    assert OF.old_event("Fox completes its acquisition of Roku.", "2026-11-06", src, at)
    assert not OF.old_event("Fox completes its acquisition of Roku.", "2026-10-01", src, at)  # a day the document doesn't give
    assert not OF.old_event("Fox reports quarterly sales.", "2026-11-30", src, at)  # the end of a period
    assert not OF.old_event("Omnicom says its president resigns on December 15, 2026.", "2026-12-15", src, at)
    assert not OF.old_event("Globe Life says its chief executive retires on April 29, 2027.", "", src, at)


def test_a_result_close_to_zero_is_not_written_as_a_loss_of_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    ends = [date(2025, 9, 30), date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)]
    monkeypatch.setattr(E, "date", type("Day", (date,), {"today": classmethod(lambda cls: date(2026, 12, 20))}))
    for loss, said in ((-2e5, False), (-3e8, True)):
        monkeypatch.setattr(E, "quarterly", lambda facts, names, loss=loss: [(d, 4.5e8 if names is E.REVENUE else loss / 4) for d in ends])
        monkeypatch.setattr(E, "_unbroken", lambda x: x)
        line = E.background(type("F", (), {"json": lambda self, u: {}})(), 1, "Alkermes")["line"]
        assert ("net loss" in line) == said and line.endswith(".")


def test_an_entity_is_told_by_the_firm_its_own_filing_shows() -> None:
    """Unity, 16 December: "director SLTA IV sells $207.0 million" named a general partner nobody knows; seven of the filing's eight
    reporting owners are Silver Lake entities."""
    owners = [("SLTA IV (GP), L.L.C.", "director"), ("Silver Lake Partners IV, L.P.", "director"), ("Silver Lake Technology Investors IV (Delaware II), L.P.", "director"),
              ("SLP Union Aggregator, L.P.", "director"), ("Silver Lake Technology Associates IV, L.P.", "director"), ("Silver Lake Group, L.L.C.", "director"), ("Durban Egon", "director")]
    who = "".join(f"<reportingOwner><reportingOwnerId><rptOwnerName>{n}</rptOwnerName></reportingOwnerId><reportingOwnerRelationship><isDirector>1</isDirector></reportingOwnerRelationship></reportingOwner>" for n, _ in owners)
    f4 = E.form4(form(code="S", shares=4e6, price=51.75, who="").replace("<reportingOwner><rptOwnerName>DOE JANE Q</rptOwnerName></reportingOwner>", who).replace("<reportingOwner>", "<reportingOwner>", 1))
    assert f4 and f4["firm"] == "Silver Lake"
    assert E.named(f4["owners"][0][0], f4) == "Silver Lake (through SLTA IV)"
    assert E.named("Silver Lake Partners IV", f4) == "Silver Lake Partners IV"            # the name already says it
    assert E.named("Egon Durban", f4) == "Egon Durban"                                     # a person is a person
    assert E.firm([("Alpha Capital LLC", "holder"), ("Beta Partners LP", "holder")]) == ""  # nothing shared, nothing made up
    assert E.firm([("Jane Doe", "director")]) == ""


def test_four_measures_say_what_kind_of_story_it_is(db: Session) -> None:
    relay = {**story(1, text="ACME names a new chief financial officer."), "kind": "official", "size": 6.0}
    record = {**story(2, text="ACME director Jo Bloggs buys $4.0 million of the company's shares, the most since at least May 2021."),
              "evidence": {"usd": 4e6, "role": "director", "place": 300, "record_since": "2021-05-01"}}
    a, b = D.measures(relay, {"decision": "pass"}, NOW), D.measures(record, {"decision": "pass"}, NOW)
    assert b["originality"]["value"] > a["originality"]["value"] and "announced by nobody" in b["originality"]["why"]
    assert b["confidence"]["value"] > a["confidence"]["value"]                           # counted from the filing, not read from a page
    assert D.measures(record, {"decision": "investigate"}, NOW)["confidence"]["value"] < D.LOW_CONFIDENCE
    assert D.measures(record, {"decision": "reject"}, NOW)["confidence"]["value"] == 0
    old = D.measures({**record, "at": NOW - timedelta(hours=12)}, None, NOW)["urgency"]["value"]
    assert b["urgency"]["value"] == 100 and 10 <= old <= 16                               # halves about every four hours
    d = W.store(db, record, None, NOW)
    assert d and set(d.chart_meta["desk"]["measures"]) == {"originality", "importance", "urgency", "confidence"}


def test_a_story_waiting_for_a_second_source_is_never_a_lead(db: Session) -> None:
    big = {**story(3, usd=5e8), "major": True}
    sure, unsure = D.judge(db, big, NOW, gate={"decision": "pass"}), D.judge(db, big, NOW, gate={"decision": "investigate"})
    assert sure["decision"] == "lead" and unsure["decision"] == "run" and any("not a lead: confidence" in w for w in unsure["why"])


def test_our_own_finding_outranks_the_same_weight_told_again(db: Session) -> None:
    told = {**story(4, text="ACME says its board approves a dividend."), "kind": "official", "size": 6.0}
    found = {**told, "text": "ACME pays its first dividend in at least 10 years.", "key": "x:5"}
    assert D.judge(db, found, NOW)["score"] > D.judge(db, told, NOW)["score"]


def test_a_story_found_wrong_lowers_confidence_in_stories_like_it_not_their_interest(db: Session) -> None:
    from app.intel import editorial as EDIT

    before = D.judge(db, story(20, ticker="NEXT"), NOW)
    d = W.store(db, story(21, ticker="WRONG"), None, NOW)
    assert d
    EDIT.mark_mistake(db, d.id, "the amount was the option grant, not a purchase", NOW)
    after = D.judge(db, story(22, ticker="NEXT"), NOW + timedelta(minutes=1))
    c0, c1 = before["measures"]["confidence"], after["measures"]["confidence"]
    assert c1["value"] == c0["value"] - 10 and "1 mistake on stories like it" in c1["why"]
    assert not any("learned" in w for w in after["why"])                                  # interest is untouched
    assert D.progress(db, NOW + timedelta(minutes=2))["mistakes"] == 1


def test_a_source_the_gate_often_refuses_starts_with_less_confidence(db: Session) -> None:
    for i in range(5):
        d = W.store(db, {**story(30 + i, ticker=f"R{i}"), "text": "ACME reports {revenue} for the quarter."}, None, NOW)
        assert d and db.get(InvCase, d.case_id).status == "rejected"                    # an unfilled template: refused
    later = D.judge(db, story(40, ticker="FRESH"), NOW + timedelta(minutes=1))
    assert "refused by the gate" in later["measures"]["confidence"]["why"]
    assert [r[0] for r in D.progress(db, NOW + timedelta(minutes=2))["refused"]] == ["sec_edgar"]


def test_a_story_that_is_held_carries_no_label(db: Session) -> None:
    f = {**story(1, usd=1e4), "fresh": True}
    d = W.store(db, f, None, NOW)
    assert d and d.chart_meta["desk"]["decision"] in ("hold", "reject") and d.chart_meta["label"] == "" and db.get(InvDraft, d.id)


# --- the job, end to end ---------------------------------------------------------------------------------------------------------------


class Sec:
    """The SEC's pages for one insider purchase and one 8-K."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def json(self, url: str) -> Any:
        if url.endswith("company_tickers.json"):
            return {str(i): {"cik_str": c, "ticker": t, "title": n} for i, (c, t, n) in enumerate([(100, "ACME", "Acme Holdings Inc"), *((1000 + i, f"X{i}", f"Other {i}") for i in range(4100))])}
        raise OSError("not here")

    def text(self, url: str) -> str:
        self.calls.append(url)
        if "getcurrent" in url:
            form_ = url.split("type=")[1].split("&")[0]
            row = lambda f, n, role, items="": f'<entry><title>{f} - Acme Holdings Inc (0000000100) ({role})</title><updated>{(NOW - timedelta(minutes=9)).isoformat()}</updated><id>x:accession-number={n}</id>{items}</entry>'  # noqa: E731
            return row("4", "0001-26-000004", "Issuer") if form_ == "4" and "start=0" in url else row("8-K", "0001-26-000008", "Filer", "Item 1.01: x") if form_ == "8-K" and "start=0" in url else ""
        if "daily-index" in url:
            raise OSError("no index")
        if url.endswith("0001-26-000004.txt"):
            return form()
        if url.endswith("-index.htm"):
            return '<tr><td><a href="/ix?doc=/Archives/edgar/data/100/000126000008/a.htm">a.htm</a></td><td>8-K</td></tr>'
        if url.endswith("a.htm"):
            return "<p>" + "Acme Holdings agrees to buy Bolt for $3.2 billion in cash. " * 9 + "</p>"
        raise OSError(url)

    def bytes(self, url: str) -> bytes:
        raise OSError("not here")


def test_the_discovery_job_finds_tells_once_and_goes_on_after_a_restart(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from app.intel import wirejobs as WJ

    monkeypatch.setattr(WJ, "_LOCAL", {})
    monkeypatch.setattr(WJ, "_now", lambda: NOW)
    monkeypatch.setattr(WJ, "LANES", {"discover": {k: 60 for k in ("companies", "insiders", "stakes", "quarters")}})
    on = SimpleNamespace(intel_wire="shadow", is_production=False, confirmed_data_sources="SEC EDGAR", intel_enabled=True)
    sec = Sec()

    def ask(system: str, user: str, schema: dict[str, Any]) -> Any:
        return {"supported": True, "why": ""} if "supported" in schema["properties"] else {"caption": "Acme Holdings agrees to buy Bolt for $3.2 billion in cash.", "importance": 8}

    r = WJ.run("discover", db, on, ask=ask, make_fetch=lambda: sec, now=NOW)
    assert all(x["ok"] for x in r["lanes"].values()) and len(r["drafts"]) == 2
    texts = [db.get(InvDraft, i) for i in r["drafts"]]
    assert any(d.body.startswith("JUST IN: Acme Holdings agrees to buy Bolt for $3.2 billion") for d in texts) and any("Jane Doe buys $2.0 million" in d.body for d in texts)
    assert all(d.licence == "publishable" for d in texts)
    monkeypatch.setattr(WJ, "_LOCAL", {})  # a restart
    n = len(sec.calls)
    assert WJ.run("discover", db, on, ask=ask, make_fetch=lambda: sec, now=NOW + timedelta(minutes=2))["drafts"] == []
    assert not any(c.endswith(("a.htm", "000004.txt")) for c in sec.calls[n:])  # nothing is read twice


def test_a_press_release_under_any_name_is_found_through_the_filings_index():
    """Carnival's results, 18 December 2026: the filing's page names no exhibit 99, so only its cover was read and the story had no figure."""
    from types import SimpleNamespace

    from app.intel import official as OF
    root = "https://www.sec.gov/Archives/edgar/data/815097/000081509726000121/"
    pages = {root + "ccl-1.htm": "<p>See the press release.</p>", root + "0000815097-26-000121-index.htm": '<tr><td>1</td><td><a href="/ix?doc=/Archives/edgar/data/815097/000081509726000121/ccl-1.htm">ccl-1.htm</a></td><td>8-K</td></tr>'
             '<tr><td>2</td><td><a href="/Archives/edgar/data/815097/000081509726000121/release.htm">release.htm</a></td><td>EX-99.1</td></tr>', root + "release.htm": "<p>Revenues of $26.6 billion.</p>"}
    it = {"url": root + "ccl-1.htm", "feed": SimpleNamespace(key="8k:CCL")}
    assert "$26.6 billion" in OF.read_document(SimpleNamespace(text=pages.__getitem__), it)
    del pages[root + "0000815097-26-000121-index.htm"]
    assert "press release" in OF.read_document(SimpleNamespace(text=pages.__getitem__), it)


def test_a_trade_deal_or_a_takeover_is_market_news_and_a_fishing_quota_is_not():
    from app.intel import wire
    assert wire._market_words("EU and India sign free trade agreement liberalising over 96% of EU exports to India.")
    assert wire._market_words("European Commission approves Boston Scientific's acquisition of Penumbra, subject to conditions.")
    assert not wire._market_words("EU and UK agree 2027 fishing opportunities for EU fishers.")


def test_the_record_starts_when_the_companys_own_insiders_began_to_report() -> None:
    """Seaport Therapeutics, December 2026: newly listed, and its first purchases were called "the most since at least July 2021"."""
    assert "since" not in find(form(), first=None)["text"]  # no earlier form at all
    assert "since" not in find(form(), first=date(2026, 3, 18))["text"]  # foreign companies' directors report since March 2026
    assert find(form(), first=date(2025, 6, 2))["text"].endswith("the most since at least June 2025.")


def test_the_data_set_gives_each_companys_first_form_bought_or_not() -> None:
    import io
    import zipfile
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("SUBMISSION.tsv", "ACCESSION_NUMBER\tFILING_DATE\tDOCUMENT_TYPE\tISSUERCIK\na\t10-AUG-2026\t4\t100\nb\t03-JUL-2026\t4\t100\nc\t05-JUL-2026\t4\t200\n")
        z.writestr("REPORTINGOWNER.tsv", "ACCESSION_NUMBER\tRPTOWNER_RELATIONSHIP\na\tDirector\nb\tOfficer\nc\tDirector\n")
        z.writestr("NONDERIV_TRANS.tsv", "ACCESSION_NUMBER\tTRANS_CODE\tTRANS_DATE\tTRANS_SHARES\tTRANS_PRICEPERSHARE\na\tP\t08-AUG-2026\t100\t50\nb\tS\t01-JUL-2026\t100\t50\nc\tA\t01-JUL-2026\t100\t0\n")
    rows, filed = E.past_purchases(SimpleNamespace(bytes=lambda u: raw.getvalue()), "2026q3")
    assert rows == [("ins:100", date(2026, 8, 8), 5000.0)] and filed == {100: date(2026, 7, 3), 200: date(2026, 7, 5)}


def test_a_comma_after_a_figure_is_not_part_of_it() -> None:
    from app.intel import official as OF
    assert OF.caption_problems("Old National Bancorp approves a $700 million share repurchase program through February 29, 2028.", "Old National Bancorp approves, through February 29, 2028, the repurchase of $700 million of share capital under a program.") == []
    assert "figures not in the document: 2029" in OF.caption_problems("Old National Bancorp approves a $700 million share repurchase program through February 29, 2029.", "Old National Bancorp approves, through February 29, 2028, the repurchase of $700 million of share capital under a program.")


def test_the_context_line_spells_the_company_as_the_story_does(monkeypatch: Any) -> None:
    from app.intel import wirejobs as J
    monkeypatch.setattr(J, "_universe", lambda t: {})
    monkeypatch.setattr(J.ED, "background", lambda *a: {"line": "Blackberry had revenue of $636 million.", "chart": {}})
    f = J._with_background({"fetch": None}, {"text": "BlackBerry reports revenue of $163.7 million.", "trigger": {"kind": "filing", "name": "Blackberry", "chart": {}}, "evidence": {}}, 1)
    assert f["context"] == "BlackBerry had revenue of $636 million."


def test_a_short_title_stands_on_the_long_one_in_the_document() -> None:
    from app.intel import official as OF
    doc = "Affiliated Managers Group names Jeffrey W. Parker as Chief Financial Officer, effective January 4, 2027."
    assert OF.caption_problems("Affiliated Managers Group names Jeffrey Parker as CFO, effective January 4, 2027.", doc) == []
    assert OF.caption_problems("Affiliated Managers Group names Jeffrey Parker as CEO, effective January 4, 2027.", doc) == ["names not in the document: CEO"]


def test_a_firm_is_not_turned_into_a_person() -> None:
    from app.intel import edgar as ED
    assert ED._person("SLTA V (GP), L.L.C.") == "SLTA V" and ED._person("BERKSHIRE HATHAWAY INC") == "Berkshire Hathaway Inc"
    assert ED._person("HUANG JEN HSUN") == "Jen Huang" and ED._person("Abell Alexander I.") == "Alexander Abell" and ED._person("Hawk Ridge Capital Management LP") == "Hawk Ridge Capital Management"
    assert ED._person("BLACKSTONE HOLDINGS III L.P.") == "Blackstone Holdings III" and ED._person("TCV XI, L.P.") == "TCV XI" and ED._person("KKR GROUP CO") == "KKR Group Co"
