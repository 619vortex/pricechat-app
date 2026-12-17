"""X originals discovery (2026-12-17): the one licence gate, the primary-source detectors on SYNTHETIC data (every template passes the figures
gate and the News Desk checks, every chart draws, every guard holds), the originality rubric, the fact gate's filing re-read and the slate.
Values are made up; nothing here touches the network or publishes."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.growth import discovery, gate, graphics, originality, primary
from app.growth import sources as src
from app.growth.detectors import primary as P
from app.growth.findings import FORMATS, Finding
from app.growth.memory import Memory
from app.newsdesk import checks

AS_OF = date(2026, 12, 17)
NOW = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
TODAY = SimpleNamespace(confirmed_data_sources="SEC EDGAR,exchange announcements,alternative_me,eia,fred")


def months(start: date, n: int, f) -> list[tuple[date, float]]:
    out = []
    y, m = start.year, start.month
    for i in range(n):
        out.append((date(y, m, 1), float(f(i))))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def all_pass(fs: list[Finding]) -> None:
    assert fs
    for f in fs:
        assert f.format in FORMATS
        for i in range(len(f.templates)):
            t = f.text(i)
            assert gate.problems(t, f) == [], (f.key, i, t, gate.problems(t, f))
            res = checks.check_post(t, source_text=t, source_names=[], max_len=gate.MAX_LEN)
            assert all(c["passed"] for c in res.checks if c["check"] not in ("figures", "figure_units")), (f.key, i, res.checks)
            assert not originality.broken(t)
        assert Finding.from_dict(f.to_dict()).text() == f.text()
        png = graphics.graphic_png(f, "x")
        assert png[:8] == b"\x89PNG\r\n\x1a\n"


# --- the one licence gate ------------------------------------------------------------------------------------------------------------


def test_licence_gate_is_strictest_wins_and_knows_aliases():
    assert src.canonical("SEC EDGAR") == "sec_edgar" and src.canonical("alternative.me") == "alternative_me"
    assert src.rights_missing(["SEC EDGAR"], TODAY) == [] and src.publish_ok(["sec_edgar", "fred"], TODAY)
    # Hyperliquid: the terms research cleared it, the owner hasn't confirmed it -> blocked for publication, still collectable
    assert src.commercial_ok("hyperliquid") and src.rights_missing(["hyperliquid"], TODAY) == ["hyperliquid"]
    assert src.status("hyperliquid", TODAY) == "awaiting owner confirmation"
    # public-domain agencies are cleared by the terms but wait for the owner's confirmation like every source
    assert src.status("bls", TODAY) == "awaiting owner confirmation" and src.status("treasury", TODAY) == "awaiting owner confirmation"
    assert src.publish_ok(["bls", "treasury"], SimpleNamespace(confirmed_data_sources="bls,U.S. Treasury"))
    # a source the terms don't allow is blocked even if someone lists it
    assert src.rights_missing(["coinbase"], SimpleNamespace(confirmed_data_sources="coinbase")) == ["coinbase"]
    assert src.status("coinbase") == "blocked" and src.rights_missing(["nobody"], TODAY) == ["nobody"] and not src.publish_ok([], TODAY)


def test_terminal_findings_use_the_same_gate():
    from app.terminal import findings as tf

    r = SimpleNamespace(sources=["SEC EDGAR", "hyperliquid"])
    assert tf.rights_missing(r, TODAY) == ["hyperliquid"]
    assert tf.rights_missing(SimpleNamespace(sources=["sec_edgar"]), TODAY) == []


def test_fred_collector_refuses_a_series_that_is_not_public_domain():
    class NoNet:
        calls = 0

        def text(self, url):  # pragma: no cover - must never be reached
            raise AssertionError("fetched")

    with pytest.raises(primary.FetchError):
        primary.fred(NoNet(), "SP500")  # S&P Dow Jones Indices' copyrighted series
    assert src.fred_public_domain("CPIAUCSL") and not src.fred_public_domain("GOLDAMGBD228NLBM")


def test_fred_csv_parsing_skips_missing_values():
    class F:
        def text(self, url):
            assert "id=DGS10" in url
            return "observation_date,DGS10\n2026-12-14,4.80\n2026-12-15,.\n2026-12-16,4.84\n"

    assert primary.fred(F(), "DGS10") == [(date(2026, 12, 14), 4.8), (date(2026, 12, 16), 4.84)]


# --- series detectors ----------------------------------------------------------------------------------------------------------------


def everyday_memory() -> Memory:
    data = {"fred:CES0500000003": months(date(2006, 3, 1), 249, lambda i: 20 + i * 0.073)}  # pay 20.00 -> ~38.1
    for k, sid in enumerate(primary.EVERYDAY):
        data[f"fred:{sid}"] = months(date(2000, 1, 1), 323, lambda i, k=k: (1 + k * 0.3) * (1 + i * 0.002 * (1 + k % 4)))
    data["fred:CPIAUCSL"] = months(date(2000, 1, 1), 323, lambda i: 170 + i * 0.5)
    return Memory.from_points(data)


def test_work_minutes_and_price_rank():
    mem = everyday_memory()
    wm = P.work_minutes(mem, AS_OF)
    all_pass(wm)
    f = wm[0]
    assert f.sources == ["bls"] and "minutes" in f.text() and f.as_of == date(2026, 11, 30)
    pr = P.price_rank(mem, AS_OF)
    all_pass(pr)
    assert "CPI" in pr[0].text() and pr[0].chart["rows"][-1]["label"] == "All items (CPI)"


def test_work_minutes_needs_fresh_data():
    mem = everyday_memory()
    assert P.work_minutes(mem, date(2027, 6, 1)) == []  # newest month more than FRESH_MONTHLY days old


def test_debt_pace_and_long_record():
    start = date(2016, 1, 4)
    pts = [(start + timedelta(days=i), 19e12 + i * 6.5e9) for i in range(0, 3999)]
    mem = Memory.from_points({"tsy:debt": pts})
    as_of = pts[-1][0] + timedelta(days=1)
    dp = P.debt_pace(mem, as_of)
    all_pass(dp)
    assert "a second" in dp[0].text(1) and dp[0].sources == ["treasury"]
    rate = months(date(2001, 1, 1), 311, lambda i: 6 - i * 0.02 if i < 250 else 1.0 + (i - 250) * 0.05)
    rate = [(date(d.year, d.month, 28), v) for d, v in rate]
    mem2 = Memory.from_points({"tsy:rate_mkt": rate})
    lr = P.long_record(mem2, rate[-1][0] + timedelta(days=3))
    all_pass(lr)
    assert "highest since" in lr[0].text()


def test_long_record_refuses_a_short_window():
    rate = [(date(2026, 1, 1) + timedelta(days=i), 4.0 + 0.001 * i) for i in range(300)]  # under a year of data
    assert P.long_record(Memory.from_points({"fred:DGS10": rate}), rate[-1][0]) == []


def test_spending_cross():
    q = [date(1990 + i // 4, 1 + 3 * (i % 4), 1) for i in range(147)]
    a = [(d, 300 + i * 7 + (i > 140) * 200) for i, d in enumerate(q)]
    b = [(d, 400 + i * 6) for i, d in enumerate(q)]
    mem = Memory.from_points({"fred:A091RC1Q027SBEA": a, "fred:FDEFX": b})
    sc = P.spending_cross(mem, q[-1] + timedelta(days=120))
    all_pass(sc)
    assert "interest" in sc[0].text().lower()


# --- filings detectors -----------------------------------------------------------------------------------------------------------


def facts(name: str, years: list[float], quarter: float, end: date = date(2026, 9, 30), filed: str = "2026-11-01",
          prev_q: tuple[float, ...] = ()) -> dict:
    annual = [(date(2016 + k, 1, 1), date(2016 + k, 12, 31), v, f"{2017 + k}-02-01", "10-K") for k, v in enumerate(years)]
    n = len(prev_q)
    qs = [(end - timedelta(days=91 * (n - k) + 91), end - timedelta(days=91 * (n - k)), v, "2026-08-01", "10-Q") for k, v in enumerate(prev_q)]
    qs.append((end - timedelta(days=91), end, quarter, filed, "10-Q"))
    return {"cik": 1, "name": name, "revenue": {"annual": annual, "quarter": qs}, "net_income": {"annual": [], "quarter": []}}


def test_quarter_beats_year_and_its_guards():
    fil = primary.Filings(as_of=AS_OF)
    fil.facts["NVDA"] = facts("NVIDIA CORP", [5e9, 6e9, 7e9, 9e9, 11e9, 17e9, 27e9, 61e9, 130e9, 190e9], 57e9)
    out = P.quarter_beats_year(fil, AS_OF)
    all_pass(out)
    assert out[0].subject == "NVDA" and "$57.00B" in out[0].text() and "Nvidia" in out[0].text()
    # an exceptional year (a one-off charge) is never the yardstick; the next normal one is
    fil.facts["NVDA"] = facts("NVIDIA CORP", [20e9, 21e9, 4e9, 22e9, 23e9, 24e9, 25e9, 26e9, 27e9, 28e9], 21.5e9)
    assert all("2018" not in f.text() for f in P.quarter_beats_year(fil, AS_OF))
    # an unusually weak quarter never "beats a year"
    fil.facts["NVDA"] = facts("NVIDIA CORP", [1e9, 2e9, 3e9, 4e9, 5e9, 6e9, 7e9, 8e9, 30e9, 40e9], 6e9, prev_q=(12e9, 12e9, 13e9, 12e9))
    assert P.quarter_beats_year(fil, AS_OF) == []
    # a stale filing is skipped
    fil.facts["NVDA"] = facts("NVIDIA CORP", [5e9, 6e9, 7e9, 9e9, 11e9, 17e9, 27e9, 61e9, 130e9, 190e9], 57e9, filed="2026-05-01")
    assert P.quarter_beats_year(fil, AS_OF) == []


def frames_filings() -> primary.Filings:
    fil = primary.Filings(as_of=AS_OF)
    fil.tickers = {1: "AAPL", 2: "GOOGL"}
    bb = [{"cik": 1, "entityName": "Apple Inc.", "val": 90e9, "end": "2025-09-27"}, {"cik": 2, "entityName": "Alphabet Inc.", "val": 45e9, "end": "2025-12-31"},
          {"cik": 3, "entityName": "PROSHARES TRUST II", "val": 99e9, "end": "2025-12-31"}]
    bb += [{"cik": 100 + i, "entityName": "COMPANY " + "".join(chr(65 + (i // 26 ** k) % 26) for k in range(2)) + " INC", "val": 1e9 + i * 1e7,
            "end": "2025-12-31"} for i in range(120)]
    word = lambda i: "".join(chr(65 + (i // 26 ** k) % 26) for k in range(3))  # noqa: E731 - names without digits (a digit in a name is a figure)
    rev = [{"cik": 1000 + i, "entityName": f"FIRM {word(i)} CORP", "val": 1e7 * (i + 1), "end": "2025-12-31"} for i in range(1500)]
    rev += [{"cik": 9, "entityName": "TIGO ENERGY, INC.", "val": 103.5e9, "end": "2025-12-31"}]
    rev += [{"cik": 2, "entityName": "Alphabet Inc.", "val": 400e9, "end": "2025-12-31"}]
    rev0 = [{"cik": r["cik"], "entityName": r["entityName"], "val": r["val"] * 0.9, "end": "2024-12-31"} for r in rev]
    rev0 = [r if r["cik"] != 9 else {**r, "val": 50e9} for r in rev0]
    ni = [{"cik": r["cik"], "entityName": r["entityName"], "val": r["val"] * (0.5 if r["cik"] % 3 else 2), "end": "2025-12-31"} for r in bb]
    fil.frames = {"PaymentsForRepurchaseOfCommonStock/USD/CY2025": bb, "Revenues/USD/CY2025": rev, "Revenues/USD/CY2024": rev0,
                  "NetIncomeLoss/USD/CY2025": ni, "Assets/USD/CY2025Q4I": [{"cik": 9, "val": 1e9}]}
    return fil


def test_buyback_scale_excludes_funds_and_counts_filers():
    fil = frames_filings()
    out = P.buyback_scale(fil, AS_OF)
    all_pass(out)
    f = out[0]
    assert f.words["who"] == "Apple" and "ProShares" not in json.dumps(f.chart)  # an ETF's redemptions are not a buyback
    assert f.numbers["total"]["value"] >= 1500 and any(n.startswith("verify|1|PaymentsForRepurchaseOfCommonStock") for n in f.notes)


def test_buyback_vs_profit_and_revenue_added():
    fil = frames_filings()
    bvp = P.buyback_vs_profit(fil, AS_OF)
    all_pass(bvp)
    ra = P.revenue_added(fil, AS_OF, min_rev=1e8)
    all_pass(ra)
    assert ra[0].words["who"] == "Alphabet"  # Tigo's implausible revenue (100x its assets) is never ranked
    assert "Tigo" not in json.dumps(ra[0].chart)


def test_holdings_change_and_insider_cluster():
    fil = primary.Filings(as_of=AS_OF)
    row = lambda c, nm, v, sh: {"cusip": c, "name": nm, "value": v, "shares": sh}  # noqa: E731
    fil.holdings["Berkshire Hathaway"] = [
        {"period": "2026-09-30", "filed": "2026-11-14", "accn": "a2", "rows": [row("A", "APPLE INC", 60e9, 280e6), row("N", "NEWCO INC", 700e6, 5e6),
                                                                              row("C", "CAPITAL ONE FINL CORP", 200e6, 1e6)]},
        {"period": "2026-06-30", "filed": "2026-08-14", "accn": "a1", "rows": [row("A", "APPLE INC", 58e9, 280e6), row("C", "CAPITAL ONE FINL CORP", 500e6, 3e6),
                                                                              row("X", "OLDCO CORP", 300e6, 2e6)]}]
    hc = P.holdings_change(fil, AS_OF)
    all_pass(hc)
    assert "Newco" in hc[0].text() and "Capital One Finl" in hc[0].text()
    fil.insider_quarter = "2026q3"
    fil.insider = [{"issuer_cik": 7, "issuer": "ACME CORP", "symbol": "ACME", "owner": f"O{i}", "owner_cik": str(i), "role": "Director",
                    "date": "29-SEP-2026", "shares": 1000, "price": 10.0, "value": 10000.0 * (i + 1)} for i in range(4)]
    fil.insider += [{**r, "issuer_cik": 8, "issuer": "BETA INC", "symbol": "BETA", "value": 100.0} for r in fil.insider[:3]]
    fil.insider.append({**fil.insider[0], "owner_cik": "99", "role": "TenPercentOwner", "value": 9e9})  # a fund: never counted
    ic = P.insider_cluster(fil, AS_OF)
    all_pass(ic)
    assert ic[0].numbers["k"]["value"] == 4 and ic[0].as_of == date(2026, 9, 29)


# --- the rubric ----------------------------------------------------------------------------------------------------------------------


def test_rubric_prefers_the_owners_hooks_over_dataset_statistics():
    hooks = ["Pokémon cards are outperforming your portfolio. PSA Bulbasaur: Sep 2025: $2,199 Sep 2026: $25,000 +1,037% in one year.",
             "Washington now spends more on interest than on its military: $1,329 billion vs $1,232 billion a year.",
             "A pound of coffee now costs 14.7 minutes of the average American worker's pay. In Mar 2006: 9.9 minutes."]
    dull = ["Over the past 90 days, Solana has moved 0.98 times as much as Bitcoin on a typical day (beta), the lowest reading since March 2025.",
            "4 of 101 Hyperliquid perps are up over the past 30 days. Breadth this weak showed up on just 4.9% of days since July 2023.",
            "Ether from Jan 1 to Dec 16, each year in Hyperliquid data: 2024 +75% · 2025 −11% · 2026 −54% / 2026 is the worst of the 3 years."]
    hs = [originality.score(t, now=NOW).total for t in hooks]
    ds = [originality.score(t, now=NOW).total for t in dull]
    assert min(hs) > max(ds), (hs, ds)
    assert all(originality.score(t, now=NOW).band == "interesting" for t in hooks[1:])
    assert all(originality.score(t, now=NOW).band == "generic" for t in dull)
    assert originality.score(hooks[2], now=NOW, repeats=2).total < originality.score(hooks[2], now=NOW).total


def test_rubric_freshness_and_broken_patterns():
    f = {"format": "extremes", "as_of": "2026-12-01", "rarity": 0.9, "subject": "BTC"}
    t = "Bitcoin closed at $43,095, the lowest since February 2024."
    assert originality.score(t, finding=f, now=NOW).parts["freshness"] < 0.01
    assert originality.broken("2026 YTD, +3.4% is the best performer at +3.4%.")
    assert originality.broken("Hyperliquid 2026 so far: −30.9% to Nov 26.")
    assert originality.broken("A bitcoin buys fewer gold than it did")
    assert not originality.broken("One bitcoin buys 12.5 oz of gold.")


def test_judge_prompt_and_parse():
    assert "Draft:" in originality.judge_prompt("x")
    assert originality.parse_judge('{"surprise": 5, "clarity": 5, "hook": 5, "relevance": 5, "share": "yes"}') == 100.0
    assert originality.parse_judge('{"surprise": 9}') is None and originality.parse_judge("no") is None
    blended = originality.score("x", now=NOW, judge=100.0).total
    assert blended > originality.score("x", now=NOW).total


# --- discovery: gates, verification, slate ------------------------------------------------------------------------------------------


class FactsFetch:
    def __init__(self, val: float):
        self.val = val

    def json(self, url):
        return {"facts": {"us-gaap": {"PaymentsForRepurchaseOfCommonStock": {"units": {"USD": [
            {"start": "2024-09-29", "end": "2025-09-27", "val": self.val, "form": "10-K", "filed": "2025-10-31"}]}}}}}


def test_discover_ranks_gates_and_re_reads_filings(tmp_path):
    fil = frames_filings()
    res = discovery.discover(everyday_memory(), fil, AS_OF, settings=TODAY, now=NOW, market=False, fetch=FactsFetch(90e9), render_top=2, img_dir=tmp_path)
    assert res["found"] and res["slate"]
    sl = res["slate"]
    assert all(c["fact_gate"] == "pass" for c in sl) and [c["score"] for c in sl] == sorted((c["score"] for c in sl), reverse=True)
    assert len({(c["detector"], c["subject"]) for c in sl}) == len(sl)
    assert max(sum(1 for c in sl if c["detector"] == d) for d in {c["detector"] for c in sl}) <= discovery.PER_DETECTOR
    by = {c["detector"]: c for c in res["evaluated"]}
    assert by["work_minutes"]["licence"] == "blocked" and by["work_minutes"]["rights_missing"] == ["bls"]
    assert by["buyback_scale"]["licence"] == "publishable" and by["buyback_scale"]["fact_gate"] == "pass"
    assert (tmp_path / sl[0]["image"].split("\\")[-1].split("/")[-1]).exists()
    # the company's own filing disagrees with the frame: held
    res2 = discovery.discover(None, fil, AS_OF, settings=TODAY, now=NOW, market=False, fetch=FactsFetch(80e9))
    bad = next(c for c in res2["evaluated"] if c["detector"] == "buyback_scale")
    assert bad["fact_gate"] == "fail" and "filing says" in " ".join(bad["fact_problems"])
    assert all(c["key"] != bad["key"] for c in res2["slate"])


def test_run_job_is_off_by_default():
    from app.config.settings import get_settings

    assert get_settings().originals_discovery == "off"
    assert discovery.run_job(None, SimpleNamespace(originals_discovery="off")) == {"skipped": "originals_discovery off"}


# --- 2026-12-17 (2): comparison detectors, the recompute fact gate, routing ----------------------------------------------------------

from app.growth import factcheck as FC  # noqa: E402
from app.growth.detectors import compare as C  # noqa: E402

QEND = ((3, 31), (6, 30), (9, 30), (12, 31))


def company_json(name: str, fn: dict[str, Any], first: int = 2012, last_q: tuple[int, int] = (2026, 3), assets: float = 1e13) -> dict[str, Any]:
    """A companyfacts document as data.sec.gov serves it: 10-Q quarters (Q1-Q3), 10-K years, calendar fiscal year; fn: concept -> f(year, q)."""
    g: dict[str, Any] = {"Assets": {"units": {"USD": [{"end": f"{y}-12-31", "val": assets, "form": "10-K", "filed": f"{y + 1}-02-01"}
                                                     for y in range(first, last_q[0])]}}}
    for concept, f in fn.items():
        rows = []
        for y in range(first, last_q[0] + 1):
            qs = [(date(y, 1 + 3 * q, 1), date(y, *QEND[q]), float(f(y, q))) for q in range(4) if (y, q + 1) <= last_q]
            for s, e, v in qs[:3]:
                rows.append({"start": s.isoformat(), "end": e.isoformat(), "val": v, "form": "10-Q", "filed": (e + timedelta(days=30)).isoformat()})
            if len(qs) == 4:
                rows.append({"start": f"{y}-01-01", "end": f"{y}-12-31", "val": sum(v for _, _, v in qs), "form": "10-K", "filed": f"{y + 1}-02-01"})
        g[concept] = {"units": {"USD": rows}}
    return {"entityName": name, "facts": {"us-gaap": g}}


class SourceFetch:
    """The fact gate's 'fresh read' in tests: serves companyfacts by CIK, FRED CSVs from a Memory, the MTS table 5 from a dict."""

    def __init__(self, docs: dict[int, dict[str, Any]] | None = None, mem: Memory | None = None, mts: dict[str, float] | None = None):
        self.docs, self.mem, self.mts, self.urls = docs or {}, mem, mts or {}, []

    def json(self, url: str) -> Any:
        self.urls.append(url)
        if "companyfacts" in url:
            return self.docs[int(url.split("CIK")[1].split(".")[0])]
        if "mts_table_5" in url:
            return {"data": [{"classification_desc": k, "current_fytd_net_outly_amt": str(v)} for k, v in self.mts.items()]}
        raise AssertionError(url)

    def text(self, url: str) -> str:
        self.urls.append(url)
        sid = url.split("id=")[1]
        s = self.mem.get(f"fred:{sid}")  # type: ignore[union-attr]
        return "observation_date," + sid + "\n" + "".join(f"{d.isoformat()},{v!r}\n" for d, v in zip(s.dates, s.values))


