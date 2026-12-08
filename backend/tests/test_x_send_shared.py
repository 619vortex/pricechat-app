"""The one X sender (app/newsdesk/xsend), shared by the News Desk and Trending Topics: the publish gate at the send, the claim, the dry run,
the picture rule, the X call, the outcome, and the one X budget both lanes count against. A mocked X API only: nothing reaches a real service."""

from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.models.newsdesk import NdPost
from app.models.trending import TtPost, TtTopic
from app.newsdesk import engine, gate, xsend
from app.services.agent_service import get_agent_config
from app.services.safety import get_or_create_policy
from app.social.budget import PlatformBudget
from app.trending import engine as trending
from tests.conftest import connect_x_user

JPEG = b"\xff\xd8\xff" + b"0" * 64
NOW = utcnow()


class X:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.timeout = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        if request.url.path == "/2/media/upload":
            return httpx.Response(200, json={"data": {"id": "1880", "media_key": "3_1880"}})
        if request.url.path == "/2/tweets":
            if self.timeout:
                raise httpx.ReadTimeout("slow")
            return httpx.Response(201, json={"data": {"id": f"19900000000000000{len(self.calls)}", "text": "t"}})
        return httpx.Response(404, json={"title": "Not Found"})


class Lane(xsend.Lane):
    """A lane that records what the sender asked of it."""

    def __init__(self, *, gate_lane: str = "owner", live: bool = True, image: bytes = JPEG, source_text: str | None = None) -> None:
        self.gate_lane, self.live, self.image, self.source_text = gate_lane, live, image, source_text
        self.seen: list[str] = []
        self.failure: xsend.Failure | None = None

    def not_sent(self, db: Session, post: Any, verdict: gate.Verdict) -> str:
        self.seen.append(f"not_sent:{verdict.check}")
        return xsend.STOPPED

    def after_claim(self, db: Session, post: Any) -> str | None:
        self.seen.append("after_claim")
        return None

    def dry_run(self, db: Session, post: Any) -> str:
        self.seen.append("dry_run")
        post.status, post.published_at = "dry_run", NOW
        db.commit()
        return "dry_run"

    def guard_blocked(self, db: Session, post: Any, problem: str) -> str:
        self.seen.append("guard_blocked")
        return "blocked"

    async def picture(self, db: Session, post: Any) -> tuple[bytes, str]:
        self.seen.append("picture")
        return self.image, "none in this test"

    def no_picture(self, db: Session, post: Any, why: str) -> str:
        self.seen.append("no_picture")
        post.status = "held"
        db.commit()
        return "held"

    async def failed(self, db: Session, post: Any, f: xsend.Failure) -> str:
        self.seen.append(f"failed:{f.kind}")
        self.failure = f
        post.status = "uncertain" if f.timed_out else "failed"
        db.commit()
        return post.status

    async def published(self, db: Session, post: Any, x_id: str, picture: bytes) -> None:
        self.seen.append("published")
        db.commit()


@pytest.fixture
def x() -> X:
    return X()


def runtime_for(db: Session, x: X) -> Any:
    connect_x_user(db)
    policy = get_or_create_policy(db, get_agent_config(db).id)
    policy.outbound_enabled, policy.kill_switch = True, False
    db.commit()
    return type("Runtime", (), {"transport": httpx.MockTransport(x.handler)})()


def nd_post(db: Session, text: str = "Exchange Bybaz halts withdrawals\n\nSource: CoinDesk") -> NdPost:
    post = NdPost(kind="news", category="crypto", priority="scheduled", status="queued", text=text, key=f"t:{utcnow().timestamp()}", fingerprint="",
                  score=1.0, facts={}, sources=[], checks=[], metrics={})
    db.add(post)
    db.commit()
    return post


def tt_post(db: Session, text: str = "Exchange Bybaz halts withdrawals, CoinDesk reports", source_text: str = "") -> TtPost:
    t = TtTopic(key=f"xsend-{utcnow().timestamp()}", title="A trend", category="crypto", parts={}, sources=[], status="active", first_seen=NOW, last_seen=NOW)
    db.add(t)
    db.commit()
    post = TtPost(topic_id=t.id, text=text, category="crypto", status="queued", sources=[], score=1.0, source_text=source_text)
    db.add(post)
    db.commit()
    return post


async def send(db: Session, post: Any, lane: Lane, runtime: Any) -> str:
    return await xsend.send(db, post, lane, get_settings(), runtime, get_agent_config(db).id, NOW)


def write_cost(db: Session) -> float:
    return float(PlatformBudget(db, get_settings()).today()["write_cost"])


async def test_one_sender_sends_both_lanes_posts_with_the_picture_and_records_them(db: Session, x: X) -> None:
    runtime = runtime_for(db, x)
    for post in (nd_post(db), tt_post(db)):
        lane = Lane()
        assert await send(db, post, lane, runtime) == "published"
        db.refresh(post)
        assert post.status == "published" and post.x_id and post.published_at is not None and post.error is None and post.attempts == 1
        assert lane.seen == ["after_claim", "picture", "published"]
    assert x.calls == ["/2/media/upload", "/2/tweets"] * 2


async def test_both_lanes_count_against_one_x_budget_and_a_link_costs_the_link_price(db: Session, x: X) -> None:
    runtime = runtime_for(db, x)
    settings = get_settings()
    start = write_cost(db)
    assert await send(db, nd_post(db, "Plain words, no link"), Lane(), runtime) == "published"
    plain = write_cost(db) - start
    mid = write_cost(db)
    assert await send(db, tt_post(db, "Words with a link https://coindesk.test/a"), Lane(), runtime) == "published"
    linked = write_cost(db) - mid
    # the same picture upload on both; the post itself is $0.015 without a link and $0.20 with one, in the one shared X budget
    assert round(linked - plain, 4) == round(settings.x_write_url_cost_usd - settings.x_write_cost_estimate_usd, 4)
    assert settings.x_write_url_cost_usd == pytest.approx(0.20) and settings.x_write_cost_estimate_usd == pytest.approx(0.015)


