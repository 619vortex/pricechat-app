"""Price Chat on the Spark, PRODUCTION environment (2026-12-29, owner: "move it all", and yes to the preparation).

Run as the owner's login (it holds the Railway CLI session), never as root and never by the service:

    python3 docs/migration/spark/production_env.py OUT_DIR

Reads the live Railway service's variables (scripts/railway_api.py, the same read the deploy script does) and writes two files into
OUT_DIR (0700), both 0600, for `install_api_standby.sh --production` to install as root:

  production.live.env    exactly Railway's values, with the Railway-only names dropped and DATABASE_URL pointed at the Spark's copy.
                         Used only at the owner's go.
  production.muted.env   the same names, but every credential blanked (the standby check's rule), its own new APP_ENCRYPTION_KEY (so
                         secrets sealed in the database stay sealed), SCHEDULER_ENABLED=false and PRICECHAT_MUTED=true: the service
                         boots with production's configuration and can reach the internet, but cannot poll, post, charge or decrypt.

No value is printed: the summary lists counts and names only.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(HERE))

import standby_check as SC  # noqa: E402  the one credential rule, shared with the checks

DB_URL = "sqlite:////var/lib/pricechat-api/data/price_chat.db"
DROP_PREFIXES = ("RAILWAY_",)
DROP_EXACT = {"PORT"}


def credential(name: str) -> bool:
    return name in SC.FORBIDDEN_EXACT or name.startswith(SC.FORBIDDEN_PREFIXES) or (
        bool(SC.SECRETISH.search(name)) and name not in SC.ALLOWED_SECRETISH)


def line(k: str, v: str) -> str:
    if "\n" in v or "\r" in v:
        raise SystemExit(f"{k}: a multi-line value cannot go in a systemd environment file")
    if "'" in v:
        return '%s="%s"' % (k, v.replace("\\", "\\\\").replace('"', '\\"'))
    return "%s='%s'" % (k, v)


def build(src: dict[str, str]) -> tuple[dict[str, str], dict[str, str], list[str]]:
    live = {k: v for k, v in src.items() if not k.startswith(DROP_PREFIXES) and k not in DROP_EXACT}
    dropped = sorted(set(src) - set(live))
    live["DATABASE_URL"] = DB_URL
    live.pop("SECRETS_FILE", None)  # the app keeps secrets.json beside the database
    muted = {k: ("" if credential(k) else v) for k, v in live.items()}
    from cryptography.fernet import Fernet

    muted["APP_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    muted["SCHEDULER_ENABLED"] = "false"
    muted["PRICECHAT_MUTED"] = "true"
    return live, muted, dropped


def write(path: Path, env: dict[str, str], head: str) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(head)
        for k in sorted(env):
            f.write(line(k, env[k]) + "\n")
    os.replace(tmp, path)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    if os.geteuid() == 0:
        print("run as the owner's login, not root")
        return 2
    out = Path(argv[0]).expanduser()
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(out, 0o700)
    import railway_api as R

    src = R.variables()
    live, muted, dropped = build(src)
    write(out / "production.live.env", live, "# Price Chat production on the Spark: LIVE (Railway's values). Installed only at the owner's go.\n")
    write(out / "production.muted.env", muted, "# Price Chat production on the Spark: MUTED (no credential, no scheduler, own key).\n")
    blanked = sorted(k for k in live if credential(k) and live[k].strip())
    print(f"read {len(src)} names from Railway; dropped {len(dropped)} Railway-only names; live has {len(live)}, muted blanks {len(blanked)}")
    print("blanked while muted:", ", ".join(blanked))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
