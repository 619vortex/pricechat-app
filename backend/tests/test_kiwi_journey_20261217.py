"""Kiwi Services, the whole customer journey with a SIMULATED worker (scripts/kiwi_fake_worker.py's answers, spoken over the real
worker routes through the TestClient; Telegram is a fake Bot API behind the real client and the real ingestion).

Covers: first use (activation from a service card), every job kind (AI Assistant, Company Research, Images, Audio, Documents with
follow-up questions), the status message (Queued with Cancel -> Working on it -> the result as a new message), usage-limit
exhaustion (a friendly card, no job), failed jobs (nothing used, Try again), cancellation while queued (never claimable, nothing
used, too late once leased), the worker offline (a "temporarily offline" card, queued jobs expire early with a message), lease
expiry and requeue, duplicate result posts, and one person never seeing or touching another person's job. Nothing here claims GPU
work happened: the simulated worker reports the fake model and a fake GPU of its own."""

import asyncio
import datetime as dt
import importlib.util
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kiwi import flows, jobs, ledger, registry
from app.kiwi import tg as ktg
from app.models.kiwi import KiwiEvent, KiwiJob, KiwiUsage
from tests.test_kiwi_ai_20261217 import (H, KINDS, PNG, TGApi, claim, heartbeat, ok_meta, open_all, owner_member, preview,  # noqa: F401
                                         result, sync)
from tests.test_kiwi_services_20261217 import CUST_TOK, tokens  # noqa: F401
from tests.test_vpn_telegram_20261217 import OWNER_UID, UID, live, run  # noqa: F401

ALL = [*KINDS, "doc.analyze"]
SPEC = importlib.util.spec_from_file_location("kfw_journey", Path(__file__).resolve().parents[1] / "scripts" / "kiwi_fake_worker.py")
kfw = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(kfw)  # type: ignore[union-attr]
TXT = ("Quarterly report.\nRevenue grew 12 percent to 4.1 million dollars. Costs fell. The team hired three engineers.\n" * 20).encode()


def docx_bytes(text: str = "Hello from a Word file") -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f"<w:document><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>")
    return out.getvalue()


