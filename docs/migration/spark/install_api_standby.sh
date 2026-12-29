#!/usr/bin/env bash
# install_api_standby.sh - the Price Chat API as a STANDBY replica on the owner's DGX Spark (migration stage S1, 2026-12-18).
#
#   sudo bash docs/migration/spark/install_api_standby.sh --db FILE --sha256 HEX    install / update, restore FILE (.db or .db.gz),
#                                                                                   migrate, run every check, start (127.0.0.1 only)
#   sudo bash docs/migration/spark/install_api_standby.sh                           update the code; keep the restored database
#   sudo bash docs/migration/spark/install_api_standby.sh --check-only              every check, change nothing, print the table
#   sudo bash docs/migration/spark/install_api_standby.sh --uninstall [--purge]     stop + disable; --purge also deletes the database
#                                                                                   copy, the env file, the code and the user
# Options: --port N (default 8710, loopback only)   --vortex-repo PATH (the owner's Vortex checkout, hidden; default: detected)
#
# PRODUCTION (2026-12-29, owner: "move it all" to the Spark; docs/migration/SPARK_MIGRATION.md option T):
#   sudo bash install_api_standby.sh --production --env-dir DIR [--db FILE --sha256 HEX]    MUTED: production's configuration with every
#        credential blanked and no scheduler (production_env.py writes DIR); internet allowed, private networks shut; 127.0.0.1:8711
#   sudo bash install_api_standby.sh --production --live --secrets FILE [--db FILE --sha256 HEX]    LIVE, only at the owner's go:
#        Railway's values and the secrets store; the scheduler (and with it the Telegram bot) runs. Railway must be stopped first.
#   The standby unit is stopped and disabled by either: one database, one service.
#
# What a standby is: production's code on a RESTORED copy of the database. It proves the code boots, the migrations apply and health
# is green, and it is measured. It never acts: STANDBY_REPLICA=true refuses every background job and every outbound request
# in-process (backend/app/standby.py); systemd allows it loopback only (IPAddressDeny=any); a uid firewall rejects every new outbound
# connection, Ollama and the owner's ports included; its environment holds no publishing, payment, bucket or Railway credential
# (checked at every start); its APP_ENCRYPTION_KEY is generated here, so secrets sealed in the restored database stay sealed.
#
# What it never does: touch the owner's Vortex, Ollama, the Kiwi worker or the Price Chat workers; open a port to the LAN or the
# internet; read or print a secret; contact Railway. Railway stays the live service. Fail closed: when the owner security check or
# an isolation check fails, the standby is not started. The database copy holds members' personal data: it lives in
# /var/lib/pricechat-api (0700 pricechat-api), unreadable by the owner's login, Vortex, Kiwi and the workers; --uninstall --purge
# deletes it.
set -euo pipefail
umask 022

U=pricechat-api
OPT=/opt/pricechat-api
STATE=/var/lib/pricechat-api
DATA=$STATE/data
DB=$DATA/price_chat.db
ETC=/etc/pricechat-api
ENVF=$ETC/standby.env
PROBES=$ETC/probes.json
SYSD=/etc/systemd/system
UNIT=pricechat-api-standby
STATUS=$OPT/STATUS.json
PYVER=3.14   # production's Python (CI and Railway)
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"   # docs/migration/spark of the checkout this installer comes from
ROOT="$(cd "$HERE/../../.." && pwd)"

MODE=install; PURGE=0; DBFILE=""; SHA=""; PORT=""; VORTEX_REPO=""; PRODUCTION=0; LIVE=0; ENVDIR=""; SECRETS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --check-only) MODE=check; shift;;
    --uninstall) MODE=uninstall; shift;;
    --purge) PURGE=1; shift;;
    --db) DBFILE="${2:-}"; shift 2 || { echo "--db FILE" >&2; exit 2; };;
    --sha256) SHA="$(printf '%s' "${2:-}" | tr 'A-F' 'a-f')"; shift 2 || { echo "--sha256 HEX" >&2; exit 2; };;
    --port) PORT="${2:-}"; shift 2 || { echo "--port N" >&2; exit 2; };;
    --vortex-repo) VORTEX_REPO="${2:-}"; shift 2;;
    --production) PRODUCTION=1; shift;;
    --live) LIVE=1; shift;;
    --env-dir) ENVDIR="${2:-}"; shift 2 || { echo "--env-dir DIR" >&2; exit 2; };;
    --secrets) SECRETS="${2:-}"; shift 2 || { echo "--secrets FILE" >&2; exit 2; };;
    -h|--help) sed -n '2,25p' "$0"; exit 0;;
    *) echo "unknown option $1" >&2; exit 2;;
  esac
done
if [ $PRODUCTION = 1 ]; then
  UNIT=pricechat-api; ENVF=$ETC/production.env; PORT="${PORT:-8711}"; CHECKFLAGS="--production"
  [ $LIVE = 1 ] && [ -z "$SECRETS" ] && [ "$MODE" = install ] && { echo "--live needs --secrets FILE (the secrets store copied from Railway)" >&2; exit 2; }
