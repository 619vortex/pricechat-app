"""The wire as scheduled jobs, long history and the shadow newsroom (2026-12-19). No network: the feeds, venues and model here are fakes."""

from __future__ import annotations

import io
import zipfile
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.growth import longhistory as LH
from app.intel import newsroom
from app.intel import official as OF
from app.intel import wire as W
from app.intel import wirejobs as WJ
from app.models.exchange import ExSetting
from app.models.intel import IntelJob
from app.models.investigations import InvDraft

ON = SimpleNamespace(intel_wire="shadow", is_production=False, confirmed_data_sources="SEC EDGAR", intel_enabled=True)
T0 = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
FEED = OF.Feed("boc", "Bank of Canada", "https://b.example/feed", "rss:bank-of-canada", "🇨🇦", every=60)
DOC = "<main>" + "The Bank of Canada today raised its policy rate by 25 basis points to 2.75 percent. " * 20 + "</main>"
CAP = "Bank of Canada raises policy rate by 25 basis points to 2.75 percent."


class Web:
    def __init__(self) -> None:
        self.items: list[tuple[str, datetime, str]] = []
        self.down = False
        self.calls: list[str] = []

    def text(self, url: str) -> str:
        self.calls.append(url)
        if url == FEED.url:
            if self.down:
                raise OSError("down")
            return "<rss>" + "".join(f"<item><title>{t}</title><link>{u}</link><pubDate>{a:%a, %d %b %Y %H:%M:%S} +0000</pubDate></item>" for u, a, t in self.items) + "</rss>"
        return DOC

    def json(self, url: str) -> Any:
        raise OSError("not here")


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> Web:
    w = Web()
    monkeypatch.setattr(OF, "FEEDS", (FEED,))
    monkeypatch.setattr(WJ, "LANES", {"fast": {}, "docs": {"official": 60}})
    monkeypatch.setattr(WJ, "_LOCAL", {})
    return w


def answer(system: str, user: str, schema: dict[str, Any]) -> Any:
    return {"supported": True, "why": ""} if "supported" in schema["properties"] else {"caption": CAP, "importance": 10}


def waiting(*a: Any) -> Any:
    raise OF.Waiting("busy")


def go(db: Session, w: Web, at: datetime, ask: Any = answer, monkeypatch: Any = None) -> dict[str, Any]:
    return WJ.run("docs", db, ON, ask=ask, make_fetch=lambda: w, now=at)


def drafts(db: Session) -> list[InvDraft]:
    return list(db.scalars(select(InvDraft).order_by(InvDraft.id)))


def state(db: Session) -> dict[str, Any]:
    db.expire_all()
    return db.get(ExSetting, WJ.KEY["docs"]).value  # type: ignore[union-attr]


# --- the scheduled job ------------------------------------------------------------------------------------------------------------------


def test_off_by_default_and_registered_only_in_shadow() -> None:
    from app.config.settings import Settings

    assert Settings.model_fields["intel_wire"].default == "off" and Settings.model_fields["growth_history_enabled"].default is False
    assert WJ.specs(SimpleNamespace(intel_wire="off")) == [] and [s.name for s in WJ.specs(ON)] == ["intel.wire", "intel.wire_docs", "intel.wire_slow", "intel.wire_discover", "intel.wire_crypto"]
    assert all(s.own_lane for s in WJ.specs(ON))  # never in the way of the other jobs


def test_a_document_is_told_once_and_survives_a_restart(db: Session, web: Web, monkeypatch: pytest.MonkeyPatch) -> None:
    web.items = [("https://b.example/1", T0 - timedelta(minutes=3), "Bank of Canada raises policy rate")]
    assert len(go(db, web, T0)["drafts"]) == 1
    monkeypatch.setattr(WJ, "_LOCAL", {})  # the process died; only the database is left
    assert go(db, web, T0 + timedelta(minutes=2))["drafts"] == [] and len(drafts(db)) == 1


