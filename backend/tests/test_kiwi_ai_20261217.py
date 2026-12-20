"""Kiwi AI services, step 2 (owner 2026-12-17): Telegram -> Price Chat -> kiwi_jobs -> the Spark's customer worker (PULL over HTTPS) ->
result -> Telegram. A fake worker (TestClient) speaks docs/kiwi/WORKER_CONTRACT.md; Telegram is a fake Bot API behind the real client.

Covers: the full path for AI Assistant (through the real ingestion: a callback and a private message), Company Research, Images and
Audio; the ledger row with timings, GPU seconds and cost; the allowance line and its decrement; the wipe; the owner token refused on
worker routes; isolation from the owner's Vortex jobs; an offline / insecure worker; preview gating; Admin's guard for public access;
the input filter; leases requeued once then failed; expiry; no prompt text in logs or the ledger."""

import asyncio
import datetime as dt
import json
import logging
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.kiwi import flows, jobs, ledger, registry
from app.kiwi import tg as ktg
from app.models.kiwi import KiwiEvent, KiwiJob, KiwiUsage
from app.telegram.client import TelegramBotClient
from app.tradingos import bot
from tests.fakes import BOT, TOKEN
from tests.test_kiwi_services_20261217 import CUST_TOK, KTG, OWNER_TOK, _member, stap, tokens  # noqa: F401
from tests.test_vpn_telegram_20261217 import OTHER, OWNER_UID, UID, live, owner_chat, run  # noqa: F401

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
OGG = b"OggS" + b"\x00" * 64
QUESTION = "What is a stablecoin, in one paragraph?"
H = {"Authorization": f"Bearer {CUST_TOK}"}
KINDS = ["ai.chat", "sec.research", "image.generate", "audio.tts"]