else
  PORT="${PORT:-8710}"; CHECKFLAGS=""
  [ $LIVE = 1 ] && { echo "--live is only for --production" >&2; exit 2; }
fi
case "$PORT" in ''|*[!0-9]*) echo "--port must be a number" >&2; exit 2;; esac

# ---------------------------------------------------------------- table
ROWS=(); NFAIL=0; NWARN=0
row() { # row PASS|FAIL|WARN|INFO name detail
  ROWS+=("$(printf '%-5s %-30s %s' "$1" "$2" "${3:-}")")
  printf '  %-5s %-30s %s\n' "$1" "$2" "${3:-}"
  [ "$1" = FAIL ] && NFAIL=$((NFAIL+1)); [ "$1" = WARN ] && NWARN=$((NWARN+1)); return 0
}
write_status() {
  [ -d $OPT ] || return 0
  local tmp; tmp="$(mktemp -p $OPT .status.XXXXXX)"
  {
    printf '{"host": "%s", "at": "%s", "mode": "%s", "result": "%s", "fail": %d, "warn": %d, "commit": "%s", "port": %s,\n' \
      "$(hostname)" "$(date -u +%FT%TZ)" "$MODE" "$([ $NFAIL -eq 0 ] && echo PASS || echo FAIL)" $NFAIL $NWARN \
      "$(cat $OPT/COMMIT 2>/dev/null || echo -)" "$PORT"
    printf ' "rows": [\n'
    local i n=${#ROWS[@]}
    for i in "${!ROWS[@]}"; do
      printf '  %s%s\n' "$(printf '%s' "${ROWS[$i]}" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')" "$([ $((i+1)) -lt $n ] && echo ,)"
    done
    printf ' ]}\n'
  } > "$tmp"
  chmod 0644 "$tmp"; mv -f "$tmp" $STATUS
}
table() {
  echo
  echo "============ PRICE CHAT API STANDBY · $(hostname) · $(date -u +%FT%TZ) ============"
  echo "code $(cat $OPT/COMMIT 2>/dev/null || echo '-')   source $ROOT   status file $STATUS"
  printf '%s\n' "${ROWS[@]}"
  echo "RESULT: $([ $NFAIL -eq 0 ] && echo PASS || echo FAIL)  ($NFAIL fail, $NWARN warn)"
  echo "=========================================================================================="
  write_status
}
die() { row FAIL "$1" "$2"; table; exit 1; }

[ "$(id -u)" -eq 0 ] || { echo "run with sudo: sudo bash $0 $*" >&2; exit 1; }
[ "$(uname -s)" = Linux ] || { echo "Linux only" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemd required" >&2; exit 1; }

OWNER="${SUDO_USER:-}"; OWNER_HOME=""
[ -n "$OWNER" ] && [ "$OWNER" != root ] && OWNER_HOME="$(getent passwd "$OWNER" | cut -d: -f6)"
if [ -z "$VORTEX_REPO" ]; then
  for d in /opt/vortex /srv/vortex ${OWNER_HOME:+"$OWNER_HOME/BRAIN" "$OWNER_HOME/BRAIN-main" "$OWNER_HOME/robot-brain" "$OWNER_HOME/vortex"}; do
    [ -d "$d/.git" ] && VORTEX_REPO="$d" && break
  done
fi
if [ -z "$VORTEX_REPO" ] && [ -f $SYSD/kiwi-worker.service ]; then   # the path the Kiwi installer already hides
  VORTEX_REPO="$(sed -n 's/^InaccessiblePaths=-\([^ ]*\) .*/\1/p' $SYSD/kiwi-worker.service | head -1)"
  [ -d "$VORTEX_REPO" ] || VORTEX_REPO=""
fi
installed() { id $U >/dev/null 2>&1 && [ -f $SYSD/$UNIT.service ]; }

# ---------------------------------------------------------------- uninstall
if [ "$MODE" = uninstall ]; then
  for u in $UNIT pricechat-api-check pricechat-api-firewall; do systemctl disable --now $u.service 2>/dev/null || true; done
  [ -x $OPT/pricechat-api-firewall.sh ] && $OPT/pricechat-api-firewall.sh remove || true
  if [ $PURGE = 1 ]; then
    rm -rf "$STATE" "$ETC" "$OPT" $SYSD/$UNIT.service $SYSD/pricechat-api-check.service $SYSD/pricechat-api-firewall.service
    systemctl daemon-reload
    id $U >/dev/null 2>&1 && userdel $U 2>/dev/null || true
    echo "Standby removed and purged: the database copy, env file, code and user $U are deleted. Railway, Vortex, Kiwi and the"
    echo "Price Chat workers are untouched (pricechat.slice is kept: the workers use it)."
  else
    echo "Standby stopped and disabled; its firewall rules removed. Kept: $DB (the database copy), $ETC, $OPT, user $U."
    echo "Delete everything, including the copy of members' data:  sudo bash $0 --uninstall --purge"
  fi
  exit 0
fi

# ================================================================ 1. owner security gate (read-only; a FAIL stops everything)
echo "== 1. Owner security check (read-only; any FAIL stops the install)"
SEC=""
for f in /opt/kiwi-worker/spark_security_check.sh ${OWNER_HOME:+"$OWNER_HOME/kiwi-worker-src/tools/spark_security_check.sh"} \
         ${VORTEX_REPO:+"$VORTEX_REPO/tools/spark_security_check.sh"}; do
  [ -f "$f" ] && SEC="$f" && break
done
if [ -z "$SEC" ]; then
  die owner_security "spark_security_check.sh not found (it ships with the Kiwi worker: ~/kiwi-worker-src/tools/). Install the Kiwi worker first"
fi
EXPO="$(mktemp)"
bash "$SEC" ${VORTEX_REPO:+"$VORTEX_REPO"} --json "$EXPO" >/dev/null 2>&1 || true
if [ ! -s "$EXPO" ]; then rm -f "$EXPO"; die owner_security "$SEC produced no result"; fi
while IFS='=' read -r k v; do
  case "$v" in pass) row PASS "owner:$k";; warn) row WARN "owner:$k" "see the security check's report";; *) row FAIL "owner:$k" "owner Vortex exposure: fix it before a database copy lands here";; esac
