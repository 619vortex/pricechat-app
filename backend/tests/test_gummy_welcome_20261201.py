"""GUMMY Welcome (owner, 2026-12-01): 100 GUMMY for a new Kiwi Passport, the same one-time claim for existing members.
TEST FIXTURES: made-up members, Telegram messages, wallets (keys generated here) and a fake Solana RPC. Nothing is sent anywhere."""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.members import gummy_welcome as gw
from app.members import rewards, service, solana
from app.members.rewards import RewardError
from app.models.gummy_welcome import GwEvent, GwOptOut, SolWallet
from app.models.members import Member
from app.models.reconnect import KrOptOut
from app.models.rewards import RewardClaim
from app.models.telegram import TelegramMessage, TelegramSource, TgStrike
from app.models.tradingos import TsAutoDelete

CHAT = -100777
OFF, PREVIEW, LIVE = (SimpleNamespace(gummy_welcome_mode=m) for m in ("off", "preview", "live"))
TREASURY = solana.b58encode(b"\x07" * 32)


class Bot:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.answers: list[tuple[str, str]] = []
        self.deleted: list[tuple[int, int]] = []

    async def send_message(self, chat_id: Any, text: str, buttons: Any = None, html: bool = False, reply_to: Any = None, **_: Any) -> dict[str, Any]:
        self.sent.append({"kind": "msg", "chat": chat_id, "text": text, "buttons": buttons, "reply_to": reply_to})
        return {"message_id": 500 + len(self.sent)}

    async def send_photo(self, chat_id: Any, png: bytes, caption: str, buttons: Any = None, reply_to: Any = None, html: bool = False, **_: Any) -> dict[str, Any]:
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        self.sent.append({"kind": "photo", "chat": chat_id, "text": caption, "buttons": buttons, "reply_to": reply_to})
        return {"message_id": 500 + len(self.sent)}

    async def answer_callback(self, cid: str, text: str, alert: bool = False) -> None:
        self.answers.append((cid, text))

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        self.deleted.append((chat_id, message_id))


_mid = iter(range(1, 10_000_000))


def group(db: Session) -> TelegramSource:
    src = TelegramSource(chat_id=CHAT, display_name="Price Chat", username="thepricechat", chat_type="supergroup")
    db.add(src)
    db.flush()
    return src


def history(db: Session, src: TelegramSource, uid: int, n: int = 6, days_ago: int = 20) -> None:
    """n distinct meaningful messages, one a day, the oldest `days_ago` days back."""
    for i in range(n):
        db.add(TelegramMessage(source_id=src.id, chat_id=CHAT, message_id=next(_mid), author_id=uid, author_name="Ann", author_is_bot=False,
                               sent_at=utcnow() - timedelta(days=days_ago - i), text=f"I think SOL holds the 140 level this week, take {i}"))
    db.flush()


def member(db: Session, tg: int | None = None, created_days_ago: int = 0) -> Member:
    m = service.create_member(db)
    if tg is not None:
        service.link_identity(db, m, "telegram", str(tg), "ann", "Ann")
    m.created_at = utcnow() - timedelta(days=created_days_ago)
    db.commit()
    return m


def keypair() -> tuple[Ed25519PrivateKey, str]:
    k = Ed25519PrivateKey.generate()
    return k, solana.b58encode(k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))


def verify_wallet(db: Session, m: Member) -> str:
    k, addr = keypair()
    ch = gw.wallet_challenge(db, m, addr)
    gw.wallet_verify(db, m, ch.id, base64.b64encode(k.sign(ch.message.encode())).decode())
    return addr


def rpc(balance: float) -> httpx.MockTransport:
    def handle(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if body["method"] == "getBalance":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"value": 10**9}})
        assert body["method"] == "getTokenAccountsByOwner" and body["params"][1] == {"mint": gw.MINT}
        acc = {"account": {"data": {"parsed": {"info": {"tokenAmount": {"uiAmount": balance}}}}}}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"value": [acc]}})
    return httpx.MockTransport(handle)