async def test_the_x_budget_refuses_before_anything_is_posted(db: Session, x: X, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = runtime_for(db, x)
    monkeypatch.setattr(get_settings(), "x_daily_budget_usd", 0.0)
    lane = Lane()
    post = tt_post(db)
    assert await send(db, post, lane, runtime) == "failed"
    assert lane.failure is not None and lane.failure.kind == xsend.X_ERROR and "/2/tweets" not in x.calls


async def test_a_post_is_claimed_once(db: Session, x: X) -> None:
    runtime = runtime_for(db, x)
    post = nd_post(db)
    assert xsend.claim(db, post) and not xsend.claim(db, post)
    assert await send(db, post, Lane(), runtime) == xsend.ALREADY_CLAIMED and x.calls == []


async def test_the_stop_holds_every_lane_and_the_pause_only_the_automatic_ones(db: Session, x: X) -> None:
    runtime = runtime_for(db, x)
    paused = trending.settings_row(db)
    paused.state = {**(paused.state or {}), "terminal_paused": True}
    db.commit()
    held = Lane(gate_lane="newsdesk")
    post = nd_post(db)
    assert await send(db, post, held, runtime) == xsend.STOPPED and held.seen == ["not_sent:paused"]
    db.refresh(post)
    assert post.status == "queued" and post.attempts == 0 and x.calls == []
    for lane_name in ("trending", "owner"):  # Trending is not an automatic lane at the gate; the owner's own posts never wait for the pause
        assert await send(db, tt_post(db), Lane(gate_lane=lane_name), runtime) == "published"
    desk = engine.settings_row(db)
    desk.kill_switch = True
    db.commit()
    x.calls.clear()
    for lane_name in ("newsdesk", "trending", "owner"):
        lane = Lane(gate_lane=lane_name)
        assert await send(db, tt_post(db), lane, runtime) == xsend.STOPPED and lane.seen == ["not_sent:stop"]
    assert x.calls == []


async def test_dry_run_records_and_never_calls_x(db: Session, x: X) -> None:
    runtime = runtime_for(db, x)
    lane = Lane(live=False)
    post = tt_post(db)
    assert await send(db, post, lane, runtime) == "dry_run" and lane.seen == ["after_claim", "dry_run"] and x.calls == []


async def test_no_picture_no_publication(db: Session, x: X) -> None:
    runtime = runtime_for(db, x)
    lane = Lane(image=b"")
    assert await send(db, nd_post(db), lane, runtime) == "held" and lane.seen[-1] == "no_picture" and x.calls == []


async def test_the_claim_gate_runs_on_the_exact_text_when_the_lane_gives_its_sources(db: Session, x: X) -> None:
    runtime = runtime_for(db, x)
    lane = Lane(source_text="Exchange Bybaz halts withdrawals, CoinDesk reports")
    post = tt_post(db, "Exchange Bybaz halts withdrawals after a $40 million hack, CoinDesk reports")
    assert await send(db, post, lane, runtime) == xsend.STOPPED and lane.seen == ["not_sent:claim"] and x.calls == []
    db.refresh(post)
    assert post.status == "queued" and post.attempts == 0
    ok = Lane(source_text="Exchange Bybaz halts withdrawals, CoinDesk reports")
    assert await send(db, tt_post(db), ok, runtime) == "published"


async def test_a_timeout_at_the_post_is_reported_as_maybe_sent(db: Session, x: X) -> None:
    runtime = runtime_for(db, x)
    x.timeout = True
    lane = Lane()
    assert await send(db, nd_post(db), lane, runtime) == "uncertain"
    assert lane.failure is not None and lane.failure.kind == xsend.UNAVAILABLE and lane.failure.stage == "post" and lane.failure.timed_out


async def test_a_broken_picture_is_a_failure_at_the_picture_stage(db: Session, x: X) -> None:
    runtime = runtime_for(db, x)

    class Broken(Lane):
        async def picture(self, db: Session, post: Any) -> tuple[bytes, str]:
            raise OSError("font missing")

    lane = Broken()
    assert await send(db, nd_post(db), lane, runtime) == "failed"
    assert lane.failure is not None and lane.failure.kind == xsend.UNEXPECTED and lane.failure.stage == "image" and x.calls == []


async def test_both_lanes_publish_through_the_one_sender(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    used: list[str] = []

    async def fake_send(db: Session, post: Any, lane: xsend.Lane, *a: Any) -> str:
        used.append(f"{type(post).__name__}:{lane.gate_lane}")
        return "dry_run"

    monkeypatch.setattr(xsend, "send", fake_send)
    s = engine.settings_row(db)
    db.commit()
    event_post = nd_post(db)
    event_post.facts = {"event_id": 1}
    db.commit()
    assert await engine.publish(db, s, event_post, get_settings(), None, 0, NOW) == "dry_run"
    assert await engine.publish(db, s, nd_post(db), get_settings(), None, 0, NOW) == "dry_run"
    assert await engine.publish(db, s, event_post, get_settings(), None, 0, NOW, force_live=True) == "dry_run"
    assert await trending.publish(db, trending.settings_row(db), tt_post(db), get_settings(), None, 0, NOW + timedelta(seconds=1)) == "dry_run"
    assert used == ["NdPost:newsdesk", "NdPost:owner", "NdPost:owner", "TtPost:trending"]
