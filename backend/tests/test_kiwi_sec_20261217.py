"""Company Research (Kiwi Services, sec.research) in Telegram: what a message becomes (ticker, question, company name), the report
with its chart and follow-up buttons (Insiders, Holders, Filings, Overview, Another company), follow-ups that don't use the allowance,
the contract's input for each section, and an offline worker. A fake worker (TestClient) speaks docs/kiwi/WORKER_CONTRACT.md."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.kiwi import flows, ledger
from app.kiwi import tg as ktg
from app.models.kiwi import KiwiJob, KiwiUsage
from app.vpn import tg as vpn_tg
from tests.test_kiwi_ai_20261217 import (PNG, TGApi, api, claim, heartbeat, ok_meta, open_all, owner_member,  # noqa: F401
                                         preview, result)
from tests.test_kiwi_services_20261217 import CUST_TOK, tokens  # noqa: F401
from tests.test_vpn_telegram_20261217 import OWNER_UID, live, run  # noqa: F401

REPORT = ("📑 <b>Apple Inc.</b> · AAPL\n<i>Electronic Computers · fiscal year ends September</i>\n\n💵 <b>Revenue</b>\n"
          "• Quarter Jun–Sep 2026*: <b>$114.5B</b> (+12% YoY) · 10-K\n\n"
          '📄 <b>Latest filings</b>\n• <a href="https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm">10-K</a>'
          " annual report · Nov 3\n\n<i>Source: SEC EDGAR. Not financial advice.</i>")
INSIDERS = "👤 <b>Apple Inc.</b> · AAPL · insiders\n<i>Form 4 filings, last 90 days</i>\n\n🟢 <b>Open-market buys:</b> none"


@pytest.mark.parametrize("text,want", [
    ("AAPL", {"ticker": "AAPL", "question": ""}),
    ("$aapl what changed in the last 10-Q?", {"ticker": "AAPL", "question": "what changed in the last 10-Q?"}),
    ("TSLA how much cash?", {"ticker": "TSLA", "question": "how much cash?"}),
    ("apple", {"ticker": "APPLE", "question": ""}),  # the worker falls back to the name
    ("Coca-Cola", {"ticker": "", "question": "", "company": "Coca-Cola"}),
    ("bank of america", {"ticker": "BANK", "question": "of america", "company": "bank of america"}),  # the name is tried first
    ("brk.b", {"ticker": "BRK.B", "question": ""}),
    ("<script>", None),
    ("", None),
])
def test_what_a_message_becomes(text: str, want: Any) -> None:
    assert flows.sec_input(text) == want


def test_ticker_comes_from_the_report_s_first_line() -> None:
    assert flows.sec_ticker(REPORT) == "AAPL" and flows.sec_ticker(INSIDERS) == "AAPL"
    assert flows.sec_ticker("<b>no header</b>", {"ticker": "MSFT"}) == "MSFT"
    assert flows.sec_ticker("<b>no header</b>", {"ticker": "BANK", "company": "bank of america"}) is None  # unknown: no follow-ups
    kb = flows.sec_buttons("AAPL", "insiders")
    data = [b["callback_data"] for row in kb for b in row]
    assert data == ["svc:sec:h:AAPL", "svc:sec:f:AAPL", "svc:sec:o:AAPL", "svc:sec:n", "svc:m"]
    assert all(len(d.encode()) <= 64 for d in data)
    assert [b["callback_data"] for row in flows.sec_buttons(None) for b in row] == ["svc:sec:n", "svc:m"]


def cq(data: str, photo: bool = True) -> dict[str, Any]:
    msg: dict[str, Any] = {"message_id": 9, "chat": {"id": OWNER_UID, "type": "private"}}
    if photo:
        msg["photo"] = [{"file_id": "x"}]
    return {"id": "cb", "from": {"id": OWNER_UID, "first_name": "K", "username": "owner"}, "data": data, "message": msg}


def kb_data(body: Any) -> list[str]:
    import json

    if isinstance(body, bytes):  # multipart (sendPhoto): the reply_markup part
        raw = body.split(b'name="reply_markup"', 1)[1].split(b"\r\n\r\n", 1)[1].split(b"\r\n--", 1)[0]
        markup = json.loads(raw)
    else:
        markup = body.get("reply_markup") or {}
        markup = json.loads(markup) if isinstance(markup, str) else markup
    return [b["callback_data"] for row in markup.get("inline_keyboard", []) for b in row if "callback_data" in b]


def test_report_chart_follow_ups_and_another_company(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                     api: TGApi) -> None:
    m = owner_member(db)
    open_all(client)
    heartbeat(client)
    t = api.client()
    flows.start(OWNER_UID, "sec")
    assert run(flows.handle_text(db, t, OWNER_UID, OWNER_UID, "$aapl"))
    got = claim(client).json()["job"]
    assert got["input"] == {"ticker": "AAPL", "question": ""}  # a v1-shaped input: no section means the overview
    meta = ok_meta(REPORT, model="sec-edgar", gpu_seconds=0, timings={"run_ms": 900, "gpu_ms": 0})
    assert result(client, got["id"], meta, ("chart.png", PNG, "image/png")).status_code == 200
    report = api.sent("sendMessage")[-1][1]  # a new message: the status message was deleted
    assert report["text"].startswith("📑 <b>Apple Inc.</b> · AAPL") and not kb_data(report)  # buttons go under the chart
    photo = api.sent("sendPhoto")[-1][1]
    assert PNG in photo and b"2 of 3 company reports left today" in photo
    assert kb_data(photo) == ["svc:sec:i:AAPL", "svc:sec:h:AAPL", "svc:sec:f:AAPL", "svc:sec:n", "svc:m"]

    # Insiders under the chart: a new job for the same company, section insiders, free
    run(ktg.handle_callback(db, t, cq("svc:sec:i:AAPL")))
    got = claim(client).json()["job"]
    assert got["kind"] == "sec.research" and got["input"] == {"ticker": "AAPL", "question": "", "section": "insiders"}
    assert result(client, got["id"], ok_meta(INSIDERS, model="sec-edgar", gpu_seconds=0)).status_code == 200
    last = api.sent("sendMessage")[-1][1]
    assert last["text"].startswith("👤 <b>Apple Inc.</b> · AAPL · insiders") and "2 of 3 company reports left today" in last["text"]
    assert kb_data(last) == ["svc:sec:h:AAPL", "svc:sec:f:AAPL", "svc:sec:o:AAPL", "svc:sec:n", "svc:m"]
    assert ledger.check(db, m, "sec", 1)["remaining"] == 2
    assert db.scalar(select(func.count()).select_from(KiwiUsage).where(KiwiUsage.outcome == "ok")) == 2
    assert db.scalar(select(func.sum(KiwiUsage.units)).where(KiwiUsage.outcome == "ok")) == 1

    # the person can type the next company straight away (still inside Company Research)
    assert flows.awaiting(OWNER_UID)
    # "Another company": a new card (the report stays), and a name goes to the worker as a company
    before = len(api.sent("sendPhoto"))
    run(ktg.handle_callback(db, t, cq("svc:sec:n", photo=False)))
    assert len(api.sent("sendPhoto")) == before + 1 and not api.sent("editMessageMedia")
    assert b"Coca-Cola" in api.sent("sendPhoto")[-1][1]
    assert run(flows.handle_text(db, t, OWNER_UID, OWNER_UID, "bank of america"))
    got = claim(client).json()["job"]
    assert got["input"] == {"ticker": "BANK", "question": "of america", "company": "bank of america"}
    assert result(client, got["id"], {"ok": False, "error": "not_found", "timings": {"run_ms": 50}}).status_code == 200
    sorry = api.sent("sendMessage")[-1][1]
    assert "find that company at the SEC" in sorry["text"] and "Nothing was used" in sorry["text"]
    assert kb_data(sorry) == ["svc:r:sec", "svc:m"]  # a failure gets Try again, like every service
    assert ledger.check(db, m, "sec", 1)["remaining"] == 2
    db.expire_all()
    assert all(j.input is None and j.output is None and j.file is None for j in db.scalars(select(KiwiJob)))


def test_follow_up_while_the_worker_is_offline_queues_nothing(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                             preview: None, api: TGApi) -> None:
    owner_member(db)
    open_all(client)
    heartbeat(client, kinds=["ai.chat"])  # online, but not for research
    run(ktg.handle_callback(db, api.client(), cq("svc:sec:h:AAPL")))
    assert "temporarily offline" in api.sent("sendMessage")[-1][1]["text"]
    assert db.scalar(select(func.count()).select_from(KiwiJob)) == 0
    # back online: Try again replays the same section, still free
    m = vpn_tg.member_of(db, OWNER_UID)
    left = ledger.check(db, m, "sec", 1)["remaining"]
    heartbeat(client)
    run(ktg.handle_callback(db, api.client(), cq("svc:r:sec")))
    got = claim(client).json()["job"]
    assert got["input"] == {"ticker": "AAPL", "question": "", "section": "holders"}
    assert result(client, got["id"], ok_meta(INSIDERS, model="sec-edgar", gpu_seconds=0)).status_code == 200
    assert ledger.check(db, m, "sec", 1)["remaining"] == left


def test_a_forged_follow_up_is_just_the_card(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                             api: TGApi) -> None:
    owner_member(db)
    open_all(client)
    heartbeat(client)
    run(ktg.handle_callback(db, api.client(), cq("svc:sec:i:../../x")))
    assert db.scalar(select(func.count()).select_from(KiwiJob)) == 0
    assert b"Company Research" in api.sent("sendPhoto")[-1][1]
