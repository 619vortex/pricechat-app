"""Vortex AI brand (owner, 2026-12-20): no old name in anything a person can read, and nothing customers rely on was renamed."""

import ast
import importlib.util
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.orm import Session

from app import brand
from app.db.migrate import alembic_config
from app.db.session import build_engine
from app.models.members import Member, ReferralCode

BACKEND = Path(__file__).parents[1]
MIGRATION = BACKEND / "migrations" / "versions" / "0157_vortex_ai_brand.py"
OLD = re.compile(r"kiwi|🥝", re.I)
BARE = re.compile(r"\bVortex\b(?! AI| VPN)")
IDENTIFIER = re.compile(r"[a-z0-9_.:/\-]*")  # a key, route, module or file name on its own, never a sentence
LOG_CALLS = {"debug", "info", "warning", "error", "exception", "critical"}
# What may stay, taken out of a string before it is checked. Each is an id or an address that would break if it were renamed.
ALLOWED = [
    (r"KIWI_[A-Z_]+", "environment variables, named in owner-only job texts"),
    (r"KIWI-", "the paid anonymous key format"),
    (r"X-Kiwi-\w+", "request and response headers"),
    (r"/downloads/KiwiVPN-Setup\.exe", "a download address already shared"),
    (r"619vortex/KIWIVPN|kiwi-ash1", "the real repository and server names, in owner-only Finance"),
    (r"docs/KIWI_BRAIN\.md", "a file name"),
    (r"--kiwi\b", "a CSS variable"),
    (r"/api/kiwi/", "API routes"),
]
ALLOWED_IN = {  # whole strings, in one file only
    "app/gummy_game/pet_words.py": {"Kiwi", "🥝", "a kiwi"},  # the fruit, one of GUMMY's twelve foods
    "app/gummy_game/goals.py": {"🥝"},  # strips the old mark from stored text
}


