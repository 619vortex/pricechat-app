"""Release candidate migration check (2026-12-01). On a throwaway SQLite file:
1. upgrade to production's head (0130_terminal_findings) and put a row in an existing table;
2. upgrade to the RC head: every new revision must be additive (only new tables), existing data untouched;
3. downgrade back to 0130 (the rollback path) and check the new tables are gone and the old data is still there;
4. upgrade to head again (a re-deploy after a rollback).

    cd backend && python ../ops/release/migration_check.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = Path(tempfile.mkdtemp(prefix="rc-mig-")) / "rc.db"
os.environ["DATABASE_URL"] = f"sqlite:///{DB.as_posix()}"
sys.path.insert(0, str(ROOT / "backend"))
PROD_HEAD = "0130_terminal_findings"
NEW = ["0131_intel_radar", "0132_radar_claims", "0133_radar_early", "0134_radar_viral", "0135_radar_graph", "0136_radar_catalysts", "0137_radar_research",
       "0138_kiwi_reconnect"]


def main() -> int:
    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, inspect, text

    cfg = Config(str(ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "backend" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", os.environ["DATABASE_URL"])
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    chain = []
    rev = script.get_revision(heads[0])
    while rev is not None and rev.revision != PROD_HEAD:
        chain.append(rev.revision)
        rev = script.get_revision(rev.down_revision) if rev.down_revision else None
    chain.reverse()
    print("heads:", heads, "| new since production:", chain)
    assert heads == [NEW[-1]] and chain == NEW, "unexpected migration chain"
    eng = create_engine(os.environ["DATABASE_URL"])

    def tables() -> set[str]:
        return set(inspect(eng).get_table_names())

    command.upgrade(cfg, PROD_HEAD)
    before = tables()
    with eng.begin() as c:
        c.execute(text("INSERT INTO tb_posts (source, message_id, text, headline, posted_at, features, outcome, match, created_at, updated_at) "
                       "VALUES ('WatcherGuru', 1, 'x', 'x', '2026-11-30 10:00:00', '{}', 'pending', '{}', '2026-11-30 10:00:00', '2026-11-30 10:00:00')"))
    command.upgrade(cfg, "head")
    added = tables() - before
    print("added tables:", sorted(added))
    assert before <= tables(), "a table disappeared on upgrade"
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM tb_posts")).scalar() == 1, "existing data changed"
    command.downgrade(cfg, PROD_HEAD)
    assert tables() == before, f"rollback left tables behind: {sorted(tables() - before)}"
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM tb_posts")).scalar() == 1, "rollback touched existing data"
    command.upgrade(cfg, "head")
    assert tables() - before == added
    print("OK: additive upgrade, data kept, clean downgrade to", PROD_HEAD, "and re-upgrade")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
