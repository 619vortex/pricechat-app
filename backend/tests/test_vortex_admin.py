"""Admin › System › Vortex (2026-11-30): the overview (status, last 24 h, latest work) and asking Vortex directly through the committee
LLM channel it already polls: refused at once when it has no token or is away, answered through /api/vortex/claim + answer."""

import threading
import time

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.committee import remote
from app.db.base import utcnow
from app.tradingos import assist

TOKEN = "vx_" + "ab12cd34" * 5


def _token() -> dict[str, str]:
    from app.security.credentials import secret_store

    secret_store().set("vortex_assist_token", TOKEN)
    return {"Authorization": f"Bearer {TOKEN}"}


def test_overview_lists_status_and_work(client: TestClient, db: Session) -> None:
    remote.create(db, role="trader", tier="fast", system="S", prompt="committee prompt", schema=None, max_tokens=100, temperature=0.1)
    ov = client.get("/api/tradingos/admin/vortex/overview").json()
    assert ov["assist"]["online"] is False and ov["assist"]["token_set"] is False
    assert ov["llm_pending"] == 1 and ov["last_24h"]["llm"] == {"pending": 1}
    call = ov["calls"][0]
    assert (call["role"], call["status"], call["question"]) == ("trader", "pending", None)  # committee prompts aren't shown


def test_ask_refused_without_token_or_when_away(client: TestClient, db: Session) -> None:
    r = client.post("/api/tradingos/admin/vortex/ask", json={"question": "hello"})
    assert r.status_code == 409 and "token" in r.json()["detail"]
    _token()
    r = client.post("/api/tradingos/admin/vortex/ask", json={"question": "hello"})
    assert r.status_code == 409 and "away" in r.json()["detail"]
    assert remote.pending_count(db) == 0  # nothing left waiting
    assert client.post("/api/tradingos/admin/vortex/ask", json={"question": "x", "tier": "synthesis"}).status_code == 422


def test_ask_roundtrip_through_the_worker_channel(client: TestClient, db: Session) -> None:
    auth = _token()
    assist.mark_seen(db, utcnow())
    db.commit()
    got: dict = {}

    def vortex() -> None:  # the PC: claim the owner's question, answer it
        for _ in range(100):
            jobs = client.post("/api/vortex/claim", json={"max": 3, "wait": 0}, headers=auth).json()["jobs"]
            llm = [j for j in jobs if j.get("kind") == "llm"]
            if llm:
                got.update(llm[0])
                client.post(f"/api/vortex/jobs/{llm[0]['id']}/answer", json={"text": "BTC looks range-bound.", "model": "qwen3:32b",
                                                                              "tokens_in": 40, "tokens_out": 6}, headers=auth)
                return
            time.sleep(0.05)

    t = threading.Thread(target=vortex)
    t.start()
    r = client.post("/api/tradingos/admin/vortex/ask", json={"question": "  What about BTC?  ", "tier": "deep"})
    t.join()
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["text"], body["model"], body["tokens_out"]) == ("BTC looks range-bound.", "qwen3:32b", 6)
    assert (got["prompt"], got["tier"], got["json_schema"], got["max_tokens"]) == ("What about BTC?", "deep", None, 1500)
    ov = client.get("/api/tradingos/admin/vortex/overview").json()
    own = ov["calls"][0]
    assert (own["role"], own["status"], own["question"], own["answer"]) == ("owner", "answered", "What about BTC?", "BTC looks range-bound.")
