"""Owner, 2026-12-02: PC uptime, model availability, last and next publication on the Terminal (app/terminal/ops.py)."""

from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.intel import channel
from app.models.newsdesk import NdPost, NdSettings, NdTelegramPost
from app.terminal import ops

TOKEN = "pci_" + "o" * 43


@pytest.fixture
def worker(db: Session, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(get_settings(), "intel_worker_token_sha256", hashlib.sha256(TOKEN.encode()).hexdigest())
    w = channel.worker_for(db, TOKEN)
    assert w is not None
    return w


def test_pc_uptime_and_model(db: Session, worker: Any) -> None:
    now = utcnow()
    channel.heartbeat(db, worker, ["qwen3.8:27b"], {"version": "1.4.0", "boot_at": (now - timedelta(hours=2)).isoformat(), "model_ok": True,
                                                    "ollama_restarts": 1}, now)
    p = ops.pc(db, now, get_settings())
    assert p["online"] and p["uptime_s"] == 7200 and p["model"] and p["ollama_restarts"] == 1
    late = ops.pc(db, now + timedelta(minutes=10), get_settings())  # it stopped reporting: no uptime, no model is claimed
    assert not late["online"] and late["uptime_s"] is None and not late["model"] and late["last_seen_at"]
    channel.heartbeat(db, worker, ["other"], {"boot_at": "nonsense", "model_ok": False, "ollama_restarts": "x"}, now)
    p = ops.pc(db, now, get_settings())
    assert p["online"] and p["uptime_s"] is None and not p["model"] and p["ollama_restarts"] == 0
    channel.heartbeat(db, worker, ["qwen3.8:27b"], {"version": "1.3.0"}, now)  # an older worker
    assert ops.pc(db, now, get_settings())["model"]


def test_last_and_next(client: TestClient, db: Session) -> None:
    now = utcnow()
    db.add(NdTelegramPost(story_link="event:1", title="t", headline="Delivered", text="", source="s", status="delivered", delivered_at=now - timedelta(hours=1)))
    db.add(NdTelegramPost(story_link="event:2", title="t", headline="Refused", text="", source="s", status="refused"))
    db.add(NdPost(kind="news", category="crypto", status="published", text="On X\nmore", key="k", published_at=now - timedelta(hours=2)))
    db.add(NdPost(kind="news", category="crypto", status="failed", text="Failed", key="k2"))
    s = db.get(NdSettings, 1) or NdSettings(id=1)
    s.automation, s.kill_switch = True, False
    db.add(s)
    db.commit()
    v = client.get("/api/terminal/ops").json()
    assert v["last"]["telegram"]["headline"] == "Delivered" and v["last"]["x"]["headline"] == "On X"
    assert v["next"]["stopped"] is None and v["next"]["flow"] is True and v["next"]["at"] is None  # flexible pacing: no fixed time
    s.kill_switch = True
    db.commit()
    assert client.get("/api/terminal/ops").json()["next"] == {"at": None, "dubai": None, "open": None, "stopped": "emergency stop"}
