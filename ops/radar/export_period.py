"""Out-of-sample replay data (owner, 2026-12-01: "Replay a different historical period without tuning against its results").

Downloads the newest production DB backup (read-only use of the backup bucket, like ops/intel/extract_news_backup.py), extracts ONLY the
News Desk's events (headline, summary, outlet names, links, each outlet's time, desk decisions) and the benchmark desks' posts (tb_posts:
headline and time) for a period, then deletes the DB copy. Same item format as backend/tests/fixtures/nd_replay_7d.json, with no labels.
Prints no secrets. Run from backend/ with the production variables injected:

    npx @railway/cli run --service api -- python ../ops/radar/export_period.py OUT.json TMPDIR 2026-11-23T15:30 2026-12-01T00:00

OUT.json is local working data (headlines and links of third-party outlets): keep it out of git.
"""
import gzip
import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backend"))
from app.config.settings import get_settings  # noqa: E402
from app.services import db_backup  # noqa: E402

out, tmpdir, start, end = sys.argv[1], sys.argv[2], sys.argv[3].replace("T", " "), sys.argv[4].replace("T", " ")
s = get_settings()
info = db_backup.newest(s)
print("backup taken_at", info["taken_at"])
s3 = db_backup._client(s)


def js(v):
    try:
        return json.loads(v) if isinstance(v, str) else (v or {})
    except Exception:  # noqa: BLE001
        return {}


with tempfile.TemporaryDirectory(dir=tmpdir) as tmp:
    gz, dbf = os.path.join(tmp, "b.db.gz"), os.path.join(tmp, "b.db")
    with open(gz, "wb") as f:
        s3.download_fileobj(s.portfolio_bucket, info["key"], f)
    with gzip.open(gz, "rb") as src, open(dbf, "wb") as dst:
        while c := src.read(1 << 24):
            dst.write(c)
    os.unlink(gz)
    con = sqlite3.connect(dbf)
    con.row_factory = sqlite3.Row
    items, posts = [], []
    for r in con.execute("SELECT id,kind,title,headline,summary,topic,category,evidence,sources,facts,status,slot,first_seen,released_at,created_at,why,"
                         "x_status,tg_status FROM nd_events WHERE first_seen >= ? AND first_seen < ? AND kind IN ('news','market','update')", (start, end)):
        srcs = [{"name": x.get("name") or x.get("outlet") or "", "url": x.get("url") or "", "at": x.get("at")}
                for x in (js(r["sources"]) if isinstance(js(r["sources"]), list) else []) if isinstance(x, dict)]
        items.append({"id": r["id"], "source": f"backup {info['taken_at']}", "kind": r["kind"], "title": r["title"], "headline": r["headline"],
                      "summary": (r["summary"] or "")[:600], "topic": r["topic"], "category": r["category"], "evidence": r["evidence"], "outlets": len(srcs),
                      "sources": srcs, "facts": js(r["facts"]), "first_seen": str(r["first_seen"]), "created_at": str(r["created_at"]),
                      "released_at": str(r["released_at"]) if r["released_at"] else None, "status": r["status"], "slot": r["slot"], "why_last": (r["why"] or "")[-200:],
                      "x_status": r["x_status"], "tg_status": r["tg_status"], "label": None, "label_why": ""})
    try:
        for r in con.execute("SELECT source,headline,posted_at FROM tb_posts WHERE posted_at >= ? AND posted_at < ?", (start, end)):
            posts.append({"source": r["source"], "headline": r["headline"], "posted_at": str(r["posted_at"])})
    except sqlite3.OperationalError as e:
        print("tb_posts:", e)
    con.close()
json.dump({"about": f"Out-of-sample News Desk period {start} .. {end}, from the production backup taken {info['taken_at']} (read-only). No labels.",
           "items": items, "benchmark_posts": posts}, open(out, "w", encoding="utf-8"), default=str, ensure_ascii=False)
print({"items": len(items), "news": sum(1 for i in items if i["kind"] == "news"), "benchmark_posts": len(posts)})