class DocApi(TGApi):
    """TEST FIXTURE: the fake Bot API plus documents: getFile and the file download (/file/bot<token>/<path>)."""

    def __init__(self) -> None:
        super().__init__()
        self.files: dict[str, bytes] = {}
        self.toasts: list[str] = []

    def document(self, uid: int, name: str, blob: bytes, mime: str = "", caption: str = "", size: int | None = None) -> None:
        fid = f"f{len(self.files)}"
        self.files[fid] = blob
        self.next_mid += 1
        doc = {"file_id": fid, "file_unique_id": "u" + fid, "file_name": name, "file_size": len(blob) if size is None else size}
        if mime:
            doc["mime_type"] = mime
        msg: dict[str, Any] = {"message_id": self.next_mid, "date": int(dt.datetime.now().timestamp()),
                               "chat": {"id": uid, "type": "private", "first_name": "K"}, "from": {"id": uid, "is_bot": False, "first_name": "K"},
                               "document": doc}
        if caption:
            msg["caption"] = caption
        self._add({"message": msg})

    def tap_on(self, uid: int, data: str, mid: int, photo: bool = False) -> None:
        msg: dict[str, Any] = {"message_id": mid, "date": 1, "chat": {"id": uid, "type": "private"}}
        if photo:
            msg["photo"] = [{"file_id": "x", "file_unique_id": "y", "width": 1, "height": 1}]
        self._add({"callback_query": {"id": "cb2", "from": {"id": uid, "is_bot": False, "first_name": "K", "username": f"u{uid}"},
                                      "chat_instance": "1", "data": data, "message": msg}})

    def _handle(self, request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if "/file/bot" in p:
            self.calls.append(("download", p))
            fid = p.rsplit("/", 1)[-1]
            return httpx.Response(200, content=self.files[fid]) if fid in self.files else httpx.Response(404)
        if p.endswith("/getFile"):
            body = json.loads(request.content or b"{}")
            self.calls.append(("getFile", body))
            fid = body["file_id"]
            return httpx.Response(200, json={"ok": True, "result": {"file_id": fid, "file_size": len(self.files.get(fid, b"")),
                                                                     "file_path": f"documents/{fid}"}})
        if p.endswith("/answerCallbackQuery"):
            self.toasts.append(json.loads(request.content or b"{}").get("text") or "")
        return super()._handle(request)

    def texts(self) -> list[str]:
        return [c[1]["text"] for c in self.sent("sendMessage", "editMessageText")]


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> DocApi:
    from app.api.routes import kiwi_worker

    a = DocApi()
    monkeypatch.setattr(kiwi_worker, "telegram_client", lambda runtime: a.client())
    return a


@pytest.fixture
def tester(monkeypatch: pytest.MonkeyPatch) -> None:
    """UID is a Kiwi VPN tester: a second preview user next to the owner."""
    from app.vpn import tg as vtg

    real = vtg.is_tester
    monkeypatch.setattr(vtg, "is_tester", lambda db, uid: int(uid) == UID or real(db, uid))


def open_everything(client: TestClient) -> None:
    open_all(client)
    r = client.put("/api/kiwi/admin/settings", json={"status": {"docs": "preview"}})
    assert r.status_code == 200, r.text
    assert heartbeat(client, kinds=ALL).status_code == 200


def work(client: TestClient, worker: str = "spark-kiwi-1", fail: str | None = None) -> dict[str, Any] | None:
    """The simulated worker: one claim, the input fetched for a document, kiwi_fake_worker's canned answer posted back."""
    r = client.post("/api/kiwi/worker/claim", headers=H, json={"worker_id": worker, "kinds": ALL, "wait": 0})
    if r.status_code == 204:
        return None
    job = r.json()["job"]
    doc = None
    if job.get("file"):
        g = client.get(job["file"]["url"], params={"worker_id": worker}, headers=H)
        assert g.status_code == 200 and g.headers["cache-control"] == "no-store"
        doc = g.content
    meta, file = kfw.answer(job, doc)
    if fail:
        meta = {"ok": False, "error": fail, "timings": {"run_ms": 40}}
        file = None
    meta["worker_id"] = worker
    r = result(client, job["id"], meta, file)
    assert r.status_code == 200, r.text
    return job


def ledger_rows(db: Session, service: str) -> list[KiwiUsage]:
    db.expire_all()
    return list(db.scalars(select(KiwiUsage).where(KiwiUsage.service == service).order_by(KiwiUsage.id)))


# --- the happy path, every kind ----------------------------------------------------------------------------------------------


def test_first_use_then_every_service_through_telegram_and_the_simulated_worker(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                                preview: None, tester: None, api: DocApi) -> None:
    open_everything(client)
    # first use: a preview user without a Kiwi account opens a service -> "Activate in one tap" -> activated
    api.tap(UID, "svc:o:ai")
    sync(db, api)
    assert b"Not activated yet" in api.sent("editMessageMedia", "sendPhoto")[-1][1] and not flows.awaiting(UID)
    api.tap(UID, "svc:act")
    sync(db, api)
    assert db.scalar(select(KiwiEvent.kind).where(KiwiEvent.kind == "registered", KiwiEvent.tg_user_id == UID)) == "registered"
    assert "✅ Your Kiwi account is ready" in api.toasts

    # AI Assistant: the card has examples and the allowance; an example button sends it
    api.tap(UID, "svc:o:ai")
    sync(db, api)
    card = api.sent("editMessageMedia", "sendPhoto")[-1][1]
    assert b"10 of 10 AI messages left today" in card and b"Preview: you're one of the first to try it" in card
    api.tap(UID, "svc:ex:ai:0")
    sync(db, api)
    status = api.sent("sendMessage")[-1][1]
    assert "●○○ Queued" in status["text"] and status["reply_markup"]["inline_keyboard"][0][0]["callback_data"].startswith("svc:x:")
    job = work(client)
    assert job["kind"] == "ai.chat" and job["input"]["messages"] == [{"role": "user", "content": flows.EXAMPLES["ai"][0]}]
    answer = api.sent("sendMessage")[-1][1]
    assert "(Fake worker)" in answer["text"] and "9 of 10 AI messages left today" in answer["text"]
    assert api.sent("deleteMessage")[-1][1]["message_id"] == status_mid(db, job["id"], api, status)

    # Company Research, Images, Audio through plain messages
    for key, text in (("sec", "AAPL"), ("images", "a red fox in snow, watercolor"), ("audio", "Hello from Kiwi.")):
        api.tap(UID, f"svc:o:{key}")
        sync(db, api)
        api.text(UID, text)
        sync(db, api)
        assert work(client)["kind"] == registry.KINDS[key]
        if key == "sec":
            assert "2 of 3 company reports left today" in api.sent("sendMessage")[-1][1]["text"]
    photo = api.sent("sendPhoto")[-1][1]
    assert b"2 of 3 pictures left today" in photo and b"svc:r:images" in photo  # "Another one" under a picture
    assert b"2 of 3 audio clips left today" in api.sent("sendVoice")[-1][1]

    # Documents: the file is downloaded, checked, held only until the worker's result; then free follow-up questions
    api.tap(UID, "svc:o:docs")
    sync(db, api)
    card = api.sent("editMessageMedia", "sendPhoto")[-1][1]
    assert b"PDF, Word (.docx) or .txt" in card and b"2 of 2 documents left today" in card
    api.document(UID, "report.txt", TXT, "text/plain", caption="What about costs?")
    sync(db, api)
    queued = db.scalar(select(KiwiJob).where(KiwiJob.kind == "doc.analyze"))
    assert queued.status == "queued" and queued.file == TXT and queued.input["question"] == "What about costs?"
    assert queued.input == {"mode": "summary", "filename": "report.txt", "format": "txt", "question": "What about costs?"}
    job = work(client)
    assert job["file"]["bytes"] == len(TXT) and job["limits"]["max_pages"] == 40
    summary = api.sent("sendMessage")[-1][1]["text"]
    assert "📄 <b>report.txt</b>" in summary and "Ask me anything about it" in summary and "1 of 2 documents left today" in summary
    db.expire_all()
    assert db.get(KiwiJob, job["id"]).file is None and db.get(KiwiJob, job["id"]).input is None  # wiped on delivery
    assert client.get(job["file"]["url"], params={"worker_id": "spark-kiwi-1"}, headers=H).status_code == 404  # gone after the result
    api.text(UID, "Did revenue grow?")
    sync(db, api)
    ask = work(client)
    assert ask["input"]["mode"] == "ask" and "Revenue grew" in ask["input"]["context"] and ask["input"]["question"] == "Did revenue grow?"
    assert "file" not in ask
    follow = api.sent("sendMessage")[-1][1]["text"]
    assert "4 questions left about this document" in follow
    m = owner_member_of(db, UID)
    assert ledger.check(db, m, "docs", 1)["remaining"] == 1  # the question was free
    assert [r.units for r in ledger_rows(db, "docs")] == [1.0, 0.0]

    # My Account shows what's left, in plain words
    acct = ktg.account_screen(db, UID)[2]
    assert "🧠 AI Assistant: 9 of 10 left today" in acct and "📄 Documents: 1 of 2 left today" in acct


def status_mid(db: Session, job_id: str, api: DocApi, status: dict[str, Any]) -> int:
    """The status message's id: the reply to its sendMessage (the job row's copy is wiped with the job's numbers kept)."""
    db.expire_all()
    return db.get(KiwiJob, job_id).status_msg_id


def owner_member_of(db: Session, uid: int) -> Any:
    from app.vpn import tg as vtg

    return vtg.member_of(db, uid)


# --- limits, failures, retries ---------------------------------------------------------------------------------------------


def test_usage_limit_exhausted_is_a_friendly_card_and_nothing_is_queued(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                         preview: None, api: DocApi) -> None:
    m = owner_member(db)
    open_everything(client)
    client.put("/api/kiwi/admin/settings", json={"allowances": {"member": {"images": {"limit": 1, "period": "day"}}}})
    api.tap(OWNER_UID, "svc:o:images")
    sync(db, api)
    api.tap(OWNER_UID, "svc:ex:images:0")
    sync(db, api)
    work(client)
    assert b"0 of 1 pictures left today" in api.sent("sendPhoto")[-1][1]
    api.text(OWNER_UID, "a lighthouse at dawn")  # one more: the limit card, no job
    sync(db, api)
    last = api.sent("sendMessage")[-1][1]
    assert "That's all your pictures for today (1 of 1 used)" in last["text"] and "back at 00:00 UTC" in last["text"]
    assert len(list(db.scalars(select(KiwiJob)))) == 1 and claim(client, ALL).status_code == 204
    assert [r.outcome for r in ledger_rows(db, "images")] == ["ok", "limited"]
    api.tap(OWNER_UID, "svc:o:images")  # the card itself says so too, before anything is typed
    sync(db, api)
    assert "That's all your pictures for today".encode() in api.sent("editMessageMedia", "sendPhoto")[-1][1] and not flows.awaiting(OWNER_UID)
    api.tap(OWNER_UID, "svc:r:images", photo=True)  # "Another one" under the picture: the limit card again, never a job
    sync(db, api)
    assert len(list(db.scalars(select(KiwiJob)))) == 1 and ledger.check(db, m, "images", 0)["remaining"] == 0


def test_failed_job_uses_nothing_and_try_again_repeats_it(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                          api: DocApi) -> None:
    m = owner_member(db)
    open_everything(client)
    api.tap(OWNER_UID, "svc:o:audio")
    sync(db, api)
    api.text(OWNER_UID, "Read this aloud please.")
    sync(db, api)
    first = work(client, fail="model_error")
    sorry = api.sent("sendMessage")[-1][1]
    assert sorry["text"].startswith("😓 Sorry") and "Nothing was used from your allowance." in sorry["text"]
    assert sorry["reply_markup"]["inline_keyboard"][0][0] == {"text": "🔁 Try again", "callback_data": "svc:r:audio"}
    assert ledger.check(db, m, "audio", 1)["remaining"] == 3 and [r.outcome for r in ledger_rows(db, "audio")] == ["failed"]
    api.tap_on(OWNER_UID, "svc:r:audio", mid=sorry_mid(api))
    sync(db, api)
    again = work(client)
    assert again["id"] != first["id"] and again["input"] == {"text": "Read this aloud please.", "voice": "default"}
    assert api.sent("sendVoice") and ledger.check(db, m, "audio", 1)["remaining"] == 2
    # AI: a failed question is dropped from the conversation; Try again asks it once, not twice
    api.tap(OWNER_UID, "svc:o:ai")
    sync(db, api)
    api.text(OWNER_UID, "first question")
    sync(db, api)
    work(client)
    api.text(OWNER_UID, "second question")
    sync(db, api)
    work(client, fail="timeout")
    assert "took too long" in api.sent("sendMessage")[-1][1]["text"]
    assert [x["role"] for x in flows._SESS[OWNER_UID].history] == ["user", "assistant"]  # the failed question was dropped
    api.tap_on(OWNER_UID, "svc:r:ai", mid=sorry_mid(api))
    sync(db, api)
    job = work(client)
    assert [x["role"] for x in job["input"]["messages"]] == ["user", "assistant", "user"]
    assert job["input"]["messages"][-1]["content"] == "second question"


def sorry_mid(api: DocApi) -> int:
    return api.next_mid


def test_try_again_after_the_session_ended_opens_the_card(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                          api: DocApi) -> None:
    owner_member(db)
    open_everything(client)
    api.tap_on(OWNER_UID, "svc:r:audio", mid=42)
    sync(db, api)
    assert b"Audio" in api.sent("sendPhoto")[-1][1] and flows.awaiting(OWNER_UID)  # a new card, the old message untouched
    assert not api.sent("deleteMessage", "editMessageMedia") and db.scalar(select(KiwiJob)) is None


# --- cancellation -----------------------------------------------------------------------------------------------------------


def test_cancel_while_queued_is_never_claimable_and_uses_nothing(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                                 api: DocApi) -> None:
    m = owner_member(db)
    open_everything(client)
    api.tap(OWNER_UID, "svc:o:images")
    sync(db, api)
    api.text(OWNER_UID, "a lighthouse at dawn")
    sync(db, api)
    job = db.scalar(select(KiwiJob))
    api.tap_on(OWNER_UID, f"svc:x:{job.id}", mid=job.status_msg_id)
    sync(db, api)
    db.expire_all()
    job = db.get(KiwiJob, job.id)
    assert job.status == "canceled" and job.input is None and job.delivered_at is not None
    edit = api.sent("editMessageText")[-1][1]
    assert edit["message_id"] == job.status_msg_id and edit["text"] == "✖️ Cancelled. Nothing was used from your allowance."
    assert edit["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "svc:r:images" and "Cancelled" in api.toasts
    assert claim(client, ALL).status_code == 204  # never claimable
    assert result(client, job.id, ok_meta(""), ("x.png", PNG, "image/png")).status_code == 409  # a stray result is refused
    assert run(flows.sweep(db, api.client()))["delivered"] == 0 and not api.sent("sendPhoto")
    assert ledger.check(db, m, "images", 1)["remaining"] == 3 and ledger_rows(db, "images") == []
    assert not jobs.in_flight(db, OWNER_UID, "image.generate")
    # once a worker has it, it's too late: the toast says so and the job still arrives
    api.tap_on(OWNER_UID, "svc:r:images", mid=edit["message_id"])
    sync(db, api)
    again = db.scalar(select(KiwiJob).where(KiwiJob.status == "queued"))
    assert claim(client, ALL).json()["job"]["id"] == again.id
    api.tap_on(OWNER_UID, f"svc:x:{again.id}", mid=again.status_msg_id)
    sync(db, api)
    assert "Too late to cancel" in api.toasts[-1]
    db.expire_all()
    assert db.get(KiwiJob, again.id).status == "leased"


# --- the worker offline ------------------------------------------------------------------------------------------------------


def test_worker_offline_card_and_queued_jobs_expire_early_with_nothing_used(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                            preview: None, api: DocApi) -> None:
    m = owner_member(db)
    open_all(client)
    api.tap(OWNER_UID, "svc:o:ai")  # never heard from the worker: the card says it plainly, nothing starts
    sync(db, api)
    card = api.sent("editMessageMedia", "sendPhoto")[-1][1]
    assert b"temporarily offline" in card and not flows.awaiting(OWNER_UID)
    heartbeat(client)
    api.tap(OWNER_UID, "svc:o:ai")
    sync(db, api)
    api.text(OWNER_UID, "hello")
    sync(db, api)
    job = db.scalar(select(KiwiJob))
    assert job.status == "queued"
    now = dt.datetime.now(dt.timezone.utc)
    assert run(flows.sweep(db, api.client(), now + dt.timedelta(seconds=30)))["expired"] == 0  # the worker is still online
    later = now + dt.timedelta(seconds=95)  # no heartbeat for 95 s: the worker is gone, the job has waited over a minute
    assert not jobs.kind_online(db, "ai.chat", later)
    out = run(flows.sweep(db, api.client(), later))
    assert out["expired"] == 1 and out["delivered"] == 1
    msg = api.sent("sendMessage")[-1][1]
    assert "busy or offline" in msg["text"] and "Nothing was used" in msg["text"] and "svc:r:ai" in json.dumps(msg["reply_markup"])
    assert api.sent("deleteMessage")[-1][1]["message_id"] == job.status_msg_id
    db.expire_all()
    assert db.get(KiwiJob, job.id).status == "expired" and ledger.check(db, m, "ai", 1)["remaining"] == 10
    # while it's offline (its last heartbeat 3 minutes old), a new message is refused before anything is queued
    hb = jobs.workers(db)[0]
    jobs.record_heartbeat(db, {k: hb[k] for k in ("worker_id", "kinds", "security")}, now=now - dt.timedelta(minutes=3))
    db.commit()
    flows.start(OWNER_UID, "ai")
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "hello again"))
    assert len(list(db.scalars(select(KiwiJob)))) == 1 and "temporarily offline" in api.sent("sendMessage")[-1][1]["text"]


