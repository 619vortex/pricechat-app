"""Verify the newest nightly production backup before any historical table is dropped (ops hygiene, 2026-12-17).

READ-ONLY against production. It reads the bucket credentials from the Railway variables (scripts/railway_api.py, the CLI's saved
login), LISTS backups/db/ and DOWNLOADS one copy into a local folder. It never writes to the bucket, Railway or the production
database, and never prints a secret (only object keys, sizes and counts).

  python scripts/verify_backup.py                     newest backup -> a temp folder: integrity, schema revision, candidate row counts
  python scripts/verify_backup.py --out D:/bk         keep the downloaded copy in D:/bk (default: a temp folder, deleted afterwards)
  python scripts/verify_backup.py --key backups/db/price_chat-20261217-105500.db.gz   a specific copy
  python scripts/verify_backup.py --file D:/bk/price_chat.db   check a copy already on disk (no download, no Railway access)
  python scripts/verify_backup.py --full              PRAGMA integrity_check (slow on 2.6 GB) instead of quick_check
  python scripts/verify_backup.py --json report.json  also write the report as JSON

Exit 0 only when: the copy downloads and gunzips, SQLite opens it, the integrity check says "ok", alembic_version has a revision,
and every candidate table exists. The report lists each candidate table's row count, to compare with the live numbers in
docs/ops/table-drop-candidates.md before anything is dropped. Dropping still needs the owner's approval.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time

PREFIX = "backups/db/"  # backend/app/services/db_backup.py

# docs/ops/table-drop-candidates.md: the historical tables that could be dropped later (requires a verified backup + owner approval)
CANDIDATE_TABLES = [
    "pokemon_provider_valuations", "pokemon_population_history", "pokemon_cards", "pokemon_price_snapshots", "pokemon_populations",
    "pokemon_sync_logs", "pokemon_reference_prices", "pokemon_listings", "pokemon_sales", "pokemon_top100_snapshots",
    "pokemon_valuation_points", "pokemon_holdings", "pokemon_holding_events", "pokemon_top100_events", "pokemon_portfolio_snapshots",
    "pokemon_pulse_posts", "pokemon_scans", "pokemon_portfolio_comments", "pokemon_portfolios", "pokemon_condition_votes",
    "pokemon_sources", "pokemon_watchlist", "pokemon_holding_photos", "pokemon_pulse_config", "pokemon_portfolio_reports",
    "vault_listings", "vault_requests", "vault_cards", "vault_redemptions", "vault_sources", "vault_card_photos",
    "vault_condition_records", "vault_events",
    "pl_candidates", "pl_decisions", "pl_posts", "pl_subscribers", "pl_state", "tb_posts",
    "social_opportunities", "content_opportunities", "topic_merge_suggestions", "cross_signals", "approval_requests",
    "combot_reputation", "combot_imports",
]


def check_db(path: str, tables: list[str] | None = None, full: bool = False) -> dict:
    """Open a copy READ-ONLY and report: integrity, schema revision, size, and the row count of each candidate table."""
    tables = CANDIDATE_TABLES if tables is None else tables
    out: dict = {"file": os.path.basename(path), "bytes": os.path.getsize(path), "problems": []}
    uri = "file:" + path.replace("\\", "/") + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    try:
        t = time.time()
        res = [r[0] for r in con.execute("PRAGMA integrity_check" if full else "PRAGMA quick_check").fetchall()]
        out["integrity"] = "ok" if res == ["ok"] else "; ".join(res[:5])
        out["integrity_check"] = "integrity_check" if full else "quick_check"
        out["integrity_s"] = round(time.time() - t, 1)
        if out["integrity"] != "ok":
            out["problems"].append(f"integrity: {out['integrity']}")
        try:
            out["alembic_version"] = [r[0] for r in con.execute("select version_num from alembic_version")]
        except sqlite3.DatabaseError:
            out["alembic_version"] = []
        if not out["alembic_version"]:
            out["problems"].append("no alembic_version revision: not a Price Chat database?")
        present = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        out["tables_total"] = len(present)
        counts: dict[str, int | None] = {}
        for name in tables:
            if name not in present:
                counts[name] = None
                out["problems"].append(f"missing table {name}")
                continue
            counts[name] = con.execute(f'select count(*) from "{name}"').fetchone()[0]
        out["rows"] = counts
    finally:
        con.close()
    out["ok"] = not out["problems"]
    return out


def _s3_and_bucket():
    """Bucket access from the production service's variables. Values are used, never printed."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import boto3
    import railway_api

    v = railway_api.variables()
    for k in ("PORTFOLIO_BUCKET", "PORTFOLIO_S3_KEY_ID", "PORTFOLIO_S3_SECRET"):
        if not v.get(k):
            raise SystemExit(f"{k} is not set on the production service: no backup bucket to read")
    s3 = boto3.client("s3", endpoint_url=v.get("PORTFOLIO_S3_ENDPOINT") or None, region_name=v.get("PORTFOLIO_S3_REGION") or "auto",
                      aws_access_key_id=v["PORTFOLIO_S3_KEY_ID"], aws_secret_access_key=v["PORTFOLIO_S3_SECRET"])
    return s3, v["PORTFOLIO_BUCKET"]