class TGApi:
    """TEST FIXTURE: a fake Telegram Bot API behind the real TelegramBotClient: every call recorded (method, JSON body or the
    multipart bytes), updates served to getUpdates, everyone a member of the community group."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.updates: list[dict[str, Any]] = []
        self.next_update = 5000
        self.next_mid = 100

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def client(self) -> TelegramBotClient:
        return TelegramBotClient(TOKEN, "https://api.telegram.test", transport=self.transport)

    def text(self, uid: int, text: str) -> None:
        self.next_mid += 1
        self._add({"message": {"message_id": self.next_mid, "date": int(dt.datetime.now().timestamp()),
                               "chat": {"id": uid, "type": "private", "first_name": "K"},
                               "from": {"id": uid, "is_bot": False, "first_name": "K"}, "text": text}})

    def tap(self, uid: int, data: str, photo: bool = True) -> None:
        msg: dict[str, Any] = {"message_id": 7, "date": 1, "chat": {"id": uid, "type": "private"}}
        if photo:
            msg["photo"] = [{"file_id": "x", "file_unique_id": "y", "width": 1, "height": 1}]
        self._add({"callback_query": {"id": "cb1", "from": {"id": uid, "is_bot": False, "first_name": "K", "username": f"u{uid}"},
                                      "chat_instance": "1", "data": data, "message": msg}})

    def _add(self, u: dict[str, Any]) -> None:
        u["update_id"] = self.next_update
        self.next_update += 1
        self.updates.append(u)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        if (request.headers.get("content-type") or "").startswith("multipart"):
            body: Any = request.content
        else:
            body = json.loads(request.content or b"{}")
        self.calls.append((method, body))
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": BOT})
        if method == "getUpdates":
            off = body.get("offset")
            if off is not None:
                self.updates = [u for u in self.updates if u["update_id"] >= off]
            return httpx.Response(200, json={"ok": True, "result": self.updates[:100]})
        if method == "getChatMember":
            return httpx.Response(200, json={"ok": True, "result": {"status": "member", "user": {"id": body["user_id"]}}})
        if method.startswith("send") and method != "sendChatAction":
            self.next_mid += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": self.next_mid, "date": 1, "chat": {"id": 1, "type": "private"}}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def sent(self, *methods: str) -> list[tuple[str, Any]]:
        return [c for c in self.calls if c[0] in methods]


@pytest.fixture
def preview(monkeypatch: pytest.MonkeyPatch, live: None, db: Session) -> None:  # noqa: F811
    monkeypatch.setattr(get_settings(), "kiwi_services_mode", "preview", raising=False)
    monkeypatch.setattr(get_settings(), "vpn_community_group", "@thepricechat", raising=False)
    owner_chat(db)
    flows._SESS.clear()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> TGApi:
    from app.api.routes import kiwi_worker

    a = TGApi()
    monkeypatch.setattr(kiwi_worker, "telegram_client", lambda runtime: a.client())
    return a


def heartbeat(client: TestClient, kinds: list[str] | None = None, passed: bool = True, tok: str = CUST_TOK) -> Any:
    return client.post("/api/kiwi/worker/heartbeat", headers={"Authorization": f"Bearer {tok}"}, json={
        "worker_id": "spark-kiwi-1", "version": "1.0.0", "kinds": KINDS if kinds is None else kinds,
        "models": {"ai.chat": "gemma3:12b", "image.generate": "flux-schnell", "audio.tts": "kokoro"},
        "gpu": {"name": "GB10", "util_pct": 12, "mem_used_mb": 1234, "mem_total_mb": 0},
        "security": {"passed": passed, "checked_at": "2026-12-17T10:00:00Z", "summary": "ok" if passed else "firewall open",
                     "checks": {"no_inbound_ports": "pass" if passed else "fail", "isolated_user": "pass", "no_owner_token": "pass"}}})


def claim(client: TestClient, kinds: list[str] | None = None) -> Any:
    return client.post("/api/kiwi/worker/claim", headers=H, json={"worker_id": "spark-kiwi-1", "kinds": kinds or KINDS, "wait": 0})


def result(client: TestClient, job_id: str, meta: dict[str, Any], file: tuple[str, bytes, str] | None = None) -> Any:
    files = {"file": file} if file else None
    return client.post(f"/api/kiwi/worker/jobs/{job_id}/result", headers=H, data={"meta": json.dumps(meta)}, files=files)


def ok_meta(text: str = "", **kw: Any) -> dict[str, Any]:
    return {"ok": True, "error": None, "text": text, "timings": {"run_ms": 8421, "gpu_ms": 7900}, "gpu_seconds": 7.9,
            "usage": {"tokens_in": 812, "tokens_out": 301}, "model": "gemma3:12b", **kw}


def open_all(client: TestClient) -> None:
    r = client.put("/api/kiwi/admin/settings", json={"status": {"ai": "preview", "sec": "preview", "images": "preview", "audio": "preview"}})
    assert r.status_code == 200, r.text


def sync(db: Session, api: TGApi) -> None:
    from app.telegram.ingestion import TelegramIngestor
    from app.telegram.state import TelegramRuntime

    run(TelegramIngestor(db, api.client(), TelegramRuntime()).sync())


def owner_member(db: Session) -> Any:
    t = KTG({OWNER_UID: "member"})
    return _member(db, t, OWNER_UID)


# --- the whole path: Telegram -> queue -> Spark -> Telegram ---------------------------------------------------------------


def test_ai_assistant_end_to_end_through_telegram_and_the_fake_worker(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                                      api: TGApi, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    member = owner_member(db)
    open_all(client)
    assert heartbeat(client).json() == {"ok": True, "accept_kinds": KINDS}
    assert claim(client).status_code == 204  # nothing queued yet

    api.tap(OWNER_UID, "svc:o:ai")  # Kiwi Services › AI Assistant
    sync(db, api)
    card = api.sent("editMessageMedia", "sendPhoto")[-1]
    assert b"AI Assistant" in card[1] and b"10 of 10 AI messages left today" in card[1] and b"svc:ex:ai:0" in card[1]
    assert flows.awaiting(OWNER_UID)

    api.text(OWNER_UID, QUESTION)  # the question: a plain private message
    sync(db, api)
    working = api.sent("sendMessage")[-1][1]
    assert working["text"] == flows.status_text("ai", "queued", 0) and working["chat_id"] == OWNER_UID
    assert "●○○ Queued · 0:00" in working["text"] and working["reply_markup"]["inline_keyboard"][0][0]["text"] == "✖️ Cancel"
    job = db.scalar(select(KiwiJob))
    assert job.status == "queued" and job.kind == "ai.chat" and job.status_msg_id is not None

    r = claim(client)
    assert r.status_code == 200
    got = r.json()["job"]
    assert got["kind"] == "ai.chat" and got["lease_s"] == 180 and got["limits"] == {"timeout_s": 120, "max_tokens": 700}
    assert got["input"] == {"messages": [{"role": "user", "content": QUESTION}], "lang": "en"}

    answer = "A <b>stablecoin</b> is a token that tries to stay worth one dollar &lt;always&gt; <script>x</script>."
    r = result(client, got["id"], ok_meta(answer))
    assert r.status_code == 200 and r.json() == {"ok": True, "delivered": True}
    assert api.sent("deleteMessage")[-1][1]["message_id"] == job.status_msg_id  # the status message goes, the answer is a new message
    edit = api.sent("sendMessage")[-1][1]
    assert "<b>stablecoin</b>" in edit["text"] and "&lt;always&gt;" in edit["text"] and "<script" not in edit["text"]  # the subset only
    assert "<i>9 of 10 AI messages left today</i>" in edit["text"]
    assert [b["text"] for row in edit["reply_markup"]["inline_keyboard"] for b in row] == ["🆕 New chat", "‹ Vortex AI Services"]

    db.expire_all()
    job = db.get(KiwiJob, got["id"])
    assert job.status == "done" and job.delivered_at is not None and job.wiped_at is not None
    assert job.input is None and job.output is None and job.file is None  # numbers only
    assert job.run_ms == 8421 and job.gpu_seconds == 7.9 and job.tokens_in == 812 and job.model == "gemma3:12b" and job.queue_ms is not None
    row = db.scalar(select(KiwiUsage).where(KiwiUsage.service == "ai"))
    assert row.outcome == "ok" and row.gpu_seconds == 7.9 and row.cost_usd is None  # no GPU price set: not guessed
    assert row.meta["run_ms"] == 8421 and row.meta["model"] == "gemma3:12b" and row.meta["tokens_in"] == 812
    assert ledger.check(db, member, "ai", 1)["remaining"] == 9
    assert result(client, got["id"], ok_meta("again")).status_code == 409

    # a follow-up keeps the conversation (memory only); with a GPU price the cost is real
    r = client.put("/api/kiwi/admin/settings", json={"costs": {"gpu_usd_per_hour": 3.6}})
    assert r.status_code == 200
    api.text(OWNER_UID, "And who issues them?")
    sync(db, api)
    got = claim(client).json()["job"]
    assert [m["role"] for m in got["input"]["messages"]] == ["user", "assistant", "user"]
    assert result(client, got["id"], ok_meta("Companies like Circle and Tether.")).status_code == 200
    db.expire_all()
    assert db.get(KiwiJob, got["id"]).cost_usd == pytest.approx(3.6 * 7.9 / 3600)

    # New chat forgets; a /command leaves AI mode
    api.tap(OWNER_UID, "svc:new:ai", photo=False)
    sync(db, api)
    assert flows._SESS[OWNER_UID].history == []
    api.text(OWNER_UID, "/price BTC")
    sync(db, api)
    assert not flows.awaiting(OWNER_UID)

    # Admin sees it; nothing the person typed is in the logs, the ledger or the events
    rep = client.get("/api/kiwi/admin").json()
    ai = next(x for x in rep["jobs"] if x["service"] == "ai")
    assert ai["today"] == 2 and ai["ok_7d"] == 2 and ai["success_rate"] == 1.0 and ai["p50_ms"] == 8421 and ai["gpu_seconds_7d"] == 15.8
    assert rep["worker"]["online"] and rep["worker"]["online_kinds"] == sorted(KINDS) and rep["worker"]["workers"][0]["security"]["passed"]
    everything = caplog.text + str([(u.meta, u.unit_kind) for u in db.scalars(select(KiwiUsage))]) + str(
        [(e.service, e.src) for e in db.scalars(select(KiwiEvent))]) + str([j.__dict__ for j in db.scalars(select(KiwiJob))])
    for secret in (QUESTION, "And who issues them", "stablecoin is a token", CUST_TOK, OWNER_TOK):
        assert secret not in everything


def test_research_images_and_audio_come_back_as_report_photo_and_voice(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                                     api: TGApi) -> None:
    owner_member(db)
    open_all(client)
    heartbeat(client)
    t = api.client()

    async def ask(key: str, text: str) -> None:
        flows.start(OWNER_UID, key)
        assert await flows.handle_text(db, t, OWNER_UID, OWNER_UID, text)

    run(ask("sec", "$aapl what changed in the last 10-Q?"))
    got = claim(client).json()["job"]
    assert got["kind"] == "sec.research" and got["input"] == {"ticker": "AAPL", "question": "what changed in the last 10-Q?"}
    report = "\n".join(f"<b>Line {i}</b> revenue up <script>x</script> <a href=\"https://sec.gov/x\">10-Q</a>" for i in range(80))
    assert result(client, got["id"], ok_meta(report)).status_code == 200
    parts = [c[1]["text"] for c in api.sent("editMessageText", "sendMessage")[-2:]]
    assert all(len(p) <= 4096 for p in parts) and "<script" not in "".join(parts)  # only <b>, <i>, <a href="https://...">
    assert '<a href="https://sec.gov/x">10-Q</a>' in parts[0] and "2 of 3 company reports left today" in parts[1]

    run(ask("images", "a kiwi bird surfing at sunset, watercolor"))
    got = claim(client).json()["job"]
    assert got["input"] == {"prompt": "a kiwi bird surfing at sunset, watercolor", "size": "1024x1024"}
    assert result(client, got["id"], ok_meta("", model="flux-schnell"), ("x.png", PNG, "image/png")).status_code == 200
    photo = api.sent("sendPhoto")[-1][1]
    assert PNG in photo and b"2 of 3 pictures left today" in photo

    run(ask("audio", "Hello from Kiwi."))
    got = claim(client).json()["job"]
    assert got["input"] == {"text": "Hello from Kiwi.", "voice": "default"}
    assert result(client, got["id"], ok_meta("", model="kokoro"), ("a.ogg", OGG, "audio/ogg")).status_code == 200
    voice = api.sent("sendVoice")[-1][1]
    assert OGG in voice and b"2 of 3 audio clips left today" in voice
    db.expire_all()
    assert all(j.file is None and j.wiped_at is not None for j in db.scalars(select(KiwiJob)))
    assert {u.service for u in db.scalars(select(KiwiUsage).where(KiwiUsage.outcome == "ok"))} == {"sec", "images", "audio"}

    # a picture that isn't a picture fails (nothing used)
    run(ask("images", "a lighthouse"))
    got = claim(client).json()["job"]
    assert result(client, got["id"], ok_meta(""), ("x.png", b"<html>", "image/png")).status_code == 200
    assert "Nothing was used" in api.sent("editMessageText", "sendMessage")[-1][1]["text"]


def test_a_failed_job_apologises_and_uses_nothing(client: TestClient, db: Session, tokens: None, preview: None, api: TGApi) -> None:  # noqa: F811
    m = owner_member(db)
    open_all(client)
    heartbeat(client)
    flows.start(OWNER_UID, "ai")
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "hi"))
    got = claim(client).json()["job"]
    assert result(client, got["id"], {"ok": False, "error": "model_error", "timings": {"run_ms": 50}}).status_code == 200
    failed = api.sent("sendMessage")[-1][1]
    assert failed["text"].startswith("😓 Sorry") and "Nothing was used" in failed["text"]
    assert [b["text"] for row in failed["reply_markup"]["inline_keyboard"] for b in row] == ["🔁 Try again", "‹ Vortex AI Services"]
    assert ledger.check(db, m, "ai", 1)["remaining"] == 10
    assert db.scalar(select(KiwiUsage.outcome)) == "failed"


def test_status_message_moves_from_queued_to_working_with_the_clock_then_stops(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, Any]] = []
    state = {"st": "queued"}

    class C:
        async def send_chat_action(self, chat: Any, action: str) -> None:
            seen.append(("action", action))

        async def edit_message_text(self, chat: Any, mid: Any, text: str, html: bool = False, buttons: Any = None) -> None:
            seen.append(("edit", (text, buttons)))

    async def go() -> None:
        flows._start_tracking(C(), 1, "job-x", "audio", 55)
        await asyncio.sleep(0.05)
        state["st"] = "leased"
        await asyncio.sleep(0.05)
        flows._DONE.add("job-x")  # delivered: the status message is never touched again
        n = len(seen)
        await asyncio.sleep(0.05)
        assert len(seen) == n

    monkeypatch.setattr(flows, "ACTION_EVERY", 0.01)
    monkeypatch.setattr(flows, "TICK", 0.0)
    monkeypatch.setattr(flows, "_PEEK", lambda job_id: state["st"])
    run(go())
    edits = [x[1] for x in seen if x[0] == "edit"]
    assert "●○○ Queued" in edits[0][0] and edits[0][1][0][0]["callback_data"] == "svc:x:job-x"  # Cancel while it waits
    assert "●●○ Recording your clip…" in edits[-1][0] and edits[-1][1] is None  # working: no Cancel
    assert {a for k, a in seen if k == "action"} == {"record_voice"}  # the chat action only while the worker runs
    assert all("Queued" in t for t, _ in edits[:1])
    flows._DONE.discard("job-x")


# --- tokens and isolation ---------------------------------------------------------------------------------------------


def test_only_the_customer_token_works_on_worker_routes(client: TestClient, db: Session, tokens: None) -> None:  # noqa: F811
    o = {"Authorization": f"Bearer {OWNER_TOK}"}  # the owner's personal Vortex token: refused on every worker route
    assert heartbeat(client, tok=OWNER_TOK).status_code == 401
    assert client.post("/api/kiwi/worker/claim", headers=o, json={"worker_id": "w", "kinds": KINDS, "wait": 0}).status_code == 401
    assert client.post("/api/kiwi/worker/jobs/x/result", headers=o, data={"meta": "{}"}).status_code == 401
    assert heartbeat(client, tok="nope-nope-nope").status_code == 401
    assert client.post("/api/kiwi/worker/claim", json={"worker_id": "w", "kinds": KINDS, "wait": 0}).status_code == 401
    assert heartbeat(client).status_code == 200
    # the customer token on the owner's own routes stays refused (Admin needs the login; /api/vortex owner jobs never shown)
    assert client.post("/api/kiwi/worker/jobs/not-a-job/result", headers=H, data={"meta": "{}"}).status_code == 404


def test_same_value_for_both_tokens_closes_the_customer_channel(client: TestClient) -> None:
    from app.security.credentials import secret_store

    secret_store().set("vortex_assist_token", CUST_TOK)
    secret_store().set("vortex_customer_token", CUST_TOK)
    assert heartbeat(client).status_code == 401


def test_customer_worker_never_sees_owner_jobs_and_owner_vortex_never_sees_customer_jobs(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                                         preview: None) -> None:
    from app.committee import remote

    remote.create(db, role="owner", tier="fast", system="s", prompt="the owner's private question", schema=None, max_tokens=10,
                  temperature=0.1, audience="owner")
    m = owner_member(db)
    open_all(client)
    heartbeat(client)
    jobs.create(db, "ai", m.id, OWNER_UID, OWNER_UID, {"messages": [{"role": "user", "content": "customer"}], "lang": "en"})
    db.commit()
    got = claim(client).json()["job"]
    assert got["input"]["messages"][0]["content"] == "customer" and "owner's private" not in json.dumps(got)
    assert claim(client).status_code == 204
    r = client.post("/api/vortex/claim", json={"wait": 0, "max": 10}, headers={"Authorization": f"Bearer {OWNER_TOK}"})
    assert "customer" not in json.dumps(r.json()) and got["id"] not in json.dumps(r.json())


# --- online / offline / security -------------------------------------------------------------------------------------------


def test_offline_or_insecure_worker_means_temporarily_unavailable_and_nothing_used(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                                    preview: None, api: TGApi) -> None:
    m = owner_member(db)
    open_all(client)
    t = api.client()
    flows.start(OWNER_UID, "ai")
    run(flows.handle_text(db, t, OWNER_UID, OWNER_UID, "hello"))  # never heard from the worker
    assert "temporarily offline" in api.sent("sendMessage")[-1][1]["text"] and db.scalar(select(KiwiJob)) is None
    heartbeat(client, passed=False)  # online, but its security check failed: no jobs for it
    assert not jobs.kind_online(db, "ai.chat")
    run(flows.handle_text(db, t, OWNER_UID, OWNER_UID, "hello"))
    assert db.scalar(select(KiwiJob)) is None and ledger.check(db, m, "ai", 1)["remaining"] == 10
    jobs.create(db, "ai", m.id, OWNER_UID, OWNER_UID, {"messages": []})
    db.commit()
    assert claim(client).status_code == 204  # an insecure worker gets nothing
    heartbeat(client, kinds=["audio.tts"])  # secure, but AI isn't among its kinds
    assert jobs.online_kinds(db) == {"audio.tts"} and claim(client).status_code == 204
    heartbeat(client)
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=91)
    assert jobs.kind_online(db, "ai.chat") and not jobs.kind_online(db, "ai.chat", later)  # 90 s without a heartbeat: offline
    s = stap(db, KTG(), OWNER_UID, "svc:o:ai")  # the card itself says so too (stapped with a fresh clock: online now)
    assert "AI Assistant" in s[2]


def test_lease_is_requeued_once_then_the_job_fails_and_unclaimed_jobs_expire(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                                             api: TGApi) -> None:
    m = owner_member(db)
    open_all(client)
    heartbeat(client)
    job = jobs.create(db, "ai", m.id, OWNER_UID, OWNER_UID, {"messages": []})
    db.commit()
    jid = claim(client).json()["job"]["id"]
    db.expire_all()
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=181)
    assert jobs.requeue_lost(db, later) == [] and db.get(KiwiJob, jid).status == "queued"
    db.commit()
    assert claim(client).json()["job"]["id"] == jid
    db.expire_all()
    failed = jobs.requeue_lost(db, later + dt.timedelta(seconds=181))
    assert [j.id for j in failed] == [jid] and db.get(KiwiJob, jid).error == "timeout"
    db.commit()
    out = run(flows.sweep(db, api.client(), later + dt.timedelta(seconds=200)))
    assert out["delivered"] == 1 and "took too long" in api.sent("sendMessage")[-1][1]["text"]
    assert ledger.check(db, m, "ai", 1)["remaining"] == 10
    stale = jobs.create(db, "ai", m.id, OWNER_UID, OWNER_UID, {"messages": []}, now=dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=6))
    db.commit()
    out = run(flows.sweep(db, api.client()))
    assert out["expired"] == 1 and "busy or offline" in api.sent("sendMessage")[-1][1]["text"]
    assert db.get(KiwiJob, stale.id).status == "expired" and db.get(KiwiJob, stale.id).input is None
    assert job.id == jid


def test_one_job_in_flight_limits_and_the_input_filter(client: TestClient, db: Session, tokens: None, preview: None, api: TGApi) -> None:  # noqa: F811
    m = owner_member(db)
    open_all(client)
    heartbeat(client)
    t = api.client()
    flows.start(OWNER_UID, "images")
    for bad in ("a naked woman on a beach", "Elon Musk riding a horse", "a bloody battlefield", "a kid in a pool", "a swastika flag"):
        run(flows.handle_text(db, t, OWNER_UID, OWNER_UID, bad))
        assert "can't make that picture" in api.sent("sendMessage")[-1][1]["text"]
    assert db.scalar(select(KiwiJob)) is None and db.scalar(select(KiwiUsage.outcome)) == "blocked"
    assert flows.unsafe_image("a kiwi bird surfing at sunset") is None and flows.unsafe_image("Essex countryside") is None
    run(flows.handle_text(db, t, OWNER_UID, OWNER_UID, "a red fox in snow"))
    run(flows.handle_text(db, t, OWNER_UID, OWNER_UID, "a blue fox in snow"))
    assert "Still working on your last one" in api.sent("sendMessage")[-1][1]["text"]
    assert len(list(db.scalars(select(KiwiJob)))) == 1
    # the allowance: used up -> the limit card, a limit event, no job
    client.put("/api/kiwi/admin/settings", json={"allowances": {"member": {"audio": {"limit": 0, "period": "day"}}}})
    flows.start(OWNER_UID, "audio")
    run(flows.handle_text(db, t, OWNER_UID, OWNER_UID, "read this"))
    assert "Vortex AI Plus" in api.sent("sendMessage")[-1][1]["text"]
    assert db.scalar(select(KiwiEvent.service).where(KiwiEvent.kind == "limit")) == "audio"
    assert not jobs.in_flight(db, OWNER_UID, "audio.tts") and m is not None
    flows.start(OWNER_UID, "audio")
    run(flows.handle_text(db, t, OWNER_UID, OWNER_UID, "x" * 601))
    assert "under 600" in api.sent("sendMessage")[-1][1]["text"]


# --- preview gating and Admin's guard ---------------------------------------------------------------------------------------


def test_preview_services_work_only_for_preview_users(client: TestClient, db: Session, tokens: None, live: None,  # noqa: F811
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "kiwi_services_mode", "live", raising=False)
    owner_chat(db)
    flows._SESS.clear()
    t = KTG({OWNER_UID: "member", UID: "member"})
    _member(db, t, OWNER_UID)
    _member(db, t, UID)
    open_all(client)
    heartbeat(client)
    assert registry.status(db, "ai") == "preview" and not registry.available(db, "ai")
    s = stap(db, t, UID, "svc:o:ai")  # a member outside the preview: Coming Soon, nothing starts
    assert "🟡 Upcoming" in s[2] and not flows.awaiting(UID)
    menu = ktg.menu_screen(db, UID)
    assert "🟡 AI Assistant" in str(menu[3])
    s = stap(db, t, OWNER_UID, "svc:o:ai")
    assert "Ask me anything" in s[2] and flows.awaiting(OWNER_UID)
    assert "🟢 AI Assistant" in str(ktg.menu_screen(db, OWNER_UID)[3])
    from app.vpn import promo

    assert "AI Assistant" not in str(promo.services_rows(db)) or "coming" in str(promo.services_rows(db))  # never advertised as open


def test_admin_preview_needs_a_handler_and_public_needs_confirmation_and_a_secure_worker(client: TestClient, db: Session, tokens: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    put = lambda body: client.put("/api/kiwi/admin/settings", json=body)  # noqa: E731
    monkeypatch.delitem(registry.HANDLERS, "video")  # a service that isn't built
    assert put({"status": {"video": "preview"}}).status_code == 400
    assert put({"status": {"ai": "preview"}}).status_code == 200
    r = put({"status": {"ai": "available"}})
    assert r.status_code == 400 and "confirmation" in r.json()["detail"]
    r = put({"status": {"ai": "available"}, "confirm_public": True})
    assert r.status_code == 400 and "isn't online" in r.json()["detail"]
    heartbeat(client, passed=False)
    assert put({"status": {"ai": "available"}, "confirm_public": True}).status_code == 400
    heartbeat(client)
    r = put({"status": {"ai": "available"}, "confirm_public": True})
    assert r.status_code == 200 and r.json()["statuses"]["ai"] == "available"
    w = client.get("/api/kiwi/admin").json()["worker"]
    assert w["price_chat_checks"]["tokens_distinct"] == "pass" and w["workers"][0]["security"]["checks"]["no_inbound_ports"] == "pass"


# --- the menu -----------------------------------------------------------------------------------------------------------------


def test_menu_has_services_and_vpn_and_dropped_commands_still_work(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "kiwi_services_mode", "preview", raising=False)
    cmds = [c for c, _ in bot.private_menu()]
    assert cmds == ["price", "chart", "signal", "alert", "markets", "predict", "stats", "passport", "aiwithdraw", "services", "vpn", "help"]
    from app.predictions import telegram as predictions

    assert "/leaderboard" in predictions.COMMANDS and "leaderboard" in [c for c, _ in bot.MENU_GROUP]
    t = KTG()
    run(bot.handle_command(db, t, OTHER, OTHER, "/services"))  # outside the preview: told it opens soon (no "I don't know")
    assert "opening soon" in t.last[2]


def test_fake_worker_cli_speaks_the_contract(client: TestClient, db: Session, tokens: None, preview: None, api: TGApi,  # noqa: F811
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """scripts/kiwi_fake_worker.py against the TestClient (its HTTP calls routed in-process): heartbeat, claim, multipart result."""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("kfw", Path(__file__).resolve().parents[1] / "scripts" / "kiwi_fake_worker.py")
    kfw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kfw)  # type: ignore[union-attr]

    def call(base: str, token: str, path: str, body: Any = None, multipart: Any = None, timeout: float = 40) -> tuple[int, Any]:
        h = {"Authorization": f"Bearer {token}"}
        if multipart is not None:
            r = client.post("/api/kiwi/worker" + path, headers={**h, "Content-Type": multipart[1]}, content=multipart[0])
        else:
            r = client.post("/api/kiwi/worker" + path, headers=h, json={**body, "wait": 0} if path == "/claim" else body)
        return r.status_code, (r.json() if r.content else None)

    monkeypatch.setattr(kfw, "call", call)
    assert kfw.main(["https://api.pricechat.live"]) == 2  # never production
    monkeypatch.setenv("KIWI_WORKER_TOKEN", CUST_TOK)
    owner_member(db)
    open_all(client)
    kfw.heartbeat("http://local", CUST_TOK, "fake-kiwi-1", KINDS)
    flows.start(OWNER_UID, "images")
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "a green square"))
    assert kfw.main(["http://local", "--once"]) == 0
    assert api.sent("sendPhoto") and db.scalar(select(KiwiJob.status)) == "done"
    w = client.get("/api/kiwi/admin").json()["worker"]["workers"][0]
    assert w["worker_id"] == "fake-kiwi-1" and "FAKE" in w["security"]["summary"]
