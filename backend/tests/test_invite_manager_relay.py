"""Community › Invite Manager: the relay between the admin panel and the desktop app on the owner's PC (app/invite_manager/relay.py)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config.settings import get_settings
from app.invite_manager import relay as rl
from app.security import admin_auth


def _b64(obj: Any) -> str:
    return base64.b64encode(json.dumps(obj).encode()).decode()


async def _round_trip(r: rl.Relay) -> tuple[dict[str, Any], dict[str, Any]]:
    async def pc() -> dict[str, Any]:
        job = await r.next({"version": "1", "port": 8718, "accounts": 6})
        assert job is not None
        seen = {"method": job.method, "path": job.path, "query": job.query, "body": job.body}
        r.answer(job.id, 200, "application/json", _b64({"accounts": [{"photo": "/api/photos/a.jpg"}]}))
        return seen

    r.last_seen = __import__("time").monotonic()  # the PC polled a moment ago
    seen_task = asyncio.create_task(pc())
    await asyncio.sleep(0)
    out = await r.ask("POST", "api/invite/send", "x=1", '{"contact": 5}')
    return await seen_task, out


def test_a_panel_request_is_answered_by_the_pc_and_pictures_load_through_the_relay() -> None:
    r = rl.Relay()
    seen, out = asyncio.run(_round_trip(r))
    assert seen == {"method": "POST", "path": "api/invite/send", "query": "x=1", "body": '{"contact": 5}'}
    assert out["status"] == 200 and json.loads(out["body"]) == {"accounts": [{"photo": "/api/invite-manager/relay/api/photos/a.jpg"}]}
    assert r.status()["online"] and r.status()["agent"] == {"version": "1", "port": "8718", "accounts": "6"}


def test_offline_pc_answers_at_once_and_late_answers_are_ignored() -> None:
    r = rl.Relay()
    out = asyncio.run(r.ask("GET", "api/state", "", None))
    assert out["status"] == 503 and "offline" in out["body"]
    assert r.answer(99, 200, "application/json", "") is False


def test_paths_are_limited_and_a_restore_is_refused() -> None:
    assert rl.path_problem("api/state") == "" and rl.path_problem("api/accounts/3/auto") == ""
    assert "only possible on the PC" in rl.path_problem("api/settings/restore")
    assert rl.path_problem("../etc/passwd") and rl.path_problem("api/../x") and rl.path_problem("admin/login")


def test_the_pc_token_is_checked_against_its_hash_only(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "invite_manager_pc_token_sha256", hashlib.sha256(b"secret-token").hexdigest())
    assert rl.token_ok(s, "Bearer secret-token")
    assert not rl.token_ok(s, "Bearer wrong") and not rl.token_ok(s, None) and not rl.token_ok(s, "secret-token")
    monkeypatch.setattr(s, "invite_manager_pc_token_sha256", "")
    assert not rl.token_ok(s, "Bearer secret-token")  # no hash configured: nobody gets in


def test_routes(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "invite_manager_pc_token_sha256", hashlib.sha256(b"tok").hexdigest())
    assert client.get("/api/invite-manager/pc/next").status_code == 401
    assert client.post("/api/invite-manager/pc/result", json={"id": 1, "status": 200}, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.post("/api/invite-manager/pc/result", json={"id": 1, "status": 200}, headers={"Authorization": "Bearer tok"}).json() == {"ok": False}
    assert client.get("/api/invite-manager/relay/api/settings/restore").status_code == 403
    monkeypatch.setattr(rl.RELAY, "last_seen", None)
    r = client.get("/api/invite-manager/relay/api/state")
    assert r.status_code == 503 and "offline" in r.json()["detail"]
    assert client.get("/api/invite-manager/status").json()["online"] is False
    # only the PC's two routes are public; the panel's need the owner's login
    assert admin_auth.is_public("GET", "/api/invite-manager/pc/next") and admin_auth.is_public("POST", "/api/invite-manager/pc/result")
    assert not admin_auth.is_public("GET", "/api/invite-manager/relay/api/state") and not admin_auth.is_public("GET", "/api/invite-manager/status")
