"""Public launch of Kiwi Services (owner, 2026-12-19): 🟢 Available / 🟡 Upcoming, a service opens by itself only after a real request was
answered end to end, the daily promotion without KiwiVPN, and the new Admin controls."""

import datetime as dt
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.kiwi import flows, jobs, launch, registry
from app.kiwi import tg as ktg
from app.models.exchange import ExSetting
from app.models.kiwi import KiwiJob
from app.telegram import destinations
from app.vpn import promo
from tests.test_kiwi_ai_20261217 import TGApi, api, claim, heartbeat, ok_meta, owner_member, preview, result  # noqa: F401
from tests.test_kiwi_services_20261217 import KTG, MON, kb_texts, tokens  # noqa: F401
from tests.test_vpn_telegram_20261217 import OWNER_UID, UID, live, run  # noqa: F401

KINDS = ["ai.chat", "sec.research", "doc.analyze"]


@pytest.fixture
def approved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "kiwi_launch", "ai, sec", raising=False)


@pytest.fixture
def public(monkeypatch: pytest.MonkeyPatch) -> None:
    """Kiwi Services live while KiwiVPN is still in preview, with AI Assistant open."""
    monkeypatch.setattr(get_settings(), "kiwi_services_mode", "live", raising=False)
    monkeypatch.setattr(get_settings(), "vpn_telegram_mode", "preview", raising=False)
    monkeypatch.setattr(get_settings(), "vpn_community_group", "@thepricechat", raising=False)
    monkeypatch.setattr(jobs, "online_kinds", lambda db, now=None: {"ai.chat"})


def go(db: Session, api: TGApi, later: int = 0) -> dict[str, str]:
    return run(launch.run(db, api.client(), utcnow() + dt.timedelta(minutes=later)))


# --- opening a service ----------------------------------------------------------------------------------------------------------------------


def test_nothing_opens_without_the_owners_list(client: TestClient, db: Session, tokens: None, preview: None, api: TGApi) -> None:  # noqa: F811
    owner_member(db)
    heartbeat(client, KINDS)
    assert launch.wanted() == [] and go(db, api) == {} and registry.status(db, "ai") == "soon" and api.sent("sendMessage") == []


def test_a_service_opens_only_when_its_answer_was_delivered_and_each_on_its_own(  # noqa: PLR0913
        client: TestClient, db: Session, tokens: None, preview: None, api: TGApi, approved: None) -> None:  # noqa: F811
    owner_member(db)
    heartbeat(client, KINDS)
    assert go(db, api) == {"ai": "testing", "sec": "testing"}
    assert {b["chat_id"] for _, b in api.sent("sendMessage")} == {OWNER_UID}  # the owner's private chat, nobody else
    assert registry.status(db, "ai") == "preview" and not registry.available(db, "ai")
    job = claim(client, ["ai.chat"]).json()["job"]
    assert go(db, api)["ai"] == "testing"  # claimed isn't answered
    assert result(client, job["id"], ok_meta("A stablecoin tracks the dollar.")).json()["delivered"] is True
    db.expire_all()
    assert go(db, api) == {"ai": "open", "sec": "testing"}
    assert registry.available(db, "ai") and not registry.available(db, "sec")  # no waiting for the unfinished one