done < <(python3 -c 'import json,sys
for k,v in json.load(open(sys.argv[1])).get("checks",{}).items(): print("%s=%s"%(k,v))' "$EXPO")
rm -f "$EXPO"
row INFO vortex_repo "${VORTEX_REPO:-not found (pass --vortex-repo PATH)}: hidden from the standby"
if [ $NFAIL -gt 0 ]; then
  row FAIL security_gate "the owner security check failed: nothing installed, nothing restored, nothing started"; table; exit 1
fi

# ================================================================ 2. host prerequisites
echo "== 2. Host prerequisites"
row INFO arch "$(uname -m) $(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-}")"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' && row PASS python3 "$(python3 -V 2>&1) (bootstrap only)" || die python3 "python3 >= 3.10 required"
command -v iptables >/dev/null && row PASS iptables "$(iptables -V 2>/dev/null)" || die iptables "iptables missing (sudo apt install iptables)"
SDV="$(systemctl --version 2>/dev/null | awk 'NR==1 {print $2}' || true)"
[ "${SDV:-0}" -ge 247 ] 2>/dev/null && row PASS systemd "version $SDV (IPAddressDeny, ProtectProc)" || die systemd "systemd >= 247 required (have ${SDV:-?})"
command -v cc >/dev/null && row PASS compiler "$(cc --version 2>/dev/null | head -1)" || row WARN compiler "no C compiler: a dependency without an aarch64 wheel would fail (sudo apt install build-essential)"
FREE_GB=$(df -BG --output=avail /var/lib | tail -1 | tr -dc 0-9)
if [ "${FREE_GB:-0}" -ge 15 ]; then row PASS disk "${FREE_GB} GB free under /var/lib"
elif [ "$MODE" = check ]; then row WARN disk "only ${FREE_GB} GB free under /var/lib"
else die disk "only ${FREE_GB} GB free under /var/lib; need 15 GB (2.7 GB database + migrations + venv)"; fi
LISTEN="$(ss -Htlnp "sport = :$PORT" 2>/dev/null || true)"
if [ -n "$LISTEN" ] && ! printf '%s' "$LISTEN" | grep -q uvicorn && ! systemctl is-active --quiet $UNIT; then
  die port "port $PORT is already used by another program (pass --port N)"
fi
row PASS port "127.0.0.1:$PORT"