def filings_of(docs: dict[int, tuple[str, dict[str, Any]]], budget: dict[str, float] | None = None) -> primary.Filings:
    fil = primary.Filings(as_of=AS_OF)
    for cik, (t, fx) in docs.items():
        fil.tickers[cik] = t
        fil.facts[t] = {"cik": cik, "name": fx["entityName"], **{k: primary.reported(fx, c, with_concept=True) for k, c in primary.METRICS.items()}}
    if budget:
        fil.budget, fil.budget_fy = budget, 2026
    return fil


def recomputes(fs: list[Finding], fetch: Any) -> None:
    """Every figure every template shows is rebuilt from the (fake) source by the fact gate's own reader, and matches."""
    for f in fs:
        for i in range(len(f.templates)):
            rec = FC.check(f, f.text(i), fetch)
            assert rec["ok"], (f.key, i, [r for r in rec["numbers"] if not r.get("ok")])
            assert all(r["method"] in ("recipe", "label") for r in rec["numbers"])


MTS = {"Total--National Aeronautics and Space Administration": 10e9, "Total--Federal Emergency Management Agency": 30e9,
       "Total--Legislative Branch": 7e9, "Total--Judicial Branch": 9e9, "Total--Environmental Protection Agency": 8e9,
       "Total--Department of State": 28e9, "Total--Internal Revenue Service": 290e9}