def test_a_failed_test_never_opens_it_and_stops_after_three(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                            api: TGApi, approved: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(get_settings(), "kiwi_launch", "ai", raising=False)
    owner_member(db)
    heartbeat(client, KINDS)
    monkeypatch.setattr(jobs, "kind_online", lambda db, kind, now=None: True)
    for n in range(1, launch.TRIES + 1):
        assert go(db, api, n * 20) == {"ai": "testing"}
        job = claim(client, ["ai.chat"]).json()["job"]
        result(client, job["id"], {"ok": False, "error": "model_error"})
        db.expire_all()
        assert go(db, api, n * 20)["ai"] == ("failed" if n == launch.TRIES else "waiting")
        assert go(db, api, n * 20 + 1)["ai"] == ("failed" if n == launch.TRIES else "waiting")  # not again at once
    assert go(db, api, 500) == {"ai": "failed"} and not registry.available(db, "ai")
    assert "failed" in launch.progress(db)["ai"]["detail"]


def test_an_undelivered_answer_is_not_proof(client: TestClient, db: Session, tokens: None, preview: None, api: TGApi,  # noqa: F811
                                            approved: None) -> None:
    owner_member(db)
    heartbeat(client, KINDS)
    go(db, api)
    job = db.get(KiwiJob, db.get(ExSetting, launch.STATE_KEY).value["ai"]["job"])  # type: ignore[union-attr]
    job.status, job.finished_at = "done", utcnow()
    db.commit()
    assert go(db, api)["ai"] == "testing"  # the sweep may still deliver it
    jobs.wipe(job)
    db.commit()
    assert go(db, api)["ai"] == "waiting" and not registry.available(db, "ai")


def test_closing_it_in_admin_sticks_and_an_offline_worker_waits(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                                api: TGApi, approved: None) -> None:  # noqa: F811
    owner_member(db)
    assert go(db, api) == {"ai": "waiting", "sec": "waiting"} and api.sent("sendMessage") == []  # no worker: no test
    db.add(ExSetting(key="x", value={}, updated_at=utcnow()))
    row = db.get(ExSetting, launch.STATE_KEY)
    row.value = {"ai": {"stage": "open"}}  # type: ignore[union-attr]
    registry.set_status(db, "ai", "soon")
    db.commit()
    heartbeat(client, KINDS)
    assert go(db, api)["ai"] == "open" and registry.status(db, "ai") == "soon"


def test_the_launch_job_is_registered() -> None:
    from app.jobs import build_jobs
    from app.services.runtime import AppRuntime

    assert "kiwi.launch" in {s.name for s in build_jobs(AppRuntime.from_settings(get_settings(), None, None, False))}


# --- the menu and the promotion while KiwiVPN isn't public ------------------------------------------------------------------------------------


def test_available_services_come_first_and_the_vpn_is_upcoming_until_its_bot_is_live(db: Session, public: None) -> None:
    registry.save(db, status={"ai": "available"})
    db.commit()
    assert registry.status(db, "vpn") == "preview" and registry.available(db, "ai")
    s = ktg.menu_screen(db, UID)
    assert kb_texts(("", "", s[2], s[3]))[0] == ["🟢 AI Assistant", "🟡 Vortex VPN"]
    assert "🟢 <b>Available</b>\n🧠 <b>AI Assistant</b>: ask anything · 10 a day\n\n🟡 <b>Upcoming</b>\n🛡️ <b>Vortex VPN</b>: private browsing\n" in s[2]
    assert len(s[2]) < 1024


def test_a_daily_post_names_only_what_is_open_and_links_to_services(db: Session, public: None) -> None:
    t = KTG()
    assert "every caption" in run(promo.run(db, t, MON))  # nothing is open: nothing is posted
    registry.save(db, status={"ai": "available"})
    db.commit()
    out = [run(promo.run(db, t, MON + dt.timedelta(days=i))) for i in range(30)]
    assert all(o.startswith("posted") for o in out)  # every 24 hours, Sundays included
    slots = [re.match(r"posted (\w+)", o).group(1) for o in out]  # type: ignore[union-attr]
    assert set(slots) == {"ai", "services"} and all(a != b for a, b in zip(slots, slots[1:], strict=False))
    posts = [x for x in t.out if x[0] == "photo"]
    assert {x[1] for x in posts} == {"@thepricechat"} and destinations.problem("@thepricechat") is None
    assert destinations.problem("@cryptopricechat")  # the old name is someone else's channel
    text = [x[2] for x in posts]
    assert all("/services" in c and "Vortex VPN" not in c for c in text)
    assert all(text[i] not in text[max(0, i - 13):i] for i in range(len(text)))  # never the same words within 14 days
    assert run(promo.run(db, t, MON + dt.timedelta(days=29, hours=1))) == "already posted today"


def test_a_preview_post_to_the_owner_does_not_use_up_the_groups_day(db: Session, public: None, monkeypatch: pytest.MonkeyPatch) -> None:
    registry.save(db, status={"ai": "available"})
    db.add(ExSetting(key=promo.STATE_KEY, value={"day": MON.date().isoformat(), "slot": "vpn", "mode": "preview"}, updated_at=utcnow()))
    db.commit()
    assert run(promo.run(db, KTG(), MON)).startswith("posted ai (live)")


# --- Admin ----------------------------------------------------------------------------------------------------------------------------------


def test_admin_sets_how_often_the_promotion_runs_and_planned_prices(client: TestClient, db: Session, public: None) -> None:
    registry.save(db, status={"ai": "available"})
    db.commit()
    put = lambda **b: client.put("/api/kiwi/admin/settings", json=b)  # noqa: E731
    s = put(promo_every_days=3, prices={"plus": 4.99}).json()
    assert s["promo_every_days"] == 3 and s["prices"] == {"plus": 4.99, "pro": None} and s["charging"] is False
    db.expire_all()
    out = [run(promo.run(db, KTG(), MON + dt.timedelta(days=i))) for i in range(7)]
    assert [o.startswith("posted") for o in out] == [True, False, False, True, False, False, True]
    put(promo_every_days=0)
    db.expire_all()
    assert run(promo.run(db, KTG(), MON + dt.timedelta(days=20))) == "paused in Admin"
    assert put(promo_every_days=31).status_code == 422 and put(prices={"member": 1}).status_code == 400


def test_a_long_line_is_told_at_once_and_uses_nothing(client: TestClient, db: Session, tokens: None, preview: None, api: TGApi,  # noqa: F811
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    owner_member(db)
    client.put("/api/kiwi/admin/settings", json={"status": {"ai": "preview"}})
    heartbeat(client, KINDS)
    monkeypatch.setitem(jobs.MAX_WAITING, "ai.chat", 1)
    jobs.create(db, "ai", None, UID, UID, {"messages": []})
    db.commit()
    flows.start(OWNER_UID, "ai")
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "hi"))
    last: Any = api.sent("sendMessage")[-1][1]["text"]
    assert "long line" in last and "Nothing was used" in last and not jobs.in_flight(db, OWNER_UID, "ai.chat")