def test_every_pass_is_saved_even_when_it_finds_nothing(db: Session, web: Web) -> None:
    for i in range(3):
        go(db, web, T0 + timedelta(minutes=2 * i))
    st = state(db)
    assert st["passes"]["last"] == (T0 + timedelta(minutes=4)).isoformat() and st["passes"]["since"] == T0.isoformat() and st["passes"]["breaks"] == 0
    assert datetime.fromisoformat(st["feeds"]["boc"]) > T0 + timedelta(minutes=4)


def test_next_months_figures_at_the_same_address_are_news_again(db: Session, web: Web, monkeypatch: pytest.MonkeyPatch) -> None:
    f = OF.Feed("census", "Census Bureau", FEED.url, "census", "🇺🇸")
    monkeypatch.setattr(OF, "FEEDS", (f,))
    for month in (0, 31):
        at = T0 + timedelta(days=month)
        web.items = [("https://b.example/retail", at, "Advance Monthly Sales for Retail")]
        go(db, web, at + timedelta(minutes=1))
        go(db, web, at + timedelta(minutes=3))
    assert len(drafts(db)) == 2


def test_a_statistic_without_its_figure_is_not_a_post(monkeypatch: pytest.MonkeyPatch) -> None:
    f = OF.Feed("census", "Census Bureau", "u", "census", "🇺🇸")
    monkeypatch.setattr(OF, "read_document", lambda *a: "text")
    for cap, kept in (("Census Bureau publishes monthly retail sales for November 2026.", 0), ("US retail sales rise 0.6% in November 2026.", 1)):
        monkeypatch.setattr(OF, "caption", lambda it, text, ask, cap=cap: {"text": cap, "by": "t", "importance": 8, "problems": []})
        assert len(W.official_finds(None, T0, answer, seen=set(), items=[{"at": T0, "title": "Retail", "url": "https://x/9", "feed": f, "summary": ""}])[0]) == kept


def test_what_came_out_during_an_outage_is_picked_up_afterwards_without_a_label(db: Session, web: Web) -> None:
    go(db, web, T0)
    web.items = [("https://b.example/2", T0 + timedelta(hours=1), "Bank of Canada raises policy rate")]
    go(db, web, T0 + timedelta(hours=20))
    d = drafts(db)[0]
    assert d.chart_meta["label"] == "" and d.chart_meta["live"] is False  # late news is neither JUST IN nor a measure of speed
    assert state(db)["passes"]["breaks"] == 1


def test_a_document_waits_for_the_model_and_keeps_the_moment_it_was_found(db: Session, web: Web) -> None:
    go(db, web, T0)
    web.items = [("https://b.example/3", T0 + timedelta(seconds=30), "Bank of Canada raises policy rate")]
    assert go(db, web, T0 + timedelta(minutes=1), ask=waiting)["waiting"] == 1 and drafts(db) == []
    found = state(db)["queue"]["https://b.example/3"]["found"]
    go(db, web, T0 + timedelta(minutes=2))
    m = drafts(db)[0].chart_meta
    assert m["found_at"] == found and m["live"] is True and state(db)["queue"] == {}


def test_a_feed_that_fails_is_asked_less_often_and_recovers(db: Session, web: Web) -> None:
    web.down = True
    go(db, web, T0)
    assert "boc" in state(db)["errors"]
    n = len(web.calls)
    go(db, web, T0 + timedelta(seconds=61))
    assert len(web.calls) == n  # backed off: not due yet
    web.down = False
    go(db, web, T0 + timedelta(minutes=3))
    assert state(db)["errors"] == {} and state(db)["fails"]["boc"] == 0