def company_set() -> dict[int, tuple[str, dict[str, Any]]]:
    nv = {"Revenues": lambda y, q: 2e9 * 1.35 ** (y - 2012) + q * 1e8, "NetIncomeLoss": lambda y, q: 0.3e9 * 1.5 ** (y - 2012) + q * 1e7,
          "ResearchAndDevelopmentExpense": lambda y, q: 7e9, "PaymentsForRepurchaseOfCommonStock": lambda y, q: 1e9}
    ap = {"Revenues": lambda y, q: 60e9 + q * 1e8, "NetIncomeLoss": lambda y, q: 12e9 + q * 1e7, "ResearchAndDevelopmentExpense": lambda y, q: 3e9}
    out = {1: ("NVDA", company_json("NVIDIA CORP", nv)), 2: ("AAPL", company_json("Apple Inc.", ap))}
    for k, (t, m) in enumerate((("WMT", 0.025), ("MSFT", 0.35), ("COST", 0.03), ("KO", 0.25), ("MCD", 0.3), ("NKE", 0.1), ("DIS", 0.08)), 3):
        out[k] = (t, company_json(t, {"Revenues": lambda y, q: 20e9 + q * 1e8, "NetIncomeLoss": lambda y, q, m=m: m * (20e9 + q * 1e8)}))
    return out


def test_quarters_derive_q4_from_the_10k_and_ttm_needs_contiguous_quarters():
    fx = company_json("X", {"Revenues": lambda y, q: 10.0 * (q + 1)}, first=2020, last_q=(2022, 2))
    fil = filings_of({5: ("AMD", fx)})
    qs = C.quarters(fil.facts["AMD"], "revenue")
    assert [q["value"] for q in qs[:4]] == [10, 20, 30, 40] and qs[3]["derived"] and not qs[2]["derived"]
    src_ = FC.Source(SourceFetch({5: fx}))
    assert src_.eval(qs[3]["recipe"]) == 40  # Q4 = the 10-K year minus the three 10-Q quarters, rebuilt from the filing
    t = C.ttm(qs)
    assert t[-1]["value"] == 10 + 20 + 30 + 40 and t[-1]["end"] == date(2022, 6, 30) and src_.eval(t[-1]["recipe"]) == 100


