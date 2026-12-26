"""Owner tools in /api/system that outlived the retired Pokémon features: the database backup download, the QA member, and
member deletion keeping the retired paper exchange's ledger whole (its tables are kept as history)."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow


def _owner_login_required(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from pydantic import SecretStr

    from app.security.admin_auth import hash_password

    runtime = client.app.state.runtime  # type: ignore[attr-defined]
    monkeypatch.setattr(runtime.settings, "admin_username", "admin")
    monkeypatch.setattr(runtime.settings, "admin_password_hash", SecretStr(hash_password("pw")))


def test_database_backup_is_owner_only(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _owner_login_required(client, monkeypatch)
    assert client.get("/api/system/db-backup").status_code == 401  # visitors: never
    client.post("/api/admin/login", json={"username": "admin", "password": "pw"})
    r = client.get("/api/system/db-backup")
    assert r.status_code == 200 and r.content[:16] == b"SQLite format 3\x00"


def test_qa_member_session_is_owner_only_and_removable(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _owner_login_required(client, monkeypatch)
    assert client.post("/api/system/qa-member-session").status_code == 401  # visitors: never
    client.post("/api/admin/login", json={"username": "admin", "password": "pw"})
    s = client.post("/api/system/qa-member-session").json()
    assert s["username"] == "qa_scanner" and len(s["token"]) > 30
    member = TestClient(client.app)
    member.cookies.set("pc_session", s["token"])
    assert member.get("/api/members/session").json()["member"]["username"] == "qa_scanner"
    assert client.delete("/api/system/qa-member").json()["deleted"] is True
    assert member.get("/api/members/session").json()["signed_in"] is False
    assert client.delete("/api/system/qa-member").json()["deleted"] is False


def test_deleting_a_member_keeps_the_retired_exchange_ledger_whole(db: Session) -> None:
    from app.members import service
    from app.members.catalog import ensure_catalog
    from app.models.exchange import ExAccount, ExBalance, ExMarket, ExOrder
    from app.models.pokemon import PokemonCard

    ensure_catalog(db)
    m = service.create_member(db)
    card = PokemonCard(identity_key="test|1|english|unlimited|", name="Test card", pokemon_name="Test", set_name="Test Set", year=1999)
    db.add(card)
    db.flush()
    mk = ExMarket(symbol="TEST1", card_id=card.id, grading_company="PSA", grade="10", title="Test card PSA 10")
    acct = ExAccount(kind="user", member_id=m.id, name="member", created_at=utcnow())
    db.add_all([mk, acct])
    db.flush()
    db.add_all([ExBalance(account_id=acct.id, asset="USDT", available=900, held=100),
                ExOrder(market_id=mk.id, account_id=acct.id, client_id="c1", side="buy", type="limit", price_cents=10, qty=10, status="open",
                        held=100, created_at=utcnow(), updated_at=utcnow()),
                ExOrder(market_id=mk.id, account_id=acct.id, client_id="c2", side="buy", type="limit", price_cents=10, qty=10, status="filled",
                        created_at=utcnow(), updated_at=utcnow())])
    db.commit()
    acct_id = acct.id

    service.delete_member(db, m, actor="admin")
    db.expire_all()
    a = db.get(ExAccount, acct_id)
    assert a is not None and a.member_id is None and a.name == "former member"  # the account and its history stay, anonymous
    bal = db.scalar(select(ExBalance).where(ExBalance.account_id == acct_id))
    assert bal is not None and (bal.available, bal.held) == (1000, 0)  # the open order's hold was given back
    assert sorted(db.scalars(select(ExOrder.status).where(ExOrder.account_id == acct_id))) == ["cancelled", "filled"]