def test_one_lane_failing_leaves_the_others_running(db: Session, web: Web, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(WJ, "LANES", {"docs": {"filings": 600, "official": 60}})
    web.items = [("https://b.example/4", T0, "Bank of Canada raises policy rate")]
    r = go(db, web, T0 + timedelta(minutes=1))  # every company's filing list fails (Web.json raises)
    assert r["lanes"]["filings"]["ok"] is False and r["lanes"]["official"]["ok"] is True and len(r["drafts"]) == 1


def test_the_model_channel_asks_once_and_reads_the_answer_later(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.settings import get_settings
    from app.intel import investigate

    monkeypatch.setattr(investigate, "think_worker_online", lambda *a: True)
    ask = WJ.channel_ask(db, get_settings().model_copy(update={"intel_enabled": True}))
    for _ in range(3):
        with pytest.raises(OF.Waiting):
            ask("s", "u", {"type": "object"})
    jobs = list(db.scalars(select(IntelJob)))
    assert len(jobs) == 1 and jobs[0].kind == "intel.think"
    jobs[0].status, jobs[0].result_by, jobs[0].result = "done", "pc", {"output": {"caption": "x"}}
    db.commit()
    assert ask("s", "u", {"type": "object"}) == {"caption": "x"}


# --- speed ------------------------------------------------------------------------------------------------------------------------------


def test_a_move_is_timed_from_the_bar_that_passed_its_line() -> None:
    def rows(at: int) -> list[dict[str, Any]]:  # two hours of 5-minute bars that jump 6% `at` bars before the end
        ms = int(T0.timestamp() * 1000)
        return [{"T": ms - 300_000 * (24 - i) - 1, "c": 106.0 if i >= 24 - at else 100.0} for i in range(24)]

    assert W.passed_at(rows(3), 1, 5.0, True, T0) == T0 - timedelta(minutes=15)
    assert W.passed_at(rows(1), 1, 5.0, True, T0) == T0 - timedelta(minutes=5)


def test_latency_counts_only_what_was_found_live(db: Session, web: Web) -> None:
    web.items = [("https://b.example/old", T0 - timedelta(hours=30), "Bank of Canada raises policy rate")]
    go(db, web, T0)
    web.items += [("https://b.example/new", T0 + timedelta(seconds=40), "Bank of Canada publishes decision")]
    go(db, web, T0 + timedelta(minutes=1))
    for d, (ev, found, made) in zip(drafts(db), ((0, 5000, 5001), (0, 20, 50)), strict=True):
        d.chart_meta = {**d.chart_meta, **{k: (T0 + timedelta(seconds=v)).isoformat() for k, v in (("event_at", ev), ("found_at", found), ("drafted_at", made))}}
    db.commit()
    r = WJ.latency(db, T0 + timedelta(minutes=5))["all"]
    assert (r["drafts"], r["live"], r["detect_p50"], r["draft_p95"]) == (2, 1, 20.0, 30.0)


def test_a_date_without_a_time_is_never_a_measure_of_speed() -> None:
    f = OF.Feed("x", "X", "u", "x", "")
    one = lambda d: OF.parse_feed(f"<rss><item><title>t</title><link>https://x/a</link><pubDate>{d}</pubDate></item></rss>", f)[0]  # noqa: E731
    assert one("Fri, 18 Dec 2026 08:30:00 EST")["timed"] and not one("Fri, 18 Dec 2026 00:00:00 +0100")["timed"]
    assert one("Fri, 18 Dec 2026 13:00:00 GMT")["timed"]  # on the hour is a time like any other
    got = one("Friday, December 18, 2026 - 16:19")
    assert got["timed"] and got["at"] == datetime(2026, 12, 18, 16, 19, tzinfo=timezone.utc)
    hk = OF.parse_feed('{"result": {"records": [{"title": "Base Rate adjusted", "link": "https://h/1", "date": "2026-12-18"}]}}', f)
    assert hk[0]["at"] == datetime(2026, 12, 17, 16, tzinfo=timezone.utc) and not hk[0]["timed"]


# --- company announcements ----------------------------------------------------------------------------------------------------------------


def _subs() -> dict[str, Any]:
    return {"NKE": {"cik": "320187", "name": "NIKE, Inc.", "filings": {"recent": {"form": ["8-K", "8-K", "4"], "items": ["2.02,9.01", "5.07", ""], "accessionNumber": ["1-2-3", "1-2-4", "1-2-5"],
                                                                                 "acceptanceDateTime": ["2026-12-18T11:00:00.000Z"] * 3, "primaryDocument": ["nke.htm", "v.htm", "f4.xml"]}}}}


def test_an_8k_is_read_through_the_press_release_it_attaches() -> None:
    it = OF.eightk_items(_subs(), T0, back=timedelta(hours=5))
    assert [i["title"] for i in it] == ["Nike 8-K: results"]  # a shareholder vote and an insider form are not news here

    class F:
        def text(self, u: str) -> str:
            return '<a href="q2exhibit991er.htm">99.1</a>' if u.endswith("nke.htm") else "NIKE revenue was $12.4 billion" if u.endswith("/q2exhibit991er.htm") else ""

    assert "12.4 billion" in OF.read_document(F(), it[0])


@pytest.mark.parametrize(("cap", "kept"), [("Nike quarterly revenue falls 4% to $12.4 billion.", 1), ("Nike reports financial results for the quarter.", 0)])
def test_results_without_a_figure_are_not_a_post(cap: str, kept: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(OF, "read_document", lambda f, it: "text")
    monkeypatch.setattr(OF, "caption", lambda it, text, ask: {"text": cap, "by": "t", "importance": 8, "problems": []})
    got, left, _ = W.official_finds(None, T0, answer, seen=set(), items=OF.eightk_items(_subs(), T0, back=timedelta(hours=5)))
    assert len(got) == kept and len(left) == 1 - kept
    if got:
        assert got[0]["trigger"]["ticker"] == "NKE" and got[0]["licences"] == ["sec_edgar"]


# --- long history -------------------------------------------------------------------------------------------------------------------------


def test_the_feds_file_is_read_by_series_and_its_no_data_days_are_dropped() -> None:
    xml = ('<m:G xmlns:m="m"><k:Series xmlns:k="k" SERIES_NAME="RXI$US_N.B.EU"><f:Obs xmlns:f="f" OBS_STATUS="A" OBS_VALUE="1.18" TIME_PERIOD="1999-01-04"/>'
           '<f:Obs xmlns:f="f" OBS_STATUS="ND" OBS_VALUE="-9999" TIME_PERIOD="1999-01-05"/></k:Series><k:Series xmlns:k="k" SERIES_NAME="OTHER"><f:Obs xmlns:f="f" OBS_STATUS="A" '
           'OBS_VALUE="5" TIME_PERIOD="1999-01-04"/></k:Series></m:G>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("H10_data.xml", xml)
    assert LH.fed_series(SimpleNamespace(bytes=lambda u: buf.getvalue()), "H10") == {"fed:USD_PER_EUR": [(date(1999, 1, 4), 1.18)]}


def test_crypto_history_is_read_whole_in_pieces_even_after_a_short_first_run(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.growth import store

    asked: list[tuple[str, int]] = []

    def venue(self: Any, v: str, coin: str, interval: str, a: datetime, b: datetime) -> list[dict[str, Any]]:
        asked.append((coin, (b - a).days))
        days = [b - timedelta(days=i) for i in range(0, (b - a).days + 1)][:1000]  # the newest 1,000 only
        return [{"t": d.timestamp() * 1000, "c": 5.0} for d in days]

    monkeypatch.setattr("app.intel.markets.Router.candles_from", venue)
    monkeypatch.setattr(LH, "BITSTAMP", {"BTC": date(2011, 8, 18)})
    now = datetime(2026, 12, 19, 9, tzinfo=timezone.utc)
    store.upsert(db, "bs:BTC:close", [(date(2024, 3, 25), 1.0), (date(2026, 12, 18), 1.0)], "bitstamp")
    LH.collect(db, settings=None, fetch=SimpleNamespace(), now=now, steps=("crypto",))
    got = store.load(db, "bs:BTC:close")
    assert got[0][0] <= date(2011, 8, 19) and got[-1][0] == date(2026, 12, 18) and len(got) > 5500
    asked.clear()
    LH.collect(db, settings=None, fetch=SimpleNamespace(), now=now, steps=("crypto",))
    assert len(asked) == 1 and asked[0][1] <= 7  # the next day only tops up


def test_company_results_keep_quarters_and_years_apart_and_the_latest_restatement() -> None:
    row = lambda v, s, e, f: {"val": v, "start": s, "end": e, "filed": f}  # noqa: E731
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [row(10, "2025-01-01", "2025-03-31", "2025-05-01"), row(11, "2025-01-01", "2025-03-31", "2026-05-01"),
                                                                row(40, "2025-01-01", "2025-12-31", "2026-02-01"), row(21, "2025-01-01", "2025-06-30", "2025-08-01")]}}}}}
    assert LH.sec_results(facts, "X") == {"sec:X:rev_q": [(date(2025, 3, 31), 11.0)], "sec:X:rev_y": [(date(2025, 12, 31), 40.0)]}