def test_rivalry_margin_and_budget_detectors_pass_every_gate_and_recompute_from_source():
    docs = company_set()
    fil = filings_of(docs, MTS)
    fetch = SourceFetch({c: fx for c, (_, fx) in docs.items()}, mts=MTS)
    riv = C.rivalry(fil, AS_OF)
    all_pass(riv)
    nv = next(f for f in riv if f.subject == "NVDA-AAPL" and "profit" in f.text())
    assert nv.words["a"] == "Nvidia" and "the other way round: Apple made" in nv.text() and nv.numbers["then_ratio"]["value"] <= 20
    mg = C.margin_gap(fil, AS_OF)
    all_pass(mg)
    assert mg[0].words["lo_n"] == "Walmart" and mg[0].numbers["lo"]["text"] == "$2.50"
    bud = C.company_vs_budget(fil, AS_OF)
    all_pass(bud)
    b = next(f for f in bud if f.subject == "NVDA")
    assert "Internal Revenue" not in b.text() and b.sources == ["sec_edgar", "treasury"] and 1.5 <= b.numbers["ratio"]["value"] <= 6
    recomputes(riv + mg + bud, fetch)


def series_memory() -> Memory:
    data = {"fred:CPIAUCSL": months(date(1990, 1, 1), 443, lambda i: 100 * 1.02 ** (i / 12) if i < 407 else 100 * 1.02 ** (407 / 12) * 1.03 ** ((i - 407) / 12)),
            "fred:FEDFUNDS": months(date(1990, 1, 1), 443, lambda i: 1.0 if i < 419 else 5.0)}
    for k, sid in enumerate(primary.EVERYDAY):  # flat nominal prices: half as dear in real terms after 35 years of 2% inflation
        data[f"fred:{sid}"] = months(date(1990, 1, 1), 443, lambda i, k=k: (1.0 + k) * (1.3 if (k == 0 and i == 442) else 1.0))
    return Memory.from_points(data)


def test_real_price_yoy_record_and_rate_vs_inflation_recompute_from_source():
    mem = series_memory()
    fetch = SourceFetch(mem=mem)
    rp = C.real_price(mem, AS_OF)
    all_pass(rp)
    assert all("cheaper" in f.text() or "less" in f.text() for f in rp) and rp[0].sources == ["bls"]
    yo = C.price_yoy_record(mem, AS_OF)
    all_pass(yo)
    assert len(yo) == 1 and yo[0].subject == "eggs" and "+30.0%" in yo[0].text() and "back to" in yo[0].text()
    rv = C.rate_vs_inflation(mem, AS_OF)
    all_pass(rv)
    assert rv[0].numbers["run"]["text"] == "24 months" and rv[0].sources == ["bls", "fred"]
    recomputes(rp + yo + rv, fetch)


def test_fact_gate_reads_figures_as_written_and_refuses_what_it_cannot_recompute():
    assert FC.text_value("$90.71B") == (90.71e9, 0.005e9) and FC.text_value("−30.3%")[0] == -30.3
    assert FC.text_matches("$1,329 billion", 1329.4e9) and not FC.text_matches("$1,329 billion", 1331e9)
    assert FC.text_matches("10.6 minutes", 10.63) and FC.text_matches("+58.0%", 58.04) and not FC.text_matches("+58.0%", -58.0)
    mem = series_memory()
    f = C.real_price(mem, AS_OF)[0]
    good = FC.check(f, f.text(), SourceFetch(mem=mem))
    assert good["ok"] and good["urls"]
    # the source says something else today: the figure is held
    other = Memory.from_points({k: [(d, v * 1.01) for d, v in zip(mem.get(k).dates, mem.get(k).values)] for k in [f"fred:{s}" for s in primary.EVERYDAY]}
                               | {"fred:CPIAUCSL": list(zip(mem.get("fred:CPIAUCSL").dates, mem.get("fred:CPIAUCSL").values))})
    bad = FC.check(f, f.text(), SourceFetch(mem=other))
    assert not bad["ok"] and any("recomputed" in str(r.get("why")) for r in bad["numbers"])
    # a figure without a recipe fails unless the detector was re-run on a fresh read
    f.numbers["p1"] = {k: v for k, v in f.numbers["p1"].items() if k != "check"}
    assert not FC.check(f, f.text(), SourceFetch(mem=mem))["ok"]
    assert FC.check(f, f.text(), SourceFetch(mem=mem), rerun={"p1": f.numbers["p1"]["value"]})["ok"]


def test_xbrl_plausibility_catches_tagging_errors():
    tigo = company_json("TIGO ENERGY", {"Revenues": lambda y, q: 25.875e9 if y == 2025 else 15e6}, first=2022, last_q=(2025, 4), assets=1e9)
    s = FC.Source(SourceFetch({9: tigo}))
    leaf = FC.xbrl(9, "Revenues", "2025-01-01", "2025-12-31")
    probs = FC.plausibility(s, leaf)
    assert any("10x the filer's total assets" in p for p in probs) and any("a year earlier" in p for p in probs)
    fine = company_json("OK CORP", {"Revenues": lambda y, q: 5e9}, first=2022, last_q=(2025, 4))
    assert FC.plausibility(FC.Source(SourceFetch({8: fine})), FC.xbrl(8, "Revenues", "2025-01-01", "2025-12-31")) == []


def test_discovery_recomputes_routes_off_by_default_and_queues_for_approval(db):
    from app.models.market_memory import GrDraft

    docs = company_set()
    fil = filings_of(docs, MTS)
    mem = series_memory()
    fetch = SourceFetch({c: fx for c, (_, fx) in docs.items()}, mem=mem, mts=MTS)
    cleared = SimpleNamespace(confirmed_data_sources="sec_edgar,fred,bls,treasury")
    res = discovery.discover(mem, fil, AS_OF, settings=cleared, now=NOW, market=False, factcheck=fetch)
    assert res["slate"] and all(c["fact_check"]["ok"] for c in res["slate"])
    c = res["slate"][0]
    assert c["routing"]["x"]["flag"] == "off" and c["routing"]["price_updates"]["flag"] == "off"
    assert len(c["x_text"]) <= discovery.X_MAX and c["x_text"].endswith(" · ".join(src.attribution(res["findings"][c["key"]].sources)))
    assert "Not financial advice" in c["telegram"]["plain"] or "not financial advice" in c["telegram"]["plain"]
    # today's production licence list: BLS and Treasury aren't confirmed yet, so their candidates can't route anywhere
    prod = discovery.discover(mem, fil, AS_OF, settings=TODAY, now=NOW, market=False, factcheck=fetch)
    blocked = [x for x in prod["evaluated"] if "bls" in x["sources"] or "treasury" in x["sources"]]
    assert blocked and all(not x["routing"]["price_updates"]["eligible"] for x in blocked)
    made = discovery.queue(db, res, cleared)
    assert made
    d = db.get(GrDraft, made[0])
    assert d.status == "pending" and d.finding["verification"]["by"] == "discovery" and d.finding["verification"]["fact_check"]["ok"]
    assert discovery.queue(db, res, cleared) == []  # drafted once a week, not twice


def test_settings_routing_flags_default_off():
    from app.config.settings import get_settings

    s = get_settings()
    assert s.originals_x == "off" and s.originals_price_updates == "off" and s.originals_discovery == "off"


def test_a_market_anomaly_family_plugs_in_and_must_be_investigated(monkeypatch):
    """The interface for the market-anomaly lane (owner, 2026-12-17): a registered family feeds the same gates; a move needs a catalyst
    (a verified primary-source URL, or "none confirmed" said in the text), and the post credits Price Chat Research beside the data."""
    from app.growth.findings import chart as mk_chart
    from app.growth.findings import n as mk_n

    def move(catalyst: dict[str, Any], text: str) -> Finding:
        return Finding(key=f"move:{len(text)}", format="extremes", detector="anomaly_move", subject="XYZ", headline="XYZ fell 9.0%",
                       numbers={"pct": FC.checked(mk_n(-9.0, "−9.0%", "move"), FC.const(-9.0))}, words={}, templates=[text], window="1d",
                       series=[], sources=["sec_edgar"], as_of=AS_OF, calculation="c", rarity=0.9, catalyst=catalyst,
                       chart=mk_chart("move_card", "XYZ", "Moves", [{"name": "XYZ", "points": [["2026-12-16", 100.0], ["2026-12-17", 91.0]]}],
                                      sources=["sec_edgar"], as_of=AS_OF))

    monkeypatch.setattr(discovery, "FAMILIES", {})
    discovery.register("anomaly", lambda ctx: [move({}, "XYZ fell −9.0% today."),
                                               move({"status": "none confirmed", "searched": ["8-K"]}, "XYZ fell −9.0% today, no confirmed catalyst in its filings."),
                                               move({"status": "none confirmed"}, "XYZ fell −9.0% today and nobody knows."),
                                               move({"status": "verified", "url": "https://www.sec.gov/x", "source": "SEC 8-K"}, "XYZ fell −9.0% after its filing with the SEC.")])
    res = discovery.discover(None, None, AS_OF, settings=TODAY, now=NOW, market=False)
    by = {c["text"] or c["key"]: c for c in res["evaluated"]}
    gates = sorted((c["fact_gate"], c["catalyst"].get("status", "")) for c in res["evaluated"])
    assert gates == [("fail", "none confirmed"), ("fail", "not investigated"), ("pass", "none confirmed"), ("pass", "verified")]
    ok = next(c for c in res["evaluated"] if c["catalyst"].get("status") == "verified")
    assert "Price Chat Research · Data: SEC EDGAR filings · Catalyst: SEC 8-K" in ok["x_text"] and by