# --- leases, duplicates, isolation ------------------------------------------------------------------------------------------


def test_lease_expiry_requeues_once_and_a_late_result_from_the_old_holder_is_refused(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                                      preview: None, api: DocApi) -> None:
    m = owner_member(db)
    open_everything(client)
    client.post("/api/kiwi/worker/heartbeat", headers=H, json={"worker_id": "spark-kiwi-2", "kinds": ALL, "security": {"passed": True}})
    flows.start(OWNER_UID, "docs")
    run(flows.handle_document(db, api.client(), OWNER_UID, OWNER_UID, ("f0", "notes.docx", "", 0)))  # not downloadable: no file f0 yet
    assert "couldn't download" in api.sent("sendMessage")[-1][1]["text"]
    api.files["f0"] = docx_bytes()
    run(flows.handle_document(db, api.client(), OWNER_UID, OWNER_UID, ("f0", "notes.docx", "", len(api.files["f0"]))))
    r = claim(client, ALL)
    assert r.status_code == 200, api.texts()
    first = r.json()["job"]
    assert first["kind"] == "doc.analyze"
    url = first["file"]["url"]
    assert client.get(url, params={"worker_id": "spark-kiwi-2"}, headers=H).status_code == 404  # not the lease holder
    assert client.get(url, params={"worker_id": "spark-kiwi-1"}).status_code == 401  # no token
    assert client.get(url, params={"worker_id": "spark-kiwi-1"}, headers=H).content == api.files["f0"]
    db.expire_all()
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=jobs.lease_s("doc.analyze") + 1)
    assert jobs.requeue_lost(db, later) == []  # lease lost: back to the queue once
    db.commit()
    assert client.get(url, params={"worker_id": "spark-kiwi-1"}, headers=H).status_code == 404  # no lease, no file
    got = client.post("/api/kiwi/worker/claim", headers=H, json={"worker_id": "spark-kiwi-2", "kinds": ALL, "wait": 0}).json()["job"]
    assert got["id"] == first["id"]
    late = {**ok_meta("late summary"), "worker_id": "spark-kiwi-1"}
    assert result(client, first["id"], late).status_code == 404  # the old holder's late answer
    doc = client.get(url, params={"worker_id": "spark-kiwi-2"}, headers=H).content
    meta, _ = kfw.answer(got, doc)
    assert result(client, got["id"], {**meta, "worker_id": "spark-kiwi-2"}).status_code == 200
    assert "notes.docx" in api.sent("sendMessage")[-1][1]["text"] and ledger.check(db, m, "docs", 1)["remaining"] == 1