def test_no_history_source_that_bars_it_is_used_and_stock_prices_are_a_stated_gap(db: Session) -> None:
    from app.growth import sources as SRC

    assert "fred.stlouisfed" not in open(LH.__file__, encoding="utf-8").read()
    assert SRC.get("bitstamp").commercial_ok is False and SRC.get("federal_reserve").commercial_ok is True  # type: ignore[union-attr]
    assert any("stock prices" in g for g in LH.coverage(db)["gaps"])


# --- the newsroom -------------------------------------------------------------------------------------------------------------------------


def test_the_newsroom_shows_posts_what_was_left_out_and_why(db: Session, web: Web) -> None:
    web.items = [("https://b.example/5", T0, "Bank of Canada raises policy rate"), ("https://b.example/6", T0, "Bank of Canada changes a form")]

    def ask(s: str, u: str, sch: dict[str, Any]) -> Any:
        return {"caption": CAP, "importance": 1} if "changes a form" in u and "caption" in sch["properties"] else answer(s, u, sch)

    go(db, web, T0 + timedelta(minutes=1), ask=ask)
    n = newsroom.snapshot(db, ON)
    assert [p["text"].split("\n")[0] for p in n["posts"]] == ["🇨🇦 " + CAP] and n["posts"][0]["publishable"]
    assert [(x["title"], x["why"]) for x in n["left"]] == [("Bank of Canada changes a form", ["not important enough"])]
    drafts(db)[0].verified = False
    db.commit()
    assert newsroom.snapshot(db, ON)["posts"] == []  # a draft that failed its checks is never shown as a post