def fund_and_activate(db: Session, budget: int = 10, balance: float = 5000) -> None:
    gw.update_config(db, {"budget": budget, "treasury": TREASURY, "auto_pay": 0})  # manual payouts (automatic ones: test_gummy_welcome_payouts)
    gw.check_treasury(db, rpc(balance))
    gw.activate(db, LIVE, "test", "ACTIVATE")


# --- the message --------------------------------------------------------------------------------------------------------------


def test_the_card_uses_the_owners_exact_wording_and_button() -> None:
    assert gw.card_text(100) == ("🎁 <b>Your Passport is waiting!</b>\n\n🟢 <b>+100 GUMMY</b>\n\n"
                                 "You've been part of Price Chat, but you haven't claimed your Passport yet.\n\n"
                                 "Create your free Price Chat Passport and claim 100 real GUMMY tokens.")
    assert gw.buttons(100, "https://x")[0][0] == {"text": "Claim my Passport & 100 GUMMY", "url": "https://x"}
    assert gw.card_png(100)[:8] == b"\x89PNG\r\n\x1a\n"
    assert gw.landing_url("group") == "https://pricechat.live/join?via=telegram&offer=gummy&src=group"


# --- Solana -------------------------------------------------------------------------------------------------------------------


def test_base58_and_ed25519() -> None:
    for raw in (b"\x00\x00abc", b"\xff" * 32, b"\x00" * 32):
        assert solana.b58decode(solana.b58encode(raw)) == raw
    assert solana.is_address(gw.MINT) and not solana.is_address("0xabc") and not solana.is_address("O" * 44)
    k, addr = keypair()
    assert solana.verify(addr, "hi", k.sign(b"hi")) and not solana.verify(addr, "hi!", k.sign(b"hi"))
    assert solana.is_tx_signature(solana.b58encode(b"\x01" * 64)) and not solana.is_tx_signature(addr)


def test_wallet_proof_one_wallet_one_passport(db: Session) -> None:
    a, b = member(db), member(db)
    k, addr = keypair()
    ch = gw.wallet_challenge(db, a, addr)
    with pytest.raises(RewardError, match="doesn't match"):
        gw.wallet_verify(db, a, ch.id, base64.b64encode(keypair()[0].sign(ch.message.encode())).decode())
    gw.wallet_verify(db, a, ch.id, base64.b64encode(k.sign(ch.message.encode())).decode())
    with pytest.raises(RewardError, match="expired"):  # single use
        gw.wallet_verify(db, a, ch.id, base64.b64encode(k.sign(ch.message.encode())).decode())
    with pytest.raises(RewardError, match="another Passport"):
        gw.wallet_challenge(db, b, addr)
    assert db.scalar(select(SolWallet.address).where(SolWallet.member_id == a.id)) == addr


# --- eligibility --------------------------------------------------------------------------------------------------------------


def test_eligibility_paths_and_reasons(db: Session) -> None:
    src = group(db)
    gw.config(db)  # the campaign starts now: Passports made before it are "existing"
    history(db, src, 11)
    assert gw.eligibility(db, member(db, tg=11))["path"] == "telegram"
    history(db, src, 12, n=2)
    e = gw.eligibility(db, member(db, tg=12))
    assert not e["ok"] and "2 of 5 messages" in e["reasons"][0] and e["progress"]["messages"] == 2
    history(db, src, 13, n=6, days_ago=3)  # enough messages but the account is new to the group
    assert any("7 days old" in r for r in gw.eligibility(db, member(db, tg=13))["reasons"])
    no_tg = member(db)
    assert "Link your Telegram" in gw.eligibility(db, no_tg)["reasons"][0]
    old = member(db, created_days_ago=60)
    old.rank_score = 10**6  # well past Kiwi Rank 2
    db.commit()
    assert gw.eligibility(db, old)["path"] == "existing"
    history(db, src, 14)
    banned = member(db, tg=14)
    db.add(TgStrike(chat_id=CHAT, user_id=14, by="auto", permanent=True))
    db.commit()
    assert not gw.eligibility(db, banned)["ok"]
    sus = member(db, tg=11 + 100)
    sus.xp_suspended = True
    assert not gw.eligibility(db, sus)["ok"]


