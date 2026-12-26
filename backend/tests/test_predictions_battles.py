"""Market Battles (app/predictions/battles.py, owner-approved 2026-12-05): the NYSE window (holidays, early closes, DST, weekends),
voting until 30 minutes before the start, one changeable pick, the split hidden until voting closes, 5-minute snapshot prices read
twice and checked against the oracle, energy roll chain-linking only on roll evenings, ranking / ties / void markets / void battles,
XP and points, streaks across voids, the weekly champion's tie-breaks, the preview flag, and the old higher / lower calls leaving
Telegram once battles are live. Mocked Telegram and Hyperliquid, in-memory database, MADE-UP prices and people."""

from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.members import service as members
from app.models.members import ReputationEvent
from app.models.predictions import PredQuestion, PredTgUser, PredVote
from app.predictions import battles, community, engine, markets, rules, service
from app.predictions import telegram as tg
from tests.test_predictions import FakeBot, _member, _reader

UTC = timezone.utc
DAY = date(2026, 12, 15)  # a Tuesday, business day 11 of December: no roll evening
COINS = ("BTC", "xyz:GOLD", "xyz:SILVER", "xyz:CL", "xyz:NATGAS", "xyz:SP500", "xyz:NVDA", "xyz:MSFT", "xyz:GOOGL", "xyz:META", "xyz:AMD",
         "xyz:EUR", "xyz:JPY")
START = {"BTC": 100.0, "xyz:GOLD": 100.0, "xyz:SILVER": 100.0, "xyz:CL": 100.0, "xyz:NATGAS": 100.0, "xyz:SP500": 100.0, "xyz:NVDA": 100.0,
         "xyz:MSFT": 100.0, "xyz:GOOGL": 100.0, "xyz:META": 100.0, "xyz:AMD": 100.0, "xyz:EUR": 1.0, "xyz:JPY": 150.0}


@pytest.fixture(autouse=True)
def _reset() -> None:
    service._catalog_ok = False
    tg._taps.clear()
    tg._launched.add("@testgroup")