def strings(source: str) -> list[tuple[int, str]]:
    """Every string in the code a person could be shown: docstrings and log lines are left out."""
    tree = ast.parse(source.lstrip("\ufeff"))
    skip: set[int] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):
            skip.add(id(n.value))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in LOG_CALLS and getattr(n.func.value, "id", "") in ("logger", "log"):
            skip.update(id(x) for a in n.args for x in ast.walk(a))
    return [(n.lineno, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip]


def old_names(source: str, file: str = "") -> list[str]:
    out = []
    for line, s in strings(source):
        if IDENTIFIER.fullmatch(s) or s in ALLOWED_IN.get(file, ()) or (file == "app/newsdesk/checks.py" and s.startswith("^(?:🔗|🥝|")):
            continue  # checks.py: the filter that recognises the signature of posts already sent
        left = s
        for pattern, _why in ALLOWED:
            left = re.sub(pattern, "", left)
        if OLD.search(left):
            out.append(f"{file}:{line} {s[:120]!r}")
    return out


def sources() -> list[tuple[str, str]]:
    return [(p.relative_to(BACKEND).as_posix(), p.read_text(encoding="utf-8")) for p in sorted((BACKEND / "app").rglob("*.py"))]


def test_no_old_name_in_any_text_of_the_app() -> None:
    found = [hit for file, src in sources() for hit in old_names(src, file)]
    assert found == [], "\n".join(found)


def test_the_scan_does_find_an_old_name() -> None:
    assert old_names('x = f"Open your Kiwi Passport, {name}"') and old_names('x = "🥝 Get VPN"') and old_names('x = "feed the kiwi"')
    assert old_names('x = "KIWI_LAUNCH opens Kiwi AI"')  # an allowed id doesn't excuse the rest of the sentence
    assert not old_names('"""Kiwi docs."""\nlogger.info("Kiwi job %s", 1)\nx = "kiwi.ask"\ny = "KIWI_LAUNCH is empty"')


def test_public_text_never_says_bare_vortex() -> None:
    """"Vortex" alone is the owner's private system. Owner-only text calls it the private Vortex."""
    found = [f"{file}:{line} {s[:120]!r}" for file, src in sources() for line, s in strings(src)
             if BARE.search(re.sub(r"(?i)\bprivate vortex\b", "", s))]
    assert found == [], "\n".join(found)


def test_menus_and_page_heads_use_the_new_names(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.settings import get_settings
    from app.seo import heads
    from app.tradingos import bot

    monkeypatch.setattr(get_settings(), "vpn_telegram_mode", "live", raising=False)
    menu = dict(bot.private_menu())
    assert "passport" in menu and "kiwi" not in menu and brand.VPN in menu["vpn"] and brand.AI in menu["services"]
    assert "/kiwi" in bot.PUBLIC and "/passport" in bot.PUBLIC  # the old command still works when typed
    assert not OLD.search(repr(menu)) and brand.VPN in repr(vars(heads)) and "Kiwi" not in repr({k: v for k, v in vars(heads).items() if k.isupper()})


# --- what customers already have keeps working ------------------------------------------------------------------------------


def test_old_invite_codes_resolve_and_new_ones_are_neutral(db: Session) -> None:
    from app.members import referrals, service

    old, new = service.create_member(db), service.create_member(db)
    db.add(ReferralCode(member_id=old.id, code="kiwi123456"))
    db.commit()
    assert referrals.owner_of(db, "KIWI123456").id == old.id and referrals.code_for(db, old) == "kiwi123456"  # type: ignore[union-attr]
    code = referrals.code_for(db, new)
    assert re.fullmatch(r"pc\d{6}", code) and referrals.owner_of(db, code).id == new.id  # type: ignore[union-attr]


def test_the_brand_names_cannot_be_taken_as_usernames(db: Session) -> None:
    from app.members import service

    for name in ("vortex", "VortexAI", "vortex_ai", "VortexVPN"):
        assert name.lower() in service.RESERVED
    assert re.fullmatch(r"Member\d{6}", service._neutral_username(db))


@pytest.mark.parametrize("signature", ["🥝 Price Chat", "🥝 Price Chat News", "Price Chat", "Price Chat · via Reuters", "Price Chat\nhttps://pricechat.live"])
def test_signatures_old_and_new_are_not_read_as_claims(signature: str) -> None:
    from app.newsdesk import checks

    assert checks.story_of(f"Nvidia shares fall 4%.\n\n{signature}") == "Nvidia shares fall 4%."


def test_a_claim_about_price_chat_is_still_checked() -> None:
    from app.newsdesk import checks

    claim = "Price Chat says Nvidia will double by June."
    assert checks.story_of(claim) == claim


# --- 0157: the names seeded into rows ----------------------------------------------------------------------------------------


def migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("m0157", MIGRATION)
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_the_migration_writes_exactly_what_the_app_seeds_today(db: Session) -> None:
    from app.finance import service as finance
    from app.members import catalog, rewards
    from app.predictions import service as predictions

    catalog.ensure_catalog(db)
    predictions.ensure_catalog(db)
    rewards.ensure_rewards(db)
    finance.ensure_seeded(db)
    db.commit()
    m = migration()
    for table, key_col, key, col, _old, new in m.RENAMES:
        got = db.execute(sa.text(f"SELECT {col} FROM {table} WHERE {key_col} = :k"), {"k": key}).scalar()
        assert got == new, (table, key, col)
    notes = set(db.execute(sa.text("SELECT availability_note FROM xp_rules WHERE event_type LIKE 'predictions.%'")).scalars())
    assert m.NOTE_NEW in notes and m.NOTE_OLD not in notes


def test_the_migration_renames_only_untouched_defaults_and_goes_back(tmp_path: Path) -> None:
    m = migration()
    engine = build_engine(f"sqlite:///{(tmp_path / 'brand.db').as_posix()}", enforce_foreign_keys=False)
    edited = ("ranks", "key", "golden", "name")  # renamed in the dashboard by the owner
    rows: dict[tuple[str, str, str], dict[str, str]] = {}
    for table, key_col, key, col, old, _new in m.RENAMES:
        rows.setdefault((table, key_col, key), {})[col] = "My Golden" if (table, key_col, key, col) == edited else old
    rows[("xp_rules", "event_type", "predictions.test")] = {"availability_note": m.NOTE_OLD}

    def insert(conn: Any, table: str, values: dict[str, Any], n: int) -> None:
        row = dict(values)
        for c in sa.inspect(conn).get_columns(table):  # the other required columns, with something valid
            if c["name"] in row or (c["nullable"] and not c.get("primary_key")):
                continue
            t = str(c["type"]).upper()
            row[c["name"]] = n if any(k in t for k in ("INT", "BOOL", "FLOAT", "NUMERIC")) else "{}" if "JSON" in t else \
                "2026-01-01 00:00:00" if "DATE" in t or "TIME" in t else f"x{n}"
        conn.execute(sa.text(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join(':' + k for k in row)})"), row)

    def read(conn: Any) -> dict[tuple[str, str, str], dict[str, str]]:
        return {k: {c: conn.execute(sa.text(f"SELECT {c} FROM {k[0]} WHERE {k[1]} = :k"), {"k": k[2]}).scalar() for c in cols} for k, cols in rows.items()}

    with engine.begin() as conn:
        config = alembic_config()
        config.attributes["connection"] = conn
        command.upgrade(config, "0156_investigations")
        for table in {k[0] for k in rows}:
            conn.execute(sa.text(f"DELETE FROM {table}"))
        for n, ((table, key_col, key), cols) in enumerate(rows.items(), 1):
            insert(conn, table, {key_col: key, **cols}, n)
        before = read(conn)
        command.upgrade(config, "0157_vortex_ai_brand")
        after = read(conn)
        for table, key_col, key, col, _old, new in m.RENAMES:
            assert after[(table, key_col, key)][col] == ("My Golden" if (table, key_col, key, col) == edited else new)
        assert after[("xp_rules", "event_type", "predictions.test")]["availability_note"] == m.NOTE_NEW
        command.downgrade(config, "0156_investigations")
        assert read(conn) == before
    engine.dispose()