# --- claims -------------------------------------------------------------------------------------------------------------------


def test_claims_stay_closed_until_activated_then_one_per_member_and_wallet(db: Session) -> None:
    src = group(db)
    history(db, src, 21)
    m = member(db, tg=21)
    assert gw.status(db, OFF, m)["visible"] is False
    assert gw.status(db, PREVIEW, m)["visible"] is False and gw.status(db, PREVIEW, m, admin_view=True)["visible"] is True
    assert gw.status(db, LIVE, m)["state"] == "need_wallet"
    addr = verify_wallet(db, m)
    assert gw.status(db, LIVE, m)["state"] == "reserved"
    with pytest.raises(RewardError, match="reserved"):
        gw.claim(db, LIVE, m)
    with pytest.raises(RewardError, match="Not ready"):
        gw.activate(db, LIVE, "test", "ACTIVATE")  # no budget / treasury yet
    gw.update_config(db, {"budget": 10, "treasury": TREASURY, "auto_pay": 0})
    gw.check_treasury(db, rpc(999))  # 999 < 10 x 100
    with pytest.raises(RewardError, match="Treasury funded"):
        gw.activate(db, LIVE, "test", "ACTIVATE")
    gw.check_treasury(db, rpc(1000))
    with pytest.raises(RewardError, match="Type ACTIVATE"):
        gw.activate(db, LIVE, "test", "yes")
    gw.activate(db, LIVE, "test", "ACTIVATE")
    with pytest.raises(RewardError, match="Deactivate"):
        gw.update_config(db, {"amount": 500})
    assert gw.status(db, LIVE, m)["state"] == "ready"
    c = gw.claim(db, LIVE, m)
    assert (c.status, c.wallet, c.reward_key) == ("PENDING", addr, "gummy_welcome")
    assert gw.status(db, LIVE, m)["state"] == "pending"
    with pytest.raises(RewardError, match="already"):
        gw.claim(db, LIVE, m)
    with pytest.raises(RewardError, match="already in"):
        gw.wallet_challenge(db, m, keypair()[1])  # the wallet can't change once claimed
    flags = db.scalar(select(GwEvent).where(GwEvent.kind == "claim")).details["flags"]
    assert "passport_new" in flags and "wallet_just_verified" in flags


def test_budget_runs_out_and_admin_decisions_recheck(db: Session) -> None:
    src = group(db)
    for uid in (31, 32):
        history(db, src, uid)
    a, b = member(db, tg=31), member(db, tg=32)
    verify_wallet(db, a)
    verify_wallet(db, b)
    fund_and_activate(db, budget=1)
    c = gw.claim(db, LIVE, a)
    with pytest.raises(RewardError, match="taken"):
        gw.claim(db, LIVE, b)
    with pytest.raises(RewardError, match="can't be"):
        rewards.decide(db, c.public_id, "fulfill", "admin")  # not approved yet: refused by the transition first
    rewards.decide(db, c.public_id, "approve", "admin")
    with pytest.raises(RewardError, match="transaction signature"):
        rewards.decide(db, c.public_id, "fulfill", "admin", reference="paid")
    tx = solana.b58encode(b"\x05" * 64)
    done = rewards.decide(db, c.public_id, "fulfill", "admin", reference=tx)
    assert done.status == "FULFILLED"
    st = gw.status(db, LIVE, a)
    assert st["state"] == "sent" and st["claim"]["explorer"] == gw.EXPLORER + tx
    assert {e.kind for e in db.scalars(select(GwEvent))} >= {"wallet", "claim", "approved", "sent"}


