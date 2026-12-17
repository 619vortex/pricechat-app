"""Terminal market-first (owner, 2026-11-29): the market lane (verified Hyperliquid moves, lines from each market's own history, two readings,
duplicates, independent pauses, majors never held by quotas, Telegram only), statistics waiting for approval, and the news side of the
Telegram lane (market link required, round-ups refused, 7-day repeats, one branded format, no link previews, X untouched).
MADE-UP prices; headlines are the channel's real ones from Nov 20-29 2026 (tests/: the audit)."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models.newsdesk import NdEvent, NdSettings, NdTelegramPost
from app.newsdesk import events, marketlane as ml, tgformat
from app.newsdesk import telegram as lane

UTC = timezone.utc
TUE = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)  # Tuesday 10:00 New York: every market open


class FakeReader:
    """Hyperliquid, faked: `now_px` per coin (oracle = mark unless `gap`), history flat at `base` with small wiggles, so the lines are
    the class floors (too little history) unless `history_days` is set."""

    def __init__(self, base: dict[str, float], now_px: dict[str, float], second: dict[str, float] | None = None, gap: dict[str, float] | None = None,
                 daily: dict[str, list[float]] | None = None, now: datetime | None = None) -> None:
        self.base, self.now_px, self.second, self.gap, self.daily = base, now_px, second, gap or {}, daily or {}
        self.now = now  # with `now`: the last 2 hours of candles already show the new price (the move happened earlier in the day)
        self.calls = 0

    def ctxs(self) -> dict[str, dict[str, float]]:
        self.calls += 1
        px = dict(self.base)
        px.update(self.now_px if self.calls == 1 or self.second is None else self.second)
        return {c: {"oracle": v, "mark": v * (1 + self.gap.get(c, 0.0))} for c, v in px.items()}

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        if interval == "1d" and coin in self.daily:
            out, t = [], start.replace(hour=0, minute=0, second=0, microsecond=0)
            for c in self.daily[coin]:
                out.append({"t": int(t.timestamp() * 1000), "T": int((t + timedelta(days=1)).timestamp() * 1000) - 1, "c": c, "o": c, "n": 100})
                t += timedelta(days=1)
            return out
        step = {"5m": 300, "1h": 3600, "4h": 14400, "1d": 86400}[interval]
        b = self.base.get(coin)
        if b is None:
            return []
        out, t = [], int(start.timestamp()) // step * step
        while t + step <= end.timestamp() + 1 and len(out) < 30:
            c = self.now_px.get(coin, b) if self.now is not None and t + step >= self.now.timestamp() - 7200 else b
            out.append({"t": t * 1000, "T": (t + step) * 1000 - 1, "c": c, "o": c, "n": 10})
            t += step
        return out


class Bot:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_photo(self, chat: Any, png: bytes, caption: str = "", **kw: Any) -> dict[str, Any]:
        assert png[:4] == b"\x89PNG"
        self.sent.append({"chat": chat, "caption": caption, **kw})
        return {"message_id": 900 + len(self.sent), "chat": {"id": -100123}}

    async def send_message(self, chat: Any, text: str, **kw: Any) -> dict[str, Any]:
        self.sent.append({"chat": chat, "caption": text, **kw})
        return {"message_id": 900 + len(self.sent), "chat": {"id": -100123}}


async def _nosleep(_: float) -> None:
    return None


@pytest.fixture
def preview(db: Session, monkeypatch: pytest.MonkeyPatch) -> Any:
    s = get_settings()
    monkeypatch.setattr(s, "terminal_market_first", "preview")
    from app import alerts

    monkeypatch.setattr(alerts, "owner_chat", lambda db: "6359691272")
    return s


# --- market hours and lines -------------------------------------------------------------------------------------------------------------


def test_market_hours_follow_each_market() -> None:
    spx, gold, eur, btc = ml.INSTRUMENTS["SPX"], ml.INSTRUMENTS["GOLD"], ml.INSTRUMENTS["EURUSD"], ml.INSTRUMENTS["BTC"]
    assert ml.is_open(spx, TUE) and not ml.is_open(spx, TUE.replace(hour=14, minute=33))  # 9:33 ET: the open's own auction first
    assert not ml.is_open(spx, datetime(2026, 11, 26, 16, 0, tzinfo=UTC))  # Thanksgiving
    assert not ml.is_open(gold, datetime(2026, 12, 1, 22, 30, tzinfo=UTC))  # 17:30 ET: the futures break
    assert not ml.is_open(gold, datetime(2026, 12, 5, 12, 0, tzinfo=UTC)) and not ml.is_open(eur, datetime(2026, 12, 6, 21, 30, tzinfo=UTC))
    assert ml.is_open(eur, datetime(2026, 12, 6, 22, 30, tzinfo=UTC))  # Sunday 17:30 ET: currencies reopen at 17:00
    assert ml.is_open(btc, datetime(2026, 12, 5, 12, 0, tzinfo=UTC))
    # a 24-hour reference on Monday morning uses Friday's last price, not the weekend
    at = ml.last_open_at(gold, datetime(2026, 12, 6, 15, 0, tzinfo=UTC))
    assert at is not None and at.astimezone(ml.NEW_YORK).weekday() == 4


def test_lines_come_from_the_market_s_own_history_never_below_the_floor() -> None:
    calm = [100 * (1 + (0.001 if i % 2 else -0.001)) for i in range(200)]
    wild = [100.0]
    for i in range(199):
        wild.append(wild[-1] * (1.08 if i % 2 else 0.93))
    now = TUE
    gold_calm = ml.calibrate(FakeReader({"xyz:GOLD": 100}, {}, daily={"xyz:GOLD": calm}), ml.INSTRUMENTS["GOLD"], now)
    gold_wild = ml.calibrate(FakeReader({"xyz:GOLD": 100}, {}, daily={"xyz:GOLD": wild}), ml.INSTRUMENTS["GOLD"], now)
    assert gold_calm["lines"]["24h"] == ml.INSTRUMENTS["GOLD"].floors["h24"]  # calm history: the class floor
    assert gold_wild["lines"]["24h"] > 6.0  # a market that moves 7-8% a day needs more than that to be news


# --- the lane ---------------------------------------------------------------------------------------------------------------------------------


def _run(db: Session, s: Any, reader: FakeReader, now: datetime = TUE, bot: Bot | None = None) -> dict[str, Any]:
    return asyncio.run(ml.tick(db, s, bot or Bot(), now, reader=reader, sleep=_nosleep))


def test_off_does_nothing(db: Session) -> None:
    out = asyncio.run(ml.tick(db, get_settings(), Bot(), TUE, reader=FakeReader({}, {})))
    assert out == {"mode": "off", "sent": []}


def test_a_verified_move_goes_to_the_owner_in_preview_and_never_to_x(db: Session, preview: Any) -> None:
    bot = Bot()
    r = FakeReader({"xyz:SP500": 7000.0}, {"xyz:SP500": 6850.0}, now=TUE)  # -2.1% since yesterday's close: past the S&P's 1.5% line
    out = _run(db, preview, r, bot=bot)
    assert len(out["sent"]) == 1 and bot.sent[0]["chat"] == "6359691272"
    cap = bot.sent[0]["caption"]
    assert cap.startswith("🔎 PREVIEW") and cap.rstrip().endswith("@thepricechat")
    # owner, 2026-12-04: no exchange in the words and no perp price; a stock perp is the stock only once the stock is seen moving
    assert "S&amp;P 500 perpetual drops 2%.\n\n@thepricechat" in cap  # owner, 2026-12-06: rounded, one fact, no window on the words
    assert "typical day" not in cap and "It tracks" not in cap and "<b>" not in cap
    assert "Source" not in cap and "<a href" not in cap
    ev = db.scalars(select(NdEvent).where(NdEvent.topic == "lane")).one()
    assert ev.status == "lane" and ev.x_status == "tg_only" and ev.tg_status == "preview"
    assert ev.facts["moves"][0]["ref"] == 7000.0 and ev.facts["data_source"].startswith("Hyperliquid")
    assert events.pending(db, "x", TUE) == [] and events.pending(db, "telegram", TUE) == []  # never released: no desk lane can pick it up
    assert db.scalars(select(NdTelegramPost)).all() == []  # preview: nothing on the channel


def test_two_readings_must_agree_or_the_market_is_held(db: Session, preview: Any) -> None:
    r = FakeReader({"xyz:SP500": 7000.0}, {"xyz:SP500": 6850.0}, second={"xyz:SP500": 6950.0})  # gone by the second reading
    assert _run(db, preview, r)["sent"] == []
    r = FakeReader({"xyz:GOLD": 3600.0}, {"xyz:GOLD": 3480.0}, second={"xyz:GOLD": 3555.0})  # -3.3% then -1.25%: readings disagree
    out = _run(db, preview, r, now=TUE + timedelta(hours=1))
    assert out["sent"] == [] and "GOLD" in out["held"]
    state = ml.state_row(db).state
    assert state["hold"]["GOLD"]["why"].startswith("the two readings disagree")
    r = FakeReader({"xyz:NVDA": 150.0}, {"xyz:NVDA": 135.0}, gap={"xyz:NVDA": 0.02})  # traded price 2% off the oracle
    out = _run(db, preview, r, now=TUE + timedelta(hours=2))
    assert out["sent"] == [] and "NVDA" in out["held"]


def test_repeats_wait_unless_the_move_grows_and_majors_skip_quotas(db: Session, preview: Any) -> None:
    bot = Bot()
    _run(db, preview, FakeReader({"BTC": 60000.0}, {"BTC": 56500.0}, now=TUE), bot=bot)  # -5.8% in 24 h
    _run(db, preview, FakeReader({"BTC": 60000.0}, {"BTC": 56300.0}, now=TUE + timedelta(minutes=30)), now=TUE + timedelta(minutes=30), bot=bot)  # a repeat
    assert len(bot.sent) == 1
    log = ml.state_row(db).state["log"]
    assert any(x["what"] == "repeat" and "the same move" in x["why"] for x in log)  # owner, 2026-12-04: no fresh leg, no second post
    # fill the channel's day: moves come before quotas (owner, 2026-11-29), significant or major
    for i in range(ml.DAILY_TARGET):
        db.add(NdTelegramPost(story_link=f"x:{i}", title="t", headline="h", text="", source="s", sources=[], fingerprint=f"f{i}", status="delivered",
                              writer="w", chat="@c", created_at=TUE, updated_at=TUE))
    db.commit()
    t = TUE + timedelta(hours=1)
    _run(db, preview, FakeReader({"xyz:GOLD": 3600.0}, {"xyz:GOLD": 3530.0}, now=t), now=t, bot=bot)  # -1.9% in 24 h: significant
    assert len(bot.sent) == 2 and "Gold falls nearly 2%.\n" in bot.sent[-1]["caption"]
    _run(db, preview, FakeReader({"xyz:CL": 80.0}, {"xyz:CL": 72.0}, now=t + timedelta(minutes=20)), now=t + timedelta(minutes=20), bot=bot)  # -10%: major
    assert len(bot.sent) == 3 and "WTI crude plunges 10%.\n" in bot.sent[-1]["caption"]
    assert "BREAKING" not in bot.sent[-1]["caption"]


def test_pauses_are_independent_and_the_stop_holds_everything(db: Session, preview: Any) -> None:
    ml.set_pause(db, "crypto", True, "testing")
    bot = Bot()
    r = FakeReader({"BTC": 60000.0, "xyz:SP500": 7000.0}, {"BTC": 50000.0, "xyz:SP500": 6800.0}, now=TUE)
    _run(db, preview, r, bot=bot)
    assert len(bot.sent) == 1 and "S&amp;P 500" in bot.sent[0]["caption"]  # crypto paused, stocks not
    desk = db.get(NdSettings, 1) or NdSettings(id=1)
    desk.state = {"liq_pause": True, "market_pause": True}  # the News Desk's own pauses don't touch the lane
    db.merge(desk)
    db.commit()
    ml.set_pause(db, "crypto", False)
    _run(db, preview, FakeReader({"BTC": 60000.0}, {"BTC": 50000.0}), now=TUE + timedelta(minutes=30), bot=bot)
    assert len(bot.sent) == 2
    desk = db.get(NdSettings, 1)
    desk.kill_switch = True
    db.commit()
    assert _run(db, preview, FakeReader({"ETH": 1600.0}, {"ETH": 1400.0}), now=TUE + timedelta(hours=1), bot=bot)["skipped"] == "Emergency stop is on"


def test_one_post_per_class_and_direction(db: Session, preview: Any) -> None:
    bot = Bot()
    r = FakeReader({"xyz:SP500": 7000.0, "xyz:NVDA": 150.0, "xyz:TSLA": 400.0}, {"xyz:SP500": 6800.0, "xyz:NVDA": 135.0, "xyz:TSLA": 372.0}, now=TUE)
    _run(db, preview, r, bot=bot)
    assert len(bot.sent) == 1
    cap = bot.sent[0]["caption"]
    assert "Nvidia, Tesla and S&amp;P 500 perpetuals drop as much as 10%." in cap and "Also:" not in cap  # each has its row
    # crypto keeps its name, but says where the price is from
    bot2 = Bot()
    later = TUE + timedelta(minutes=20)  # past the lane gap after the S&P post
    _run(db, preview, FakeReader({"BTC": 60000.0}, {"BTC": 56500.0}, now=later), now=later, bot=bot2)
    assert "Bitcoin " in bot2.sent[0]["caption"] and "$56,500" not in bot2.sent[0]["caption"]  # owner, 2026-12-06: the price is on the card
    assert "perp" not in bot2.sent[0]["caption"]


# --- statistics (owner approval) ---------------------------------------------------------------------------------------------------------------


def test_statistics_are_true_to_the_closes_and_named_windows() -> None:
    btc = ml.INSTRUMENTS["BTC"]
    closes = [(date(2026, 1, 1) + timedelta(days=i), 100.0 + (i % 3) * 0.5) for i in range(80)]
    closes.append((date(2026, 3, 22), closes[-1][1] * 1.09))  # +9%: biggest in the data
    st = ml.stats_for(btc, closes)
    big = next(x for x in st if x["type"] == "biggest")
    assert big["since"] is None and "in the 80 sessions of Hyperliquid data" in big["headline"] and big["pct"] == 9.0
    up = [(date(2026, 1, 1) + timedelta(days=i), 100.0 + (i % 2)) for i in range(61)]  # ends on a down day
    for k in range(6):
        up.append((up[-1][0] + timedelta(days=1), up[-1][1] * 1.004))
    streak = next(x for x in ml.stats_for(btc, up) if x["type"] == "streak")
    assert streak["sessions"] == 6 and streak["headline"] == "Bitcoin: 6 up days in a row"


def test_a_statistic_waits_for_approval_and_is_rechecked(db: Session, preview: Any) -> None:
    daily = [100.0 + (i % 3) * 0.5 for i in range(80)] + [110.0]
    r = FakeReader({"BTC": 110.0}, {}, daily={"BTC": daily})
    state: dict[str, Any] = {}
    n = ml.draft_stats(db, state, r, datetime(2026, 12, 1, 1, 0, tzinfo=UTC), per_pass=1)
    db.commit()
    assert n >= 1
    ev = db.scalars(select(NdEvent).where(NdEvent.topic == "lane_stat")).first()
    assert ev.tg_status == "approval" and ev.x_status == "tg_only" and ev.released_at is None
    bot = Bot()
    out = asyncio.run(ml.approve_stat(db, preview, bot, ev, datetime(2026, 12, 1, 2, 0, tzinfo=UTC), reader=r))
    assert out["ok"] and bot.sent[0]["chat"] == "6359691272" and ev.tg_status == "preview"
    ev.tg_status = "approval"
    db.commit()
    changed = FakeReader({"BTC": 110.0}, {}, daily={"BTC": daily[:-1] + [101.0]})  # the data no longer says it
    out = asyncio.run(ml.approve_stat(db, preview, bot, ev, datetime(2026, 12, 1, 2, 0, tzinfo=UTC), reader=changed))
    assert not out["ok"] and ev.tg_status == "skipped"


# --- news on the markets channel ------------------------------------------------------------------------------------------------------------


POSTED = [  # the channel's posts, Nov 20-29, and whether the market-first filter keeps them
    ("politics", "Ukraine claims drone strikes that sank Russian warship off Libya", True),  # 2026-12-03: in scope
    ("politics", "FAA probes Amazon delivery drone crash in Michigan near Detroit", True),  # Amazon: a company
    ("politics", "At least 30 killed as fuel tanker crash ignites large fire on Cairo highway", False),
    ("politics", "Ukraine attacks Russian military base, says five planes struck", True),  # 2026-12-03: in the approved news scope, no market link needed
    ("politics", "Middle East latest: Two Italians killed in Iranian drone attack in Kuwait", False),
    ("politics", "Two staff killed in Israeli strike on Gaza medical clinic, MSF says", True),  # 2026-12-03: in the approved news scope, no market link needed
    ("politics", "Ukrainian Mothership That Launched Benghazi Sea Drone Attacks Hunted By Russia: Report", True),  # 2026-12-03: in the approved news scope, no market link needed
    ("politics", "At least 9 reported killed across Ukraine, while Russia downs near-record number of drones", True),  # 2026-12-03: in the approved news scope, no market link needed
    ("politics", "Mecca pact allies condemn 'Heinous' Houthi attacks on Saudi Arabia", True),  # 2026-12-03: in the approved news scope, no market link needed
    ("politics", "Four More Ships Attacked as Iran Widens Hormuz Crackdown to Tugboats", True),
    ("politics", "Attack on Saudi's Jazan refinery kills one person, disrupts operations", True),
    ("politics", "Senate Investigates Vance's Alleged Role in Venezuela Oil Deal", True),
    ("crypto", "Tether Sought 20% Fees From Some Hack Victims: Bloomberg", True),
    ("economics", "Market rout kills 50 basis points December Fed rate hike bets", True),
]


def _news(cat: str, head: str, **kw: Any) -> SimpleNamespace:
    return SimpleNamespace(**{"headline": head, "title": head, "summary": "", "category": cat, "facts": {}, "evidence": "two outlets", "label": "",
                              "sources": [{"name": "X", "url": "https://example.com/a"}], "first_seen": TUE - timedelta(hours=2), "kind": "news", **kw})


@pytest.mark.parametrize("cat,head,keep", POSTED)
def test_news_needs_the_channel_scope_not_a_market_link(cat: str, head: str, keep: bool) -> None:
    assert (tgformat.news_problem(None, _news(cat, head), TUE) == "") is keep


def test_major_global_events_and_round_ups() -> None:
    major = _news("politics", "Earthquake kills hundreds in capital", facts={"major": "major: people killed (score 88; size +40)"}, evidence="official")
    assert tgformat.news_problem(None, major, TUE) == ""
    hard = _news("politics", "Ukraine claims drone strikes that sank Russian warship off Libya", facts={"major": "hard geopolitical event (geopolitics: drone)"})
    assert tgformat.news_problem(None, hard, TUE) == ""  # owner 2026-12-03: geopolitics is in the channel's scope without a market link
    gossip = _news("politics", "Pop star's divorce from footballer turns ugly", facts={})
    assert "outside the channel's news scope" in tgformat.news_problem(None, gossip, TUE)
    assert tgformat.news_problem(None, _news("politics", "Saudi national charged in OpenAI bugging to be released on $1M bond"), TUE) == ""  # OpenAI: a company
    assert tgformat.news_problem(None, _news("politics", "Russia and Ukraine's drone war sends optical fibre prices soaring"), TUE) == ""
    pod = _news("politics", "Iranian drone attack hits Kuwait, Hatta opens hydroelectric plant",
                sources=[{"name": "The National", "url": "https://www.thenationalnews.com/podcasts/trending/2026/11/27/x"}])
    assert "round-up" in tgformat.news_problem(None, pod, TUE)


def test_a_story_already_on_the_channel_this_week_is_a_repeat(db: Session) -> None:
    db.add(NdTelegramPost(story_link="event:1", title="t", headline="Tether sought 20% fees from some hack victims: Bloomberg.", text="", source="s",
                          sources=[], fingerprint="f1", status="delivered", writer="w", chat="@c", message_id=219, created_at=TUE - timedelta(days=2), updated_at=TUE))
    db.commit()
    assert "message 219" in tgformat.repeat_of(db, "Tether Sought 20% Fees From Some Hack Victims: Bloomberg", TUE)
    assert tgformat.repeat_of(db, "Tether sought 20% fees", TUE + timedelta(days=8)) == ""


def test_the_branded_format() -> None:
    ev = _news("crypto", "Tether Sought 20% Fees From Some Hack Victims: Bloomberg")
    htm, plain = tgformat.compose({"headline": ev.headline, "summary": "Tether sought 20% fees from some hack victims. These are allegations, not findings."}, ev, TUE)
    assert htm.startswith("<b>Tether sought 20% fees from some hack victims, Bloomberg reports</b>")
    assert "allegations, not findings" not in plain and "Source" not in plain and plain.endswith("\n\n@thepricechat")
    assert "These are" not in plain and "\n" in plain
    ev2 = _news("economics", "Market rout kills 50 basis points December Fed rate hike bets", facts={"major": "major: macro shock (score 82)"}, label="🚨 BREAKING")
    htm2, plain2 = tgformat.compose({"headline": ev2.headline, "summary": "Traders have removed the possibility of a 50-basis-point December Fed rate hike after last week's market rout."}, ev2, TUE)
    assert plain2.startswith("BREAKING: Market rout kills 50 basis points December Fed rate hike bets")
    fresh = _news("crypto", "BREAKING: SEC APPROVES SOLANA ETF", first_seen=TUE - timedelta(minutes=10))
    assert tgformat.compose({"headline": fresh.headline}, fresh, TUE)[1].startswith("JUST IN: Sec approves solana ETF") or \
        tgformat.compose({"headline": fresh.headline}, fresh, TUE)[1].startswith("JUST IN: SEC approves Solana ETF")


# --- end to end on the Telegram lane (the desk's own harness) -----------------------------------------------------------------------------------

from tests.test_newsdesk_breaking_e2e import BETWEEN, _both_report, _desk_tick, live  # noqa: E402,F401 - the fixture
from tests.test_newsdesk_wire_e2e import TextTg  # noqa: E402


@pytest.mark.usefixtures("stand_in_photo")  # a stand-in licensed photo: this test is about the branded words and X's package
async def test_live_channel_gets_the_branded_format_under_its_picture_and_x_is_unchanged(client: Any, db: Session, live: dict[str, Any],  # noqa: F811
                                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "terminal_market_first", "live")
    _both_report(live)
    await _desk_tick(db)
    ev = db.scalars(select(NdEvent).where(NdEvent.status == "released")).one()
    package_before = dict((ev.facts or {}).get("package") or {})
    tg = TextTg()
    out = await lane.tick(db, get_settings(), tg, BETWEEN + timedelta(seconds=30))
    assert out.get("sent"), out
    sent = tg.sent[0]
    cap = sent["caption"]
    # owner, 2026-12-04 (URGENT): the branded words go as the uploaded picture's caption; never the article's link preview, never words alone
    assert sent["image"] is not None and not sent.get("preview_url")
    assert "Ras Tanura" in cap and cap.rstrip().endswith("@thepricechat")
    db.expire_all()
    ev = db.get(NdEvent, ev.id)
    pkg_after = dict((ev.facts or {}).get("package") or {})
    for k in ("telegram_html", "x_text", "x"):  # the stored package X posts from is never rewritten by the Telegram format
        if k in package_before:
            assert pkg_after.get(k) == package_before.get(k)


async def test_live_leaves_desk_market_posts_to_the_lane(client: Any, db: Session, live: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(get_settings(), "terminal_market_first", "live")
    now = BETWEEN
    ev = NdEvent(key="move:SI=F:24h:down:x", kind="market", title="SILVER FALLS 5.3% IN 24 HOURS", headline="SILVER FALLS 5.3% IN 24 HOURS", summary="",
                 topic="move", category="commodities", status="released", released_at=now, first_seen=now, facts={"symbol": "SI=F"}, sources=[],
                 x_status="pending", tg_status="pending")
    db.add(ev)
    db.commit()
    tg = TextTg()
    await lane.tick(db, get_settings(), tg, now + timedelta(seconds=30))
    db.expire_all()
    ev = db.get(NdEvent, ev.id)
    assert tg.sent == [] and ev.tg_status == "skipped" and "market lane" in ev.tg_note
    assert ev.x_status == "pending"  # X still gets the desk's market post as before


def _cand(db: Session, head: str, cat: str, score: float, evidence: str = "two outlets", why: str = "scores 50, under the bar of 56", age_min: int = 30) -> NdEvent:
    ev = NdEvent(key=f"story:{head[:40]}", kind="news", title=head, headline=head, summary="", topic="x", category=cat, status="candidate", virality=score,
                 evidence=evidence, why=why, first_seen=TUE - timedelta(minutes=age_min), facts={}, sources=[{"name": "A", "url": "https://a.example/x"}],
                 x_status="pending", tg_status="pending")
    db.add(ev)
    db.commit()
    return ev


@pytest.mark.usefixtures("newsworthy_shadow")  # the fixture headline states no consequence; this test is not about the audience gate
def test_a_held_political_story_is_replaced_by_the_best_verified_financial_one(db: Session) -> None:
    _cand(db, "Gaza ceasefire talks resume in Cairo", "politics", 90)  # not financial: never a substitute
    _cand(db, "BlackRock files for a staked Ether ETF", "crypto", 62, evidence="")  # one outlet: not verified
    _cand(db, "Ether ETF flows: nothing happened", "crypto", 70, why="nothing happened that the headline states")  # judged weak
    _cand(db, "Old story about Fed minutes", "economics", 80, age_min=300)  # too old
    good = _cand(db, "Japan's 10-year yield hits highest since 2008 as BOJ signals hike", "economics", 58)
    _cand(db, "Coinbase shares rise after earnings beat", "stocks", 51)
    assert tgformat.substitute(db, TUE).id == good.id
    assert tgformat.substitute(db, TUE, {good.id}).headline.startswith("Coinbase")
    assert good.x_status == "pending" and good.status == "candidate"  # choosing it changes nothing for X



import pytest as _pt_budget


@_pt_budget.fixture(autouse=True)
def _pre_news_first_budget(monkeypatch):
    """These tests check the lane's detection, pauses, previews and grouping under the limits they were written for; the news-first budget
    (owner, 2026-12-03: ~3 routine alerts a day, gathered, no quick reversals) is tested in test_news_first_20261203.py."""
    from datetime import timedelta as _td

    from app.newsdesk import marketlane as _ml

    monkeypatch.setattr(_ml, "GATHER", _td(0))
    monkeypatch.setattr(_ml, "ROUTINE_PER_DAY", 999)
    monkeypatch.setattr(_ml, "MAJOR_EXTRA_PER_DAY", 999)
    monkeypatch.setattr(_ml, "ROUTINE_GAP", _ml.LANE_GAP)
    monkeypatch.setattr(_ml, "MAJOR_GAP", _td(0))
    # owner, 2026-12-04 ("Keep market alerts limited, consolidated and accurate"): the channel share and the class rules (one story per
    # class and direction) are tested in test_market_recovery_20261204.py; off here like the rest of the budget
    monkeypatch.setattr(_ml, "CHANNEL_SHARE", 1.0)
    monkeypatch.setattr(_ml, "CORRELATED", _td(0))
    monkeypatch.setattr(_ml, "REBOUND", _td(0))
    monkeypatch.setattr(_ml, "MAX_PER_ASSET_DAY", 3)
    monkeypatch.setattr(_ml, "REVERSAL_QUIET", _td(0))


async def test_a_stock_perp_is_called_the_stock_only_when_the_stock_moved(monkeypatch) -> None:
    """Owner, 2026-12-04: verify the underlying stock before presenting a perpetual's move as stock performance."""
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    from app.newsdesk import marketlane as ml

    now = datetime(2026, 12, 4, 17, 0, tzinfo=timezone.utc)
    m = ml.Move(ml.INSTRUMENTS["NVDA"], "day", -8.7, 138.29, 151.52, now - timedelta(hours=20), 5.0, None)

    async def quote(pct):
        async def fetch(_symbol):
            return SimpleNamespace(price=100 * (1 + pct / 100), previous_close=100.0, as_of=now - timedelta(minutes=2))
        return fetch

    monkeypatch.setattr(ml, "fetch_stock_quote", await quote(-8.1))
    checked = await ml.stock_check([m], now)
    assert checked == {"NVDA": True}
    assert ml.caption([m], now, checked)[1].startswith("Nvidia drops nearly 9%.\n")
    assert "confirmed" in ml.source_line([m], checked)
    monkeypatch.setattr(ml, "fetch_stock_quote", await quote(-1.0))  # the stock barely moved: the perp's move is not the stock's
    checked = await ml.stock_check([m], now)
    assert checked == {"NVDA": False}
    assert ml.caption([m], now, checked)[1].startswith("Nvidia perpetual drops nearly 9%.\n")
    assert "not the official stock price" in ml.source_line([m], checked)
    png = ml.card([m], now, series=[(now.timestamp() - 3600 * (20 - i), 151.52 - i * 0.6) for i in range(21)], checked=checked)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_crypto_keeps_its_price_and_no_caption_names_the_exchange() -> None:
    from datetime import datetime, timedelta, timezone

    from app.newsdesk import marketlane as ml

    now = datetime(2026, 12, 4, 17, 0, tzinfo=timezone.utc)
    btc = ml.Move(ml.INSTRUMENTS["BTC"], "24h", -5.2, 50418.0, 53165.0, now - timedelta(hours=24), 4.0, None)
    eth = ml.Move(ml.INSTRUMENTS["ETH"], "24h", -3.4, 1550.4, 1604.9, now - timedelta(hours=24), 4.0, None)
    assert ml.caption([btc], now)[1].startswith("Bitcoin drops more than 5%.\n")  # owner, 2026-12-06: no price (on the card), rounded
    assert ml.caption([btc, eth], now)[1].startswith("Bitcoin and Ethereum drop as much as 5%.\n")
    assert "Hyperliquid" not in ml.caption([btc, eth], now)[1]
    assert ml.card([btc, eth], now)[:8] == b"\x89PNG\r\n\x1a\n"
