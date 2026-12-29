"""Community AI consent (2026-12-03, app/community/ai_consent.py): Telegram's terms allow AI processing of other people's group messages
only with each person's explicit consent, for that chat. These tests run WITHOUT the all_consented fixture: the real gate."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.routing import ModelRouter
from app.community import ai_consent
from app.community.ai_consent_purge import purge
from app.community.extraction import extract_memories
from app.community.opportunities import detect_opportunities
from app.community.processing import process_pending
from app.community.ranking import rank_opportunities
from app.community.search import CommunitySearch, MessageHit, SearchResults, evidence_text, parse_time_window
from app.community.summaries import generate_summary
from app.community.topics import name_topics
from app.community.tuning import CommunityTuning
from app.config.settings import Settings
from app.models.agent import AgentConfig
from app.models.ai_consent import TgAiConsent, TgAiConsentEvent
from app.models.community import CommunitySummary, CommunityTopic
from app.models.enums import MemoryLayer, MessageCategory, SummaryKind, TopicStatus, TopicTrend
from app.models.telegram import TelegramMessage, TelegramMessageVector, TelegramSource
from app.social.cross_signals import detect_cross_signals
from tests.conftest import FakeEmbedder, FakeProvider

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
TUNING = CommunityTuning()
CHAT, OTHER_CHAT = -100111, -100222
FUNDING = [
    "funding rates are spiking on bitcoin today",
    "bitcoin funding rates are spiking again",
    "why are funding rates spiking on bitcoin",
    "funding rates on bitcoin are spiking hard today",
    "funding rates on bitcoin keep spiking this week",
    "bitcoin funding rates spiking, longs are paying",
]


@pytest.fixture
def source(db: Session, agent_config: AgentConfig) -> TelegramSource:
    s = TelegramSource(chat_id=CHAT, display_name="Community")
    db.add(s)
    db.commit()
    return s


def add(db: Session, source: TelegramSource, texts: list[str], authors: list[int], start: datetime = NOW - timedelta(hours=2),
        chat_id: int | None = None) -> list[TelegramMessage]:
    base = int(db.scalar(select(TelegramMessage.message_id).order_by(TelegramMessage.message_id.desc()).limit(1)) or 0)
    rows = [TelegramMessage(source_id=source.id, chat_id=chat_id or source.chat_id, message_id=base + i + 1, author_id=a,
                            author_name=f"Person{a}", sent_at=start + timedelta(minutes=i), text=t)
            for i, (t, a) in enumerate(zip(texts, authors, strict=True))]
    db.add_all(rows)
    db.commit()
    return rows


def router(db: Session, provider: FakeProvider) -> ModelRouter:
    return ModelRouter(db, Settings(), provider)


def prompts(provider: FakeProvider) -> str:
    return "\n".join(m.content for msgs, _ in provider.calls for m in msgs)


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.answers: list[tuple[str, bool]] = []

    async def send_message(self, chat_id: int, text: str, buttons: Any = None, reply_to: int | None = None, silent: bool = False,
                           **_: Any) -> dict[str, Any]:
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons, "reply_to": reply_to})
        return {"message_id": 1}

    async def answer_callback(self, callback_id: str, text: str, alert: bool = False, url: str | None = None) -> None:
        self.answers.append((text, alert))


ON, OFF = SimpleNamespace(community_ai_consent="on"), SimpleNamespace(community_ai_consent="off")


# --- the gate ------------------------------------------------------------------------------------------------------------


def test_nobody_has_consent_by_default(db: Session, source: TelegramSource) -> None:
    rows = add(db, source, ["hello there everyone", "another message here"], [1, 2])
    assert ai_consent.allowed(db, rows) == []
    assert list(db.scalars(select(TelegramMessage).where(ai_consent.clause()))) == []
    assert not ai_consent.has_consent(db, CHAT, 1)


def test_consent_is_per_person_per_chat_and_from_the_moment_given(db: Session, source: TelegramSource) -> None:
    ai_consent.grant(db, CHAT, 1, "Person1", "button", now=NOW - timedelta(hours=1))
    db.commit()
    before = add(db, source, ["sent before agreeing"], [1], start=NOW - timedelta(hours=2))
    after = add(db, source, ["sent after agreeing", "someone else"], [1, 2], start=NOW - timedelta(minutes=30))
    elsewhere = add(db, source, ["same person, another chat"], [1], start=NOW - timedelta(minutes=10), chat_id=OTHER_CHAT)
    ok = ai_consent.allowed(db, [*before, *after, *elsewhere])
    assert [m.text for m in ok] == ["sent after agreeing"]
    in_sql = [m.text for m in db.scalars(select(TelegramMessage).where(ai_consent.clause()))]
    assert in_sql == ["sent after agreeing"]  # SQL and Python apply the same rule


def test_messages_without_a_person_are_never_eligible(db: Session, source: TelegramSource) -> None:
    rows = add(db, source, ["posted as the group"], [1])
    rows[0].author_id = None
    db.commit()
    assert ai_consent.allowed(db, rows) == []


def test_a_new_wording_version_needs_a_new_yes(db: Session, source: TelegramSource, monkeypatch: pytest.MonkeyPatch) -> None:
    ai_consent.grant(db, CHAT, 1, "Person1", "button", now=NOW - timedelta(hours=3))
    db.commit()
    rows = add(db, source, ["a message"], [1])
    assert ai_consent.allowed(db, rows)
    monkeypatch.setattr(ai_consent, "VERSION", "v2")
    assert ai_consent.allowed(db, rows) == []
    assert list(db.scalars(select(TelegramMessage).where(ai_consent.clause()))) == []


def test_grant_records_wording_version_and_time_and_withdrawal_is_immediate(db: Session, source: TelegramSource) -> None:
    ai_consent.grant(db, CHAT, 1, "Person1", "button", now=NOW - timedelta(hours=3))
    db.commit()
    rows = add(db, source, ["a message about funding rates today"], [1])
    db.add(TelegramMessageVector(message_id=rows[0].id, model="m", dimensions=1, vector=b"\x00\x00\x00\x00"))
    rows[0].topic_id = None
    db.commit()
    ev = db.scalar(select(TgAiConsentEvent))
    assert (ev.action, ev.version, ev.via, ev.chat_id, ev.user_id) == ("granted", ai_consent.VERSION, "button", CHAT, 1)
    assert ev.wording == ai_consent.WORDING and "this group" in ev.wording and ev.at is not None
    assert ai_consent.withdraw(db, CHAT, 1, "command") == 1
    db.commit()
    assert ai_consent.allowed(db, rows) == []
    assert db.scalar(select(TelegramMessageVector)) is None  # its AI data is deleted at once
    row = db.scalar(select(TgAiConsent))
    assert row.status == "withdrawn" and row.withdrawn_at is not None
    assert [e.action for e in db.scalars(select(TgAiConsentEvent).order_by(TgAiConsentEvent.id))] == ["granted", "withdrawn"]


def test_withdrawing_privately_withdraws_every_chat(db: Session, source: TelegramSource) -> None:
    ai_consent.grant(db, CHAT, 1, "P", "button")
    ai_consent.grant(db, OTHER_CHAT, 1, "P", "button")
    db.commit()
    assert ai_consent.withdraw(db, None, 1, "command") == 2
    assert not ai_consent.has_consent(db, CHAT, 1) and not ai_consent.has_consent(db, OTHER_CHAT, 1)


# --- the features: no AI on messages without consent -----------------------------------------------------------------------


async def test_processing_without_consent_uses_rules_only_and_embeds_nothing(db: Session, source: TelegramSource, fake_provider: FakeProvider) -> None:
    emb = FakeEmbedder(dims=512)
    rows = add(db, source, [*FUNDING, "gm", "what does price chat actually do?"], list(range(1, 9)))
    report = await process_pending(db, router(db, fake_provider), emb, TUNING)
    assert fake_provider.calls == [] and emb.calls == 0  # no model, no embedding
    assert report.processed == 8 and report.classifier == "rules"
    for m in rows:  # the non-AI labels and counters still work
        db.refresh(m)
        assert m.processed_at is not None and m.classified_by == "rules" and m.topic_id is None
    assert {m.text: m.category for m in rows}["gm"] == MessageCategory.NOISE
    assert {m.text: m.is_question for m in rows}["what does price chat actually do?"] is True
    assert db.scalar(select(TelegramMessageVector)) is None


async def test_processing_sends_only_consented_messages_to_the_model(db: Session, source: TelegramSource, fake_provider: FakeProvider) -> None:
    for a in (1, 2, 3, 4):
        ai_consent.grant(db, CHAT, a, f"P{a}", "button", now=NOW - timedelta(days=1))
    db.commit()
    emb = FakeEmbedder(dims=512)
    rows = add(db, source, [*FUNDING, "my secret plan nobody agreed to share"], [1, 2, 3, 4, 5, 6, 7])
    await process_pending(db, router(db, fake_provider), emb, TUNING)
    sent = prompts(fake_provider)
    assert fake_provider.calls and FUNDING[0] in sent and FUNDING[3] in sent
    assert FUNDING[4] not in sent and FUNDING[5] not in sent and "secret plan" not in sent
    vec_ids = set(db.scalars(select(TelegramMessageVector.message_id)))
    assert vec_ids == {m.id for m in rows[:4]}
    by = {m.text: m for m in rows}
    assert by["my secret plan nobody agreed to share"].classified_by == "rules"


async def test_summaries_read_only_consented_messages_and_are_marked(db: Session, source: TelegramSource, fake_provider: FakeProvider) -> None:
    add(db, source, FUNDING, [1, 2, 3, 4, 5, 6])
    assert await generate_summary(db, router(db, fake_provider), TUNING, SummaryKind.RECENT, NOW - timedelta(hours=6), NOW, source=source) is None
    assert fake_provider.calls == []
    for a in (1, 2, 3, 4, 5):
        ai_consent.grant(db, CHAT, a, f"P{a}", "button", now=NOW - timedelta(days=1))
    db.commit()
    s = await generate_summary(db, router(db, fake_provider), TUNING, SummaryKind.RECENT, NOW - timedelta(hours=6), NOW, source=source)
    assert s is not None and s.message_count == 5 and ai_consent.gated_summary(s)
    assert FUNDING[5] not in prompts(fake_provider)


async def test_topic_naming_skips_topics_nobody_consented_to(db: Session, source: TelegramSource, fake_provider: FakeProvider) -> None:
    t = CommunityTopic(name="funding / rates", status=TopicStatus.ACTIVE, first_seen_at=NOW, last_seen_at=NOW, needs_naming=True)
    db.add(t)
    db.commit()
    for m in add(db, source, FUNDING[:3], [1, 2, 3]):
        m.topic_id = t.id
    db.commit()
    assert await name_topics(db, router(db, fake_provider)) == 0
    assert fake_provider.calls == [] and t.name == "funding / rates" and t.needs_naming is False


def test_search_never_shows_a_model_unconsented_messages_or_old_summaries(db: Session, source: TelegramSource) -> None:
    ai_consent.grant(db, CHAT, 1, "P1", "button", now=NOW - timedelta(days=1))
    db.commit()
    yes, no = add(db, source, ["consented words about funding", "private words about funding"], [1, 2])
    old = CommunitySummary(kind=SummaryKind.RECENT, source_id=source.id, period_start=NOW - timedelta(hours=6), period_end=NOW,
                           headline="made before the gate", body="", data={"overview": "x"}, message_count=2, participant_count=2,
                           provider="fake", model="m", generated_at=NOW, duration_ms=1.0)
    db.add(old)
    db.commit()
    res = SearchResults("funding", parse_time_window("funding", NOW), messages=[MessageHit(yes, 1.0, "k"), MessageHit(no, 1.0, "k")],
                        summaries=[old])
    ok = {m.id for m in ai_consent.allowed(db, [yes, no])}
    for h in res.messages:
        h.ai_ok = h.message.id in ok
    text, ids = evidence_text(res)
    assert "consented words" in text and "private words" not in text and "made before the gate" not in text
    assert ids == {f"m{yes.id}"}


async def test_search_marks_hits_through_the_gate(db: Session, source: TelegramSource, agent_config: AgentConfig) -> None:
    ai_consent.grant(db, CHAT, 1, "P1", "button", now=NOW - timedelta(days=1))
    db.commit()
    add(db, source, ["consented words about funding", "private words about funding"], [1, 2])
    res = await CommunitySearch(db, agent_config.id, None).search("funding", now=NOW)
    assert {h.message.text: h.ai_ok for h in res.messages} == {"consented words about funding": True, "private words about funding": False}


# --- chat-derived data outside its chat: off by default (COMMUNITY_AI_REUSE) ---------------------------------------------------


def test_reuse_is_off_by_default() -> None:
    assert Settings().community_ai_reuse == "off" and Settings().community_ai_consent == "off"
    assert ai_consent.reuse_on(Settings()) is False


async def test_reuse_features_make_no_model_call_while_off(db: Session, source: TelegramSource, fake_provider: FakeProvider,
                                                           agent_config: AgentConfig) -> None:
    for a in range(1, 7):
        ai_consent.grant(db, CHAT, a, f"P{a}", "button", now=NOW - timedelta(days=1))
    db.commit()
    add(db, source, FUNDING, [1, 2, 3, 4, 5, 6])
    s = await generate_summary(db, router(db, fake_provider), TUNING, SummaryKind.RECENT, NOW - timedelta(hours=6), NOW, source=source)
    assert s is not None
    db.add(CommunityTopic(name="funding", status=TopicStatus.ACTIVE, first_seen_at=NOW, last_seen_at=NOW, trend=TopicTrend.RISING,
                          importance=0.9, count_24h=10, centroid=b"\x00" * 16, embedding_model="fake-embed"))
    db.commit()
    fake_provider.calls.clear()
    emb = FakeEmbedder()
    assert (await extract_memories(db, router(db, fake_provider), agent_config.id, emb)).created == 0
    assert (await detect_opportunities(db, router(db, fake_provider), agent_config.id, TUNING, now=NOW)).evaluated == 0
    assert await rank_opportunities(db, agent_config.id, emb, NOW) == 0
    assert (await detect_cross_signals(db, router(db, fake_provider), "fake-embed")).topics_checked == 0
    assert fake_provider.calls == [] and emb.calls == 0

    from app.terminal import findings

    assert findings.radar(db, NOW) == 0  # members' topics and questions stay out of the Terminal / Radar


def test_agent_recall_leaves_out_memories_learned_from_chats_while_reuse_is_off() -> None:
    from app.memory.store import APPROVED_ONLY
    from app.services.agent_service import _without_community

    f = _without_community(APPROVED_ONLY)
    assert f is not None and MemoryLayer.COMMUNITY not in (f.layers or ()) and f.review_statuses == APPROVED_ONLY.review_statuses


# --- Telegram: /aiconsent, /aiwithdraw, the Allow button --------------------------------------------------------------------


def test_commands_are_ours_only_when_they_should_be() -> None:
    assert not ai_consent.is_ours("/aiconsent", OFF)  # nobody is asked until the owner turns it on
    assert ai_consent.is_ours("/aiconsent@pricechatbot", ON)
    assert ai_consent.is_ours("/aiwithdraw", OFF) and ai_consent.is_ours("/aiwithdraw", ON)  # a "no" never depends on a setting
    assert not ai_consent.is_ours("/price btc", ON) and not ai_consent.is_ours("", ON)


async def test_aiconsent_shows_the_exact_wording_and_only_the_sender_can_allow(db: Session, source: TelegramSource) -> None:
    bot = FakeBot()
    await ai_consent.handle_command(db, bot, ON, CHAT, 7, "/aiconsent", True, 55, "Seven")
    msg = bot.sent[-1]
    assert ai_consent.WORDING in msg["text"] and ai_consent.VERSION in msg["text"] and msg["reply_to"] == 55
    allow = msg["buttons"][0][0]
    assert "Allow Price Chat AI to read my messages in this group" in allow["text"] and allow["callback_data"] == "aic:y:7"
    assert db.scalar(select(TgAiConsent)) is None  # asking records nothing

    cq = {"id": "c1", "data": "aic:y:7", "from": {"id": 8, "first_name": "Eight"}, "message": {"chat": {"id": CHAT}}}
    await ai_consent.handle_callback(db, bot, ON, cq)
    assert db.scalar(select(TgAiConsent)) is None and bot.answers[-1][1] is True  # someone else's tap changes nothing

    await ai_consent.handle_callback(db, bot, ON, {**cq, "data": "aic:n:7", "from": {"id": 7}})
    assert db.scalar(select(TgAiConsent)) is None  # "No thanks" records nothing

    await ai_consent.handle_callback(db, bot, ON, {**cq, "from": {"id": 7, "first_name": "Seven"}})
    assert ai_consent.has_consent(db, CHAT, 7) and not ai_consent.has_consent(db, OTHER_CHAT, 7)
    assert db.scalar(select(TgAiConsentEvent)).wording == ai_consent.WORDING


async def test_the_button_records_nothing_while_collection_is_off(db: Session, source: TelegramSource) -> None:
    bot = FakeBot()
    cq = {"id": "c1", "data": "aic:y:7", "from": {"id": 7}, "message": {"chat": {"id": CHAT}}}
    await ai_consent.handle_callback(db, bot, OFF, cq)
    assert db.scalar(select(TgAiConsent)) is None


async def test_aiconsent_in_private_points_to_the_group_and_aiwithdraw_always_answers(db: Session, source: TelegramSource) -> None:
    bot = FakeBot()
    await ai_consent.handle_command(db, bot, ON, 7, 7, "/aiconsent", False, None, "Seven")
    assert "per group" in bot.sent[-1]["text"] and db.scalar(select(TgAiConsent)) is None
    ai_consent.grant(db, CHAT, 7, "Seven", "button")
    db.commit()
    await ai_consent.handle_command(db, bot, OFF, CHAT, 7, "/aiwithdraw", True, 9, "Seven")
    assert "no longer reads your messages in this group" in bot.sent[-1]["text"]
    assert not ai_consent.has_consent(db, CHAT, 7)


# --- the one-off clean-up of AI data made before the gate -----------------------------------------------------------------------


def test_purge_counts_by_default_and_clears_only_unconsented_ai_data(db: Session, source: TelegramSource) -> None:
    ai_consent.grant(db, CHAT, 1, "P1", "button", now=NOW - timedelta(days=1))
    db.commit()
    yes, no = add(db, source, ["consented", "not consented"], [1, 2])
    for m in (yes, no):
        db.add(TelegramMessageVector(message_id=m.id, model="m", dimensions=1, vector=b"\x00\x00\x00\x00"))
    db.commit()
    dry = purge(db)
    assert dry["applied"] is False and dry["vectors"] == 1
    assert len(list(db.scalars(select(TelegramMessageVector)))) == 2  # a dry run changes nothing
    purge(db, apply=True)
    assert list(db.scalars(select(TelegramMessageVector.message_id))) == [yes.id]
    assert len(list(db.scalars(select(TelegramMessage)))) == 2  # raw messages (counters, XP) are untouched