def test_a_new_primary_collector_is_one_small_class(monkeypatch):
    """ECB / World Bank / OECD plug in as a Collector: collected under their own prefix, credited to their own registry source, and the
    licence gate (not the collector) decides publication."""
    from app.growth.memory import _default_source

    class Demo(primary.Collector):
        source, prefix = "fred", "demo"

        def points(self, fetch):
            return {"demo:EURUSD": [(date(2026, 12, 16), 1.05)], "other:X": [(date(2026, 12, 16), 1.0)]}

    monkeypatch.setattr(primary, "COLLECTORS", {})
    primary.register(Demo())
    out = primary.series_points(SimpleNamespace(), fred_ids=(), report={})
    assert out["demo:EURUSD"] == [(date(2026, 12, 16), 1.05)] and "other:X" not in out
    assert _default_source("demo:EURUSD") == "fred"


# --- 2026-12-17 (3): official collectors, the catalyst resolver, the market-anomaly lane ------------------------------------------------

import io as _io  # noqa: E402
import zipfile as _zipfile  # noqa: E402

from app.growth import catalyst as CAT  # noqa: E402
from app.growth import official as O  # noqa: E402
from app.growth.detectors import market as M  # noqa: E402

DEC17 = date(2026, 12, 17)


def bdays(end: date, n: int) -> list[date]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def wiggle(days: list[date], base: float, last_move: float = 0.0, amp: float = 0.002) -> list[tuple[date, float]]:
    """A deterministic daily series: +-amp alternating moves, then last_move (fraction) on the last day."""
    v, out = base, []
    for i, d in enumerate(days):
        if i:
            v *= 1 + (last_move if i == len(days) - 1 else amp * (1 if (i * 7919) % 3 else -1) * (0.5 + (i % 5) / 4))
        out.append((d, round(v, 6)))
    return out


def ecb_csv(key: str, pts: list[tuple[date, float]]) -> str:
    return "KEY,FREQ,TIME_PERIOD,OBS_VALUE\n" + "".join(f"{key},D,{d.isoformat()},{v!r}\n" for d, v in pts)


def make_xlsx(rows: list[list[str]], sheet: str = "Monthly Prices") -> bytes:
    """A minimal .xlsx (inline numbers, shared strings for text) the World Bank parser reads."""
    strings: list[str] = []
    cells = []
    for r, row in enumerate(rows, 1):
        cs = []
        for c, v in enumerate(row):
            ref = chr(65 + c) + str(r)
            try:
                float(v)
                cs.append(f'<c r="{ref}"><v>{v}</v></c>')
            except ValueError:
                strings.append(v)
                cs.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
        cells.append(f'<row r="{r}">{"".join(cs)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    b = _io.BytesIO()
    with _zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                                      f'<sheet name="Other" sheetId="1" r:id="rId1"/><sheet name="{sheet}" sheetId="2" r:id="rId2"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData/></worksheet>')
        z.writestr("xl/worksheets/sheet2.xml", f'<worksheet {ns}><sheetData>{"".join(cells)}</sheetData></worksheet>')
    return b.getvalue()


class Routes:
    """An offline Fetch: URL substring -> payload (text, bytes, JSON or a callable); POST bodies are recorded."""

    def __init__(self, routes: dict[str, Any]):
        self.routes, self.urls, self.posts = routes, [], []

    def _get(self, url: str) -> Any:
        self.urls.append(url)
        for k, v in self.routes.items():
            if k in url:
                return v(url) if callable(v) else v
        raise primary.FetchError(f"HTTP 404 for {primary.redact(url)}")

    def text(self, url: str) -> str:
        v = self._get(url)
        return v.decode() if isinstance(v, bytes) else v

    def bytes(self, url: str) -> bytes:
        v = self._get(url)
        return v if isinstance(v, bytes) else str(v).encode()

    def json(self, url: str) -> Any:
        v = self._get(url)
        return json.loads(v) if isinstance(v, (str, bytes)) else v

    def post(self, url: str, body: dict[str, Any]) -> Any:
        self.posts.append((url, body))
        return self._get(url)


def test_official_collectors_parse_offline_fixtures(monkeypatch):
    monkeypatch.setattr(primary, "secret", lambda name, settings=None: "")
    ecb = O.EcbCollector()
    f = Routes({"data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR": ecb_csv("EXR.D.USD.EUR.SP00.A", [(date(2026, 12, 16), 1.0704), (date(2026, 12, 17), 1.0711)])})
    assert ecb.series(f, "EXR.D.USD.EUR.SP00.A") == [(date(2026, 12, 16), 1.0704), (date(2026, 12, 17), 1.0711)]
    assert "startPeriod=1999-01-01" in f.urls[0]
    # World Bank: the edition link read from its page, the "Monthly Prices" sheet parsed with the standard library
    x = make_xlsx([["World Bank Commodity Price Data (The Pink Sheet)"], ["", "Crude oil, Brent", "Gold", "Silver"],
                   ["", "($/bbl)", "($/troy oz)", "($/troy oz)"], ["2026M10", "62.5", "4100.5", "50.25"], ["2026M11", "61.0", "4210.0", "…"]])
    f = Routes({"research/commodity-markets": '<a href="https://thedocs.worldbank.org/en/doc/abc-0050012026/related/CMO-Historical-Data-Monthly.xlsx">x</a>',
                "abc-0050012026": x})
    wb = O.WorldBankCollector()
    assert wb.series(f, "GOLD") == [(date(2026, 10, 1), 4100.5), (date(2026, 11, 1), 4210.0)] and wb.series(f, "SILVER") == [(date(2026, 10, 1), 50.25)]
    assert sum("abc-0050012026" in u for u in f.urls) == 1  # one download per Fetch, every series read from it
    # OECD: every area in one request
    csv_ = "REF_AREA,Reference area,TIME_PERIOD,OBS_VALUE\nUSA,United States,2026-10,99.5\nUSA,United States,2026-11,99.7\nCHN,China,2026-11,101.2\n"
    f = Routes({"sdmx.oecd.org": csv_})
    oc = O.OecdCollector()
    assert oc.series(f, "CLI.USA") == [(date(2026, 10, 1), 99.5), (date(2026, 11, 1), 99.7)] and oc.series(f, "CLI.CHN") == [(date(2026, 11, 1), 101.2)]
    assert len(f.urls) == 1 and "USA+CHN+DEU+JPN+GBR+G7" in f.urls[0]
    # CFTC: speculators' net = non-commercial long - short
    rows = [{"report_date_as_yyyy_mm_dd": "2026-12-08T00:00:00.000", "cftc_contract_market_code": "088691", "noncomm_positions_long_all": "216801",
             "noncomm_positions_short_all": "49088", "open_interest_all": "364820"}]
    f = Routes({"publicreporting.cftc.gov": rows})
    cf = O.CftcCollector()
    assert cf.series(f, "088691:net") == [(date(2026, 12, 8), 167713.0)] and cf.series(f, "088691:oi") == [(date(2026, 12, 8), 364820.0)]
    assert "cftc_contract_market_code%20in(" in f.urls[0]
    # BLS keyless: v1, 10 years a query, no key in the body
    bls = {"status": "REQUEST_SUCCEEDED", "Results": {"series": [{"seriesID": "CUUR0000SEFH", "data": [
        {"year": "2026", "period": "M11", "value": "312.5"}, {"year": "2026", "period": "M13", "value": "1"}, {"year": "2025", "period": "M11", "value": "-"}]}]}}
    f = Routes({"api.bls.gov": bls})
    b = O.BlsCollector()
    assert b.series(f, "CUUR0000SEFH") == [(date(2026, 11, 1), 312.5)]
    assert all(u == O.BLS_V1 and "registrationkey" not in body for u, body in f.posts) and len(f.posts) == 2
    # every new source is in the registry, terms cleared, NOT owner-confirmed (EIA already is)
    for c in (O.EcbCollector, O.WorldBankCollector, O.OecdCollector, O.CftcCollector):
        assert src.commercial_ok(c.source) and src.status(c.source, TODAY) == "awaiting owner confirmation" and src.attribution([c.source])
    assert src.status("eia", TODAY) == "publishable" and src.attribution(["world_bank"]) == ["Source: The World Bank"]
    assert set(primary.COLLECTORS) >= {"ecb", "wb", "oecd", "eia", "bls", "cot"}