def test_approve_is_refused_after_deactivation(db: Session) -> None:
    src = group(db)
    history(db, src, 41)
    m = member(db, tg=41)
    verify_wallet(db, m)
    fund_and_activate(db)
    c = gw.claim(db, LIVE, m)
    gw.deactivate(db, "admin")
    with pytest.raises(RewardError, match="Activate"):
        rewards.decide(db, c.public_id, "approve", "admin")


# --- prompts ------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def community(db: Session, monkeypatch: pytest.MonkeyPatch) -> TelegramSource:
    from app.community import reconnect

    src = group(db)
    monkeypatch.setattr(reconnect, "community_ids", lambda _db: (CHAT, {CHAT}))
    return src


def say(db: Session, bot: Bot, settings: Any, uid: int, text: str = "BTC dominance keeps rising this month") -> str | None:
    return asyncio.run(gw.on_group_message(db, bot, settings, CHAT, uid, next(_mid), text))


def test_group_invite_goes_only_to_real_community_members_without_a_passport(db: Session, community: TelegramSource) -> None:
    bot = Bot()
    history(db, community, 51, n=2)
    assert say(db, bot, LIVE, 51) is None  # not enough history: never invited
    history(db, community, 52)
    member(db, tg=52)
    assert say(db, bot, LIVE, 52) is None  # already has a Passport
    history(db, community, 53)
    assert say(db, bot, LIVE, 53, "gm") is None  # not a meaningful message
    assert say(db, bot, OFF, 53) is None
    assert say(db, bot, LIVE, 53) == "prompt_group"
    p = bot.sent[-1]
    assert p["kind"] == "photo" and p["text"] == gw.card_text(100) and p["reply_to"]
    assert p["buttons"][0][0]["text"] == "Claim my Passport & 100 GUMMY" and "/api/members/gw/go?src=group&e=" in p["buttons"][0][0]["url"]
    assert p["buttons"][1][0]["callback_data"] == "gw:no:53"
    assert db.scalar(select(TsAutoDelete).where(TsAutoDelete.chat_id == CHAT)) is not None  # cleaned up after 10 minutes


def test_group_limits_gap_daily_cap_cooldown_and_optouts(db: Session, community: TelegramSource) -> None:
    bot = Bot()
    for uid in (61, 62, 63, 64):
        history(db, community, uid)
    assert say(db, bot, LIVE, 61) == "prompt_group"
    assert say(db, bot, LIVE, 62) is None  # one per group_gap_hours
    assert gw.may_prompt(db, LIVE, 62, "group", CHAT, utcnow()) == "group gap"
    later = utcnow() + timedelta(hours=5)
    assert gw.may_prompt(db, LIVE, 62, "group", CHAT, later) is None
    assert gw.may_prompt(db, LIVE, 61, "group", CHAT, later) == "user cooldown"
    gw.kiwi_reply(db, LIVE, 62, "kiwi")  # 62 asked for the card itself: that counts as invited
    assert gw.may_prompt(db, LIVE, 62, "group", CHAT, later) == "user cooldown"
    db.query(GwEvent).filter(GwEvent.kind == "card").delete()
    db.commit()
    db.add(GwOptOut(tg_user_id=63, at=utcnow()))
    db.add(KrOptOut(user_id=64, via="button"))  # Kiwi Reconnect's "Don't tag me" counts too
    db.commit()
    assert gw.may_prompt(db, LIVE, 63, "group", CHAT, later) == "opted out"
    assert gw.may_prompt(db, LIVE, 64, "group", CHAT, later) == "opted out"
    gw.update_config(db, {"group_daily_cap": 1})
    assert gw.may_prompt(db, LIVE, 62, "group", CHAT, utcnow() + timedelta(hours=5)) == "group daily cap"


