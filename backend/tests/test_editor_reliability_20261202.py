"""Owner, 2026-12-02: fund returns are not asset moves, the slot picker goes on after a refusal, repeated publishing failures are told at once."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app import alerts
from app.newsdesk import chaos, events, importance, newsworthy, vehicles
from app.terminal import intel
from app.trending import writer
from tests.test_newsdesk_editorial import SLOT
from tests.test_newsdesk_hardblock import _desk, _news  # noqa: F401 - the fixture

FUND = "Bitcoin fund loses 16.5% in November after Deribit outage leaves it unable to hedge"
NOT_THE_ASSET = [FUND, "Bitcoin ($BTC) fund loses 16.5% in November", "Spot Bitcoin ETF falls 12% in a day", "Bitcoin ETFs lose 11%",
                 "Bitcoin miner MARA plunges 18%", "Bitcoin treasury company Strategy drops 14%", "Bitcoin-heavy Strategy slides 14%",
                 "Ether treasury firm BitMine sinks 20%", "Crypto hedge fund loses 30%", "Crypto stocks plunge 15%"]
THE_ASSET = ["Bitcoin falls 12% in a day", "Bitcoin price plunges 12% as ETF outflows hit $1 billion", "Ether falls 15% after hack", "BTC drops 16%"]


@pytest.mark.parametrize("head", [*NOT_THE_ASSET])
def test_a_vehicle_s_return_is_not_the_asset_s_move(head: str) -> None:
    kind, why = intel.impact_class(head, "", [], {})
    assert not (kind == "markets" and why.startswith("major move")), why
    assert "crypto move" not in newsworthy.assess(head, "").why
    assert "bitcoin/ether move" not in importance._move_points(head)[1]
    c = chaos.claim_of(head)
    assert c is None or c.asset not in ("BTC", "ETH"), c


@pytest.mark.parametrize("head", THE_ASSET)
def test_the_asset_s_own_move_still_counts(head: str) -> None:
    kind, why = intel.impact_class(head, "", [], {})
    assert kind == "markets" and why.startswith("major move"), (kind, why)
    assert "crypto move" in newsworthy.assess(head, "").why
    assert "bitcoin/ether move" in importance._move_points(head)[1]


def test_a_company_s_figure_is_not_lent_to_the_asset_named_later() -> None:
    kind, why = intel.impact_class("Strategy shares plunge 14% as Bitcoin slips 2%", "", [], {})
    assert not (kind == "markets" and "BTC" in why), why


def test_index_names() -> None:
    assert vehicles.mask("Nasdaq stocks fall 3%") == "Nasdaq stocks fall 3%"
    assert "Nasdaq" not in vehicles.mask("Nasdaq 100 ETF falls 3%")
    assert "gold" not in vehicles.mask("Fund tied to gold loses 9%")
    assert len(vehicles.mask(FUND)) == len(FUND)


def test_no_cashtag_beside_a_fund_s_figure() -> None:
    assert "$BTC" not in writer.with_one_cashtag(FUND, FUND)
    assert "Bitcoin ($BTC) falls" in writer.with_one_cashtag("Bitcoin falls 12%", "Bitcoin falls 12%")


OUTLETS = ["CNBC", "Bloomberg", "New York Times"]


def _three(db: Session) -> tuple[Any, Any]:
    a = _news(db, "a", "Russia and Ukraine sign ceasefire agreement in Abu Dhabi", 80, OUTLETS)
    b = _news(db, "b", "Saudi Aramco cuts oil exports after pipeline attack", 60, OUTLETS)
    return a, b


def test_the_next_story_is_tried_when_both_platforms_refuse_the_first(db: Session) -> None:
    a, b = _three(db)
    first = events.release(db, SLOT + timedelta(minutes=1), events.policy({}))
    db.commit()
    assert first is not None
    other = b if first is a else a
    assert events.release(db, SLOT + timedelta(minutes=3), events.policy({})) is None  # in flight: the slot is taken
    first.tg_status = first.x_status = "skipped"
    db.commit()
    assert events.slot_filled(db, SLOT, events.policy({})) is None
    assert events.release(db, SLOT + timedelta(minutes=8), events.policy({})) is other  # no 20-minute wait after a post that never went out


# owner QA 2026-12-04: a story Telegram refused or held no longer keeps the slot, even if X posted it (tests/test_owner_format_20261204.py)
@pytest.mark.parametrize("tg,x", [("delivered", "skipped"), ("failed", "skipped"), ("uncertain", "skipped"), ("pending", "pending")])
def test_anything_else_keeps_the_slot(db: Session, tg: str, x: str) -> None:
    a, b = _three(db)
    first = events.release(db, SLOT + timedelta(minutes=1), events.policy({}))
    first.tg_status, first.x_status = tg, x
    db.commit()
    assert events.slot_filled(db, SLOT, events.policy({})) is first


def test_it_stops_after_five(db: Session) -> None:
    for i in range(events.SLOT_TRIES):
        ev = _news(db, f"t{i}", f"Story number {i}", 60, OUTLETS)
        ev.status, ev.released_at, ev.tg_status, ev.x_status = "released", SLOT + timedelta(minutes=i + 1), "skipped", "skipped"
    db.commit()
    assert events.slot_filled(db, SLOT, events.policy({})) is not None


async def test_two_posts_that_went_out_nowhere_are_told_at_once(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    got: list[tuple[str, str]] = []

    async def fake(db_: Session, key: str, text: str, *, open_: bool | None = None, **k: Any) -> bool:
        got.append((key, text))
        row = db_.get(alerts.OwnerAlert, key) or alerts.OwnerAlert(key=key, sent_count=0)
        if open_ is not None:
            row.open = open_
        db_.add(row)
        db_.commit()
        return True

    monkeypatch.setattr(alerts, "notify_owner", fake)
    assert not alerts.is_digest(f"{events.PUBLISH_KEY}:nowhere") and not alerts.is_digest("job:newsdesk.telegram")
    for i in range(3):
        ev = _news(db, f"n{i}", f"Story {i}", 60, OUTLETS)
        ev.status, ev.released_at, ev.tg_status, ev.x_status, ev.tg_note = "released", SLOT + timedelta(hours=i), "skipped", "skipped", "no market link"
        db.commit()
        now = SLOT + timedelta(hours=i, minutes=10)
        await events._alert_publishing(db, now)
        assert len(got) == (0 if i == 0 else 1)  # told once, at the second
    assert "2 posts in a row" in got[0][1] and "no market link" in got[0][1]
    ok = _news(db, "ok", "Story out", 60, OUTLETS)
    ok.status, ok.released_at, ok.tg_status, ok.x_status = "released", SLOT + timedelta(hours=4), "delivered", "published"
    db.commit()
    await events._alert_publishing(db, SLOT + timedelta(hours=4, minutes=10))
    assert got[-1][0].endswith(":recovered") and len(got) == 2