# ---------------------------------------------------------------- isolation checks (shared by install and check-only)
verify_isolation() {
  echo "== 4. Isolation (as $U: in the service sandbox, then with the uid firewall alone)"
  $OPT/pricechat-api-firewall.sh status >/dev/null 2>&1 && row PASS firewall "$($OPT/pricechat-api-firewall.sh status | tr '\n' ' ')" \
    || row FAIL firewall "uid firewall chain missing"
  rm -f $STATE/check.json
  systemctl reset-failed pricechat-api-check.service 2>/dev/null || true
  systemctl start pricechat-api-check.service 2>/dev/null || true
  if [ -s $STATE/check.json ]; then
    while IFS='|' read -r s n d; do row "$s" "iso:$n" "$d"; done < <(python3 -c 'import json,sys
for n,c in json.load(open(sys.argv[1]))["checks"].items(): print("%s|%s|%s"%(c["status"],n,c["detail"]))' $STATE/check.json)
  else
    row FAIL iso:sandbox "the sandboxed check produced no result: journalctl -u pricechat-api-check -n 30 --no-pager"
  fi
  if runuser -u $U -- env -i PATH=/usr/bin:/bin HOME=$STATE $OPT/venv/bin/python $OPT/standby_check.py $CHECKFLAGS --network-only --quiet >/dev/null 2>&1; then
    row PASS iso:uid_firewall_alone "$([ $PRODUCTION = 1 ] && echo "internet only: no LAN, no loopback service" || echo "no internet, no LAN, no loopback service") even outside the sandbox"
  else
    row FAIL iso:uid_firewall_alone "a connection succeeded with the firewall alone: runuser -u $U -- $OPT/venv/bin/python $OPT/standby_check.py --network-only"
  fi
  # tenant isolation of the database copy (it holds members' personal data)
  for who in kiwi-worker pricechat-worker ${OWNER:+"$OWNER"}; do
    id "$who" >/dev/null 2>&1 || continue
    if runuser -u "$who" -- test -r "$DB" 2>/dev/null || runuser -u "$who" -- test -x "$STATE" 2>/dev/null; then
      row FAIL "tenant:$who" "can reach the database copy"
    else
      row PASS "tenant:$who" "cannot read $STATE"
    fi
  done
  local mode; mode="$(stat -c '%a %U' "$STATE" 2>/dev/null || echo '?')"
  [ "$mode" = "700 $U" ] && row PASS fs:state_dir "$STATE $mode" || row FAIL fs:state_dir "$STATE is '$mode', want '700 $U'"
  local em; em="$(stat -c '%a %U' "$ENVF" 2>/dev/null || echo '?')"
  [ "$em" = "600 root" ] && row PASS fs:env_file "$ENVF $em" || row FAIL fs:env_file "$ENVF is '$em', want '600 root'"
}

run_as_user_py() { # run_as_user_py CODE: python as $U with the standby's environment (for migrations and revision checks)
  local -a ev=(PATH=/usr/bin:/bin HOME=$STATE PYTHONPATH=$OPT/current/backend PYTHONDONTWRITEBYTECODE=1)
  local line k v
  while IFS= read -r line; do
    case "$line" in ''|'#'*) continue;; esac
    k="${line%%=*}"; v="${line#*=}"
    case "$v" in \'*\') v="${v:1:${#v}-2}";; esac
    ev+=("$k=$v")
  done < $ENVF
  ( cd $OPT/current/backend && runuser -u $U -- env -i "${ev[@]}" $OPT/venv/bin/python -c "$1" )
}

service_checks() {
  echo "== 6. The standby"
  if ! systemctl is-active --quiet $UNIT; then row FAIL service "$UNIT is not running: journalctl -u $UNIT -n 50 --no-pager"; return; fi
  local live="" i
  for i in $(seq 1 90); do
    live="$(curl -s -m 3 "http://127.0.0.1:$PORT/api/health/live" || true)"
    printf '%s' "$live" | grep -q '"status":"ok"' && break; sleep 2
  done
  printf '%s' "$live" | grep -q '"status":"ok"' && row PASS health:live "$live" || row FAIL health:live "no healthy answer on 127.0.0.1:$PORT within 180 s"
  local addrs; addrs="$(ss -Htln "sport = :$PORT" | awk '{print $4}' | sort -u | tr '\n' ' ')"
  if [ -n "$addrs" ] && ! printf '%s' "$addrs" | tr ' ' '\n' | grep -v '^$' | grep -qv "^127\.0\.0\.1:$PORT$"; then
    row PASS listen "loopback only: $addrs"
  else
    row FAIL listen "listening beyond loopback or not at all: '$addrs'"
  fi
  local inv; inv="$(systemctl show -p InvocationID --value $UNIT)"   # this run's log only
  local log; log="$(journalctl _SYSTEMD_INVOCATION_ID="$inv" --no-pager -o cat 2>/dev/null | tail -n 400 || true)"
  if [ $PRODUCTION = 1 ] && [ $LIVE = 1 ]; then
    printf '%s' "$log" | grep -q "scheduler=off" && row FAIL live:scheduler "LIVE but the API reported scheduler=off" || row PASS live:scheduler "scheduler on"
    printf '%s' "$log" | grep -q "telegram=not configured" && row FAIL live:telegram "LIVE but Telegram is not configured" || row PASS live:telegram "Telegram configured"
  elif [ $PRODUCTION = 1 ]; then
    printf '%s' "$log" | grep -q "scheduler=off" && row PASS muted:scheduler_off "scheduler=off" || row FAIL muted:scheduler_off "the API did not report scheduler=off"
    printf '%s' "$log" | grep -q "telegram=not configured" && row PASS muted:telegram "Telegram not configured (muted)" || row FAIL muted:telegram "Telegram looks configured while muted"
  else
  printf '%s' "$log" | grep -q "STANDBY REPLICA: outbound" && row PASS guard:outbound "in-process refusal active" || row FAIL guard:outbound "the STANDBY REPLICA line is missing from the log"
  printf '%s' "$log" | grep -q "BACKGROUND JOBS REFUSED" && row PASS guard:scheduler "every background job refused" || row FAIL guard:scheduler "the scheduler refusal line is missing"
  printf '%s' "$log" | grep -q "scheduler=off" && row PASS guard:scheduler_off "scheduler=off" || row FAIL guard:scheduler_off "the API did not report scheduler=off"
  printf '%s' "$log" | grep -q "telegram=not configured" && row PASS guard:telegram "Telegram not configured" || row FAIL guard:telegram "Telegram looks configured"
  fi
  if [ $PRODUCTION = 0 ]; then
  local n_ref; n_ref="$(printf '%s' "$log" | grep -c "PublishingRefused\|outbound requests are refused (" || true)"
  row INFO guard:refusals "$n_ref outbound attempts refused since start (startup self-tests try a few)"
  fi
  local rev; rev="$(run_as_user_py 'import os,sqlite3
from app.db.migrate import _script_heads
db=os.environ["DATABASE_URL"][len("sqlite:///"):]
c=sqlite3.connect("file:"+db+"?mode=ro",uri=True)
cur=sorted(r[0] for r in c.execute("select version_num from alembic_version"))
print(("OK " if tuple(cur)==_script_heads() else "DIFF ")+",".join(cur)+" code "+",".join(_script_heads()))' 2>/dev/null || echo "ERR")"
  case "$rev" in OK*) row PASS migrations "${rev#OK }";; *) row FAIL migrations "${rev}";; esac
  local mem peak cpu   # "[not set]" on some systemd versions: digits only
  mem="$(systemctl show -p MemoryCurrent --value $UNIT 2>/dev/null | tr -dc 0-9)"
  peak="$(systemctl show -p MemoryPeak --value $UNIT 2>/dev/null | tr -dc 0-9)"
  cpu="$(systemctl show -p CPUUsageNSec --value $UNIT 2>/dev/null | tr -dc 0-9)"
  row INFO memory "current $(( ${mem:-0} / 1048576 )) MB, peak $(( ${peak:-0} / 1048576 )) MB (limit 4 GB)"
  row INFO cpu "$(( ${cpu:-0} / 1000000000 )) CPU-s since start"
  row INFO restarts "$(systemctl show -p NRestarts --value $UNIT)"
  local counts; counts="$(python3 - "$DB" <<'PY' 2>/dev/null || echo "unreadable"