def test_private_invite_only_after_their_own_command_and_weekly(db: Session, community: TelegramSource) -> None:
    bot = Bot()
    history(db, community, 71)
    assert asyncio.run(gw.after_command(db, bot, LIVE, 71, 71, False, 9, "/price")) == "prompt_dm"
    assert asyncio.run(gw.after_command(db, bot, LIVE, 71, 71, False, 10, "/price")) is None  # dm_cooldown_days
    assert bot.sent[-1]["buttons"] == [[{"text": "Claim my Passport & 100 GUMMY", "url": bot.sent[-1]["buttons"][0][0]["url"]}]]  # no opt-out row in DMs
    assert asyncio.run(gw.after_command(db, bot, LIVE, 72, 72, False, 1, "/kiwi")) is None  # /kiwi answers itself


def test_preview_logs_shadow_invites_and_posts_nothing(db: Session, community: TelegramSource) -> None:
    bot = Bot()
    history(db, community, 81)
    assert say(db, bot, PREVIEW, 81) == "prompt_shadow"
    assert bot.sent == [] and gw.funnel(db)["prompts_shadow"] == 1


def test_not_interested_only_for_the_invited_person(db: Session) -> None:
    bot = Bot()
    cq = {"id": "c1", "data": "gw:no:91", "from": {"id": 92}, "message": {"message_id": 5, "chat": {"id": CHAT}}}
    asyncio.run(gw.handle_callback(db, bot, cq))
    assert db.scalar(select(GwOptOut)) is None and "someone else" in bot.answers[-1][1]
    asyncio.run(gw.handle_callback(db, bot, {**cq, "from": {"id": 91}}))
    assert db.scalar(select(GwOptOut.tg_user_id)) == 91 and bot.deleted == [(CHAT, 5)]


# --- /kiwi, attribution, tracking ---------------------------------------------------------------------------------------------


def test_kiwi_command_card_status_and_off(db: Session, community: TelegramSource) -> None:
    text, btns, png = gw.kiwi_reply(db, LIVE, 101, "kiwi")
    assert text == gw.card_text(100) and png and btns[0][0]["text"] == "Claim my Passport & 100 GUMMY"
    text, _, png = gw.kiwi_reply(db, OFF, 101, "kiwi")
    assert png is None and "GUMMY" not in text
    history(db, community, 102)
    m = member(db, tg=102)
    text, btns, png = gw.kiwi_reply(db, LIVE, 102, "passport")
    assert png is None and f"@{m.username}" in text and "Connect a Solana wallet" in text and btns[0][0]["url"].endswith("/earn#gummy-welcome")


def test_registration_is_attributed_to_the_invite(db: Session, community: TelegramSource, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gw, "mode", lambda settings=None: "live")
    history(db, community, 111)
    assert say(db, Bot(), LIVE, 111) == "prompt_group"
    e = db.scalar(select(GwEvent).where(GwEvent.kind == "prompt_group"))
    assert gw.click(db, "group", e.id) == gw.landing_url("group")
    service.sign_in_with(db, {"platform": "telegram", "id": "111", "username": "ann"}, "login", None)
    reg = db.scalar(select(GwEvent).where(GwEvent.kind == "registered"))
    assert reg is not None and reg.tg_user_id == 111 and reg.member_id
    f = gw.funnel(db)
    assert (f["prompted_users"], f["clicks"], f["registered"], f["conversion_pct"]) == (1, 1, 1, 100.0)


def test_normal_xp_is_untouched(db: Session, community: TelegramSource) -> None:
    from app.models.members import ReputationEvent

    history(db, community, 121)
    m = member(db, tg=121)
    before = (len(db.scalars(select(ReputationEvent).where(ReputationEvent.member_id == m.id)).all()), m.xp_total, m.rank_score)
    verify_wallet(db, m)
    fund_and_activate(db)
    gw.claim(db, LIVE, m)
    db.refresh(m)
    assert (len(db.scalars(select(ReputationEvent).where(ReputationEvent.member_id == m.id)).all()), m.xp_total, m.rank_score) == before


