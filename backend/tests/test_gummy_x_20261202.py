"""GUMMY's own X (x_life.py). TEST FIXTURES: a made-up account and people, a fake X server, no network."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy.orm import Session

from app.gummy_game import characters, engine as e, menu, pet, x_life as x
from app.gummy_game import service as svc
from app.models.intel import IntelJob

DAY0 = 1_796_220_000.0


def at(hour: float, day: int = 0) -> float:
    return e.day_start(DAY0) + hour * 3600 + day * 86400 + 60


class Store(dict):  # type: ignore[type-arg]
    def set(self, k: str, v: str) -> None:
        self[k] = v

    def delete(self, k: str) -> bool:
        return self.pop(k, None) is not None


S = SimpleNamespace(gummy_life_mode="live", gummy_x_mode="live", gummy_x_username="gummyonsolana", members_public_url="https://pc.test", dashboard_url="https://pc.test/admin",
                    x_oauth2_authorize_url="https://x.test/authorize", x_oauth2_token_url="https://api.x.test/token", x_api_base="https://api.x.test", gummy_goals_mode="off",
                    gummy_pet_mode="live", league_mode="off")


class X:
    """A fake X."""

    def __init__(self, username: str = "gummyonsolana") -> None:
        self.username, self.calls, self.fail, self.tweets = username, [], None, []  # type: ignore[var-annotated]
        self.metrics: dict[str, Any] = {"like_count": 25, "reply_count": 5, "retweet_count": 2, "quote_count": 0, "impression_count": 900}

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.calls.append(r)
        p = r.url.path
        if p == "/token":
            return httpx.Response(200, json={"access_token": "A2", "refresh_token": "R2", "expires_in": 7200})
        if p == "/2/users/me":
            return httpx.Response(200, json={"data": {"id": "7", "username": self.username}})
        if p == "/2/media/upload":
            return httpx.Response(200, json={"data": {"id": "m1"}})
        if p == "/2/tweets" and r.method == "POST":
            if self.fail == "down":
                raise httpx.ConnectTimeout("slow")
            if self.fail == "no":
                return httpx.Response(403, json={"detail": "no"})
            self.tweets.append(json.loads(r.content))
            return httpx.Response(201, json={"data": {"id": str(100 + len(self.tweets))}})
        if p == "/2/tweets":
            ids = r.url.params["ids"].split(",")
            return httpx.Response(200, json={"data": [{"id": i, "public_metrics": self.metrics, "attachments": {"poll_ids": ["p"]}} for i in ids],
                                             "includes": {"polls": [{"id": "p", "voting_status": "closed", "options": [{"label": "Soup", "votes": 3}, {"label": "Bed", "votes": 9}]}]}})
        return httpx.Response(404, json={})

    @property
    def t(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> Store:
    st = Store()
    monkeypatch.setattr(x, "_store", lambda s: st)
    return st


@pytest.fixture
def linked(store: Store) -> Store:
    store["gummy_x_tokens"] = json.dumps({"access": "A", "refresh": "R", "until": 9e12})
    return store


def game() -> dict[str, Any]:
    g = e.new_state(DAY0, e.Rnd(3))
    pet.ensure(g, True, DAY0)
    return g


@pytest.fixture(autouse=True)
def queue(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.intel import router

    def enqueue(db: Session, kind: str, payload: dict[str, Any], priority: str = "slot", *, key: str | None = None, **_: Any) -> IntelJob:
        assert payload["pc_only"]  # never a paid AI
        j = IntelJob(kind=kind, priority=priority, key=key, payload=payload, status="queued", route="pc", attempts=0, max_attempts=2)
        db.add(j)
        db.commit()
        return j

    monkeypatch.setattr(router, "enqueue", enqueue)


def answer(db: Session, text: str) -> None:
    """The PC answers everything it was asked."""
    for j in db.query(IntelJob).filter(IntelJob.status == "queued"):
        j.status, j.result_by, j.result = "done", "pc", {"output": {"text": text}}
    db.commit()


GOOD = {"survivor": "A draught came under the door and I stared it down until it left.\nWhat did you get through this morning?",
        "troll": "BAKED was asked to pass the remote and has been considering it since breakfast.\nWhich of you would be faster?",
        "poll": "The nurse has left the ward. What do I do with it?\n- Build a blanket fort\n- Hide the thermometer\n- Nap professionally"}


def run(db: Session, g: dict[str, Any], now: float, t: Any) -> list[dict[str, str]]:
    return asyncio.run(x.tick(db, S, g, now, t))


def slot(db: Session, fmt: str, t: Any, g: dict[str, Any] | None = None) -> list[dict[str, str]]:
    g = g or game()
    h = x.SLOTS[fmt]
    for f, v in x.SLOTS.items():
        if v < h:
            st = x.state(db)
            st["day"], st["done"] = e.day_key(at(h)), [*st["done"], f] if st["day"] == e.day_key(at(h)) else [f]
            x._save(db, st)
    run(db, g, at(h - 1), t)
    answer(db, GOOD[fmt])
    return run(db, g, at(h), t)


def test_connecting_keeps_only_gummys_own_account(db: Session, store: Store) -> None:
    with pytest.raises(x.XError):
        x.authorize_url(S, "me")
    x.save_keys(S, "client-id-123", "secret-123456")
    for name, ok in (("thepricechat", False), ("GummyOnSolana", True)):
        u = urlsplit(x.authorize_url(S, "me"))
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        assert q["redirect_uri"] == "https://pc.test/api/gummy-brain/x/callback" and q["code_challenge_method"] == "S256" and "secret" not in u.query
        with pytest.raises(x.XError):
            asyncio.run(x.finish(db, S, "c", q["state"], "somebody else", X(name).t))
        q = {k: v[0] for k, v in parse_qs(urlsplit(x.authorize_url(S, "me")).query).items()}
        if ok:
            assert asyncio.run(x.finish(db, S, "c", q["state"], "me", X(name).t)) == name
        else:
            with pytest.raises(x.XError, match="not @gummyonsolana"):
                asyncio.run(x.finish(db, S, "c", q["state"], "me", X(name).t))
            assert "gummy_x_tokens" not in store
        with pytest.raises(x.XError):
            asyncio.run(x.finish(db, S, "c", q["state"], "me", X(name).t))  # once
    assert x.connected(S) and x.view(db, S)["account"]["username"] == "GummyOnSolana"
    assert not any(s in json.dumps(x.view(db, S)) for s in ("secret-123456", "A2", "R2"))
    x.disconnect(db, S)
    assert not x.connected(S)


def test_an_old_sign_in_is_renewed_and_the_new_one_kept(store: Store) -> None:
    store["gummy_x_tokens"] = json.dumps({"access": "A", "refresh": "R", "until": 0})
    assert asyncio.run(x._access(S, X().t)) == "A2" and json.loads(store["gummy_x_tokens"])["refresh"] == "R2"


def test_not_connected_means_written_and_kept_but_never_sent(db: Session, store: Store) -> None:
    fake = X()
    slot(db, "survivor", fake.t)
    p = x.state(db)["posts"][0]
    assert p["status"] == "shadow" and p["text"].startswith("Day ") and fake.calls == []


@pytest.mark.parametrize("fmt", list(x.SLOTS))
def test_each_slot_posts_once_without_links_or_mentions(db: Session, linked: Store, fmt: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(x, "picture", lambda g, now: b"png")
    fake, g = X(), game()
    out = slot(db, fmt, fake.t, g)
    assert len(fake.tweets) == 1 and out[-1]["line"].startswith("🐦")
    tw = fake.tweets[0]
    assert "http" not in tw["text"] and "@" not in tw["text"] and "reply" not in tw and len(tw["text"]) <= 280
    assert ("poll" in tw) == (fmt == "poll") and ("media" in tw) == (fmt == "survivor")
    run(db, g, at(x.SLOTS[fmt]) + 300, fake.t)
    assert len(fake.tweets) == 1 and x.spent(x.state(db), e.day_key(at(12))) == x.COST_POST


def test_an_unclear_answer_is_never_repeated_and_a_refusal_is_shown(db: Session, linked: Store) -> None:
    fake, g = X(), game()
    fake.fail = "down"
    slot(db, "troll", fake.t, g)
    assert x.state(db)["posts"][-1]["status"] == "unknown"
    n = len(fake.calls)
    run(db, g, at(16.5) + 300, fake.t)
    assert len(fake.calls) == n
    fake.fail = "no"
    slot(db, "poll", fake.t, g)
    assert x.state(db)["posts"][-1]["status"] == "failed" and "403" in x.view(db, S)["error"]


@pytest.mark.parametrize("bad", ["Buy before the price goes up, friends. What are you waiting for?", "I survived day 12 of this. Did you?", "Hello @somebody, can you even stand up?",
                                 "Elon Musk visited the ward today. Who is next?", ""])
def test_what_the_pc_wrote_is_refused_unless_it_keeps_every_rule(db: Session, linked: Store, bad: str) -> None:
    fake, g = X(), game()
    run(db, g, at(10.5), fake.t)
    answer(db, bad)
    run(db, g, at(11.5), fake.t)
    answer(db, bad)
    run(db, g, at(11.5) + 300, fake.t)
    assert fake.tweets == [] and x.state(db)["posts"] == []
    run(db, g, at(12.7), fake.t)
    assert "survivor" in x.state(db)["done"]  # silence


def test_pause_the_budget_and_death_stop_him(db: Session, linked: Store) -> None:
    fake, g = X(), game()
    x.pause(db, True)
    slot(db, "survivor", fake.t, g)
    x.pause(db, False)
    st = x.state(db)
    st["spend"] = {str(e.day_key(at(12))): x.DAY_USD}
    x._save(db, st)
    slot(db, "poll", fake.t, g)
    assert fake.tweets == [] and x.state(db)["posts"][-1]["status"] == "budget"
    g["dead"] = True
    assert run(db, g, at(20.5, 1), fake.t) == []


def test_what_x_does_is_a_moment_in_the_game_that_scores_nothing(db: Session, linked: Store) -> None:
    fake, g = X(), game()
    slot(db, "poll", fake.t, g)
    out = run(db, g, at(20.5) + x.READ_EVERY + 60, fake.t)
    assert any("Bed" in m["line"] for m in out) and any("likes" in m["line"] for m in out)
    before = (dict(g["stats"]), g["evo_xp"])
    x.apply(g, out, at(12))
    assert (dict(g["stats"]), g["evo_xp"]) == before and g["pet"]["react"]["k"] in ("cheer", "faint")
    n = len(fake.calls)
    run(db, g, at(20.5) + 2 * x.READ_EVERY + 300, fake.t)  # settled
    assert len(fake.calls) == n


def player(db: Session, *uids: int) -> None:
    ps, rows = svc.players(db)
    for u in uids:
        ps.setdefault(str(u), e.new_player(f"P{u}"))["counts"] = {"feed": 1}
    svc._store_players(db, ps, rows, {str(u) for u in uids})
    db.commit()


def test_the_community_writes_votes_and_the_owner_decides(db: Session, linked: Store) -> None:
    now, line = at(10), "BAKED has been told about stairs and asked whether they are compulsory."
    assert "looked after him" in x.submit(db, S, 1, "Ann", line, now)
    player(db, 1, 2, 3, 4, 5)
    for bad in ("buy this token while it is cheap", "ask @someone about the soup please", "there were 12 spoons in the ward", "short"):
        assert "It's in" not in x.submit(db, S, 2, "Bob", bad, now)
    assert "It's in" in x.submit(db, S, 1, "Ann", line, now) and "One line a day" in x.submit(db, S, 1, "Ann", "Another line about the lazy couch today.", now)
    lid = x.state(db)["lines"][0]["id"]
    assert "your own" in x.vote(db, S, 1, lid) and "tap first" in x.vote(db, S, 99, lid)
    for u in (2, 2, 3):
        x.vote(db, S, u, lid)
    assert len(x.state(db)["lines"][0]["votes"]) == 2
    assert "Chosen" in x.vote(db, S, 4, lid)
    fake, g = X(), game()
    st = x.state(db)
    st["day"], st["done"] = e.day_key(now), ["survivor"]
    x._save(db, st)
    run(db, g, at(16.5), fake.t)
    assert fake.tweets == []  # chosen is not approved
    x.decide(db, lid, True)
    out = run(db, g, at(16.5) + 60, fake.t)
    assert fake.tweets[0]["text"] == line and "Ann" not in json.dumps(fake.tweets) and "Ann" in out[-1]["line"]
    with pytest.raises(ValueError):
        x.decide(db, lid, False)


def test_the_menu_page_and_baked_has_none(db: Session, store: Store) -> None:
    player(db, 1, 2)
    x.submit(db, S, 1, "Ann", "The couch has filed a complaint about <b>BAKED</b> being too quiet.", at(10))
    text, kb = menu.page(db, S, "x", game(), {}, "2", at(11))
    assert "&lt;b&gt;" in text and len(text) < 1024 and any("m:xv:" in b.get("callback_data", "") for r in kb for b in r)
    assert any(b["callback_data"].endswith("m:x") for r in menu.page(db, S, "home", game(), {}, "2", at(11))[1] for b in r)
    with characters.use("baked"):
        assert x.mode(S) == "off" and x.view(db, S) is None