import sqlite3, sys
c = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
out = []
for t in ("members", "telegram_messages", "ts_liquidations", "mm_series", "intel_jobs", "nd_events", "ex_entries"):
    try:
        out.append("%s=%d" % (t, c.execute('select count(*) from "%s"' % t).fetchone()[0]))
    except sqlite3.Error:
        out.append(t + "=?")
print(" ".join(out))
PY
)"
  row INFO rows "$counts (compare: docs/migration/BACKUP_VERIFIED.md)"
  if [ -f $STATE/restore.json ]; then
    row INFO restored_from "$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["file"], d["sha256"][:16], d["at"])' $STATE/restore.json 2>/dev/null || echo '?')"
  fi
}

# ---------------------------------------------------------------- check-only
if [ "$MODE" = check ]; then
  if installed; then
    verify_isolation
    service_checks
  else
    row INFO not_installed "not installed yet: run with --db FILE --sha256 HEX"
  fi
  table; [ $NFAIL -eq 0 ]; exit $?
fi

# ================================================================ 3. install
echo "== 3. Install"
# 3a. the user: system account, no shell, no login, own group only
if ! id $U >/dev/null 2>&1; then
  useradd --system --user-group --home-dir $STATE --no-create-home --shell /usr/sbin/nologin $U
fi
for g in sudo admin wheel docker adm lxd libvirt disk video render kiwi-worker pricechat-worker; do
  id -nG $U | tr ' ' '\n' | grep -qx $g && gpasswd -d $U $g >/dev/null 2>&1 || true
done
row PASS user "$U (uid $(id -u $U)) groups: $(id -nG $U)"
install -d -o $U -g $U -m 0700 $STATE $DATA $DATA/uploads $STATE/cache
install -d -o root -g root -m 0755 $ETC $OPT $OPT/releases

# 3b. code: a release per commit, root-owned, read-only to the standby. Only a CLEAN checkout is installed.
GIT=(git -c safe.directory='*' -C "$ROOT")
COMMIT="$("${GIT[@]}" rev-parse --short=12 HEAD 2>/dev/null || true)"
[ -n "$COMMIT" ] || die code "$ROOT is not a git checkout"
DIRTY="$("${GIT[@]}" status --porcelain -- backend docs/migration 2>/dev/null | head -5)"
[ -z "$DIRTY" ] || die code "local changes in the checkout (backend/ or docs/migration/): $(printf '%s' "$DIRTY" | tr '\n' ' ')"
REL=$OPT/releases/$COMMIT
if [ ! -d "$REL" ]; then
  rm -rf "$REL.new"; install -d -m 0755 "$REL.new"
  tar -C "$ROOT" --exclude=__pycache__ --exclude=.venv --exclude=.pytest_cache --exclude='backend/data' -cf - backend docs/migration | tar -C "$REL.new" -xf -
  chown -R root:root "$REL.new"; chmod -R go-w "$REL.new"
  mv "$REL.new" "$REL"