def test_bls_with_a_key_uses_v2_and_never_leaks_it(monkeypatch):
    monkeypatch.setattr(primary, "secret", lambda name, settings=None: "SECRETKEY" if name == "bls_api_key" else "")
    f = Routes({"api.bls.gov": {"status": "REQUEST_SUCCEEDED", "Results": {"series": []}}})
    O.BlsCollector().table(f)
    assert len(f.posts) == 1 and f.posts[0][0] == O.BLS_V2 and f.posts[0][1]["registrationkey"] == "SECRETKEY"
    assert int(f.posts[0][1]["endyear"]) - int(f.posts[0][1]["startyear"]) == 19


def test_eia_without_a_key_skips_quietly_once_and_with_one_pages(monkeypatch, caplog):
    monkeypatch.setattr(primary, "secret", lambda name, settings=None: "")
    monkeypatch.setattr(O, "_WARNED", set())
    e = O.EiaCollector()
    with caplog.at_level("WARNING"):
        assert e.points(Routes({})) == {} and e.points(Routes({})) == {}
    assert sum("EIA_API_KEY" in r.message for r in caplog.records) == 1
    with pytest.raises(primary.FetchError):
        e.series(Routes({}), "PET.RWTC.D")
    rep: dict[str, Any] = {}
    monkeypatch.setattr(primary, "COLLECTORS", {"eia": e})
    assert primary.series_points(Routes({}), fred_ids=(), report=rep) == {} and not [x for x in rep.get("errors", []) if x.startswith("eia")]
    # with a key: the v2 seriesid route, paged; the key is redacted from every error
    monkeypatch.setattr(primary, "secret", lambda name, settings=None: "K123" if name == "eia_api_key" else "")
    page = {"response": {"total": 2, "data": [{"period": "2026-12-11", "value": 421.3}, {"period": "2026-12-04", "value": "419.1"}]}}
    f = Routes({"api.eia.gov/v2/seriesid/PET.WCESTUS1.W": page})
    assert e.series(f, "PET.WCESTUS1.W") == [(date(2026, 12, 4), 419.1), (date(2026, 12, 11), 421.3)] and "api_key=K123" in f.urls[0]
    with pytest.raises(primary.FetchError) as err:
        e.series(Routes({}), "PET.RWTC.D")
    assert "K123" not in str(err.value) and "api_key=***" in str(err.value)


def test_fred_allowlist_refuses_prohibited_series_and_uses_the_key_when_set(monkeypatch):
    for sid in ("SP500", "DJIA", "NASDAQCOM", "VIXCLS", "BAMLH0A0HYM2", "BAMLC0A0CM", "MORTGAGE30US"):
        assert not src.fred_public_domain(sid)
        f = Routes({})
        with pytest.raises(primary.FetchError):
            primary.fred(f, sid, key="")
        assert f.urls == []  # refused before any request
    monkeypatch.setitem(src.FRED_PUBLIC_DOMAIN, "SP500", "BLS")  # even if someone adds one to the allowlist, the prohibited list wins
    assert not src.fred_public_domain("SP500")
    for sid in ("DCOILBRENTEU", "DGS30", "DFEDTARU", "DEXJPUS", "DTWEXBGS"):
        assert src.fred_public_domain(sid) and sid in primary.DEFAULT_FRED
    f = Routes({"api.stlouisfed.org": {"observations": [{"date": "2026-12-16", "value": "4.1"}, {"date": "2026-12-17", "value": "."}]}})
    assert primary.fred(f, "DGS10", key="KEY9") == [(date(2026, 12, 16), 4.1)] and "api_key=KEY9" in f.urls[0]
    f = Routes({"fredgraph.csv": "observation_date,DGS10\n2026-12-16,4.1\n"})  # the API refuses: the keyless CSV
    assert primary.fred(f, "DGS10", key="KEY9") == [(date(2026, 12, 16), 4.1)]


def test_sec_user_agent_comes_from_settings(monkeypatch):
    from app.config.settings import get_settings
    from app.radar import catalysts as rc

    assert get_settings().sec_user_agent == primary.SEC_UA == rc.SEC_UA
    assert primary.Fetch().ua == primary.SEC_UA and rc.sec_ua() == primary.SEC_UA
    monkeypatch.setattr(get_settings(), "sec_user_agent", "Price Chat Research research@example.com")
    assert primary.Fetch().ua == rc.sec_ua() == "Price Chat Research research@example.com"
    for name in ("eia_api_key", "bls_api_key", "fred_api_key"):
        assert getattr(get_settings(), name) is None


# --- the resolver ----------------------------------------------------------------------------------------------------------------

ECB_RSS = """<rss><channel>
<item><title> Monetary policy decisions</title><link>https://www.ecb.europa.eu//press/pr/date/2026/html/ecb.mp261217~97b834c192.en.html</link>
<pubDate>Thu, 17 Dec 2026 14:15:00 +0100</pubDate></item>
<item><title> ECB selects design for new euro banknotes</title><link>https://www.ecb.europa.eu//press/pr/date/2026/html/x.en.html</link>
<pubDate>Mon, 14 Dec 2026 17:40:00 +0100</pubDate></item></channel></rss>"""
FED_RSS = """<rss><channel><item> <title>Federal Reserve issues FOMC statement</title>
<link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm]]></link>
<pubDate><![CDATA[Wed, 9 Dec 2026 14:00:00 -0500]]></pubDate></item>
<item><title>Minutes of the Board's discount rate meetings</title><link><![CDATA[https://www.federalreserve.gov/x.htm]]></link>
<pubDate><![CDATA[Tue, 24 Nov 2026 14:00:00 -0500]]></pubDate></item></channel></rss>"""
BLS_PAGE = """<tr><td id="d1210"><p class="day">10</p><p><strong>Consumer Price Index<br></strong>November 2026<br>08:30 AM</p>
<p><strong>Real Earnings<br></strong>November 2026<br>08:30 AM</p></td><td id="d1216"><p class="day">16</p><p><strong>College Enrollment and Work
Activity of High School Graduates<br></strong>Annual 2025<br>10:00 AM</p></td><td class="other-month" id="d1130"><p>x</p></td></tr>"""


def cet(y: int, mo: int, d: int, h: int, mi: int) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=CAT.CET).astimezone(timezone.utc)


def test_resolver_counts_a_release_only_if_it_came_before_the_move():
    f = Routes({"ecb.europa.eu/rss": ECB_RSS, "feeds/press_monetary": FED_RSS, "fomccalendars": "", "bls.gov/schedule/2026/12": BLS_PAGE})
    r = CAT.Resolver(f, now=datetime(2026, 12, 18, 18, tzinfo=timezone.utc))
    # the reference rate is set at 14:10 CET, five minutes BEFORE the 14:15 decision: the decision can't explain that day's fixing
    same_day = r.resolve(M.EURUSD, "fx_eur", cet(2026, 12, 17, 14, 10), cet(2026, 12, 16, 14, 10))
    assert same_day["status"] == "none confirmed" and "ECB press releases" in same_day["searched"]
    # ... but it can explain the next day's
    nxt = r.resolve(M.EURUSD, "fx_eur", cet(2026, 12, 18, 14, 10), cet(2026, 12, 17, 14, 10))
    assert nxt["status"] == "verified" and nxt["url"].startswith("https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261217")
    assert nxt["source"] == "ECB" and nxt["phrase"] == "the ECB's monetary policy decision"
    assert CAT.before_move(cet(2026, 12, 17, 14, 15), cet(2026, 12, 17, 14, 10), cet(2026, 12, 18, 14, 10))
    assert not CAT.before_move(cet(2026, 12, 17, 14, 15), cet(2026, 12, 16, 14, 10), cet(2026, 12, 17, 14, 10))
    # BLS calendar: only market-moving releases, at their ET time; CPI before a 2-year-yield close on Dec 10
    ev = CAT.parse_bls_schedule(BLS_PAGE, 2026, 12)
    assert [e["title"] for e in ev] == ["BLS: Consumer Price Index", "BLS: Real Earnings"]
    assert ev[0]["at"] == datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)
    cpi = r.resolve("fred:DGS2", "rates_us", datetime(2026, 12, 10, 20, 30, tzinfo=timezone.utc), datetime(2026, 12, 9, 20, 30, tzinfo=timezone.utc))
    assert cpi["status"] == "verified" and cpi["kind"] == "bls" and cpi["phrase"] == "the BLS Consumer Price Index release"
    # the FOMC statement (14:00 ET) came before that day's 15:30 ET Treasury close
    fomc = r.resolve("fred:DGS2", "rates_us", datetime(2026, 12, 9, 20, 30, tzinfo=timezone.utc), datetime(2026, 12, 8, 20, 30, tzinfo=timezone.utc))
    assert fomc["status"] == "verified" and fomc["kind"] == "fed" and "monetary20261209a" in fomc["url"]
    # a calendar that can't be read is reported as unavailable, never as searched
    bad = CAT.Resolver(Routes({}), now=datetime(2026, 12, 18, tzinfo=timezone.utc)).resolve("x", "gas", cet(2026, 12, 18, 14, 10), cet(2026, 12, 17, 14, 10))
    assert bad["status"] == "verified" and bad["kind"] == "eia_wngsr"  # the EIA schedule is computed, not read: Thursday 10:30 ET
    none = CAT.Resolver(Routes({}), now=datetime(2026, 12, 18, tzinfo=timezone.utc)).resolve("x", "fx_eur", cet(2026, 12, 18, 14, 10), cet(2026, 12, 17, 14, 10))
    assert none["status"] == "none confirmed" and none["searched"] == [] and "ECB press releases" in none["unavailable"]