def test_the_page_shows_what_a_story_rests_on_and_compares_only_when_asked(db: Session, web: Web, tmp_path: Any) -> None:
    import json
    import urllib.error
    import urllib.request

    web.items = [("https://b.example/5", T0, "Bank of Canada raises policy rate")]
    go(db, web, T0 + timedelta(minutes=1), ask=answer)
    p = newsroom.snapshot(db, ON)["posts"][0]
    assert p["gate"] == "pass" and p["checks"] and all(set(c) == {"name", "ok", "note"} for c in p["checks"]) and "source_url" in p
    m = _script()
    for cmp, found in ((None, 404), ((tmp_path / "own.db", tmp_path / "other.db", T0), 200)):
        for f in (cmp or ())[:2]:
            import sqlite3

            c = sqlite3.connect(f)
            c.execute("create table inv_cases (id integer primary key, status text, trigger text)")
            c.execute("create table inv_drafts (id integer primary key, case_id int, headline text, chart_meta text, licence text, chart_png blob)")
            c.commit()
        srv = m.page_server(0, cmp)
        port = srv.server_address[1]
        srv.server_close()
        srv = m.page_server(port, cmp)
        import threading

        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            try:
                r = urllib.request.urlopen(f"http://127.0.0.1:{port}/compare", timeout=10)
                code, body = r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                code, body = e.code, None
        finally:
            srv.shutdown()
            srv.server_close()
        assert code == found and (body is None or set(body) >= {"old", "new", "head_to_head"})


