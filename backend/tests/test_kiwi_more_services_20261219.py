"""Stock Analysis, and the launch test for Stock Analysis, Audio and Images (2026-12-19). No network: Telegram and the worker are fakes."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.kiwi import flows, launch, ledger, registry
from app.models.kiwi import KiwiJob
from tests.test_kiwi_ai_20261217 import OGG, PNG, TGApi, api, claim, heartbeat, ok_meta, owner_member, preview, result  # noqa: F401
from tests.test_kiwi_services_20261217 import tokens  # noqa: F401
from tests.test_vpn_telegram_20261217 import OWNER_UID, live, run  # noqa: F401

KINDS = ["sec.research", "stock.analyze", "audio.tts", "image.generate"]
REPORT = "📊 <b>Apple Inc.</b> · AAPL\n\n🟢 <b>Going well</b>\n• It earned $112.0B over the last 12 months."


def test_stock_analysis_takes_a_company_and_comes_back_as_a_report(client: TestClient, db: Session, tokens: None, preview: None, api: TGApi) -> None:  # noqa: F811
    m = owner_member(db)
    heartbeat(client, KINDS)
    registry.set_status(db, "stocks", "preview")
    db.commit()
    assert "not financial advice" in flows.open_screen(db, OWNER_UID, "stocks")[2]
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "$AAPL should I buy it?"))
    got = claim(client, KINDS).json()["job"]
    assert got["kind"] == "stock.analyze" and got["input"] == {"ticker": "AAPL"}  # the question isn't sent: no advice is ever asked for
    assert result(client, got["id"], ok_meta(REPORT, model="sec-edgar"), ("c.png", PNG, "image/png")).status_code == 200
    assert any("It earned $112.0B" in str(b.get("text")) for _, b in api.sent("sendMessage"))
    photo = api.sent("sendPhoto")[-1][1]
    assert b"svc:new:stocks" in photo and b"2 of 3 stock analyses left today" in photo
    assert ledger.check(db, m, "stocks", 1)["remaining"] == 2
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "???"))
    assert "Send a ticker or a company name" in api.sent("sendMessage")[-1][1]["text"]


@pytest.mark.parametrize("key, kind, part", [("stocks", "stock.analyze", None), ("audio", "audio.tts", ("a.ogg", OGG, "audio/ogg")),
                                             ("images", "image.generate", ("a.png", PNG, "image/png"))])
def test_each_new_service_opens_only_after_its_own_answer_arrives(client: TestClient, db: Session, tokens: None, preview: None, api: TGApi,  # noqa: F811, PLR0913
                                                                  monkeypatch: pytest.MonkeyPatch, key: str, kind: str, part: tuple | None) -> None:
    monkeypatch.setattr(get_settings(), "kiwi_launch", key, raising=False)
    owner_member(db)
    heartbeat(client, ["ai.chat"])
    assert run(launch.run(db, api.client(), utcnow())) == {key: "waiting"} and registry.status(db, key) == "soon"  # not installed on the worker
    heartbeat(client, KINDS)
    assert run(launch.run(db, api.client(), utcnow())) == {key: "testing"}
    job = db.scalars(select(KiwiJob)).one()
    assert job.kind == kind and not registry.available(db, key)
    got = claim(client, KINDS).json()["job"]
    assert result(client, got["id"], ok_meta(REPORT if key == "stocks" else "", model="m"), part).status_code == 200
    db.expire_all()
    assert run(launch.run(db, api.client(), utcnow())) == {key: "open"} and registry.status(db, key) == "available"