def test_eia_schedule_moves_in_holiday_weeks():
    ev = CAT.eia_weekly(date(2026, 11, 23), date(2026, 11, 29), "wngsr")  # Thanksgiving Thursday: storage report on Wednesday noon
    assert ev[0]["at"] == datetime(2026, 11, 25, 17, 0, tzinfo=timezone.utc)
    ev = CAT.eia_weekly(date(2026, 12, 14), date(2026, 12, 20), "wpsr")
    assert ev[0]["at"] == datetime(2026, 12, 16, 15, 30, tzinfo=timezone.utc)
    ev = CAT.eia_weekly(date(2026, 1, 19), date(2026, 1, 25), "wpsr")  # MLK Monday: Thursday 11:00 ET
    assert ev[0]["at"] == datetime(2026, 1, 22, 16, 0, tzinfo=timezone.utc)


def test_resolver_company_filings_and_outlet_hints():
    sub = {"name": "MODERNA, INC.", "filings": {"recent": {
        "form": ["8-K", "4", "8-K", "8-K"], "accessionNumber": ["0001-26-1", "0001-26-2", "0001-26-3", "0001-26-4"],
        "acceptanceDateTime": ["2026-12-17T11:45:00.000Z", "2026-12-17T12:00:00.000Z", "2026-12-17T22:00:00.000Z", "2026-12-17T10:00:00.000Z"],
        "items": ["7.01,9.01", "", "2.02", "9.01"], "primaryDocument": ["a.htm", "b.xml", "c.htm", "d.htm"]}}}
    f = Routes({"submissions/CIK0001682852": sub, "feeds/press_monetary": FED_RSS, "fomccalendars": "", "bls.gov/schedule": BLS_PAGE,
                "efts.sec.gov": {"hits": {"hits": []}}})
    r = CAT.Resolver(f, now=datetime(2026, 12, 18, tzinfo=timezone.utc))
    open_ = datetime(2026, 12, 17, 14, 30, tzinfo=timezone.utc)
    c = r.resolve("MRNA", "stock", open_, datetime(2026, 12, 16, 21, tzinfo=timezone.utc), cik=1682852, names=("Moderna",))
    # the 7.01 filing before the open counts; the exhibits-only one doesn't; the 2.02 filed after the move can't
    assert c["status"] == "verified" and c["url"] == "https://www.sec.gov/Archives/edgar/data/1682852/0001261/a.htm"
    assert c["kind"] == "sec" and "Regulation FD disclosure" in c["title"] and c["at"].startswith("2026-12-17T11:45")
    # outlets are leads, never the catalyst; a primary-domain item is a primary source
    hints = [{"title": "Moderna soars on cancer data", "url": "https://www.outlet.example/moderna", "source": "Outlet", "at": "2026-12-17T12:00:00+00:00",
              "subjects": ["fx_eur"]},
             {"title": "Board statement", "url": "https://www.federalreserve.gov/newsevents/pressreleases/other20261217a.htm", "source": "Federal Reserve",
              "at": "2026-12-17T13:00:00+00:00", "subjects": ["fx_eur"]}]
    r2 = CAT.Resolver(Routes({}), now=datetime(2026, 12, 18, tzinfo=timezone.utc), hints=hints[:1])
    c2 = r2.resolve("x", "fx_eur", open_, datetime(2026, 12, 16, 21, tzinfo=timezone.utc))
    assert c2["status"] == "none confirmed" and c2["leads"][0]["source"] == "Outlet" and "news leads" in c2["searched"]
    r3 = CAT.Resolver(Routes({}), now=datetime(2026, 12, 18, tzinfo=timezone.utc), hints=hints)
    c3 = r3.resolve("x", "fx_eur", open_, datetime(2026, 12, 16, 21, tzinfo=timezone.utc))
    assert c3["status"] == "verified" and c3["kind"] == "primary_hint" and "federalreserve.gov" in c3["url"]


# --- the market-anomaly lane, end to end -----------------------------------------------------------------------------------------


def market_memory() -> tuple[Memory, list[tuple[date, float]]]:
    eur = wiggle(bdays(DEC17, 400), 1.17, last_move=-0.015)
    btc = [(DEC17 - timedelta(days=399 - i), v) for i, (_, v) in enumerate(wiggle(bdays(DEC17, 400), 90000, last_move=0.12, amp=0.01))]
    return Memory.from_points({"ecb:EXR.D.USD.EUR.SP00.A": eur, "px:BTC:close": btc}), eur


def ecb_fetch(mem: Memory, extra: dict[str, Any] | None = None) -> Routes:
    def ecb(url: str) -> str:
        key = url.split("/service/data/")[1].split("?")[0].replace("/", ".")
        s = mem.get(f"ecb:{key}")
        return ecb_csv(key, list(zip(s.dates, s.values)))  # type: ignore[union-attr]

    return Routes({"data-api.ecb.europa.eu": ecb, "ecb.europa.eu/rss": ECB_RSS.replace("17 Dec 2026 14:15", "16 Dec 2026 14:15"),
                   "feeds/press_monetary": FED_RSS, "fomccalendars": "", **(extra or {})})


def test_market_family_investigates_every_move_recomputes_it_and_keeps_the_licence_gate(monkeypatch):
    mem, eur = market_memory()
    f = ecb_fetch(mem)
    res = discovery.discover(mem, None, DEC17, settings=TODAY, now=NOW, market=False, fetch=f, factcheck=f)
    ev = {c["subject"]: c for c in res["evaluated"] if c["detector"] == "abnormal_move"}
    e = ev["ecb:EXR.D.USD.EUR.SP00.A"]
    assert e["catalyst"]["status"] == "verified" and e["catalyst"]["source"] == "ECB"  # the decision on the 16th, before the 17th's fixing
    assert "It came after the ECB's monetary policy decision on Dec 16, 2026." in e["text"] and "fell 1.5%" in e["text"]
    assert e["fact_gate"] == "pass" and e["fact_check"]["ok"] and {r["method"] for r in e["fact_check"]["numbers"]} <= {"recipe", "label"}
    assert any(r["key"] == "z" and r["method"] == "recipe" for r in e["fact_check"]["numbers"])  # the z itself is recomputed from source
    assert e["licence"] == "blocked" and e["rights_missing"] == ["ecb"] and e["licence_status"] == {"ecb": "awaiting owner confirmation"}
    assert "Price Chat Research · Source: ECB (Price Chat calculations) · Catalyst: ECB" in e["x_text"]
    # Hyperliquid: detected, investigated, and still blocked by the licence gate exactly like today
    b = ev["px:BTC:close"]
    assert b["rights_missing"] == ["hyperliquid"] and "Hyperliquid" in b["text"] and b["catalyst"]["status"] in ("verified", "none confirmed")
    # the owner confirms the ECB: the same candidate unblocks (strictest wins, nothing else changes)
    ok = discovery.discover(mem, None, DEC17, settings=SimpleNamespace(confirmed_data_sources=TODAY.confirmed_data_sources + ",ecb"), now=NOW,
                            market=False, fetch=f)
    assert next(c for c in ok["evaluated"] if c["subject"] == "ecb:EXR.D.USD.EUR.SP00.A" and c["detector"] == "abnormal_move")["licence"] == "publishable"
    # no resolver (no fetch): the move is "not investigated" and fails the gate; it never goes out without a catalyst verdict
    blind = discovery.discover(mem, None, DEC17, settings=TODAY, now=NOW, market=False)
    moves = [c for c in blind["evaluated"] if c["detector"] == "abnormal_move"]
    assert moves and all(c["fact_gate"] == "fail" and c["catalyst"]["status"] == "not investigated" for c in moves)
    # nothing confirmed: the text says so
    quiet = ecb_fetch(mem, {"ecb.europa.eu/rss": "<rss></rss>"})
    q = discovery.discover(mem, None, DEC17, settings=TODAY, now=NOW, market=False, fetch=quiet)
    qe = next(c for c in q["evaluated"] if c["subject"] == "ecb:EXR.D.USD.EUR.SP00.A" and c["detector"] == "abnormal_move")
    assert qe["catalyst"]["status"] == "none confirmed" and "No confirmed catalyst for the move: we checked the" in qe["text"] and qe["fact_gate"] == "pass"