def test_duplicate_result_posts_deliver_once(client: TestClient, db: Session, tokens: None, preview: None, api: DocApi) -> None:  # noqa: F811
    owner_member(db)
    open_everything(client)
    flows.start(OWNER_UID, "images")
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "a green square"))
    got = claim(client, ALL).json()["job"]
    for code in (200, 409, 409):
        assert result(client, got["id"], ok_meta("", model="fake"), ("x.png", PNG, "image/png")).status_code == code
    assert len(api.sent("sendPhoto")) == 1 and len(ledger_rows(db, "images")) == 1
    assert run(flows.sweep(db, api.client()))["delivered"] == 0


def test_one_person_never_sees_or_touches_another_persons_job(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                              tester: None, api: DocApi) -> None:
    from tests.test_kiwi_services_20261217 import KTG, _member

    owner_member(db)
    _member(db, KTG({UID: "member"}), UID)
    open_everything(client)
    flows.start(OWNER_UID, "docs")
    api.files["mine"] = b"%PDF-1.4 the owner's private file"
    run(flows.handle_document(db, api.client(), OWNER_UID, OWNER_UID, ("mine", "private.pdf", "application/pdf", 40)))
    job = db.scalar(select(KiwiJob))
    # the other person can't cancel it, read it, or be blocked by it
    api.tap_on(UID, f"svc:x:{job.id}", mid=job.status_msg_id)
    sync(db, api)
    assert api.toasts[-1] == "That request is gone." and db.get(KiwiJob, job.id).status == "queued"
    with pytest.raises(jobs.NotFound):
        jobs.cancel(db, job.id, UID)
    assert not jobs.in_flight(db, UID, "doc.analyze") and jobs.in_flight(db, OWNER_UID, "doc.analyze")
    assert not flows.awaiting(UID)
    api.text(UID, "show me the owner's document")  # outside any service: not a Kiwi input at all
    sync(db, api)
    assert len(list(db.scalars(select(KiwiJob)))) == 1
    # a job's input is only for the worker holding its lease, and the result goes only to its owner's chat
    assert client.get(f"/api/kiwi/worker/jobs/{job.id}/input", params={"worker_id": "spark-kiwi-1"}, headers=H).status_code == 404
    work(client)
    sent_to = {c[1]["chat_id"] for c in api.sent("sendMessage")}
    assert sent_to == {OWNER_UID} and all(b"private.pdf" not in json.dumps(c[1]).encode() for c in api.sent("sendMessage")
                                         if c[1].get("chat_id") == UID)


