"""The old-versus-new comparison (app.intel.compare) on two small databases: what counts, what is a repeat, who was first."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.intel import compare as C

T0 = datetime(2026, 12, 21, 8, tzinfo=timezone.utc)


def db(path: Path, rows: list[tuple]) -> Path:
    c = sqlite3.connect(path)
    c.execute("create table inv_cases (id integer primary key, status text, trigger text)")
    c.execute("create table inv_drafts (id integer primary key, case_id int, headline text, chart_meta text, licence text, chart_png blob)")
    for i, (head, minutes, drafted_after, licence, decision, who, status) in enumerate(rows, 1):
        ev = T0 + timedelta(minutes=minutes)
        meta = {"event_at": ev.isoformat(), "drafted_at": (ev + timedelta(minutes=drafted_after)).isoformat(), "live": True}
        if decision:
            meta["desk"] = {"decision": decision, "measures": {"originality": {"value": 85 if "most since" in head else 20}}}
        c.execute("insert into inv_cases values (?, ?, ?)", (i, status, json.dumps({"ticker": who})))
        c.execute("insert into inv_drafts values (?, ?, ?, ?, ?, ?)", (i, i, head, json.dumps(meta), licence, b"png" if i % 2 else None))
    c.commit()
    c.close()
    return path


def test_both_newsrooms_are_counted_alike_and_the_faster_one_is_named(tmp_path: Path) -> None:
    old = db(tmp_path / "old.db", [
        ("ACME agrees to buy Bolt for $3.2 billion.", 10, 30, "publishable", None, "ACME", "verified"),
        ("ACME to buy Bolt for $3.2 billion in cash.", 20, 5, "publishable", None, "ACME", "verified"),      # a repeat
        ("Gold falls on GMX.", 30, 2, "blocked", None, "GOLD", "verified"),                                 # could not go out
        ("Before the trial began.", -90, 1, "publishable", None, "OLD", "verified"),                        # the backlog never counts
        ("Refused.", 40, 1, "publishable", None, "X", "rejected")])
    new = db(tmp_path / "new.db", [
        ("ACME agrees to buy Bolt for $3.2 billion in cash.", 10, 4, "publishable", "lead", "ACME", "verified"),
        ("Zed director buys $2 million of shares, the most since at least 2021.", 50, 3, "publishable", "run", "ZED", "verified"),
        ("Held story.", 60, 3, "publishable", "hold", "Q", "verified")])
    r = C.build(old, new, T0, now=T0 + timedelta(hours=2))
    assert (r["old"]["verified"], r["old"]["out"], r["old"]["duplicates"]) == (3, 2, 1)
    assert (r["new"]["verified"], r["new"]["out"], r["new"]["duplicates"]) == (3, 2, 0)
    assert r["new"]["original_by_wording"] == 1 and r["new"]["original_by_own_measure"] == 1 and r["old"]["original_by_own_measure"] is None
    h = r["head_to_head"]
    assert h["both_told"] == 1 and h["new_first"] == 1 and h["median_new_minus_old_min"] == -26.0 and h["only_new"] == 1 and h["only_old"] == 1
    assert r["new"]["minutes_to_story_live"]["median"] == 3.5



def test_who_was_first_is_timed_only_when_both_were_watching(tmp_path: Path) -> None:
    """A newsroom started later reads the same events days afterwards: being "second by 2,849 minutes" then says nothing about speed."""
    old = db(tmp_path / "old.db", [("ACME agrees to buy Bolt for $3.2 billion.", 10, 5, "publishable", None, "ACME", "verified")])
    new = db(tmp_path / "new.db", [("ACME agrees to buy Bolt for $3.2 billion in cash.", 10, 2849, "publishable", "lead", "ACME", "verified")])
    c = sqlite3.connect(new)
    c.execute("update inv_drafts set chart_meta = json_set(chart_meta, '$.live', json('false'))")
    c.commit()
    h = C.build(old, new, T0)["head_to_head"]
    assert h["both_told"] == 1 and h["both_live"] == 0 and h["median_new_minus_old_min"] is None and h["old_first"] == 0