def _script() -> Any:
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("newsroom_script", Path(__file__).parents[1] / "scripts" / "intel_newsroom.py")
    m = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(m)  # type: ignore[union-attr]
    return m


def test_the_newsroom_gives_way_to_customers() -> None:
    m = _script()
    asked: list[str] = []
    tenants = {"owner": {"owner": True, "holders": 1, "waiting": 0}, "kiwi": {"owner": False, "holders": 0, "waiting": 0}}
    model = object.__new__(m.Model)
    lease = SimpleNamespace(expires_at=9e12, start_renewing=lambda: lease, release=lambda: asked.append("released"))
    model.name, model.held, model.glc = "x", None, SimpleNamespace(status=lambda: {"tenants": tenants}, acquire=lambda *a, **k: asked.append("acquired") or lease)
    model._hold()
    assert asked == ["acquired"]  # the owner's own work doesn't count as a customer
    tenants["kiwi"]["waiting"] = 1
    with pytest.raises(OF.Waiting):
        model._hold()
    assert asked == ["acquired", "released"] and model.held is None


def test_slow_calls_hold_no_write_open() -> None:
    import threading

    m, seen = _script(), []
    db = SimpleNamespace(commit=lambda: seen.append("saved"))
    f = m.Saving(db, SimpleNamespace(json=lambda u: seen.append(u) or 1, calls=3))
    assert f.json("page") == 1 and f.calls == 3 and m.Saving(db, lambda p: seen.append(p))("question") is None
    assert seen == ["saved", "page", "saved", "question"]
    t = threading.Thread(target=f.json, args=("other",))
    t.start()
    t.join()
    assert seen[-2:] == ["question", "other"]  # never from another thread


def test_the_newsroom_route_reads_only_and_is_not_public() -> None:
    from app.main import create_app
    from app.security import admin_auth

    route = "/api/intel/investigations/newsroom"
    c = TestClient(create_app())
    assert c.get(route).status_code == 200 and c.post(route).status_code == 405  # tests run without an owner login configured
    assert not admin_auth.is_public("GET", route)


def test_a_company_chart_stands_only_beside_news_about_its_figures_and_only_when_current(monkeypatch: pytest.MonkeyPatch) -> None:
    """21 December: Jabil's results ($12.5 billion) beside a chart ending the quarter before ($10.6 billion); Dropbox's new chief executive
    beside its revenue chart."""
    from app.intel import wirejobs as WJ

    at = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
    chart = lambda end: {"type": "bars", "title": "x", "rows": [("2026-05-31", 1.0), (end, 2.0)]}  # noqa: E731
    assert WJ.current(chart("2026-11-30"), at) and not WJ.current(chart("2026-08-31"), at) and not WJ.current({"rows": []}, at)
    t = {"fetch": None}
    monkeypatch.setattr(WJ, "_universe", lambda t: {7: (100, "JBL", "JABIL INC")})
    for title, end, drawn in (("Jabil 8-K: results", "2026-11-30", True), ("Jabil 8-K: results", "2026-08-31", False), ("Jabil 8-K: officers", "2026-11-30", False)):
        monkeypatch.setattr(WJ.ED, "background", lambda fetch, cik, name, end=end: {"line": "Jabil had revenue.", "chart": chart(end)})
        f = WJ._with_background(t, {"at": at, "text": "Jabil reports.", "evidence": {"title": title}, "trigger": {"kind": "filing", "name": "Jabil"}}, 7)
        assert bool(f["trigger"].get("chart")) == drawn, title + " " + end
        assert f["context"] == "Jabil had revenue."                                    # the line of context stays either way