# --- documents: what is refused before anything is queued ------------------------------------------------------------------


def test_documents_refuse_wrong_files_before_queueing(client: TestClient, db: Session, tokens: None, preview: None, api: DocApi) -> None:  # noqa: F811
    m = owner_member(db)
    open_everything(client)
    t = api.client()
    flows.start(OWNER_UID, "docs")
    run(flows.handle_text(db, t, OWNER_UID, OWNER_UID, "summarise it"))  # no file yet
    assert "Send me a file first" in api.texts()[-1]
    api.files["exe"] = b"MZ\x90\x00"
    run(flows.handle_document(db, t, OWNER_UID, OWNER_UID, ("exe", "setup.exe", "application/x-msdownload", 4)))
    assert "PDF, Word (.docx) and .txt" in api.texts()[-1]
    run(flows.handle_document(db, t, OWNER_UID, OWNER_UID, ("big", "huge.pdf", "application/pdf", 11 * 1024 * 1024)))
    assert "The limit is 10 MB" in api.texts()[-1] and not api.sent("getFile")  # never downloaded
    api.files["fake"] = b"<html>not a pdf</html>"
    run(flows.handle_document(db, t, OWNER_UID, OWNER_UID, ("fake", "trick.pdf", "application/pdf", 22)))
    assert "doesn't look like a real PDF" in api.texts()[-1]
    api.files["zip"] = docx_bytes().replace(b"word/document.xml", b"xl/workbook.xmlxx")
    run(flows.handle_document(db, t, OWNER_UID, OWNER_UID, ("zip", "sheet.docx", "", 10)))
    assert "doesn't look like a real DOCX" in api.texts()[-1]
    assert db.scalar(select(KiwiJob)) is None and ledger.check(db, m, "docs", 1)["remaining"] == 2
    # a file sent inside another service is pointed to Documents
    flows.start(OWNER_UID, "ai")
    run(flows.handle_document(db, t, OWNER_UID, OWNER_UID, ("exe", "a.pdf", "", 4)))
    assert "doesn't read files" in api.texts()[-1] and db.scalar(select(KiwiJob)) is None
    # the worker's own refusals arrive as kind messages, nothing used
    flows.start(OWNER_UID, "docs")
    api.files["long"] = b"%PDF-1.7 long"
    run(flows.handle_document(db, t, OWNER_UID, OWNER_UID, ("long", "book.pdf", "", 13)))
    work(client, fail="too_long")
    assert "over 40 pages" in api.texts()[-1] and ledger.check(db, m, "docs", 1)["remaining"] == 2
    assert api.sent("sendMessage")[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "svc:new:docs"


def test_follow_up_questions_are_capped_and_a_new_document_resets(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                                  api: DocApi, monkeypatch: pytest.MonkeyPatch) -> None:
    owner_member(db)
    open_everything(client)
    monkeypatch.setattr(flows, "MAX_DOC_QUESTIONS", 2)
    flows.start(OWNER_UID, "docs")
    api.files["t"] = TXT
    run(flows.handle_document(db, api.client(), OWNER_UID, OWNER_UID, ("t", "r.txt", "text/plain", len(TXT))))
    work(client)
    for q in ("one?", "two?"):
        run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, q))
        work(client)
    assert "0 questions left about this document" in api.texts()[-1]
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "three?"))
    assert "That's 2 questions about this document" in api.texts()[-1] and claim(client, ALL).status_code == 204
    api.tap_on(OWNER_UID, "svc:new:docs", mid=api.next_mid)
    sync(db, api)
    assert flows._SESS[OWNER_UID].doc is None and flows._SESS[OWNER_UID].service == "docs"


