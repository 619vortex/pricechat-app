"""Admin › Kiwi Services: the owner can put each AI service in private preview (owner 2026-12-18: "Admin does not allow me to change the
three AI services to Preview"). The page took its AI list from a hard-coded copy without Document Analysis; the backend now sends it
(registry.KINDS). Preview through the real Admin route must reach the worker (wanted_kinds) and stay private (never "available").

TEST FIXTURES only: a throwaway test database."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.kiwi import jobs, registry
from app.db.session import SessionLocal


def test_settings_name_every_ai_service_for_the_page(client: TestClient) -> None:
    s = client.get("/api/kiwi/admin").json()["settings"]
    assert s["ai_services"] == sorted(registry.KINDS)
    assert {"ai", "sec", "docs"} <= set(s["ai_services"]) <= set(s["handlers"])
    assert "vpn" not in s["ai_services"] and "account" not in s["ai_services"]


def test_private_preview_for_the_three_reaches_the_worker_and_stays_private(client: TestClient) -> None:
    r = client.put("/api/kiwi/admin/settings", json={"status": {"ai": "preview", "sec": "preview", "docs": "preview"}})
    assert r.status_code == 200, r.text
    assert {k: r.json()["statuses"][k] for k in ("ai", "sec", "docs")} == {"ai": "preview", "sec": "preview", "docs": "preview"}
    with SessionLocal() as db:
        assert {"ai.chat", "sec.research", "doc.analyze"} <= set(jobs.wanted_kinds(db))
        assert not any(registry.available(db, k) for k in ("ai", "sec", "docs"))  # never advertised to members
        assert "image.generate" not in jobs.wanted_kinds(db) and "audio.tts" not in jobs.wanted_kinds(db)
    # Public needs the owner's explicit confirmation, for Document Analysis too.
    r = client.put("/api/kiwi/admin/settings", json={"status": {"docs": "available"}})
    assert r.status_code == 400 and "confirmation" in r.json()["detail"]
    # Close works the same way.
    r = client.put("/api/kiwi/admin/settings", json={"status": {"docs": "soon"}})
    assert r.status_code == 200 and r.json()["statuses"]["docs"] == "soon"
