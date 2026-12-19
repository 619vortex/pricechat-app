"""What X actually cost per day (read-only, from the newest production backup): reads, writes and their cost per UTC day, plus the configured
caps. For sizing the Viral Radar inside the existing $30/month (owner, 2026-12-01). Prints no secrets.

    npx @railway/cli run --service api -- python ../ops/radar/x_usage.py TMPDIR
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

s = get_settings()
info = db_backup.newest(s)
s3 = db_backup._client(s)
with tempfile.TemporaryDirectory(dir=sys.argv[1]) as tmp:
    gz, dbf = os.path.join(tmp, "b.db.gz"), os.path.join(tmp, "b.db")
    with open(gz, "wb") as f:
        s3.download_fileobj(s.portfolio_bucket, info["key"], f)
    with gzip.open(gz, "rb") as src, open(dbf, "wb") as dst:
        while c := src.read(1 << 24):
            dst.write(c)
    os.unlink(gz)
    con = sqlite3.connect(dbf)
    rows = con.execute("SELECT platform, usage FROM connector_state").fetchall()
    con.close()
out = {"backup": str(info["taken_at"]), "caps": {"daily_usd": s.x_daily_budget_usd, "monthly_usd": s.x_monthly_budget_usd,
                                                  "viral_radar_daily_usd": getattr(s, "viral_radar_daily_usd", None),
                                                  "x_perf_history_daily_usd": getattr(s, "x_perf_history_daily_usd", None)}}
for platform, usage in rows:
    u = json.loads(usage) if isinstance(usage, str) else (usage or {})
    if "x" in str(platform).lower():
        out["days"] = {k: v for k, v in sorted(u.items()) if not k.startswith("_")}
print(json.dumps(out, indent=1))