def test_status_message_tracks_a_real_job_from_queued_to_working(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                                 api: DocApi, monkeypatch: pytest.MonkeyPatch) -> None:
    """The tracker reads the job's real status from the database (its own session) and edits the one status message."""
    owner_member(db)
    open_everything(client)
    monkeypatch.setattr(flows, "ACTION_EVERY", 0.02)
    monkeypatch.setattr(flows, "TICK", 0.0)

    async def go() -> None:
        flows.start(OWNER_UID, "audio")
        await flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "Hello there.")
        await asyncio.sleep(0.15)
        await asyncio.to_thread(claim, client, ALL)
        await asyncio.sleep(0.15)

    run(go())
    texts = [c[1]["text"] for c in api.sent("editMessageText")]
    assert any("●○○ Queued" in t for t in texts) and "●●○ Recording your clip…" in texts[-1]
    assert "record_voice" in {c[1].get("action") for c in api.sent("sendChatAction")}


def test_parser_reads_a_documents_handle_only(db: Session) -> None:
    from app.telegram.parser import parse_update

    p = parse_update({"update_id": 1, "message": {"message_id": 2, "date": 1, "chat": {"id": 5, "type": "private"}, "from": {"id": 5},
                                                  "document": {"file_id": "abc", "file_name": "a.pdf", "mime_type": "application/pdf",
                                                               "file_size": 1234}}})
    assert p.document == ("abc", "a.pdf", "application/pdf", 1234) and p.media_type == "document"
    assert parse_update({"update_id": 1, "message": {"message_id": 2, "date": 1, "chat": {"id": 5, "type": "private"},
                                                     "from": {"id": 5}, "text": "hi"}}).document is None
