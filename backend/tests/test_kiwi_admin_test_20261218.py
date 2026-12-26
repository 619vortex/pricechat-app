"""Admin › Kiwi Services › Send a test request (owner 2026-12-18): a real request as the owner, through the bot's own queue() and the
Spark worker's contract, delivered to the owner's private chat and counted in Admin, without a second Telegram poller."""

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kiwi import ledger
from app.models.kiwi import KiwiJob
from tests.test_kiwi_ai_20261217 import TGApi, api, claim, heartbeat, ok_meta, open_all, owner_member, preview, result  # noqa: F401
from tests.test_kiwi_services_20261217 import tokens  # noqa: F401
from tests.test_vpn_telegram_20261217 import OWNER_UID, live  # noqa: F401


def send(client: TestClient, service: str, text: str) -> Any:
    return client.post("/api/kiwi/admin/test", json={"service": service, "text": text})


def test_a_test_request_goes_through_the_queue_and_the_worker_to_the_owners_chat_and_is_counted(  # noqa: PLR0913
        client: TestClient, db: Session, tokens: None, preview: None, api: TGApi) -> None:  # noqa: F811
    member = owner_member(db)
    open_all(client)
    heartbeat(client)
    r = send(client, "ai", "What is a stablecoin?")
    assert r.status_code == 200 and r.json()["queued"] is True, r.text
    first = [b for m, b in api.sent("sendMessage")]
    assert first[0]["chat_id"] == OWNER_UID and "Admin test" in first[0]["text"]  # marked as a test, in the owner's own chat
    assert first[1]["chat_id"] == OWNER_UID and "Queued" in first[1]["text"]  # the bot's own status message

    got = claim(client).json()["job"]  # the Spark worker's claim: the same job a member's message makes
    assert got["kind"] == "ai.chat" and got["input"] == {"messages": [{"role": "user", "content": "What is a stablecoin?"}], "lang": "en"}
    assert result(client, got["id"], ok_meta("A token that tracks the dollar.")).json() == {"ok": True, "delivered": True}
    answer = api.sent("sendMessage")[-1][1]
    assert answer["chat_id"] == OWNER_UID and "tracks the dollar" in answer["text"]
    assert ledger.check(db, member, "ai", 1)["remaining"] == 9  # it used the owner's allowance like any request

    ai = next(x for x in client.get("/api/kiwi/admin").json()["jobs"] if x["service"] == "ai")
    assert ai["ok_7d"] == 1 and ai["gpu_seconds_7d"] == 7.9 and ai["p50_ms"] == 8421


def test_research_and_documents_queue_their_own_kinds(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                      api: TGApi) -> None:  # noqa: F811
    owner_member(db)
    open_all(client)
    client.put("/api/kiwi/admin/settings", json={"status": {"docs": "preview"}})
    heartbeat(client, kinds=["ai.chat", "sec.research", "doc.analyze"])
    assert send(client, "sec", "NVDA").json()["queued"]
    assert send(client, "docs", "Meeting notes. Decision: launch in April.").json()["queued"]
    jobs = {j.kind: j for j in db.scalars(select(KiwiJob))}
    assert jobs["sec.research"].input["ticker"] == "NVDA"
    assert jobs["doc.analyze"].input["format"] == "txt" and jobs["doc.analyze"].file == b"Meeting notes. Decision: launch in April."


def test_it_refuses_plainly_and_queues_nothing(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                               api: TGApi) -> None:  # noqa: F811
    owner_member(db)
    r = send(client, "ai", "hello")  # still "soon": not open even for the owner
    assert r.status_code == 409 and "Preview" in r.json()["detail"]
    open_all(client)
    r = send(client, "ai", "hello")  # no worker heartbeat: the bot's own "temporarily unavailable"
    assert r.status_code == 200 and r.json()["queued"] is False
    assert send(client, "vpn", "a cat").status_code == 422  # only the services that run on the worker
    assert db.scalar(select(KiwiJob)) is None


def test_only_the_owners_own_account(client: TestClient, db: Session, tokens: None, preview: None, api: TGApi) -> None:  # noqa: F811
    from app.models.alerts import OwnerAlertSettings

    owner_member(db)
    open_all(client)
    heartbeat(client)
    row = db.get(OwnerAlertSettings, 1)
    row.telegram_chat = "-1001234567890"  # a group: never a destination for a test request
    db.commit()
    r = send(client, "ai", "hello")
    assert r.status_code == 409 and "Link my Telegram" in r.json()["detail"]
    assert db.scalar(select(KiwiJob)) is None and not api.sent("sendMessage")