def list_backups(s3, bucket: str) -> list[dict]:
    objs, tok = [], None
    while True:
        kw = {"Bucket": bucket, "Prefix": PREFIX}
        if tok:
            kw["ContinuationToken"] = tok
        page = s3.list_objects_v2(**kw)
        objs += page.get("Contents") or []
        if not page.get("IsTruncated"):
            return sorted((o for o in objs if o["Key"].endswith(".db.gz")), key=lambda o: o["Key"])
        tok = page["NextContinuationToken"]


def download(s3, bucket: str, key: str, folder: str) -> str:
    gz = os.path.join(folder, "backup.db.gz")
    db = os.path.join(folder, os.path.basename(key)[:-3])
    s3.download_file(bucket, key, gz)  # a GET: nothing in the bucket changes
    with gzip.open(gz, "rb") as src, open(db, "wb") as dst:
        shutil.copyfileobj(src, dst, 1 << 24)
    os.unlink(gz)
    return db


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--key")
    ap.add_argument("--out")
    ap.add_argument("--file")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--json")
    a = ap.parse_args(argv)

    tmp = None
    if a.file:
        path, meta = a.file, {"source": "local file"}
    else:
        s3, bucket = _s3_and_bucket()
        copies = list_backups(s3, bucket)
        if not copies:
            print("FAILED: no backup in backups/db/")
            return 1
        print("newest copies:", ", ".join(f"{o['Key'].rsplit('/', 1)[-1]} ({o['Size'] / 1e6:.0f} MB)" for o in copies[-3:]))
        key = a.key or copies[-1]["Key"]
        obj = next((o for o in copies if o["Key"] == key), None)
        if obj is None:
            print(f"FAILED: {key} is not in backups/db/")
            return 1
        folder = a.out or (tmp := tempfile.mkdtemp(prefix="pc-backup-verify-"))
        os.makedirs(folder, exist_ok=True)
        print(f"downloading {key} ...")
        path = download(s3, bucket, key, folder)
        meta = {"source": key, "compressed_bytes": obj["Size"], "last_modified": str(obj.get("LastModified"))}
    try:
        rep = {**meta, **check_db(path, full=a.full)}
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"{rep['source']}: {rep['bytes'] / 1e6:.0f} MB, {rep['integrity_check']} {rep['integrity']} ({rep['integrity_s']} s), "
          f"revision {','.join(rep['alembic_version']) or '-'}, {rep['tables_total']} tables")
    for name, n in rep["rows"].items():
        print(f"  {name:32} {'MISSING' if n is None else n}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, indent=2, default=str)
    print("VERIFIED" if rep["ok"] else "FAILED: " + "; ".join(rep["problems"]))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