# --- API ----------------------------------------------------------------------------------------------------------------------


def test_api_member_flow_and_tracked_link(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.settings import get_settings

    monkeypatch.setattr(get_settings(), "gummy_welcome_mode", "live")
    src = group(db)
    history(db, src, 131)
    m = member(db, tg=131)
    assert client.get("/api/members/gummy-welcome").json()["state"] == "sign_in"
    client.cookies.set("pc_session", service.new_session(db, m, 7))
    assert client.get("/api/members/gummy-welcome").json()["state"] == "need_wallet"
    k, addr = keypair()
    ch = client.post("/api/members/gummy-welcome/wallet/challenge", json={"address": addr}).json()
    sig = base64.b64encode(k.sign(ch["message"].encode())).decode()
    st = client.post("/api/members/gummy-welcome/wallet/verify", json={"challenge_id": ch["challenge_id"], "signature": sig}).json()
    assert st["state"] == "reserved" and st["wallet"]["address"] == addr
    r = client.post("/api/members/gummy-welcome/claim")
    assert r.status_code == 409 and "reserved" in r.json()["detail"]
    r = client.get("/api/members/gw/go?src=dm", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == gw.landing_url("dm")
    monkeypatch.setattr(get_settings(), "gummy_welcome_mode", "off")
    assert client.get("/api/members/gummy-welcome").json()["visible"] is False
    assert client.post("/api/members/gummy-welcome/claim").status_code == 404


@pytest.mark.asyncio
async def test_through_the_bot_loop_start_link_group_message_and_kiwi(db: Session, fake_telegram: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.community import reconnect
    from app.config.settings import get_settings
    from app.telegram.ingestion import TelegramIngestor
    from app.telegram.state import TelegramRuntime
    from app.telegram.client import TelegramBotClient
    from tests.test_telegram import _client

    photos: list[dict[str, Any]] = []

    async def send_photo(self: Any, chat_id: Any, png: bytes, caption: str, buttons: Any = None, reply_to: Any = None, **_: Any) -> dict[str, Any]:
        photos.append({"chat": chat_id, "caption": caption, "reply_to": reply_to})
        return {"message_id": 700 + len(photos), "chat": {"id": chat_id}}

    monkeypatch.setattr(TelegramBotClient, "send_photo", send_photo)
    monkeypatch.setattr(get_settings(), "gummy_welcome_mode", "live")
    monkeypatch.setattr(reconnect, "community_ids", lambda _db: (CHAT, {CHAT}))
    src = group(db)
    history(db, src, 141)
    history(db, src, 143)
    db.commit()
    fake_telegram.add_chat(141, "Ann", "private")
    fake_telegram.message(141, "/start gw", user_id=141, name="Ann")
    fake_telegram.message(CHAT, "ETH funding flipped negative on most venues today", user_id=141, name="Ann")  # just saw the card: no invite
    fake_telegram.message(CHAT, "SOL ETF flows were strong again this week", user_id=143, name="Cy")
    fake_telegram.message(CHAT, "/kiwi", user_id=142, name="Bob")
    await TelegramIngestor(db, _client(fake_telegram), TelegramRuntime(configured=True)).sync()
    assert len(photos) == 3, photos  # the /start gw card for Ann, one group invite for Cy, /kiwi for Bob (no Passport)
    assert [p["chat"] for p in photos].count(CHAT) == 2 and photos[0]["chat"] == 141
    assert all(p["caption"] == gw.card_text(100) for p in photos)
    kinds = sorted(e.kind for e in db.scalars(select(GwEvent)))
    assert kinds.count("card") == 2 and kinds.count("prompt_group") == 1
    assert db.scalar(select(TelegramMessage).where(TelegramMessage.text == "/start gw")) is None
