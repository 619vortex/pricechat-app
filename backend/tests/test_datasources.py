"""The unified data-source layer: registry seeding, Admin confirmation -> gate, the declarative collector (offline fixtures), health
recording, the investigator's tools contract and the Admin routes (auth, no secret leakage). TEST FIXTURES only: no network."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.datasources import health, licence, registry, spec, tools
from app.growth import primary
from app.models.datasources import DataSource


@pytest.fixture(autouse=True)
def _clean_layer(monkeypatch: pytest.MonkeyPatch):
    licence.invalidate()
    tools.reset()
    health.reset()
    monkeypatch.setattr(primary, "secret", lambda name, settings=None: "")  # this machine's .env never decides which FRED URL is read
    yield
    licence.invalidate()
    tools.reset()
    health.reset()


class Resp:
    def __init__(self, status: int, body: Any, headers: dict[str, str] | None = None) -> None:
        self.status_code = status
        self.content = body if isinstance(body, bytes) else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
        self.headers = headers or {}


class FakeHttp:
    """TEST FIXTURE: answers by URL substring; records every request (with its headers)."""

    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = routes
        self.seen: list[tuple[str, dict[str, str]]] = []

    def _answer(self, url: str) -> Resp:
        for k, v in self.routes.items():
            if k in url:
                return v(url) if callable(v) else v
        return Resp(404, "")

    def get(self, url: str, headers: dict[str, str] | None = None) -> Resp:
        self.seen.append((url, headers or {}))
        return self._answer(url)

    def post(self, url: str, content: str = "", headers: dict[str, str] | None = None) -> Resp:
        self.seen.append((url, headers or {}))
        r = self._answer(url)
        return r(content) if callable(r) else r


def fetch_of(routes: dict[str, Any]) -> tuple[primary.Fetch, FakeHttp]:
    http = FakeHttp(routes)
    return primary.Fetch(client=http, sleep=lambda s: None), http


FRED_CSV = "observation_date,DGS10\n" + "\n".join(f"2026-12-{d:02d},{4 + d / 100:.2f}" for d in range(1, 16)) + "\n2026-12-16,.\n"


# --- registry ---------------------------------------------------------------------------------------------------------------------


def test_seed_brings_every_existing_registry_in_and_is_idempotent(db: Session) -> None:
    from app.growth import sources as gsrc
    from app.newsdesk import sources as nds

    out = registry.seed(db)
    db.commit()
    rows = {r.key: r for r in registry.rows(db)}
    assert out["added"] == len(rows) == out["total"]
    assert set(gsrc.SOURCES) <= set(rows)  # all 23 data sources
    for name, lic in nds.FEED_LICENCE.items():  # every outlet whose terms were read, with the same verdict
        r = rows[registry.feed_key(name)]
        assert r.kind == "news" and r.terms == {"permitted": "commercial_ok", "licence needed": "licence_needed",
                                                "non-commercial": "non_commercial", "unclear": "unknown"}[lic]
    for f in [*nds.DEFAULT_FEEDS, *nds.EXTRA_FEEDS, *nds.WORLDMONITOR_FEEDS, *nds.COMPLIANT_FEEDS]:  # every feed address is kept
        assert f["url"] in rows[registry.feed_key(f["name"])].meta["urls"]
    assert rows["eia"].auth_secret == "ds.eia.api_key" and rows["eia"].meta["env_secret"] == "eia_api_key"
    assert rows["ecb"].meta["collectors"] == ["ecb"] and rows["cftc"].meta["collectors"] == ["cot"]  # code collectors join the registry
    assert rows["hyperliquid"].owner_confirmed is False  # awaiting the owner's decision, visible in Admin
    assert rows["yahoo"].internal_use is False and rows["binance"].internal_use is False and rows["liquidations"].internal_use is True

    rows["fred"].enabled = False  # the owner's choices survive a re-seed; the code-owned columns are restored
    rows["hyperliquid"].owner_confirmed = True
    rows["coinbase"].terms = "commercial_ok"
    db.commit()
    again = registry.seed(db)
    db.commit()
    assert again["added"] == 0 and again["updated"] == 1
    assert registry.row(db, "fred").enabled is False and registry.row(db, "hyperliquid").owner_confirmed is True
    assert registry.row(db, "coinbase").terms == "licence_needed"


def test_admin_confirmation_flows_into_the_publish_gate(db: Session) -> None:
    from app.growth import sources as gsrc

    s = SimpleNamespace(confirmed_data_sources="SEC EDGAR,exchange announcements,alternative_me,eia,fred", is_production=True)
    registry.seed(db)
    db.commit()
    licence.load_overlay(db)
    assert gsrc.rights_missing(["Hyperliquid", "fred"], s) == ["Hyperliquid"]
    assert licence.licence_class("hyperliquid", s) == "commercial_ok_unconfirmed"
    for key in ("hyperliquid", "yahoo", "rss:coindesk"):
        registry.row(db, key).owner_confirmed = True
    db.commit()
    licence.load_overlay(db)
    assert gsrc.rights_missing(["Hyperliquid", "fred"], s) == []  # env var ∪ Admin confirmations
    assert licence.licence_class("hyperliquid", s) == "cleared" and gsrc.status("hyperliquid", s) == "publishable"
    assert licence.allowed("yahoo", "publish", s) is False  # confirming never overrides terms that aren't cleared
    assert licence.allowed("rss:coindesk", "publish", s) is False  # feeds: the outlet's terms alone decide
    registry.row(db, "fred").owner_confirmed = False  # withdrawing in Admin cannot override the env var
    db.commit()
    licence.load_overlay(db)
    assert licence.allowed("fred", "publish", s) is True


def test_unknown_and_admin_added_sources() -> None:
    s = SimpleNamespace(confirmed_data_sources="", is_production=True)
    licence.set_overlay({"mysrc"}, {"mysrc": licence.Custom("mysrc", "commercial_ok", True, True),
                                    "other": licence.Custom("other", "unknown", True, True)})
    assert licence.allowed("mysrc", "publish", s) and licence.licence_class("mysrc", s) == "cleared"
    assert not licence.allowed("other", "publish", s) and licence.allowed("other", "investigate", s) and licence.allowed("other", "internal", s)
    assert not licence.allowed("nobody", "investigate", s) and not licence.allowed("nobody", "internal", s)
    with pytest.raises(ValueError):
        licence.allowed("fred", "everything", s)


# --- declarative collector --------------------------------------------------------------------------------------------------------

EP = {"name": "obs", "path": "/v1/series/{sid}", "params": [{"name": "sid", "type": "string", "required": True},
                                                          {"name": "start", "type": "date"}],
      "fixed": {"fmt": "json"}, "format": "json", "rows": "$.data.points[*]", "fields": {"date": "t", "value": "v.close"}, "series": "demo:{sid}",
      "collect": [{"sid": "ABC"}], "description": "Demo observations"}
SRC = {"key": "demo", "base_url": "https://api.example.com/", "auth_type": "query", "auth_param": "api_key", "auth_secret": "ds.demo.api_key"}
DOC = {"data": {"points": [{"t": "2026-12-01", "v": {"close": "1,000.5"}}, {"t": "2026-12-02", "v": {"close": 1001}},
                           {"t": "bad", "v": {"close": 3}}, {"t": "2026-12-03", "v": {"close": None}}]}}


def test_spec_validation_blocks_unsafe_requests() -> None:
    for bad in ("http://api.example.com", "https://localhost/x", "https://10.0.0.5", "https://169.254.169.254/latest", "https://intranet",
                "https://user:pw@api.example.com", "https://db.railway.internal"):
        with pytest.raises(spec.SpecError):
            spec.check_base_url(bad)
    assert spec.check_base_url("https://api.example.com/v2/") == "https://api.example.com/v2"
    for bad_ep in ({**EP, "name": "Bad Name"}, {**EP, "path": "https://evil.com/x"}, {**EP, "path": "/a/../b"}, {**EP, "rows": "$..x"},
                   {**EP, "format": "xml"}, {**EP, "path": "/x/{nope}"}, {**EP, "fields": {"date": "t"}}):
        with pytest.raises(spec.SpecError):
            spec.check_endpoint(bad_ep)
    ep = spec.check_endpoint(EP)
    url, headers = spec.build_url(SRC, ep, {"sid": "A/B?c=d", "start": "2026-12-01"}, "s3cret")
    assert url == "https://api.example.com/v1/series/A%2FB%3Fc%3Dd?fmt=json&start=2026-12-01&api_key=s3cret" and headers == {}
    assert "s3cret" not in spec.redact_url(url, SRC, "s3cret")
    url2, headers2 = spec.build_url({**SRC, "auth_type": "header", "auth_param": "X-Key"}, ep, {"sid": "A"}, "s3cret")
    assert "s3cret" not in url2 and headers2 == {"X-Key": "s3cret"}
    with pytest.raises(spec.SpecError):
        spec.build_url(SRC, ep, {"sid": "A"}, None)  # a keyed source without its key
    with pytest.raises(spec.SpecError):
        spec.build_url(SRC, ep, {"sid": "A", "evil": "1"}, "k")


def test_spec_parses_json_and_csv_into_rows_and_series() -> None:
    ep = spec.check_endpoint(EP)
    rows = spec.parse(json.dumps(DOC).encode(), ep)
    assert rows[0] == {"date": "2026-12-01", "value": "1,000.5"} and len(rows) == 4
    assert spec.points(rows, ep, {"sid": "ABC"}) == {"demo:ABC": [(date(2026, 12, 1), 1000.5), (date(2026, 12, 2), 1001.0)]}
    assert spec.select({"a": [{"b": 1}, {"b": 2}]}, "$.a[*].b") == [1, 2] and spec.select({"a": [5, 6]}, "$['a'][1]") == [6]
    csv_ep = spec.check_endpoint({"name": "c", "format": "csv", "fields": {"date": "DATE", "value": "VAL"}, "series": "demo:csv"})
    crow = spec.parse(b"\xef\xbb\xbfDATE,VAL,X\n2026-01-01,5,z\n2026-01-02,6,z\n", csv_ep)
    assert crow == [{"date": "2026-01-01", "value": "5"}, {"date": "2026-01-02", "value": "6"}]
    found = spec.detect([{"period": "2026-12-01", "value": "4.1", "name": "x"}, {"period": "2026-12-02", "value": "4.2", "name": "y"}])
    assert found["suggested"] == {"date": "period", "value": "value"}


def test_spec_collector_runs_through_fetch_and_redacts_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.security import credentials

    monkeypatch.setattr(credentials, "ds_resolve", lambda s, f="api_key", settings=None: "s3cret" if s == "demo" else None)
    f, http = fetch_of({"api.example.com/v1/series/ABC": Resp(200, DOC), "api.example.com/v1/series/BAD": Resp(403, "no")})
    c = spec.SpecCollector({**SRC, "endpoints": [EP]})
    assert c.points(f) == {"demo:ABC": [(date(2026, 12, 1), 1000.5), (date(2026, 12, 2), 1001.0)]}
    assert "api_key=s3cret" in http.seen[0][0]  # the key reaches only the request itself
    res = spec.run(f, SRC, spec.check_endpoint(EP), {"sid": "BAD"})
    assert not res.ok and res.status == 403 and "s3cret" not in res.error + res.url and "api_key=***" in res.url


# --- health ------------------------------------------------------------------------------------------------------------------


def test_every_fetch_records_health_by_source(db: Session) -> None:
    calls = {"n": 0}

    def flaky(url: str) -> Resp:
        calls["n"] += 1
        return Resp(429, "slow down", {"Retry-After": "120"}) if calls["n"] == 1 else Resp(200, FRED_CSV)

    f, _ = fetch_of({"fred.stlouisfed.org": flaky, "data.sec.gov": Resp(500, "x"), "example.org": Resp(200, "x")})
    assert len(primary.fred(f, "DGS10")) == 15  # 429 retried, then 200
    with pytest.raises(primary.FetchError):
        f.json("https://data.sec.gov/submissions/CIK0000320193.json?api_key=zzz")
    f.bytes("https://example.org/unrelated")  # a host no source declares: not recorded
    p = health.pending()
    assert [e["status"] for e in p["fred"]] == [429, 200] and len(p["sec_edgar"]) == 4 and set(p) == {"fred", "sec_edgar"}
    registry.seed(db)
    assert health.flush(db) == 2
    db.commit()
    fred, sec = registry.row(db, "fred").health, registry.row(db, "sec_edgar").health
    assert fred["calls"] == 2 and fred["errors"] == 1 and fred["error_streak"] == 0 and fred["last_success_at"] and fred["p50_ms"] is not None
    assert fred["rate_limit"]["limited"] is False and fred["rate_limit"]["retry_after_s"] == 120.0
    assert sec["error_streak"] == 4 and sec["last_error"] == "HTTP 500" and "zzz" not in json.dumps(sec)
    h = health.fold({}, [{"at": datetime.now(timezone.utc).isoformat(), "ok": False, "status": 429, "ms": 5.0, "error": "", "retry_after": 60}])
    assert health.rate_limited(h) is True


# --- the tools contract -------------------------------------------------------------------------------------------------------

SPEC_KEYS = {"name", "description", "parameters", "source_key", "licence_class"}
RESULT_KEYS = {"ok", "data", "rows_count", "source_key", "url", "fetched_at", "licence_class", "recipe", "error"}


def test_list_tools_is_generated_and_licence_filtered(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    registry.seed(db)
    db.commit()
    specs = tools.list_tools("investigate", db=db)
    names = {t["name"] for t in specs}
    assert {"fred.series", "ecb.fx", "sec.companyfacts", "sec.filings", "bls.series", "cftc.cot", "market_memory.candles", "treasury.debt",
            "treasury.avg_rate", "treasury.mts_outlays", "edgar.search", "world_bank.series", "oecd.series"} <= names
    assert "eia.series" not in names  # no EIA key on this machine: not offered
    for t in specs:
        assert set(t) == SPEC_KEYS and t["parameters"]["type"] == "object" and t["licence_class"] in licence.LICENCE_CLASSES
    hl = next(t for t in specs if t["name"] == "market_memory.candles")
    assert hl["source_key"] == "hyperliquid" and hl["licence_class"] == "commercial_ok_unconfirmed" and "internal evidence only" in hl["description"]
    monkeypatch.setattr(primary, "secret", lambda name, settings=None: "k" if name == "eia_api_key" else "")
    assert "eia.series" in {t["name"] for t in tools.list_tools(db=db)}
    pub = {t["name"] for t in tools.list_tools("publish", db=db)}
    assert "fred.series" in pub and "market_memory.candles" not in pub  # Hyperliquid isn't owner-confirmed
    registry.row(db, "sec_edgar").enabled = False
    db.commit()
    assert not {"sec.filings", "edgar.search"} & {t["name"] for t in tools.list_tools(db=db)}


def test_call_tool_contract_recipe_budget_cache_and_health(db: Session) -> None:
    from app.growth import factcheck

    registry.seed(db)
    db.commit()
    f, http = fetch_of({"fred.stlouisfed.org": Resp(200, FRED_CSV)})
    r = tools.call_tool("fred.series", {"id": "DGS10", "start": "2026-12-05"}, budget=tools.Budget(max_rows=3), db=db, fetch=f)
    assert set(r) == RESULT_KEYS and r["ok"] and r["error"] is None
    assert r["rows_count"] == 11 and r["data"]["rows"] == [{"date": "2026-12-13", "value": 4.13}, {"date": "2026-12-14", "value": 4.14},
                                                           {"date": "2026-12-15", "value": 4.15}]
    assert r["data"]["omitted"] == 8 and r["data"]["summary"]["last_value"] == 4.15 and r["data"]["summary"]["first"] == "2026-12-05"
    assert r["source_key"] == "fred" and r["licence_class"] == "cleared" and r["url"].startswith("https://fred.stlouisfed.org")
    assert r["recipe"]["tool"] == "fred.series" and r["recipe"]["each"] == {"src": "fred", "id": "DGS10", "date": "{date}"}
    rec = tools.recipe_for(r, r["data"]["rows"][-1])
    assert rec == factcheck.fred("DGS10", "2026-12-15")
    assert factcheck.Source(f).eval(rec) == 4.15  # the number recomputes from a fresh read through the fact gate
    db.commit()
    assert registry.row(db, "fred").health["calls"] >= 1  # recorded in the source's health

    n = len(http.seen)
    again = tools.call_tool("fred.series", {"id": "DGS10", "start": "2026-12-05"}, budget=tools.Budget(max_rows=1), db=db, fetch=f)
    assert len(http.seen) == n and again["data"]["rows"] == [{"date": "2026-12-15", "value": 4.15}]  # cached, re-cut to the new budget
    small = tools.call_tool("fred.series", {"id": "DGS10"}, budget=tools.Budget(max_chars=200), db=db, fetch=f)
    assert len(json.dumps(small["data"], separators=(",", ":"))) <= 200 and small["rows_count"] == 15

    b = tools.Budget(max_calls=1)
    assert tools.call_tool("fred.series", {"id": "DGS10"}, budget=b, db=db, fetch=f)["ok"]
    spent = tools.call_tool("fred.series", {"id": "DGS2"}, budget=b, db=db, fetch=f)
    assert not spent["ok"] and "budget exhausted" in spent["error"]


def test_call_tool_refusals(db: Session) -> None:
    registry.seed(db)
    db.commit()
    f, http = fetch_of({})
    b = tools.Budget()
    assert tools.call_tool("nope.tool", {}, budget=b, db=db, fetch=f)["error"] == "unknown tool 'nope.tool'"
    bad = tools.call_tool("fred.series", {"id": "SP500"}, budget=b, db=db, fetch=f)  # prohibited series: not even an allowed value
    assert not bad["ok"] and bad["error"].startswith("arguments:")
    assert "unknown argument" in tools.call_tool("fred.series", {"id": "DGS10", "x": 1}, budget=b, db=db, fetch=f)["error"]
    assert "expected YYYY-MM-DD" in tools.call_tool("fred.series", {"id": "DGS10", "start": "yesterday"}, budget=b, db=db, fetch=f)["error"]
    registry.row(db, "ecb").enabled = False
    db.commit()
    off = tools.call_tool("ecb.fx", {"pair": "USD"}, budget=b, db=db, fetch=f)
    assert not off["ok"] and "disabled" in off["error"]
    registry.row(db, "treasury").rate_limit_per_min = 1
    db.commit()
    f2, _ = fetch_of({"fiscaldata": Resp(200, {"data": [{"record_date": "2026-12-01", "tot_pub_debt_out_amt": "1"}], "meta": {"total-pages": 1}})})
    assert tools.call_tool("treasury.debt", {}, budget=b, db=db, fetch=f2)["ok"]
    limited = tools.call_tool("treasury.debt", {"start": "2026-01-01"}, budget=b, db=db, fetch=f2)
    assert not limited["ok"] and "rate limit" in limited["error"]
    assert http.seen == []  # nothing refused ever reached the network


def test_market_memory_candles_and_licence_blocked_sources(db: Session) -> None:
    from app.growth import store

    registry.seed(db)
    days = [date(2026, 12, 1) + timedelta(days=i) for i in range(5)]
    store.upsert(db, "px:BTC:close", [(d, 90000.0 + i) for i, d in enumerate(days)], "hyperliquid")
    store.upsert(db, "px:BTC:vol", [(d, 1e9) for d in days], "hyperliquid")
    db.commit()
    f, http = fetch_of({})
    r = tools.call_tool("market_memory.candles", {"symbol": "btc", "start": "2026-12-03"}, budget=tools.Budget(), db=db, fetch=f)
    assert r["ok"] and r["rows_count"] == 3 and r["data"]["rows"][-1] == {"date": "2026-12-05", "close": 90004.0, "volume_usd": 1e9}
    assert tools.recipe_for(r, r["data"]["rows"][-1], "close") == {"src": "hl", "coin": "BTC", "date": "2026-12-05"}
    assert r["licence_class"] == "commercial_ok_unconfirmed" and http.seen == []
    hl = {"api.hyperliquid.xyz": Resp(200, [{"t": 1765000800000, "o": "1", "h": "2", "l": "0.5", "c": "1.5", "v": "10", "n": 3}])}
    f2, _ = fetch_of(hl)
    intr = tools.call_tool("market_memory.candles", {"symbol": "GOLD", "interval": "1h", "start": "2026-12-06", "end": "2026-12-06"},
                           budget=tools.Budget(), db=db, fetch=f2)
    assert intr["ok"] and intr["data"]["rows"][0]["close"] == 1.5
    rec = tools.recipe_for(intr, intr["data"]["rows"][0], "close")
    assert rec == {"src": "hl_candle", "coin": "xyz:GOLD", "interval": "1h", "t": 1765000800000}
    from app.growth import factcheck

    assert factcheck.Source(f2).eval(rec) == 1.5
    for blocked in ("yahoo", "binance", "okx"):  # terms forbid any use: never offered, never called
        assert not licence.allowed(blocked, "investigate")


def test_declarative_source_becomes_a_tool(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.security import credentials

    registry.seed(db)
    db.add(DataSource(key="demo", name="Demo API", kind="discovery", builtin=False, base_url="https://api.example.com", terms_url="",
                      auth_type="query", auth_param="api_key", auth_secret="ds.demo.api_key", endpoints=[spec.check_endpoint(EP)], schedule_seconds=0,
                      rate_limit_per_min=30, terms="unknown", licence_note="", attribution="", internal_use=True, owner_confirmed=False,
                      confirmed_by="", enabled=True, health={}, meta={}))
    db.commit()
    licence.load_overlay(db)
    monkeypatch.setattr(credentials, "ds_resolve", lambda s, f="api_key", settings=None: "s3cret" if s == "demo" else None)
    t = next(x for x in tools.list_tools(db=db) if x["name"] == "demo.obs")
    assert t["source_key"] == "demo" and t["licence_class"] == "unknown" and t["parameters"]["required"] == ["sid"]
    assert t["parameters"]["properties"]["start"] == {"type": "string", "format": "date"}
    f, _ = fetch_of({"api.example.com": Resp(200, DOC)})
    r = tools.call_tool("demo.obs", {"sid": "ABC"}, budget=tools.Budget(), db=db, fetch=f)
    assert r["ok"] and r["rows_count"] == 4 and "s3cret" not in json.dumps(r) and r["recipe"]["each"]["key"] == "demo:ABC"
    assert not licence.allowed("demo", "publish")  # an Admin-added source is never publishable until terms are cleared and confirmed


# --- routes ---------------------------------------------------------------------------------------------------------------------


def _owner(db: Session, client: TestClient) -> None:
    from app.models.admin import AdminSession
    from app.security import admin_auth

    db.add(AdminSession(token_hash=admin_auth._digest("owner-token"), username="owner", expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
    db.commit()
    client.cookies.set(admin_auth.COOKIE, "owner-token")


def test_routes_list_detail_credential_and_owner_confirmation(client: TestClient, db: Session) -> None:
    from app.security import credentials

    r = client.get("/api/admin/datasources")
    assert r.status_code == 200
    body = r.json()
    keys = {s["key"]: s for s in body["sources"]}
    assert len(keys) >= 100 and keys["hyperliquid"]["licence_class"] == "commercial_ok_unconfirmed" and keys["fred"]["licence_class"] == "cleared"
    assert keys["rss:coindesk"]["kind"] == "news" and keys["eia"]["health"]["state"] == "unknown" and body["tools"] >= 10
    d = client.get("/api/admin/datasources/eia").json()
    assert d["auth"]["configured"] is False and d["auth"]["env_name"] == "EIA_API_KEY" and d["licence"]["uses"]["publish"]["ok"] is True
    assert any(t["name"] == "eia.series" and t["available"] is False for t in d["tools"])
    assert client.get("/api/admin/datasources/nope").status_code == 404

    secret = "eia-SECRET-123456"
    saved = client.put("/api/admin/datasources/eia/credential", json={"value": secret})
    assert saved.status_code == 200 and secret not in saved.text and saved.json()["auth"]["source"] == "dashboard"
    assert credentials.ds_resolve("eia") == secret and primary.SECRET_SOURCE["eia_api_key"] == "eia"
    for path in ("/api/admin/datasources", "/api/admin/datasources/eia"):
        assert secret not in client.get(path).text
    assert client.put("/api/admin/datasources/fred/credential", json={"field": "token", "value": "x"}).status_code == 400
    assert client.put("/api/admin/datasources/ecb/credential", json={"value": "x"}).status_code == 400  # keyless source
    assert client.delete("/api/admin/datasources/eia/credential").json()["auth"]["configured"] is False

    assert client.post("/api/admin/datasources/hyperliquid/confirm", json={"confirmed": True}).status_code == 403  # owner only
    _owner(db, client)
    ok = client.post("/api/admin/datasources/hyperliquid/confirm", json={"confirmed": True, "note": "HL replied in writing"})
    assert ok.status_code == 200 and ok.json()["licence"]["confirmed_by"] == "owner" and ok.json()["licence"]["confirmed_at"]
    assert ok.json()["effect"].startswith("publishable") and licence.allowed("hyperliquid", "publish")
    no = client.post("/api/admin/datasources/coinbase/confirm", json={"confirmed": True}).json()
    assert "NOT publishable" in no["effect"] and not licence.allowed("coinbase", "publish")
    assert client.post("/api/admin/datasources/rss:sec/confirm", json={"confirmed": True}).status_code == 400
    assert client.post("/api/admin/datasources/hyperliquid/enabled", json={"enabled": False}).json()["enabled"] is False


def test_routes_add_test_enable_a_declarative_source(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    f, http = fetch_of({"api.example.com": Resp(200, DOC)})
    monkeypatch.setattr(tools, "_new_fetch", lambda: f)
    base = {"key": "demo", "name": "Demo API", "base_url": "https://api.example.com", "auth_type": "query", "auth_param": "api_key", "endpoints": [EP]}
    assert client.post("/api/admin/datasources", json={**base, "base_url": "http://api.example.com"}).status_code == 400
    assert client.post("/api/admin/datasources", json={**base, "auth_param": "q"}).status_code == 400  # a parameter the logs wouldn't redact
    assert client.post("/api/admin/datasources", json={**base, "key": "fred"}).status_code == 409
    assert client.post("/api/admin/datasources", json={**base, "key": "sec"}).status_code == 409
    made = client.post("/api/admin/datasources", json=base)
    assert made.status_code == 200, made.text
    assert made.json()["enabled"] is False and made.json()["licence"]["licence_class"] == "unknown"
    assert client.post("/api/admin/datasources/demo/enabled", json={"enabled": True}).status_code == 400  # test first
    no_key = client.post("/api/admin/datasources/demo/test", json={}).json()
    assert no_key["ok"] is False and "needs a key" in no_key["error"]
    secret = "demo-KEY-987"
    client.put("/api/admin/datasources/demo/credential", json={"value": secret})
    t = client.post("/api/admin/datasources/demo/test", json={})
    assert t.status_code == 200 and t.json()["ok"] is True and t.json()["rows_count"] == 4 and secret not in t.text
    assert "api_key=***" in t.json()["url"] and f"api_key={secret}" in http.seen[-1][0]
    ins = client.post("/api/admin/datasources/demo/inspect", json={"args": {"sid": "ABC"}}).json()
    assert ins["series_preview"][0] == {"key": "demo:ABC", "points": 2, "first_day": "2026-12-01", "last_day": "2026-12-02", "last_value": 1001.0}
    assert ins["detected"]["suggested"] == {"date": "date", "value": "value"}
    assert client.post("/api/admin/datasources/demo/enabled", json={"enabled": True}).json()["enabled"] is True
    assert "demo.obs" in {x["name"] for x in tools.list_tools(db=db)}
    up = client.put("/api/admin/datasources/demo", json={"endpoints": [{**EP, "path": "/v2/series/{sid}"}]})
    assert up.status_code == 200 and up.json()["enabled"] is False  # a changed request must pass its test again
    assert client.put("/api/admin/datasources/fred", json={"name": "x"}).status_code == 400  # built-ins are defined in code
    blocked = client.post("/api/admin/datasources/yahoo/test", json={}).json()
    assert blocked["ok"] is False and blocked["error"].startswith("not called")
    assert secret not in client.get("/api/admin/datasources/demo").text


def test_routes_need_the_owner_login_in_production() -> None:
    from app.main import create_app
    from app.security import admin_auth
    from tests.test_production import DOMAIN, PASSWORD, prod_settings

    admin_auth.reset_for_tests()
    with TestClient(create_app(app_settings=prod_settings(), background_jobs=False), base_url=DOMAIN) as c:
        for method, path in (("GET", "/api/admin/datasources"), ("GET", "/api/admin/datasources/fred"), ("POST", "/api/admin/datasources/fred/test"),
                             ("PUT", "/api/admin/datasources/eia/credential"), ("POST", "/api/admin/datasources/hyperliquid/confirm")):
            r = c.request(method, path, json={})
            assert r.status_code == 401 and r.json()["code"] == "admin_auth", (method, path)
        assert c.post("/api/admin/login", json={"username": "owner", "password": PASSWORD}).status_code == 200
        assert c.get("/api/admin/datasources").status_code == 200
    admin_auth.reset_for_tests()