def test_market_record_and_ecb_policy_reaction():
    days = bdays(DEC17, 700)
    eur = [(d, round(1.20 - 0.0002 * i, 6)) for i, d in enumerate(days)]  # a steady slide: today's fixing is the lowest in the series
    dfr = [(date(2026, 6, 10), 2.0), (date(2026, 12, 23), 2.25)]
    mem = Memory.from_points({M.EURUSD: eur, M.DFR: dfr})
    f = ecb_fetch(mem, {"ecb.europa.eu/rss": ECB_RSS})
    c = M.Ctx(mem, DEC17, CAT.Resolver(f, now=NOW))
    rec = M.market_record(c)
    assert rec and rec[0].detector == "market_record" and "lowest" in rec[0].text() and rec[0].catalyst["status"] in ("verified", "none confirmed")
    pol = M.policy_reaction(c)
    assert len(pol) == 1 and pol[0].key == "policy_reaction:ecb-level:2026-12-17"
    t = pol[0].text()
    # the decided rate is read from the ECB's own series, dated from its later effective day; the fixing was set before the decision
    assert t.startswith("The ECB raised its deposit rate by 25 basis points to 2.25% on Dec 17, 2026.") and "lowest since" in t
    assert "just before the decision" in t
    # the decision came AFTER that fixing, so it is not that level's catalyst
    assert pol[0].catalyst["status"] == "none confirmed" and "No confirmed catalyst for the move" in t
    all_market_pass(rec + pol)


def all_market_pass(fs: list[Finding]) -> None:
    """At least one wording of every market finding passes every gate (discovery takes the best passing template; a long one may run
    past 280 characters), and every wording carries the catalyst verdict."""
    for f in fs:
        ok = []
        for i in range(len(f.templates)):
            t = f.text(i)
            assert discovery.catalyst_problems(f, t, "market") == [], (f.key, t)
            ok.append(gate.problems(t, f) == [])
        assert any(ok), (f.key, [gate.problems(f.text(i), f) for i in range(len(f.templates))])
        assert graphics.graphic_png(f, "x")[:4] == b"\x89PNG"


def weekly(start: date, n: int, f) -> list[tuple[date, float]]:
    return [(start + timedelta(days=7 * i), float(f(i))) for i in range(n)]


def test_storage_surprise_and_the_energy_report_cross_reference():
    import math

    start = date(2014, 1, 3)
    norm = lambda i: 3000 + 900 * math.sin(2 * math.pi * i / 52.18) + (i % 3) * 4  # noqa: E731 - seasonal stocks
    pts = weekly(start, 675, norm)
    last = pts[-1][0]
    pts[-1] = (last, pts[-2][1] - 400)  # a 400 Bcf draw in one week: far beyond the same-week norm
    days = [d for d in (last - timedelta(days=500) + timedelta(days=k) for k in range(510)) if d.weekday() < 5]
    hh = wiggle(days, 3.0, amp=0.01)
    j = next(q for q, (d, _) in enumerate(hh) if d > last + timedelta(days=6))  # the first Henry Hub value after Thursday's report
    hh = hh[:j] + [(hh[j][0], hh[j - 1][1] * 0.9)] + [(d, hh[j - 1][1] * 0.9) for d, _ in hh[j + 1:j + 1]]
    mem = Memory.from_points({"eia:NG.NW2_EPG0_SWO_R48_BCF.W": pts, "fred:DHHNGSP": hh})
    as_of = hh[-1][0]
    ss = M.storage_surprise(mem, as_of)
    assert len(ss) == 1 and "fell 400 Bcf" in ss[0].text() and ss[0].sources == ["eia"]
    all_pass(ss)
    rr = CAT.Resolver(Routes({}), now=NOW)
    er = M.energy_report(M.Ctx(mem, as_of, rr))
    assert len(er) == 1 and "still fell" in er[0].text()  # a big draw (bullish) and the price fell anyway
    assert er[0].catalyst["status"] == "verified" and er[0].catalyst["kind"] == "eia_wngsr"  # the report came before the next 10:00 ET reading
    all_market_pass(er)
    fetch = SourceFetch(mem=mem)
    obs_fetch = Routes({"api.eia.gov": lambda url: {"response": {"total": len(pts), "data": [{"period": d.isoformat(), "value": v} for d, v in pts]}},
                        "fredgraph.csv": lambda url: fetch.text(url)})
    import app.growth.primary as _p

    old = _p.secret
    _p.secret = lambda name, settings=None: "k" if name == "eia_api_key" else ""
    try:
        for f in ss + er:
            rec = FC.check(f, f.text(), obs_fetch)
            assert rec["ok"], [r for r in rec["numbers"] if not r.get("ok")]
            assert all("api_key=k&" not in u for u in rec["urls"])  # the key never lands in the stored fact-check
    finally:
        _p.secret = old


def test_cpi_component_positioning_and_official_records():
    cpi = months(date(2004, 1, 1), 275, lambda i: 100 * 1.02 ** (i / 12))
    eggs = months(date(2004, 1, 1), 275, lambda i: 100 * 1.02 ** (i / 12) * (1.25 if i == 274 else 1))
    cot = weekly(date(2020, 1, 7), 362, lambda i: 50000 + 1000 * math.sin(i / 9) - (90000 if i == 361 else 0)) if (math := __import__("math")) else []
    rep = cot[-1][0]
    eur = [(d, 1.10 + 0.002 * k) for k, d in enumerate(bdays(rep, 300))]  # the euro rose while speculators went short
    gold = months(date(1990, 1, 1), 443, lambda i: 400 + i * 2 + (900 if i == 442 else 0))
    mem = Memory.from_points({"bls:CUUR0000SEFH": eggs, "bls:CUUR0000SA0": cpi, "cot:099741:net": cot, M.EURUSD: eur, "wb:GOLD": gold})
    cc = M.cpi_component(mem, AS_OF)
    assert len(cc) == 1 and "U.S. eggs prices are up" in cc[0].text() and "All items: +2.0%." in cc[0].text()
    all_pass(cc)
    po = M.positioning(mem, rep + timedelta(days=3))
    assert len(po) == 1 and "net short" in po[0].text() and "rose" in po[0].text() and sorted(po[0].sources) == ["cftc", "ecb"]
    all_pass(po)
    orc = M.official_record(mem, AS_OF)
    assert any(f.subject == "wb:GOLD" and "highest" in f.text() for f in orc) and all(f.sources == ["world_bank"] for f in orc)
    all_pass(orc)


def test_fed_policy_reaction_against_the_textbook():
    days = bdays(date(2026, 12, 9), 300)
    dgs2 = [(d, round(4.80 + (0.01 if i % 2 else -0.01), 4)) for i, d in enumerate(days)]
    dgs2[-1] = (dgs2[-1][0], round(dgs2[-2][1] - 0.06, 4))  # the yield fell 6 bp on the day of a hike
    tgt = [(date(2026, 11, 1) + timedelta(days=k), 4.0 if date(2026, 11, 1) + timedelta(days=k) <= date(2026, 12, 9) else 4.25) for k in range(47)]
    mem = Memory.from_points({"fred:DGS2": dgs2, "fred:DFEDTARU": tgt})
    r = CAT.Resolver(Routes({"feeds/press_monetary": FED_RSS, "fomccalendars": "", "ecb.europa.eu/rss": "<rss></rss>"}), now=NOW)
    pol = M.policy_reaction(M.Ctx(mem, DEC17, r))
    assert len(pol) == 1 and pol[0].sources == ["fred"]
    assert pol[0].text() == "The Fed raised rates by 25 basis points on Dec 9, 2026. The two-year Treasury yield still fell 6 basis points that day, to 4.73%."
    assert pol[0].catalyst["status"] == "verified" and "monetary20261209a" in pol[0].catalyst["url"]  # the statement (14:00 ET) preceded the close
    all_market_pass(pol)
    fetch = SourceFetch(mem=mem)
    assert FC.check(pol[0], pol[0].text(), fetch)["ok"]
    assert src.rights_missing(pol[0].sources, TODAY) == []  # FRED (Fed H.15) is cleared and confirmed: publishable once approved