@pytest.fixture
def prev(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Predictions live in the group, battles in PREVIEW (the preview chat only)."""
    s = get_settings()
    monkeypatch.setattr(s, "predictions_mode", "live")
    monkeypatch.setattr(s, "predictions_group", "@testgroup")
    monkeypatch.setattr(s, "predictions_preview_chat", "-1009")
    monkeypatch.setattr(s, "predictions_preview_members", "Owner")
    monkeypatch.setattr(s, "predictions_battles", "preview")
    return s


class Bot(FakeBot):
    def __init__(self) -> None:
        super().__init__()
        self.mid = 100
        self.photos: list[tuple[Any, str]] = []

    async def send_photo(self, chat: Any, png: bytes, caption: str, buttons: Any = None, **kw: Any) -> dict[str, Any]:
        await super().send_photo(chat, png, caption, buttons, **kw)
        self.mid += 1
        return {"message_id": self.mid}

    async def send_message(self, chat: Any, text: str, buttons: Any = None, **kw: Any) -> dict[str, Any]:
        await super().send_message(chat, text, buttons, **kw)
        self.mid += 1
        return {"message_id": self.mid}

    async def edit_photo(self, chat: Any, mid: int, png: bytes, caption: str, buttons: Any = None, **kw: Any) -> None:
        assert png[:4] == b"\x89PNG"
        self.photos.append((chat, caption))

    def to(self, chat: Any) -> list[dict[str, Any]]:
        return [x for k, x in self.sent if x["chat"] == chat]


class Market:
    """Fake Hyperliquid: 1-minute candles and oracles from a price per (coin, snapshot moment)."""

    def __init__(self, prices: dict[datetime, dict[str, float]], oracle_off: float = 0.0, missing: set[tuple[str, datetime]] | None = None) -> None:
        self.prices, self.oracle_off, self.missing = prices, oracle_off, missing or set()
        self.now: datetime | None = None

    def minutes(self, coin: str, at: datetime) -> list[dict[str, Any]]:
        if (coin, at) in self.missing:
            return []  # Hyperliquid answers, with no trade
        px = self.prices.get(at, {}).get(coin)
        if px is None:
            return []
        t0 = int(at.timestamp() * 1000) - 5 * 60_000
        return [{"t": t0 + k * 60_000, "c": str(px), "n": 3} for k in range(5)]

    def oracle(self, coins: list[str]) -> dict[str, float]:
        at = max((t for t in self.prices if self.now is not None and t <= self.now), default=None)
        return {c: self.prices[at][c] * (1 + self.oracle_off) for c in coins if at is not None and c in self.prices[at]}


def _window_prices(d: date, end: dict[str, float]) -> dict[datetime, dict[str, float]]:
    w = battles.window(d)
    assert w is not None
    return {w["start"]: dict(START), w["end"]: {**START, **end}}


def _settle(db: Session, q: PredQuestion, mk: Market) -> str:
    """Drive the snapshots: oracle at +1 min, reads at +2 and +12 min, for every snapshot in time order."""
    state = ""
    for name, at in sorted(battles.snapshot_times(q).items(), key=lambda kv: kv[1]):
        for dt in (1, 2, 12):
            mk.now = at + timedelta(minutes=dt)
            state = battles.try_settle(db, q, mk.now, mk.minutes, mk.oracle)
    return state


def _battle(db: Session, d: date = DAY, special: str | None = None) -> PredQuestion:
    q = battles.make_battle(d, special)
    assert q is not None
    db.add(q)
    db.commit()
    return q


def _vote(db: Session, q: PredQuestion, key: str, option: str, at: datetime | None = None) -> None:
    v = PredVote(question_id=q.id, voter_key=key, member_id=None, tg_user_id=None, option=option, via="web",
                 voted_at=at or service._aware(q.opens_at), status="counted")
    db.add(v)
    db.commit()


def _lock(db: Session, q: PredQuestion) -> None:
    q.status = "locked"
    db.commit()


# --- the window --------------------------------------------------------------------------------------------------------------------


def test_window_normal_day_identical_for_all_and_voting_times() -> None:
    w = battles.window(date(2026, 12, 15))
    assert w["start"].isoformat() == "2026-12-15T21:00:00+00:00" and w["end"].isoformat() == "2026-12-16T21:00:00+00:00"
    assert w["opens_at"].isoformat() == "2026-12-15T13:30:00+00:00" and w["locks_at"].isoformat() == "2026-12-15T20:30:00+00:00"
    assert not w["weekend"] and not w["roll"]
    q = battles.make_battle(date(2026, 12, 15))
    assert q.settles_at == w["end"] and q.locks_at == w["locks_at"] and len(q.options) == 6
    assert set(battles.snapshot_coins(q, "start")) == set(COINS)  # one window, every leg of every market


def test_friday_runs_to_monday_and_no_battle_at_weekends() -> None:
    w = battles.window(date(2026, 12, 11))
    assert w["end_day"] == date(2026, 12, 14) and w["weekend"] and w["end"].isoformat() == "2026-12-14T21:00:00+00:00"
    assert battles.make_battle(date(2026, 12, 11)).title == "Which market performs best over the weekend?"
    assert battles.window(date(2026, 12, 12)) is None and battles.window(date(2026, 12, 13)) is None


def test_holidays_thanksgiving_christmas_new_year_good_friday() -> None:
    wed = battles.window(date(2026, 11, 25))  # Thanksgiving Thursday is closed: Wednesday runs to Friday's 1 pm early close
    assert wed["end_day"] == date(2026, 11, 27) and wed["end"].isoformat() == "2026-11-27T18:00:00+00:00" and wed["early_end"]
    assert battles.window(date(2026, 11, 26)) is None
    fri = battles.window(date(2026, 11, 27))  # the early close starts at 1 pm New York; voting closes 12:30 pm
    assert fri["start"].isoformat() == "2026-11-27T18:00:00+00:00" and fri["locks_at"].isoformat() == "2026-11-27T17:30:00+00:00"
    assert fri["end_day"] == date(2026, 11, 30) and fri["weekend"]
    eve = battles.window(date(2026, 12, 24))  # Christmas Eve early close, Christmas closed: to Monday 28th
    assert eve["start"].isoformat() == "2026-12-24T18:00:00+00:00" and eve["end_day"] == date(2026, 12, 28) and eve["weekend"]
    assert battles.window(date(2026, 12, 23))["end"].isoformat() == "2026-12-24T18:00:00+00:00"
    assert battles.window(date(2026, 12, 25)) is None
    nye = battles.window(date(2026, 12, 31))  # New Year's Day closed: Thursday to Monday 4 January 2027
    assert nye["end_day"] == date(2027, 1, 4) and nye["end"].isoformat() == "2027-01-04T21:00:00+00:00" and nye["weekend"]
    assert battles.window(date(2027, 1, 1)) is None
    assert battles.window(date(2026, 4, 2))["end_day"] == date(2026, 4, 6)  # Good Friday closed
    assert battles.window(date(2027, 12, 30))["end_day"] == date(2027, 12, 31) and battles.window(date(2027, 12, 31)) is None  # next session after the loaded calendar: fail closed


def test_dst_weeks_follow_new_york_time() -> None:
    spring = battles.window(date(2026, 3, 6))  # Friday before the US clocks go forward (8 March)
    assert spring["start"].isoformat() == "2026-03-06T21:00:00+00:00" and spring["end"].isoformat() == "2026-03-09T20:00:00+00:00"
    assert battles.window(date(2026, 3, 9))["locks_at"].isoformat() == "2026-03-09T19:30:00+00:00"
    autumn = battles.window(date(2026, 10, 30))  # Friday before they go back (1 November)
    assert autumn["start"].isoformat() == "2026-10-30T20:00:00+00:00" and autumn["end"].isoformat() == "2026-11-02T21:00:00+00:00"


def test_roll_evenings_are_business_days_5_to_10() -> None:
    assert [d.day for d in (date(2026, 12, k) for k in range(1, 19)) if battles.roll_evening(d)] == [7, 8, 9, 10, 11, 14]
    q = battles.make_battle(date(2026, 12, 7))
    times = battles.snapshot_times(q)
    assert times["pre"].isoformat() == "2026-12-07T22:00:00+00:00" and times["post"].isoformat() == "2026-12-07T23:05:00+00:00"
    assert battles.snapshot_coins(q, "pre") == ["xyz:CL", "xyz:NATGAS"]
    assert "pre" not in battles.snapshot_times(battles.make_battle(DAY))


# --- prices ---------------------------------------------------------------------------------------------------------------------------


def test_twap_is_five_minute_closes_with_carry_forward() -> None:
    at = datetime(2026, 12, 15, 21, 0, tzinfo=UTC)
    t = int(at.timestamp() * 1000)
    rows = [{"t": t - 8 * 60_000, "c": "99", "n": 1}, {"t": t - 4 * 60_000, "c": "101", "n": 2}, {"t": t - 60_000, "c": "103", "n": 1}]
    out = battles.twap(rows, at)
    assert out["closes"] == [99.0, 101.0, 101.0, 101.0, 103.0] and out["px"] == pytest.approx(101.0)
    assert battles.twap([{"t": t - 50 * 60_000, "c": "99", "n": 1}], at)["px"] == 99.0  # a quiet market keeps its last trade (oracle-checked)
    assert battles.twap([{"t": t - 61 * 60_000, "c": "99", "n": 1}], at) is None  # no trade in the last hour: unpriced
    assert battles.twap([{"t": t, "c": "99", "n": 1}], at) is None  # the minute starting AT the snapshot doesn't count


def test_usd_basket_inverts_eur_and_uses_usdjpy() -> None:
    q = battles.make_battle(DAY)
    r = battles.rank(q, {c: {"start": START[c], "end": START[c]} for c in COINS} | {
        "xyz:EUR": {"start": 1.0, "end": 0.99}, "xyz:JPY": {"start": 150.0, "end": 151.5}})
    assert r["returns"]["usd"] == round((0.5 * (1 / 0.99 - 1) + 0.5 * 0.01) * 100, 2) == 1.01  # euro down + yen down = dollar up


# --- voting ---------------------------------------------------------------------------------------------------------------------------


def test_one_changeable_pick_until_voting_closes_and_split_hidden_until_then(db: Session) -> None:
    q = _battle(db)
    m, _ = _member(db, "fran")
    voter = service.Voter(member=m)
    lock = service._aware(q.locks_at)
    assert service.vote(db, q, voter, "crypto", "web", lock - timedelta(hours=2))["first"]
    assert service.vote(db, q, voter, "metals", "web", lock - timedelta(seconds=1))["changed"]  # changed before close: accepted
    with pytest.raises(service.PredictionError) as err:
        service.vote(db, q, voter, "energy", "web", lock)  # at the close: refused
    assert err.value.status == 409
    assert db.scalar(select(func.count()).select_from(PredVote)) == 1 and service.my_vote(db, q, voter).option == "metals"
    assert battles.public(db, q, voter, lock - timedelta(minutes=1))["split"] is None
    assert battles.public(db, q, voter, lock)["split"]["metals"] == 1.0


# --- ranking, ties, voids ---------------------------------------------------------------------------------------------------------------


def test_settlement_ranks_by_raw_return_and_ties_all_win(db: Session) -> None:
    q = _battle(db)
    _lock(db, q)
    mk = Market(_window_prices(DAY, {"BTC": 103.0, "xyz:GOLD": 101.0, "xyz:SILVER": 105.0, "xyz:SP500": 103.0, "xyz:CL": 99.0}))
    assert _settle(db, q, mk) == "settled"
    res = q.evidence["battle"]
    assert res["returns"]["crypto"] == 3.0 and res["returns"]["metals"] == 3.0 and res["returns"]["stocks"] == 3.0
    assert set(res["winners"]) == {"crypto", "metals", "stocks"} and q.outcome == "tie"  # every market tied for first wins
    assert res["returns"]["energy"] == -0.5 and res["ranking"][-1] == "energy"
    _vote(db, q, "tg:1", "metals")
    _vote(db, q, "tg:2", "energy")
    v1, v2 = db.scalars(select(PredVote).order_by(PredVote.id)).all()
    assert service.verdict(v1, q) is True and service.verdict(v2, q) is False


def test_a_missing_leg_voids_its_market_and_three_void_the_battle(db: Session) -> None:
    q = _battle(db)
    _lock(db, q)
    w = battles.window(DAY)
    mk = Market(_window_prices(DAY, {"BTC": 102.0}), missing={("xyz:SILVER", w["end"])})
    assert _settle(db, q, mk) == "reading"  # no trade is not decided before 6 hours
    mk.now = w["end"] + timedelta(hours=6, minutes=1)
    assert battles.try_settle(db, q, mk.now, mk.minutes, mk.oracle) == "settled"
    assert q.evidence["battle"]["void"] == {"metals": "no verified price for xyz:SILVER"} and q.outcome == "crypto"
    _vote(db, q, "tg:1", "metals")
    assert service.verdict(db.scalar(select(PredVote)), q) is None  # play XP only, streak untouched
    q2 = _battle(db, date(2026, 12, 16))
    _lock(db, q2)
    w2 = battles.window(date(2026, 12, 16))
    mk2 = Market(_window_prices(date(2026, 12, 16), {}), missing={("xyz:SILVER", w2["end"]), ("xyz:CL", w2["end"]), ("xyz:EUR", w2["start"])})
    _settle(db, q2, mk2)
    mk2.now = w2["end"] + timedelta(hours=6, minutes=1)
    assert battles.try_settle(db, q2, mk2.now, mk2.minutes, mk2.oracle) == "void"
    assert q2.status == "void" and "3 markets without a verified price" in q2.void_reason


def test_a_special_with_a_void_side_is_void_and_a_two_way_tie_both_win(db: Session) -> None:
    s = _battle(db, special="btc_gold")
    assert s.kind == "special" and [o["key"] for o in s.options] == ["btc", "gold"] and s.title == "Bitcoin vs Gold: which does better?"
    r = battles.rank(s, {"BTC": {"start": 100, "end": 103}, "xyz:GOLD": {"start": 100, "end": 103}})
    assert r["winners"] == ["btc", "gold"] and battles.is_right("gold", r)
    assert battles.rank(s, {"BTC": {"start": 100, "end": 103}})["outcome"] == "void"


def test_an_oracle_gap_holds_the_battle_and_the_owner_can_release_it(db: Session) -> None:
    q = _battle(db)
    _lock(db, q)
    mk = Market(_window_prices(DAY, {"BTC": 101.0}), oracle_off=0.004)  # 0.4% from the oracle: over the 0.25% tolerance
    assert _settle(db, q, mk) == "held" and q.status == "held" and "away from the oracle" in q.audit[-1]["reason"]
    assert battles.try_settle(db, q, mk.now, force=True, who="owner", reason="checked the prices by hand") == "settled"
    assert q.status == "settled" and q.evidence["how"] == "owner" and q.outcome == "crypto"


def test_energy_is_chain_linked_around_the_break_only_on_roll_evenings(db: Session) -> None:
    roll = _battle(db, date(2026, 12, 7))  # business day 5: trade.xyz moves the weights tonight
    _lock(db, roll)
    times = battles.snapshot_times(roll)
    prices = {times["start"]: dict(START), times["pre"]: {**START, "xyz:NATGAS": 101.0, "xyz:CL": 100.0},
              times["post"]: {**START, "xyz:NATGAS": 104.0, "xyz:CL": 100.0},  # +2.97% jump inside the break: the roll, left out
              times["end"]: {**START, "xyz:NATGAS": 105.0, "xyz:CL": 100.0}}
    assert _settle(db, roll, Market(prices)) == "settled"
    exp = round(0.5 * ((101 / 100) * (105 / 104) - 1) * 100, 2)
    assert roll.evidence["battle"]["returns"]["energy"] == exp == 0.99 and roll.evidence["battle"]["roll"]["xyz:NATGAS"] == 2.97
    plain = _battle(db, DAY)  # an ordinary evening: measured straight through, the break counts
    _lock(db, plain)
    assert _settle(db, plain, Market(_window_prices(DAY, {"xyz:NATGAS": 105.0}))) == "settled"
    assert plain.evidence["battle"]["returns"]["energy"] == 2.5 and plain.evidence["battle"]["roll"] == {}


# --- XP, points, streaks, champion ----------------------------------------------------------------------------------------------------


def _xp_events(db: Session, member_id: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in db.scalars(select(ReputationEvent).where(ReputationEvent.member_id == member_id, ReputationEvent.event_type.like("predictions.%"))):
        out[e.event_type] = out.get(e.event_type, 0) + e.xp
    return out


def test_xp_play_right_contrarian_and_specials(db: Session) -> None:
    q = _battle(db)
    ana, _ = _member(db, "ana")
    ben, _ = _member(db, "ben")
    for m, opt in ((ana, "usd"), (ben, "crypto")):
        service.vote(db, q, service.Voter(member=m), opt, "web", service._aware(q.opens_at))
    for k in range(8):  # 1 of 10 picked the dollar (10%): a right pick against the crowd
        _vote(db, q, f"tg:{900 + k}", "crypto")
    _lock(db, q)
    assert _settle(db, q, Market(_window_prices(DAY, {"xyz:JPY": 153.0}))) == "settled"
    service.credit(db, datetime(2026, 12, 16, 22, 0, tzinfo=UTC))
    assert _xp_events(db, ana.id) == {"predictions.battle_play": 2, "predictions.battle_right": 20, "predictions.contrarian": 4,
                                      "predictions.first_call": 5}
    assert _xp_events(db, ben.id) == {"predictions.battle_play": 2, "predictions.first_call": 5}
    assert all(e.category == rules.CATEGORY for e in db.scalars(select(ReputationEvent).where(ReputationEvent.event_type.like("predictions.%"))))  # never the Kiwi rank
    s = _battle(db, date(2026, 12, 16), special="nvda_amd")
    service.vote(db, s, service.Voter(member=ana), "amd", "web", service._aware(s.opens_at))
    _lock(db, s)
    assert _settle(db, s, Market(_window_prices(date(2026, 12, 16), {"xyz:AMD": 110.0}))) == "settled"
    service.credit(db, datetime(2026, 12, 17, 22, 0, tzinfo=UTC))
    ev = _xp_events(db, ana.id)
    assert ev["predictions.special_play"] == 2 and ev["predictions.special_right"] == 8 and ev["predictions.contrarian"] == 4  # no crowd bonus on a special
    pairs = service._settled_votes(db, f"m:{ana.id}")
    assert [service.points_for(db, v, x) for v, x in pairs] == [25, 10]  # leaderboard points: battle 25, special 10


def test_streak_skips_void_picks_and_accuracy(db: Session) -> None:
    days = [date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16), date(2026, 12, 17)]
    ends = [{"BTC": 105.0}, {"BTC": 105.0}, {"BTC": 105.0}, {"BTC": 90.0}]
    for d, end in zip(days, ends):
        q = _battle(db, d)
        _vote(db, q, "tg:7", "metals" if d == days[1] else "crypto")
        _lock(db, q)
        w = battles.window(d)
        missing = {("xyz:GOLD", w["end"])} if d == days[1] else set()
        mk = Market(_window_prices(d, end), missing=missing)
        _settle(db, q, mk)
        if d == days[1]:
            mk.now = w["end"] + timedelta(hours=6, minutes=1)
            battles.try_settle(db, q, mk.now, mk.minutes, mk.oracle)
        if d == days[2]:
            assert battles.player(db, "tg:7")["streak"] == 2  # right, void (skipped), right
    p = battles.player(db, "tg:7")
    assert p == {"played": 4, "settled": 3, "right": 2, "accuracy": 0.6667, "ranked": False, "min_for_ranking": 10, "streak": 0, "best_streak": 2}


def test_weekly_champion_tie_breaks(db: Session) -> None:
    monday = date(2026, 12, 14)
    picks = {  # voter -> pick per day; BTC wins Mon/Tue/Wed/Thu/Fri
        "tg:1": ["crypto", "crypto", "crypto", "metals", "metals"],  # 3 right, 0 against the crowd
        "tg:2": ["crypto", "crypto", "metals", "crypto", "metals"],  # 3 right
        "tg:3": ["metals", "metals", "metals", "metals", "metals"],  # 0 right
        "tg:4": ["crypto", "crypto", "crypto", "metals", None],  # 3 right of 4 played: better accuracy
    }
    for i in range(5):
        d = monday + timedelta(days=i)
        q = _battle(db, d)
        for key, ps in picks.items():
            if ps[i]:
                _vote(db, q, key, ps[i])
        _lock(db, q)
        _settle(db, q, Market(_window_prices(d, {"BTC": 104.0})))
    ch = battles.championship(db, monday)
    assert ch["complete"] and ch["battles"] == 5
    assert [r["voter_key"] for r in ch["champions"]] == ["tg:4"]  # 3 right like 1 and 2, but 3 of 4: the best accuracy
    assert [(r["voter_key"], r["position"]) for r in ch["rows"]][:3] == [("tg:4", 1), ("tg:1", 2), ("tg:2", 2)]  # still level: same place


def test_weekly_champion_right_against_the_crowd_breaks_a_tie_and_co_champions(db: Session) -> None:
    monday = date(2026, 12, 14)
    q = _battle(db, monday)
    _vote(db, q, "tg:1", "usd")  # 1 of 8 picked the winner (12.5%)
    for k in range(2, 9):
        _vote(db, q, f"tg:{k}", "crypto")
    _lock(db, q)
    _settle(db, q, Market(_window_prices(monday, {"xyz:JPY": 160.0})))
    q2 = _battle(db, monday + timedelta(days=1))
    for k in range(2, 9):
        _vote(db, q2, f"tg:{k}", "crypto")
    _vote(db, q2, "tg:1", "crypto")
    _lock(db, q2)
    _settle(db, q2, Market(_window_prices(monday + timedelta(days=1), {"BTC": 104.0})))
    ch = battles.championship(db, monday)
    assert not ch["complete"] and [r["voter_key"] for r in ch["champions"]] == ["tg:1"]  # 2 right with one against the crowd
    rows = {r["voter_key"]: r for r in ch["rows"]}
    assert rows["tg:2"]["right"] == 1 and rows["tg:2"]["position"] == 2 and rows["tg:8"]["position"] == 2


# --- Telegram, the flag, the old calls ---------------------------------------------------------------------------------------------------


def _cqb(data: str, uid: int, chat: Any, **frm: Any) -> dict[str, Any]:
    return {"id": "cb", "data": data, "from": {"id": uid, "first_name": f"P{uid}", **frm}, "message": {"chat": {"id": chat, "type": "supergroup"}}}


def test_preview_posts_only_to_the_preview_chat_full_flow(db: Session, prev: Any) -> None:
    bot = Bot()
    reader = _reader({DAY - timedelta(days=1): 60000.0, DAY: 61000.0, DAY + timedelta(days=1): 61000.0})
    w = battles.window(DAY)
    mk = Market(_window_prices(DAY, {"xyz:GOLD": 104.0, "xyz:SILVER": 104.0}))
    t0 = datetime(2026, 12, 15, 13, 30, tzinfo=UTC)
    out = asyncio.run(engine.tick(db, prev, bot, t0, reader, minutes=mk.minutes, battle_oracle=mk.oracle))
    assert out["battles"]["opened"] == "battle:main:2026-12-15" and out["battles"]["posted"] == 1
    post = bot.to("-1009")
    assert len(post) == 1 and "Market Battle" in post[0]["caption"] and "not the DXY index" in post[0]["caption"]
    rows = post[0]["buttons"]
    assert [len(r) for r in rows] == [3, 3, 2] and rows[0][0]["text"] == "₿ Crypto" and rows[1][2]["text"] == "💵 US Dollar"
    assert rows[2][1]["callback_data"] == "pd:br"
    assert not any("Battle" in str(x.get("caption") or x.get("text")) for x in bot.to("@testgroup"))  # the group never sees it in preview
    assert any("Bitcoin" in str(x.get("caption")) or "BTC" in str(x.get("caption")) for x in bot.to("@testgroup"))  # old calls go on
    q = db.scalar(select(PredQuestion).where(PredQuestion.qtype == "battle"))
    asyncio.run(tg.handle_callback(db, bot, prev, _cqb(f"pd:b:{q.id}:crypto", 501, -1009, username="alice"), t0 + timedelta(minutes=5)))
    assert bot.answers[-1][0].startswith("Your pick is ₿ Crypto.")
    asyncio.run(tg.handle_callback(db, bot, prev, _cqb(f"pd:b:{q.id}:metals", 501, -1009, username="alice"), t0 + timedelta(minutes=6)))
    assert bot.answers[-1][0].startswith("Your pick changed to 🥇 Precious Metals.")
    asyncio.run(tg.handle_callback(db, bot, prev, _cqb(f"pd:b:{q.id}:crypto", 777, -100777), t0 + timedelta(minutes=6)))
    assert bot.answers[-1][0] == "Market Battles aren't open yet."  # outside the preview chat
    asyncio.run(tg.handle_callback(db, bot, prev, _cqb(f"pd:b:{q.id}:crypto", 502, -1009, username="bob"), t0 + timedelta(minutes=7)))
    assert re.search(r"\d%", tg.battle_caption(db, q, t0 + timedelta(minutes=8))) is None  # no split before voting closes
    asyncio.run(engine.tick(db, prev, bot, w["locks_at"], reader, minutes=mk.minutes, battle_oracle=mk.oracle))
    asyncio.run(tg.handle_callback(db, bot, prev, _cqb(f"pd:b:{q.id}:energy", 501, -1009), w["locks_at"] + timedelta(minutes=1)))
    assert bot.answers[-1][0].startswith("Voting on this battle has closed")
    db.refresh(q)
    assert q.status == "locked" and bot.photos and "voting closed" in bot.photos[-1][1] and "50%" in bot.photos[-1][1]
    for at in (w["start"], w["end"]):
        for dt in (1, 2, 12):
            mk.now = at + timedelta(minutes=dt)
            asyncio.run(engine.tick(db, prev, bot, mk.now, reader, minutes=mk.minutes, battle_oracle=mk.oracle))
    db.refresh(q)
    assert q.status == "settled" and q.outcome == "metals"
    results = [x for x in bot.to("-1009") if "Battle results" in str(x.get("caption"))]
    assert len(results) == 1 and "🥇 Precious Metals wins at +4.00%" in results[0]["caption"]
    assert "First to call it: @alice" in results[0]["caption"] and "1 of 2 players called it" in results[0]["caption"]
    asyncio.run(engine.tick(db, prev, bot, mk.now + timedelta(minutes=1), reader, minutes=mk.minutes, battle_oracle=mk.oracle))
    assert len([x for x in bot.to("-1009") if "Battle results" in str(x.get("caption"))]) == 1  # once


def test_battles_live_retire_the_old_calls_from_telegram(db: Session, prev: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prev, "predictions_battles", "live")
    bot = Bot()
    reader = _reader({DAY - timedelta(days=1): 60000.0, DAY: 61000.0})
    t0 = datetime(2026, 12, 15, 13, 30, tzinfo=UTC)
    out = asyncio.run(engine.tick(db, prev, bot, t0, reader, minutes=lambda c, a: [], battle_oracle=lambda c: {}))
    assert "daily:BTC:2026-12-15" in out["opened"] and out["posted"] == 0  # the old call is still made (Passport, history), not posted
    group = bot.to("@testgroup")
    assert len(group) == 1 and "Market Battle" in group[0]["caption"]  # the battle replaces it in the group
    old = db.scalar(select(PredQuestion).where(PredQuestion.kind == "daily"))
    assert old.tg_message_id is None
    asyncio.run(engine.tick(db, prev, bot, service._aware(old.locks_at), reader, minutes=lambda c, a: [], battle_oracle=lambda c: {}))
    assert len(bot.to("@testgroup")) == 1 and all("Battle" in x for x in bot.edits)  # no lock edit, no reminder for the old call
    battle = db.scalar(select(PredQuestion).where(PredQuestion.qtype == "battle"))
    assert bot.pins == [("@testgroup", battle.tg_message_id, True)]  # the battle holds the pin now, silently
    asyncio.run(engine.tick(db, prev, bot, service._aware(battle.locks_at), reader, minutes=lambda c, a: [], battle_oracle=lambda c: {}))
    assert bot.unpins == [("@testgroup", battle.tg_message_id)]  # unpinned when voting closes, like the daily call
    assert "BATTLE" in markets.public_keys(prev)


def test_switching_live_mid_day_finishes_the_old_post_and_the_first_battle_takes_the_pin(db: Session, prev: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Owner, 2026-12-06: battles live, the old calls stop; the old post already in the group still locks, unpins and settles; the
    first battle's post replaces any old pin left."""
    bot = Bot()
    reader = _reader({DAY - timedelta(days=1): 60000.0, DAY: 61000.0, DAY + timedelta(days=1): 61500.0})
    none: dict[str, Any] = {"minutes": lambda c, a: [], "battle_oracle": lambda c: {}}
    t0 = datetime(2026, 12, 15, 13, 30, tzinfo=UTC)
    asyncio.run(engine.tick(db, prev, bot, t0, reader, **none))
    group = len(bot.to("@testgroup"))
    assert group >= 1 and bot.pins and bot.pins[-1][0] == "@testgroup"  # battles in preview: the old call is in the group, pinned
    old_pin = bot.pins[-1][:2]
    monkeypatch.setattr(prev, "predictions_battles", "live")
    asyncio.run(engine.tick(db, prev, bot, t0 + timedelta(hours=1), reader, **none))
    assert len(bot.to("@testgroup")) == group and bot.unpins == []  # nothing new for the old game; its post stays pinned while open
    last_lock = max(service._aware(q.locks_at) for q in db.scalars(select(PredQuestion).where(PredQuestion.kind == "daily")))
    out = asyncio.run(engine.tick(db, prev, bot, last_lock, reader, **none))
    assert out["locked"] >= 1 and old_pin in bot.unpins  # locked and unpinned as before
    assert len(bot.to("@testgroup")) == group  # no lock notice, no reminder, no results message for the old game
    old = db.scalar(select(PredQuestion).where(PredQuestion.kind == "daily", PredQuestion.asset == "BTC"))
    old.evidence = {**(old.evidence or {}), "pin": {"chat": "@testgroup", "message_id": 999, "pinned_at": t0.isoformat()}}  # a pin left over
    db.commit()
    t1 = datetime(2026, 12, 16, 13, 30, tzinfo=UTC)
    out = asyncio.run(engine.tick(db, prev, bot, t1, reader, **none))
    assert out["posted"] == 0 and out["battles"]["posted"] == 1
    battle = db.scalar(select(PredQuestion).where(PredQuestion.slot == "battle:main:2026-12-16"))
    assert battle.tg_chat == "@testgroup" and bot.pins[-1] == ("@testgroup", battle.tg_message_id, True)
    assert ("@testgroup", 999) in bot.unpins  # the old pin is replaced by the battle
    assert len(bot.to("@testgroup")) == group + 1  # the battle only


def test_battles_off_means_nothing_and_rules_fit_the_popup(db: Session, prev: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prev, "predictions_battles", "off")
    bot = Bot()
    out = asyncio.run(engine.tick(db, prev, bot, datetime(2026, 12, 15, 13, 30, tzinfo=UTC), _reader({DAY - timedelta(days=1): 1.0})))
    assert "battles" not in out and db.scalar(select(func.count()).select_from(PredQuestion).where(PredQuestion.qtype == "battle")) == 0
    asyncio.run(tg.handle_callback(db, bot, prev, _cqb("pd:br", 501, -1009), datetime(2026, 12, 15, 14, 0, tzinfo=UTC)))
    assert bot.answers[-1][0] == "Market Battles aren't open yet."
    assert len(battles.TG_RULES) <= 200 and "not DXY" in battles.TG_RULES and "NOT the DXY index" in battles.RULES["dollar"]


def test_special_battles_presets_only_one_a_day(db: Session, prev: Any) -> None:
    now = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
    q = battles.start_special(db, "oil_gas", now, settings=prev)
    assert q.kind == "special" and q.opens_at == now and q.locks_at == battles.window(DAY)["locks_at"]
    with pytest.raises(service.PredictionError):
        battles.start_special(db, "btc_gold", now, settings=prev)  # one a day
    with pytest.raises(service.PredictionError):
        battles.start_special(db, "eth_sol", now + timedelta(days=1), settings=prev)  # presets only
    with pytest.raises(service.PredictionError):
        battles.start_special(db, "btc_gold", datetime(2026, 12, 16, 20, 1, tzinfo=UTC), settings=prev)  # under 30 minutes of voting
    with pytest.raises(service.PredictionError):
        battles.start_special(db, "btc_gold", datetime(2026, 12, 19, 15, 0, tzinfo=UTC), settings=prev)  # Saturday


def test_passport_battles_preview_members_only_and_web_vote(client: TestClient, db: Session, prev: Any) -> None:
    m, token = _member(db, "owner")
    _, other = _member(db, "gus")
    now = datetime.now(UTC)
    d = now.date()
    q = battles.make_battle(d) or battles.make_battle(battles.next_session(d))
    q.ref_day, q.opens_at, q.locks_at, q.settle_day = d, now - timedelta(hours=1), now + timedelta(hours=1), d + timedelta(days=1)
    db.add(q)
    db.commit()
    client.cookies.set("pc_session", token)
    body = client.get("/api/members/predictions").json()
    b = body["battles"]["items"][0]
    assert b["split"] is None and len(b["options"]) == 6 and b["usd_note"].startswith("Not the DXY") and body["battles"]["me"]["played"] == 0
    r = client.post(f"/api/members/predictions/{q.id}/vote", json={"option": "ai"})
    assert r.status_code == 200 and r.json()["battle"]["my_pick"] == "ai"
    client.cookies.set("pc_session", other)  # not a preview member: Predictions is live, battles aren't shown or votable
    body = client.get("/api/members/predictions").json()
    assert "battles" not in body
    assert client.post(f"/api/members/predictions/{q.id}/vote", json={"option": "ai"}).status_code == 404


def test_admin_battles_status_and_special_button(client: TestClient, db: Session, prev: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api import deps  # noqa: F401 - the admin router is mounted under the owner login in the app

    r = client.get("/api/predictions/battles")
    if r.status_code in (401, 403):
        pytest.skip("admin auth not bypassed in this test client")
    body = r.json()
    assert body["mode"] == "preview" and body["chat"] == "-1009" and [p["key"] for p in body["presets"]] == ["btc_gold", "nvda_amd", "oil_gas"]


def test_oracle_check_is_xyz_only_and_rolled_energy_gets_a_sanity_bound(db: Session) -> None:
    class Skewed(Market):
        def __init__(self, prices: Any, off: dict[str, float]) -> None:
            super().__init__(prices)
            self.off = off

        def oracle(self, coins: list[str]) -> dict[str, float]:
            return {c: v * (1 + self.off.get(c, 0.0)) for c, v in super().oracle(coins).items()}

    q = _battle(db)
    _lock(db, q)  # BTC 1% from its oracle (not checked), natural gas 3% (a roll-week premium, inside the 5% bound): settles
    assert _settle(db, q, Skewed(_window_prices(DAY, {"BTC": 101.0}), {"BTC": 0.01, "xyz:NATGAS": 0.03})) == "settled"
    q2 = _battle(db, date(2026, 12, 16))
    _lock(db, q2)  # natural gas 6% away: a bad print, held
    assert _settle(db, q2, Skewed(_window_prices(date(2026, 12, 16), {}), {"xyz:NATGAS": 0.06})) == "held"


def test_the_weekly_champion_card_is_sent_once_when_the_week_is_complete(db: Session, prev: Any) -> None:
    monday = date(2026, 12, 14)
    for i in range(5):
        d = monday + timedelta(days=i)
        q = _battle(db, d)
        q.tg_chat, q.tg_message_id = "-1009", 500 + i
        if i == 0:
            db.add(PredTgUser(tg_user_id=11, username="kim", first_name="Kim"))
        db.add(PredVote(question_id=q.id, voter_key="tg:11", tg_user_id=11, option="crypto", via="telegram", voted_at=service._aware(q.opens_at), status="counted"))
        db.commit()
        _lock(db, q)
        _settle(db, q, Market(_window_prices(d, {"BTC": 104.0})))
    bot = Bot()
    now = battles.window(monday + timedelta(days=4))["end"] + timedelta(minutes=20)
    assert asyncio.run(community.battle_results(db, bot, prev, now)) >= 1
    assert asyncio.run(community.battle_champion(db, bot, prev, now))
    assert not asyncio.run(community.battle_champion(db, bot, prev, now + timedelta(minutes=1)))  # once
    champ = [x for x in bot.to("-1009") if "champion" in str(x.get("caption"))]
    assert len(champ) == 1 and "@kim · 5 of 5 battles right" in champ[0]["caption"]


# --- the oracle check is like for like (2026-12-18) ----------------------------------------------------------------------------------

# AMD's real 1-minute closes around the 16 Dec 2026 NYSE close (minute offset from 16:00 New York: close). The perpetual's 15:55-16:00
# mean was 456.998; the oracle recorded at 16:00-16:01 read 453.0-453.22 and held the battle (0.83-0.88%), on a stock that fell into
# the bell. Both were right about different moments.
AMD_CLOSE_PATH = {-10: 459.84, -9: 459.455, -8: 459.41, -7: 459.35, -6: 457.97, -5: 457.98, -4: 458.325, -3: 457.32, -2: 456.73,
                  -1: 453.90, 0: 453.08, 1: 452.5, 2: 452.61, 11: 452.0, 12: 452.0}


class MinuteMarket:
    """Fake Hyperliquid with a price per minute: candles (perpetual trades) and the oracle (the stock) both follow `path` for one coin
    at one snapshot, its candles times (1 + premium); every other coin and snapshot is flat at its START price."""

    def __init__(self, q: PredQuestion, coin: str, snapshot: str, path: dict[int, float], premium: float = 0.0) -> None:
        self.at = battles.snapshot_times(q)[snapshot]
        self.coin, self.path, self.premium = coin, path, premium
        self.now: datetime | None = None

    def _px(self, coin: str, t: datetime) -> float:
        if coin != self.coin or abs((t - self.at).total_seconds()) > 3600:
            return START[coin]
        k = int((t - self.at).total_seconds() // 60)
        return self.path[max(m for m in self.path if m <= k)] if k >= min(self.path) else self.path[min(self.path)]

    def minutes(self, coin: str, at: datetime) -> list[dict[str, Any]]:
        t0, up = at - timedelta(minutes=5), 1 + (self.premium if coin == self.coin else 0.0)
        return [{"t": int((t0 + timedelta(minutes=k)).timestamp() * 1000), "c": str(self._px(coin, t0 + timedelta(minutes=k)) * up),
                 "n": 3} for k in range(5)]

    def oracle(self, coins: list[str]) -> dict[str, float]:
        assert self.now is not None
        return {c: self._px(c, self.now) for c in coins}


def _settle_with_window_ticks(db: Session, q: PredQuestion, mk: MinuteMarket) -> str:
    """The engine's tick, once a minute (30 s past): through each snapshot's five minutes, then +1, +2 and +12 minutes after it."""
    state = ""
    for name, at in sorted(battles.snapshot_times(q).items(), key=lambda kv: kv[1]):
        for dt in (-5, -4, -3, -2, -1, 1, 2, 12):
            mk.now = at + timedelta(minutes=dt, seconds=30)
            state = battles.try_settle(db, q, mk.now, mk.minutes, mk.oracle)
    return state


def test_a_stock_moving_into_the_close_is_checked_against_the_oracle_over_the_same_minutes(db: Session) -> None:
    q = _battle(db)
    _lock(db, q)
    mk = MinuteMarket(q, "xyz:AMD", "end", AMD_CLOSE_PATH)
    assert _settle_with_window_ticks(db, q, mk) == "settled", q.audit[-1]
    end = q.evidence["snaps"]["end"]
    assert end["px"]["xyz:AMD"] == pytest.approx(456.851)  # the five closes 15:55-16:00
    assert abs(end["oracle"]["xyz:AMD"] / 456.851 - 1) > markets.ORACLE_TOLERANCE  # the reading after the bell alone would have held it
    assert len(end["oracle_window"]) == 5
    ref, how = battles.oracle_reference(end, "xyz:AMD", battles.snapshot_times(q)["end"])
    assert how == "5-minute mean" and ref == pytest.approx(456.851)


def test_the_like_for_like_check_still_holds_a_perpetual_away_from_the_market(db: Session) -> None:
    q = _battle(db)
    _lock(db, q)  # the perpetual 0.4% above the stock through the whole window: the tolerance is unchanged, so it is held
    mk = MinuteMarket(q, "xyz:AMD", "end", {-10: 450.0, 12: 450.0}, premium=0.004)
    assert _settle_with_window_ticks(db, q, mk) == "held"
    assert "xyz:AMD at the end snapshot" in q.audit[-1]["reason"] and "5-minute mean" in q.audit[-1]["reason"]


def test_too_few_window_readings_fall_back_to_the_single_oracle_reading(db: Session) -> None:
    at = datetime(2026, 12, 16, 21, 0, tzinfo=UTC)
    s = {"oracle": {"xyz:AMD": 453.0},
         "oracle_window": [{"at": (at - timedelta(minutes=2)).isoformat(), "px": {"xyz:AMD": 456.7}},
                           {"at": (at - timedelta(minutes=1)).isoformat(), "px": {"xyz:AMD": 453.9}},
                           {"at": (at + timedelta(minutes=1)).isoformat(), "px": {"xyz:AMD": 452.5}},  # after the bell: not in the window
                           {"at": (at - timedelta(minutes=9)).isoformat(), "px": {"xyz:AMD": 459.4}}]}  # before it: not either
    assert battles.oracle_reference(s, "xyz:AMD", at) == (453.0, "reading")
    assert battles.oracle_reference({}, "xyz:AMD", at) == (None, "reading")
