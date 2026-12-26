"""A server down for HIDE_OFFLINE_AFTER leaves every member's list (2026-12-27: Germany's agent had been down for days and still showed);
Admin keeps seeing it, and it comes back by itself once it answers again."""
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.vpn import VpnServer
from app.vpn import service as vpn
from tests.test_vpn import FakeNode, add_server, member_at, open_vpn, signed_in
from tests.test_vpn_browser import fake  # noqa: F401


def names(out: dict) -> list[str]:
    return sorted(s["name"] for s in out["servers"])


def test_a_server_down_for_hours_is_hidden_and_comes_back(client: TestClient, db: Session, fake: FakeNode) -> None:  # noqa: F811
    open_vpn(db)
    add_server(db, fake, "Helsinki 1")
    de = add_server(db, fake, "Germany")
    row = db.get(VpnServer, de.id)
    row.online, row.last_seen = False, vpn.utcnow() - timedelta(minutes=30)
    db.commit()
    c = signed_in(client, db, member_at(db, "egg", "member1"))
    assert names(c.get("/api/members/vpn").json()) == ["Germany", "Helsinki 1"]  # a short outage: still listed, as offline
    row.last_seen = vpn.utcnow() - vpn.HIDE_OFFLINE_AFTER - timedelta(minutes=1)
    db.commit()
    assert names(c.get("/api/members/vpn").json()) == ["Helsinki 1"]
    assert [s["name"] for s in client.get("/api/members/vpn/stats").json()["servers"]] == ["Helsinki 1"]
    assert any(s["id"] == de.id for s in client.get("/api/vpn/admin/overview").json()["servers"])  # Admin still sees it
    row.online, row.last_seen = True, vpn.utcnow()
    db.commit()
    assert names(c.get("/api/members/vpn").json()) == ["Germany", "Helsinki 1"]