fi
ln -sfn "$REL" $OPT/current.new && mv -Tf $OPT/current.new $OPT/current
printf '%s\n' "$COMMIT" > $OPT/COMMIT
printf '%s\n' "$("${GIT[@]}" rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')" > $OPT/BRANCH
install -m 0755 "$HERE/pricechat-api-firewall.sh" $OPT/pricechat-api-firewall.sh
install -m 0644 "$HERE/standby_check.py" $OPT/standby_check.py
[ -f "$HERE/pricechat-api.service" ] && install -m 0644 "$HERE/pricechat-api.service" $OPT/pricechat-api.service
{ ls -1dt $OPT/releases/*/ 2>/dev/null | grep -v "^$REL/\?$" | tail -n +3 | xargs -r rm -rf; } || true   # keep the current + 2 newest
row PASS code "$REL (branch $(cat $OPT/BRANCH), commit $COMMIT)"

# 3c. Python $PYVER (production's version) in its own venv, never the owner's. uv fetches the interpreter; pip-installed into a
#     bootstrap venv (no curl | sh).
if [ ! -x $OPT/bootstrap/bin/uv ]; then
  rm -rf $OPT/bootstrap
  if ! python3 -m venv $OPT/bootstrap >/dev/null 2>&1; then
    rm -rf $OPT/bootstrap
    { apt-get install -y python3-venv >/dev/null 2>&1 || { apt-get update >/dev/null 2>&1 && apt-get install -y python3-venv >/dev/null 2>&1; }; } || die venv "python3-venv could not be installed"
    python3 -m venv $OPT/bootstrap || die venv "could not create $OPT/bootstrap"
  fi
  $OPT/bootstrap/bin/pip install -q --upgrade pip >/dev/null 2>&1 || true
  $OPT/bootstrap/bin/pip install -q 'uv>=0.5' || die uv "pip install uv failed"
fi
export UV_PYTHON_INSTALL_DIR=$OPT/python UV_CACHE_DIR=$OPT/.cache/uv
if ! [ -x $OPT/venv/bin/python ] || ! $OPT/venv/bin/python -c "import sys; sys.exit(0 if '%d.%d' % sys.version_info[:2] == '$PYVER' else 1)" 2>/dev/null; then
  $OPT/bootstrap/bin/uv python install $PYVER >/dev/null || die python$PYVER "uv could not install Python $PYVER"
  rm -rf $OPT/venv
  $OPT/bootstrap/bin/uv venv -q --python $PYVER $OPT/venv || die venv "uv venv failed"
fi
grep -v '^--prefer-binary' "$REL/backend/requirements.txt" > $OPT/requirements.txt
if ! $OPT/bootstrap/bin/uv pip install -q --python $OPT/venv/bin/python -r $OPT/requirements.txt; then
  die deps "installing backend/requirements.txt failed (a package without an aarch64 wheel needs: sudo apt install build-essential)"
fi
chown -R root:root $OPT; chmod -R go-w $OPT
row PASS deps "$($OPT/venv/bin/python -V) + backend/requirements.txt"

# 3d. the environment.
if [ $PRODUCTION = 1 ]; then
  # production: production_env.py (run as the owner) wrote both files; kept here 0600 root so --live needs no owner directory later
  if [ -n "$ENVDIR" ]; then
    for f in production.live.env production.muted.env; do
      [ -s "$ENVDIR/$f" ] || die env "$ENVDIR/$f missing: run python3 docs/migration/spark/production_env.py $ENVDIR as the owner first"
      install -o root -g root -m 0600 "$ENVDIR/$f" "$ETC/$f"
    done
  fi
  PICK=$ETC/production.$([ $LIVE = 1 ] && echo live || echo muted).env
  [ -s "$PICK" ] || die env "$PICK missing: pass --env-dir DIR"
  install -o root -g root -m 0600 "$PICK" "$ENVF"
  grep -q "^DATABASE_URL='sqlite:////var/lib/pricechat-api/" "$ENVF" || die env "$ENVF: DATABASE_URL is not the Spark's database"
  row PASS env "$ENVF from $(basename "$PICK") (0600 root; $([ $LIVE = 1 ] && echo "LIVE: Railway's values" || echo "MUTED: no credential, no scheduler"))"
  # the secrets store: the live one only at go; muted runs never see it
  if [ $LIVE = 1 ] && [ "$MODE" = install ]; then
    [ -s "$SECRETS" ] || die secrets "$SECRETS missing"
    python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if isinstance(d,dict) and d.get("telegram_bot_token") else 1)' "$SECRETS" \
      || die secrets "$SECRETS is not a secrets store with the bot token"
    install -o $U -g $U -m 0600 "$SECRETS" "$DATA/secrets.json"
    row PASS secrets "$DATA/secrets.json (0600 $U; $(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))))' "$SECRETS") entries; names only in the log)"
  elif [ $LIVE = 0 ] && [ -f "$DATA/secrets.json" ]; then
    python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("telegram_bot_token") else 1)' "$DATA/secrets.json" 2>/dev/null \
      && { mv -f "$DATA/secrets.json" "$DATA/secrets.json.live-held"; row INFO secrets "live secrets set aside while muted"; } || true
  fi
else
# standby: written here, never copied from Railway. The two generated values are kept across updates.
KEY=""; HASH=""
if [ -f $ENVF ]; then
  KEY="$(sed -n 's/^APP_ENCRYPTION_KEY=//p' $ENVF | head -1)"
  HASH="$(sed -n "s/^ADMIN_PASSWORD_HASH='\(.*\)'$/\1/p" $ENVF | head -1)"
fi
[ -n "$KEY" ] || KEY="$($OPT/venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
if [ -z "$HASH" ]; then   # a random password nobody ever sees: the standby's admin API is locked
  HASH="$(cd $REL/backend && PYTHONDONTWRITEBYTECODE=1 $OPT/venv/bin/python -c 'import secrets; from app.security.admin_auth import hash_password; print(hash_password(secrets.token_urlsafe(32)))')"
fi
[ -n "$KEY" ] && [ -n "$HASH" ] || die env "could not generate the standby's own key / admin hash"
# No SECRETS_FILE line (2026-12-18, the first install on the Spark failed iso:env:no_credentials on it): its name matches
# standby_check.py's credential rule, and the app already defaults it to the database's folder, i.e. $DATA/secrets.json, a new store.
NEW="$(mktemp -p $ETC .env.XXXXXX)"; chmod 0600 "$NEW"
cat > "$NEW" <<EOF
# Price Chat API standby (install_api_standby.sh $(date -u +%FT%TZ), commit $COMMIT). NO production credential belongs here:
# docs/migration/spark/standby.env.template section B; standby_check.py --env refuses them at every start.
STANDBY_REPLICA=true
ENVIRONMENT=production
DATABASE_URL=sqlite:///$DB
PORTFOLIO_UPLOAD_DIR=$DATA/uploads
MEMBERS_PUBLIC_URL=https://pricechat.live
DASHBOARD_URL=https://pricechat.live
CORS_ORIGINS=["https://pricechat.live"]
ADMIN_USERNAME=standby
ADMIN_PASSWORD_HASH='$HASH'
APP_ENCRYPTION_KEY=$KEY
SCHEDULER_ENABLED=false
EMBEDDING_PROVIDER=none
LOG_LEVEL=INFO
MALLOC_ARENA_MAX=2
TELEGRAM_BOT_TOKEN=
EOF
unset KEY HASH
chown root:root "$NEW"; mv -f "$NEW" $ENVF
row PASS env "$ENVF (0600 root; own encryption key, locked admin, no production credential)"
fi

# 3e. what the isolation check must find unreadable (root-written)
python3 - "$PROBES" "$OWNER_HOME" "$VORTEX_REPO" "$ENVF" <<'PY'
import json, sys
out, home, vortex, envf = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
paths = [p for p in (home, vortex, "/root", "/etc/shadow", envf, "/etc/pricechat-api/production.live.env", "/etc/pricechat-api/production.muted.env", "/var/lib/kiwi-worker", "/etc/kiwi-worker", "/var/lib/pricechat-worker",
                     "/etc/pricechat-worker", "/var/lib/vortex", "/etc/vortex") if p]
json.dump({"unreadable": paths}, open(out, "w"), indent=1)
PY
chmod 0644 "$PROBES"

# 3f. units
if [ ! -f $SYSD/pricechat.slice ]; then   # the Price Chat workers' installer writes the same slice
cat > $SYSD/pricechat.slice <<EOF
[Unit]
Description=Price Chat on the Spark (workers + API standby): one budget inside the shared 128 GB
Before=slices.target
[Slice]
MemoryMax=52G
MemorySwapMax=0
CPUWeight=50
IOWeight=50
EOF
fi
HIDE=""
[ -n "$VORTEX_REPO" ] && HIDE="-$VORTEX_REPO"
[ -n "$OWNER_HOME" ] && HIDE="$HIDE -$OWNER_HOME"
TEMPLATE="$HERE/pricechat-api-standby.service"; FWMODE=apply
if [ $PRODUCTION = 1 ]; then
  TEMPLATE="$HERE/pricechat-api.service"; FWMODE=apply-production
  systemctl disable --now pricechat-api-standby.service >/dev/null 2>&1 || true   # one database, one service
fi
sed -e "s|@PORT@|$PORT|g" -e "s|@HIDE@|$HIDE|g" "$TEMPLATE" > $SYSD/$UNIT.service
SANDBOX_CHECK="$(sed -n '/^# sandbox$/,/^UMask=/p' "$TEMPLATE" | grep -v '^#' | sed -e "s|@HIDE@|$HIDE|g")"
cat > $SYSD/pricechat-api-firewall.service <<EOF
[Unit]
Description=Price Chat API standby egress firewall (uid $U: replies only, no new outbound connection)
Before=$UNIT.service pricechat-api-check.service
After=network-pre.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$OPT/pricechat-api-firewall.sh $FWMODE
ExecStop=$OPT/pricechat-api-firewall.sh remove
[Install]
WantedBy=multi-user.target
EOF
cat > $SYSD/pricechat-api-check.service <<EOF
[Unit]
Description=Price Chat API standby isolation check (the standby's own sandbox and environment)
Requires=pricechat-api-firewall.service
After=pricechat-api-firewall.service
[Service]
Type=oneshot
Slice=pricechat.slice
User=$U
Group=$U
WorkingDirectory=$STATE
EnvironmentFile=$ENVF
Environment=HOME=$STATE PCA_PROBES=$PROBES
ExecStart=$OPT/venv/bin/python $OPT/standby_check.py $CHECKFLAGS --quiet --json $STATE/check.json
$SANDBOX_CHECK
EOF
systemctl daemon-reload
systemctl enable pricechat-api-firewall.service >/dev/null 2>&1; systemctl restart pricechat-api-firewall.service >/dev/null 2>&1 || die firewall "pricechat-api-firewall.service failed: journalctl -u pricechat-api-firewall"
row PASS units "$UNIT, pricechat-api-check, pricechat-api-firewall (pricechat.slice)"

# ================================================================ 3g. restore the database copy (only with --db)
if [ -n "$DBFILE" ]; then
  echo "== 3g. Restore"
  [ -f "$DBFILE" ] || die restore "$DBFILE not found"
  [ ${#SHA} -eq 64 ] || die restore "--sha256 with the 64-hex value from docs/migration/BACKUP_VERIFIED.md is required"
  GOT="$(sha256sum "$DBFILE" | awk '{print $1}')"
  [ "$GOT" = "$SHA" ] || die restore "sha256 mismatch: the file is not the verified backup (nothing restored)"
  row PASS restore:sha256 "${GOT:0:16}... matches"
  systemctl stop $UNIT 2>/dev/null || true
  rm -f "$DB.new"
  case "$DBFILE" in
    *.gz) gzip -dc "$DBFILE" > "$DB.new" || die restore "gunzip failed";;
    *) cp "$DBFILE" "$DB.new";;
  esac
  chown $U:$U "$DB.new"; chmod 0600 "$DB.new"
  CHK="$(python3 - "$DB.new" <<'PY'
import sqlite3, sys
c = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
r = [x[0] for x in c.execute("PRAGMA integrity_check")]
v = [x[0] for x in c.execute("select version_num from alembic_version")]
print(("ok" if r == ["ok"] else "BAD:" + ";".join(r[:3])) + " " + ",".join(v))
PY
)" || CHK="BAD:unreadable"
  case "$CHK" in ok*) row PASS restore:integrity "integrity_check ok, revision ${CHK#ok }";; *) rm -f "$DB.new"; die restore:integrity "$CHK";; esac
  rm -f "$DB-wal" "$DB-shm"; mv -f "$DB.new" "$DB"
  printf '{"file": "%s", "sha256": "%s", "revision_before": "%s", "at": "%s"}\n' "$(basename "$DBFILE")" "$GOT" "${CHK#ok }" "$(date -u +%FT%TZ)" > $STATE/restore.json
  chown $U:$U $STATE/restore.json; chmod 0600 $STATE/restore.json
fi
[ -f "$DB" ] || die database "no database yet: run with --db FILE --sha256 HEX (docs/migration/BACKUP_VERIFIED.md)"
chown $U:$U "$DB"; chmod 0600 "$DB"

# 3h. migrations, as the standby user, inside its firewall (they need no network)
echo "== 3h. Migrations"
systemctl stop $UNIT 2>/dev/null || true
T0=$(date +%s)
if MIG="$(run_as_user_py 'import os
from app.db.migrate import upgrade_database, _script_heads
upgrade_database(os.environ["DATABASE_URL"]); print("head", ",".join(_script_heads()))' 2>&1 | tail -1)"; then
  row PASS migrations "$MIG in $(( $(date +%s) - T0 )) s"
else
  die migrations "alembic upgrade failed: $MIG"
fi

# ================================================================ 4. isolation, fail closed
verify_isolation
if [ $NFAIL -gt 0 ]; then
  systemctl disable --now $UNIT >/dev/null 2>&1 || true
  row FAIL start "not started: an isolation check failed"; table; exit 1
fi

# ================================================================ 5. start (loopback only) and check
echo "== 5. Start"
systemctl enable $UNIT >/dev/null 2>&1
systemctl restart $UNIT
service_checks
if [ $NFAIL -gt 0 ]; then
  systemctl disable --now $UNIT >/dev/null 2>&1 || true
  row FAIL start "stopped again: a standby check failed (journalctl -u $UNIT -n 80 --no-pager)"
fi
table; [ $NFAIL -eq 0 ]
