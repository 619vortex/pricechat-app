"""Admin › Finance (owner, 2026-12-02): running costs and wallets in one place.
TEST FIXTURES: made-up tokens, servers, prices, wallets and charges, served by a fake network (httpx.MockTransport). Nothing is sent anywhere."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.earn import gummy_market
from app.finance import readings as rd
from app.finance import service as fin
from app.members import solana
from app.models.committee import CmUsage
from app.models.enums import Platform
from app.models.exchange import ExSetting
from app.models.finance import FinCost
from app.models.intel import AiUsage
from app.models.social_intel import ConnectorState
from app.security import admin_auth

WALLET = solana.b58encode(b"\x05" * 32)
TREASURY = solana.b58encode(b"\x07" * 32)
FAKE_TOKEN = "hc-test-token-not-real-1234567890"


def server(name: str, loc: str, stype: str, price: str) -> dict[str, Any]:
    return {"name": name, "status": "running", "location": {"name": loc}, "public_net": {"ipv4": {"ip": "192.0.2.1"}},
            "server_type": {"name": stype, "prices": [{"location": loc, "price_monthly": {"net": price, "gross": price}}]}}


def network(calls: list[str], *, hetzner_fail: bool = False, vercel_lines: list[dict[str, Any]] | None = None) -> httpx.MockTransport:
    def handle(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        calls.append(url)
        if "api.hetzner.cloud" in url:
            if hetzner_fail:
                return httpx.Response(401, json={"error": {"code": "unauthorized", "message": "unable to authenticate"}})
            if "/servers" in url:
                return httpx.Response(200, json={"servers": [server("hel1", "hel1", "cpx12", "10.99"), server("ash1", "ash", "cpx11", "20.49")],
                                                 "meta": {"pagination": {"next_page": None}}})
            if "/floating_ips" in url:
                return httpx.Response(200, json={"floating_ips": [{"name": "fip", "type": "ipv4", "home_location": {"name": "hel1"}}],
                                                 "meta": {"pagination": {"next_page": None}}})
            if "/pricing" in url:
                ip = lambda loc, p: {"location": loc, "price_monthly": {"net": p, "gross": p}}  # noqa: E731
                return httpx.Response(200, json={"pricing": {"currency": "USD", "primary_ips": [{"type": "ipv4", "prices": [ip("hel1", "0.60"), ip("ash", "0.60")]}],
                                                             "floating_ips": [{"type": "ipv4", "prices": [ip("hel1", "3.50")]}]}})
        if "api.vercel.com" in url:
            return httpx.Response(200, text="\n".join(json.dumps(x) for x in (vercel_lines or [])))
        if "backboard.railway.com" in url:
            return httpx.Response(200, json={"data": {"estimatedUsage": [{"measurement": "CPU_USAGE", "estimatedValue": 11.6}]}})
        if "prices/SOL-USD" in url:
            return httpx.Response(200, json={"data": {"amount": "150.00", "currency": "USD"}})
        if "exchange-rates" in url:
            return httpx.Response(200, json={"data": {"currency": "EUR", "rates": {"USD": "1.10"}}})
        if "dexscreener" in url:
            return httpx.Response(200, json=[{"baseToken": {"address": gummy_market.MINT}, "priceUsd": "0.002", "liquidity": {"usd": 1000}}])
        if req.method == "POST":  # Solana RPC
            body = json.loads(req.content)
            if body["method"] == "getBalance":
                return httpx.Response(200, json={"result": {"value": 2 * rd.LAMPORTS}})
            return httpx.Response(200, json={"result": {"value": [{"account": {"data": {"parsed": {"info": {"tokenAmount": {"uiAmount": 5000.0}}}}}}]}})
        return httpx.Response(404)

    return httpx.MockTransport(handle)


@pytest.fixture(autouse=True)
def _fake_network(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(rd, "TRANSPORT", network(calls))
    rd.clear_cache()
    gummy_market._cache.clear()
    yield calls
    rd.clear_cache()
    gummy_market._cache.clear()


def settings(**over: Any) -> SimpleNamespace:
    base = {"hcloud_token": None, "railway_api_token": None, "railway_project_id": "", "vercel_token": None, "vercel_team_id": "",
            "solana_rpc_url": "https://rpc.test", "x_daily_budget_usd": 5.0, "x_monthly_budget_usd": 30.0}
    return SimpleNamespace(**{**base, **over})


def run(db: Session, s: SimpleNamespace, refresh: bool = True) -> dict[str, Any]:
    return asyncio.run(fin.overview(db, s, refresh))


def test_finance_is_behind_the_owner_login() -> None:
    for method, path in (("GET", "/api/finance"), ("POST", "/api/finance/costs"), ("POST", "/api/finance/wallets"), ("DELETE", "/api/finance/wallets/1")):
        assert not admin_auth.is_public(method, path)


def test_first_visit_seeds_the_repos_services_once_with_stated_amounts_only(db: Session) -> None:
    out = run(db, settings())
    by_key = {c.seed_key: c for c in db.query(FinCost)}
    assert set(by_key) == {s[0] for s in fin.SEEDS}
    assert (by_key["hetzner_hel1"].amount, by_key["hetzner_fsn1"].amount, by_key["hetzner_ash1"].amount) == (15.09, 8.09, 21.09)
    for unknown in ("railway", "vercel", "github", "apple", "anthropic", "domain", "codemagic"):
        assert by_key[unknown].amount is None  # never a guessed price
    s = out["summary"]
    assert s["run_rate_usd"] == pytest.approx(15.09 + 8.09 + 21.09)
    assert s["by_project"] == {"kiwi_vpn": pytest.approx(44.27)}
    assert "Railway" in s["missing_amount"] and "GitHub Pro" in s["missing_amount"]
    assert "GUMMY welcome payouts" not in s["missing_amount"]  # recorded by its payout reading instead
    hz = next(r for r in out["readings"] if r["key"] == "hetzner")
    assert hz["status"] == "not_connected" and "HCLOUD_TOKEN" in hz["note"]

    # a deleted seed never comes back, nothing is duplicated
    fin.delete_cost(db, by_key["combot"].id)
    run(db, settings())
    assert db.query(FinCost).count() == len(fin.SEEDS) - 1


def test_hetzner_reading_replaces_the_server_items_once_and_never_returns_the_token(db: Session, _fake_network: list[str]) -> None:
    out = run(db, settings(hcloud_token=SecretStr(FAKE_TOKEN)))
    hz = next(r for r in out["readings"] if r["key"] == "hetzner")
    assert hz["status"] == "ok" and hz["monthly_usd"] == pytest.approx(10.99 + 0.60 + 20.49 + 0.60 + 3.50)
    assert [r["monthly"] for r in hz["details"]["servers"]] == [11.59, 21.09]
    s = out["summary"]
    assert s["run_rate_usd"] == pytest.approx(36.18)  # the live figure, not the three seeded items as well
    assert {c["counted"] for c in out["costs"] if c["reading"] == "hetzner"} == {"live"}
    assert FAKE_TOKEN not in json.dumps(out)


def test_a_failed_reading_is_text_and_the_manual_items_count(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rd, "TRANSPORT", network([], hetzner_fail=True))
    out = run(db, settings(hcloud_token=SecretStr(FAKE_TOKEN)))
    hz = next(r for r in out["readings"] if r["key"] == "hetzner")
    assert hz["status"] == "error" and "HTTP 401" in hz["error"] and FAKE_TOKEN not in hz["error"]
    assert out["summary"]["run_rate_usd"] == pytest.approx(44.27)


def test_readings_are_cached_until_a_refresh(db: Session, _fake_network: list[str]) -> None:
    s = settings(hcloud_token=SecretStr(FAKE_TOKEN))
    run(db, s, refresh=False)
    n = len([u for u in _fake_network if "hetzner" in u])
    run(db, s, refresh=False)
    assert len([u for u in _fake_network if "hetzner" in u]) == n
    run(db, s, refresh=True)
    assert len([u for u in _fake_network if "hetzner" in u]) == 2 * n


def test_vercel_and_railway_readings(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    now = utcnow()
    this, last = rd.month_starts(now)
    lines = [{"BilledCost": 20.0, "ChargePeriodStart": this.isoformat(), "ServiceName": "Pro plan"},
             {"BilledCost": 1.5, "ChargePeriodStart": this.isoformat(), "ServiceName": "Edge Requests"},
             {"BilledCost": 20.0, "ChargePeriodStart": (last + timedelta(hours=8)).isoformat(), "ServiceName": "Pro plan"}]
    monkeypatch.setattr(rd, "TRANSPORT", network([], vercel_lines=lines))
    out = run(db, settings(vercel_token=SecretStr("vc-test"), railway_api_token=SecretStr("rw-test"), railway_project_id="proj-1"))
    vc = next(r for r in out["readings"] if r["key"] == "vercel")
    assert (vc["this_month_usd"], vc["last_month_usd"], vc["monthly_usd"]) == (21.5, 20.0, 20.0)
    assert vc["basis"] == "last month's actual"
    rw = next(r for r in out["readings"] if r["key"] == "railway")
    assert rw["status"] == "ok" and rw["details"]["estimated_usage"] == {"CPU_USAGE": 11.6} and rw["monthly_usd"] is None
    assert out["summary"]["live_usd"]["vercel"] == 20.0
    assert out["summary"]["by_category"]["hosting"] == 20.0


def test_ai_and_x_spend_from_the_ledgers(db: Session) -> None:
    now = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
    db.add_all([AiUsage(day="2026-12-01", at=now, model="m", purpose="intel.analyze", status="done", cost_usd=0.5),
                AiUsage(day="2026-12-02", at=now, model="m", purpose="intel.analyze", status="reserved", cost_usd=9.0),  # open: not spent
                AiUsage(day="2026-11-10", at=now, model="m", purpose="editor.decide", status="failed", cost_usd=3.0),
                CmUsage(day="2026-11-11", key="u1", count=1, calls=1, cost_usd=1.0)])
    db.add(ConnectorState(platform=Platform.X, usage={"2026-12-01": {"cost": 0.4, "write_cost": 0.2}, "2026-11-20": {"cost": 12.0},
                                                      "_watermarks": {"a": "b"}}))
    db.commit()
    ai = rd.ai_spend(db, now)
    assert (ai["this_month_usd"], ai["last_month_usd"], ai["monthly_usd"]) == (0.5, 4.0, 4.0)
    assert ai["details"]["by_purpose"]["committee"] == {"this_month": 0.0, "last_month": 1.0}
    x = rd.x_spend(db, settings(), now)
    assert (x["this_month_usd"], x["last_month_usd"], x["details"]["this_month_posting_usd"]) == (0.4, 12.0, 0.2)
    # no last month: this month so far, projected (1.5 days elapsed of 31)
    assert rd.run_rate(1.5, 0.0, now) == (31.0, "this month so far, projected to a full month")


def test_cost_items_add_edit_cancel_delete_through_the_api(client: TestClient) -> None:
    r = client.post("/api/finance/costs", json={"vendor": "EDIS hel2", "category": "vpn_servers", "project": "kiwi_vpn", "amount": 60,
                                                "currency": "EUR", "cadence": "yearly", "next_renewal": (date.today() + timedelta(days=5)).isoformat(),
                                                "billing_url": "https://edis.at/"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    assert client.post("/api/finance/costs", json={"vendor": "x", "category": "nope", "project": "shared", "cadence": "monthly"}).status_code == 422
    bad = client.post("/api/finance/costs", json={"vendor": "x", "category": "other", "project": "shared", "cadence": "monthly", "billing_url": "http://x"})
    assert bad.status_code == 400 and "https://" in bad.json()["detail"]

    page = client.get("/api/finance").json()
    row = next(c for c in page["costs"] if c["id"] == cid)
    assert row["counted"] == "amount" and row["monthly_usd"] == pytest.approx(5.0 * 1.10)  # €60/yr at the live EUR rate
    assert [x["vendor"] for x in page["summary"]["renewals"]] == ["EDIS hel2"]

    assert client.patch(f"/api/finance/costs/{cid}", json={"amount": None}).json()["amount"] is None
    assert client.patch(f"/api/finance/costs/{cid}", json={"status": "cancelled"}).json()["status"] == "cancelled"
    page = client.get("/api/finance").json()
    assert next(c for c in page["costs"] if c["id"] == cid)["counted"] == "cancelled"
    assert page["summary"]["renewals"] == []
    assert client.delete(f"/api/finance/costs/{cid}").status_code == 200
    assert client.delete(f"/api/finance/costs/{cid}").status_code == 404


def test_wallets_validate_and_read_balances_with_solscan_links(client: TestClient, db: Session) -> None:
    db.add(ExSetting(key="gummy_welcome", value={"config": {"treasury": TREASURY}}, updated_at=utcnow()))
    db.commit()
    assert client.post("/api/finance/wallets", json={"label": "Ops", "address": "0x" + "1" * 40}).status_code == 400
    r = client.post("/api/finance/wallets", json={"label": "Ops", "address": WALLET, "purpose": "fees"})
    assert r.status_code == 200, r.text
    assert client.post("/api/finance/wallets", json={"label": "Again", "address": WALLET}).status_code == 409

    page = client.get("/api/finance").json()
    ws = {w["address"]: w for w in page["wallets"]}
    assert ws[TREASURY]["source"] == "gummy_welcome" and ws[TREASURY]["id"] is None
    w = ws[WALLET]
    assert (w["sol"], w["gummy"], w["sol_usd"], w["gummy_usd"], w["total_usd"]) == (2.0, 5000.0, 300.0, 10.0, 310.0)
    assert w["explorer"] == f"https://solscan.io/account/{WALLET}"
    assert page["summary"]["wallets_usd"] == pytest.approx(620.0)
    assert client.delete(f"/api/finance/wallets/{w['id']}").status_code == 200


def test_revenue_readings_without_data_are_calm(db: Session) -> None:
    out = run(db, settings())
    rev = {r["key"]: r for r in out["revenue"]}
    assert rev["kiwi_revenue"]["this_month_usd"] == 0.0
    assert rev["hyperliquid"]["status"] == "not_connected"
    assert rev["gummy_welcome"]["details"]["sent_gummy"] == 0
