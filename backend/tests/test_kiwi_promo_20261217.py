"""The daily Kiwi promo, step 2 (owner 2026-12-17): one post a day alternating KiwiVPN and the AI day, Sunday rest, eight caption
variants per slot so the 14-day no-repeat rule doesn't skip days, the AI slot only for PUBLIC AI services (never preview), real
numbers only, buttons "Get VPN" / "Explore Services"."""

import datetime as dt
import re

import pytest
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.kiwi import registry
from app.vpn import promo
from tests.test_kiwi_services_20261217 import KTG
from tests.test_vpn import FakeNode, fake  # noqa: F401
from tests.test_vpn_telegram_20261217 import live, open_community, run  # noqa: F401

UTC = dt.timezone.utc
MON = dt.datetime(2026, 12, 14, 14, 5, tzinfo=UTC)


@pytest.fixture
def svc_live(monkeypatch: pytest.MonkeyPatch, live: None) -> None:  # noqa: F811
    monkeypatch.setattr(get_settings(), "kiwi_services_mode", "live", raising=False)


def _days(db: Session, t: KTG, n: int, start: dt.datetime = MON) -> list[str]:
    return [run(promo.run(db, t, start + dt.timedelta(days=i))) for i in range(n)]


def test_eight_variants_per_slot_plain_and_honest(db: Session, svc_live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    for key in ("vpn", "services", "ai"):
        assert len(promo.CAPTIONS[key]) >= 8
    texts = [c(db) for k in ("vpn", "services") for c in promo.CAPTIONS[k]]
    assert len(set(texts)) == len(texts)
    assert not any("free" in x.lower() for x in texts)
    assert promo.SLOTS["vpn"].button == "🛡️ Get VPN" and promo.SLOTS["services"].button == promo.SLOTS["ai"].button == "🌀 Explore Services"


def test_sixty_days_with_constant_numbers_post_every_day_but_the_rest_day(db: Session, svc_live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    registry.save(db, promo={"rest_days": [6]})  # Admin chose Sunday (none by default since 2026-12-19)
    t = KTG()
    out = _days(db, t, 60)
    for i, o in enumerate(out):
        day = MON + dt.timedelta(days=i)
        if day.weekday() == 6:
            assert o == "rest day: no post", (day, o)
        else:
            assert o.startswith("posted"), (day, o)
    slots = [re.match(r"posted (\w+)", o).group(1) for o in out if o.startswith("posted")]
    assert all(a != b for a, b in zip(slots, slots[1:]))  # strictly alternating
    assert set(slots) == {"vpn", "services"}  # no AI service is public: the AI day is Explore Services
    posts = [(MON + dt.timedelta(days=i)).date() for i, o in enumerate(out) if o.startswith("posted")]
    captions = [x[2] for x in t.out if x[0] == "photo"]
    for i, c in enumerate(captions):  # never the same caption within 14 days
        for j in range(i):
            if (posts[i] - posts[j]).days < 14:
                assert captions[j] != c


def test_ai_slot_only_for_public_ai_services_and_names_only_those(db: Session, svc_live: None, fake: FakeNode,  # noqa: F811
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    open_community(db, fake)
    from app.kiwi import jobs as kjobs

    monkeypatch.setattr(kjobs, "online_kinds", lambda db, now=None: {"ai.chat"})  # public needs the worker online (2026-12-18)
    registry.save(db, status={"ai": "preview", "images": "preview"})
    db.commit()
    assert not promo.eligible(db, "ai", "live")  # preview is never promoted
    registry.save(db, status={"ai": "available", "images": "preview"})  # (Admin's guard: tests/test_kiwi_ai_20261217.py)
    db.commit()
    assert promo.eligible(db, "ai", "live") and promo.ai_public(db) == ["ai"]
    t = KTG()
    out = _days(db, t, 13)
    slots = [re.match(r"posted (\w+)", o).group(1) for o in out if o.startswith("posted")]
    assert slots == ["vpn", "ai"] * 6 + ["vpn"]  # 13 days, every day
    ai_caps = [x for x in t.out if x[0] == "photo" and "Vortex AI" in x[2]]
    assert len(ai_caps) == 6 and all("Images" not in x[2] and "AI Assistant" in x[2] for x in ai_caps)
    assert ai_caps[0][3] == [[{"text": "🌀 Explore Services", "url": "https://t.me/cryptopricechatbot?start=services_ai"}]]
    from app.kiwi import tg as ktg

    assert ktg.parse_start("services_ai") == "ai"
