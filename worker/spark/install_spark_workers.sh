#!/usr/bin/env bash
# install_spark_workers.sh - Price Chat's AI workers on the owner's DGX Spark, ISOLATED from the personal Vortex and from Kiwi.
#
#   sudo bash worker/spark/install_spark_workers.sh                      install / update the intel worker (asks for the pci_ token once)
#   sudo bash worker/spark/install_spark_workers.sh --images             also the News Desk picture worker (asks for the pcw_ token once)
#   sudo bash worker/spark/install_spark_workers.sh --download-models klein|qwen|all
#                                                                        picture models, downloaded AS pricechat-worker through its firewall
#   sudo bash worker/spark/install_spark_workers.sh --check-only         every check, change nothing, print the PASS/FAIL table
#   sudo bash worker/spark/install_spark_workers.sh --rotate-token intel|images   ask for a new token, restart that worker
#   sudo bash worker/spark/install_spark_workers.sh --rotate-token intel-new      MAKE a new intel token here (never shown or pasted),
#                                                  print only its SHA-256 for Railway's INTEL_WORKER_TOKEN_SHA256, restart
#   sudo bash worker/spark/install_spark_workers.sh --uninstall          stop + disable both workers, remove their firewall rules
#
# Options: --vortex-repo PATH (the owner's Vortex checkout, hidden from the workers; default: detected)
#          --server URL (default https://api.pricechat.live)
#
# What it never does: touch the owner's Vortex services, Ollama's configuration, Ollama's restart, or the Kiwi worker. It may
# `ollama pull` Price Chat's own models when they are missing (that only downloads; it is listed in the table).
# Ollama only through Price Chat's own restricted Ollama proxy (owner decision 2026-12-18): uid pricechat-ollama on 127.0.0.1:11436,
# installed FIRST from 619vortex/BRAIN (sudo bash tools/install_pricechat_proxy.sh). It forwards chat/generate/show/embed only with a
# live "pricechat" GPU broker lease (X-GPU-Lease) for allow-listed models, and no model management; the firewall keeps uid
# pricechat-worker off Ollama's own 11434. No proxy -> this installer stops.
# Outbound only: the workers PULL jobs from Railway over HTTPS. No inbound port. Fail closed: if an isolation check fails, the
# workers are not started. Tokens are read with `read -s` from stdin (never argv, never shell history, never printed) into
# /etc/pricechat-worker/*.token.env (0600 root:pricechat-worker), which systemd reads; the worker processes cannot read the files.
set -euo pipefail
umask 022

U=pricechat-worker
OPT=/opt/pricechat-worker
STATE=/var/lib/pricechat-worker
HF=$STATE/hf
ETC=/etc/pricechat-worker
ENVF=$ETC/worker.env
TOK_INTEL=$ETC/intel.token.env
TOK_IMAGES=$ETC/images.token.env
SYSD=/etc/systemd/system
BROKER_SOCK=/run/vortex-gpu/broker.sock   # the Spark's one GPU resource manager (619vortex/BRAIN gpu_broker.py, GPU_BROKER.md)
GPU_CLIENTS=vortex-gpu-clients            # the broker's socket group; the broker knows $U by uid as tenant "pricechat"
OWNER_RUN=/run/kiwi-owner
OLLAMA=http://127.0.0.1:11434              # read by this installer (root) only; the workers get $PROXY
PROXY_PORT=11436
PROXY=http://127.0.0.1:$PROXY_PORT           # Price Chat's Ollama proxy (619vortex/BRAIN tools/install_pricechat_proxy.sh)
PROXY_USER=pricechat-ollama
PROXY_CONF=/etc/pricechat-ollama/ollama_proxy.json
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"   # worker/ of the checkout this installer comes from
INTEL_MODEL_DEFAULT="qwen3.8:27b"   # the PC's INTEL_MODEL (owner 2026-11-25 benchmark)
EMBED_MODEL_DEFAULT="nomic-embed-text"
COPY_MODEL_DEFAULT="gpt-oss:20b"    # News Desk captions written next to the picture (newsdesk_images.write_copy)
KLEIN_REPO="black-forest-labs/FLUX.2-klein-4B"
QWEN_REPO="Qwen/Qwen-Image-2512"

MODE=install; IMAGES=0; DL=""; ROTATE=""; VORTEX_REPO=""; SERVER=""
while [ $# -gt 0 ]; do
  case "$1" in
    --check-only) MODE=check; shift;;
    --uninstall) MODE=uninstall; shift;;
    --images) IMAGES=1; shift;;
    --download-models) MODE=download; DL="${2:-}"; shift 2 || { echo "--download-models klein|qwen|all" >&2; exit 2; };;
    --rotate-token) MODE=rotate; ROTATE="${2:-}"; shift 2 || { echo "--rotate-token intel|intel-new|images" >&2; exit 2; };;
    --vortex-repo) VORTEX_REPO="$2"; shift 2;;
    --server) SERVER="$2"; shift 2;;
    -h|--help) sed -n '2,24p' "$0"; exit 0;;
    *) echo "unknown option $1" >&2; exit 2;;
  esac
done

# ---------------------------------------------------------------- table
ROWS=(); NFAIL=0; NWARN=0
row() { # row PASS|FAIL|WARN|INFO name detail
  ROWS+=("$(printf '%-5s %-30s %s' "$1" "$2" "${3:-}")")
  printf '  %-5s %-30s %s\n' "$1" "$2" "${3:-}"
  [ "$1" = FAIL ] && NFAIL=$((NFAIL+1)); [ "$1" = WARN ] && NWARN=$((NWARN+1)); return 0
}
table() {
  echo
  echo "============ PRICE CHAT SPARK WORKERS · $(hostname) · $(date -u +%FT%TZ) ============"
  echo "code $(cat $OPT/COMMIT 2>/dev/null || echo '-')   source $SRC"
  printf '%s\n' "${ROWS[@]}"
  echo "RESULT: $([ $NFAIL -eq 0 ] && echo PASS || echo FAIL)  ($NFAIL fail, $NWARN warn)"
  echo "======================================================================================"
}
die() { row FAIL "$1" "$2"; table; exit 1; }

[ "$(id -u)" -eq 0 ] || { echo "run with sudo: sudo bash $0 $*" >&2; exit 1; }
[ "$(uname -s)" = Linux ] || { echo "Linux only" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemd required" >&2; exit 1; }

OWNER="${SUDO_USER:-}"; OWNER_HOME=""
[ -n "$OWNER" ] && [ "$OWNER" != root ] && OWNER_HOME="$(getent passwd "$OWNER" | cut -d: -f6)"
envget() { [ -f "$ENVF" ] && grep -m1 "^$1=" "$ENVF" | cut -d= -f2- || true; }
installed() { id $U >/dev/null 2>&1 && [ -f $SYSD/pricechat-intel.service ]; }

# the owner's Vortex checkout: hidden from the workers (InaccessiblePaths) and probed by the isolation check
if [ -z "$VORTEX_REPO" ]; then
  for d in /opt/vortex /srv/vortex ${OWNER_HOME:+"$OWNER_HOME/BRAIN" "$OWNER_HOME/BRAIN-main" "$OWNER_HOME/robot-brain" "$OWNER_HOME/vortex"}; do
    [ -d "$d/.git" ] && VORTEX_REPO="$d" && break
  done
fi
if [ -z "$VORTEX_REPO" ] && [ -f $SYSD/kiwi-worker.service ]; then   # the path the Kiwi installer already hides
  VORTEX_REPO="$(sed -n 's/^InaccessiblePaths=-\([^ ]*\) .*/\1/p' $SYSD/kiwi-worker.service | head -1)"
  [ -d "$VORTEX_REPO" ] || VORTEX_REPO=""
fi

# ---------------------------------------------------------------- uninstall
if [ "$MODE" = uninstall ]; then
  for u in pricechat-images pricechat-intel pricechat-firewall; do systemctl disable --now $u.service 2>/dev/null || true; done
  [ -x $OPT/pricechat-firewall.sh ] && $OPT/pricechat-firewall.sh remove || true
  echo "pricechat-intel and pricechat-images stopped and disabled; firewall rules removed. Ollama, Vortex and Kiwi untouched."
  echo "Kept: user $U, $STATE (models), $ETC (tokens). Purge everything:"
  echo "  sudo rm -rf $OPT $STATE $ETC $SYSD/pricechat-* /etc/tmpfiles.d/spark-gate.conf && sudo systemctl daemon-reload && sudo userdel $U"
  echo "(Price Chat models pulled into Ollama stay; list: grep PCW_PULLED $ENVF)"
  exit 0
fi

# ---------------------------------------------------------------- tokens
ask_token() { # ask_token LABEL PREFIX FILE VAR
  local label="$1" prefix="$2" file="$3" var="$4" t
  echo
  echo "Paste the $label (starts with ${prefix}; input is hidden), then press Enter:"
  IFS= read -r -s t || true; echo
  t="${t//[[:space:]]/}"
  if [ "${t#"$prefix"}" = "$t" ] || [ ${#t} -lt 24 ]; then unset t; return 1; fi
  local new; new="$(mktemp -p $ETC .tok.XXXXXX)"; chmod 0600 "$new"
  printf '%s=%s\n' "$var" "$t" > "$new"; unset t
  chown root:$U "$new"; chmod 0600 "$new"; mv -f "$new" "$file"
  return 0
}

if [ "$MODE" = rotate ]; then
  installed || { echo "not installed yet: run without --rotate-token" >&2; exit 1; }
  case "$ROTATE" in
    intel) ask_token "Price Chat INTEL worker token" pci_ $TOK_INTEL INTEL_WORKER_TOKEN || die token "not a pci_ token: nothing changed"
           systemctl restart pricechat-intel.service; row PASS token "intel token replaced; pricechat-intel restarted";;
    intel-new)  # the same format as production's app.intel.channel.new_token; the token goes only into $TOK_INTEL
      new="$(mktemp -p $ETC .tok.XXXXXX)"; chmod 0600 "$new"
      digest="$(python3 -I -c 'import hashlib, secrets, sys
t = "pci_" + secrets.token_urlsafe(32)
open(sys.argv[1], "w").write("INTEL_WORKER_TOKEN=%s\n" % t)
print(hashlib.sha256(t.encode()).hexdigest())' "$new")" || { rm -f "$new"; die token "could not make a token: nothing changed"; }
      chown root:$U "$new"; chmod 0600 "$new"; mv -f "$new" $TOK_INTEL
      systemctl restart pricechat-intel.service
      row PASS token "new intel token made and stored in $TOK_INTEL (0600, never printed); pricechat-intel restarted"
      echo
      echo "Set this on Railway (it is only a hash, safe to copy). Until then Railway refuses the new token; once set, the old token is dead:"
      echo "  INTEL_WORKER_TOKEN_SHA256=$digest";;
    images) ask_token "Price Chat AI worker token (Brand Manager)" pcw_ $TOK_IMAGES PRICECHAT_WORKER_TOKEN || die token "not a pcw_ token: nothing changed"
            systemctl is-enabled --quiet pricechat-images 2>/dev/null && systemctl restart pricechat-images.service
            row PASS token "images token replaced";;
    *) echo "--rotate-token intel|intel-new|images" >&2; exit 2;;
  esac
  table; exit 0
fi

# ---------------------------------------------------------------- model downloads (as the worker user, through its firewall)
if [ "$MODE" = download ]; then
  installed && [ -x $OPT/venv/bin/python ] || { echo "install first (with --images)" >&2; exit 1; }
  $OPT/venv/bin/python -c 'import huggingface_hub' 2>/dev/null || { echo "picture dependencies missing: run the installer with --images first" >&2; exit 1; }
  case "$DL" in klein) REPOS="$KLEIN_REPO";; qwen) REPOS="$QWEN_REPO";; all) REPOS="$KLEIN_REPO $QWEN_REPO";; *) echo "--download-models klein|qwen|all" >&2; exit 2;; esac
  free_gb=$(df -BG --output=avail "$STATE" | tail -1 | tr -dc 0-9)
  need=20; [ "$DL" != klein ] && need=80
  [ "${free_gb:-0}" -ge $need ] || die disk "only ${free_gb} GB free under $STATE; need about $need GB"
  row PASS disk "${free_gb} GB free under $STATE"
  HFTOK=""
  for repo in $REPOS; do
    echo "   downloading $repo into $HF (klein ~16 GB, Qwen-Image-2512 ~58 GB; resumable: re-run if it stops) ..."
    try() {  # the optional HF token goes through stdin (printf is a shell builtin): never in argv, never in the environment of others
      printf '%s' "$HFTOK" | runuser -u $U -- env -i PATH=/usr/bin:/bin HOME=$STATE HF_HOME=$HF HF_HUB_DISABLE_TELEMETRY=1 \
        $OPT/venv/bin/python -c 'import sys; from huggingface_hub import snapshot_download as s; t=sys.stdin.read().strip() or None; print(s(sys.argv[1], token=t))' "$repo"
    }
    if try; then row PASS "model:${repo##*/}" "downloaded"
    else
      echo
      echo "The download failed. If the page https://huggingface.co/$repo asks you to accept terms, accept them in the browser,"
      echo "then paste a READ-ONLY Hugging Face token here (hidden; used for this download only, never saved), or press Enter to skip:"
      IFS= read -r -s HFTOK || true; echo
      if [ -n "$HFTOK" ] && try; then row PASS "model:${repo##*/}" "downloaded (with your HF token, not saved)"
      else row FAIL "model:${repo##*/}" "download failed"; fi
      unset HFTOK; HFTOK=""
    fi
  done
  echo "   the lettering check's OCR model (EasyOCR, ~100 MB) ..."
  if runuser -u $U -- env -i PATH=/usr/bin:/bin HOME=$STATE $OPT/venv/bin/python -c 'import easyocr; easyocr.Reader(["en"], gpu=False, verbose=False)' >/dev/null 2>&1
  then row PASS model:easyocr "downloaded to $STATE/.EasyOCR"; else row WARN model:easyocr "not downloaded: pictures go out without the lettering check"; fi
  chown -R $U:$U $HF $STATE/.EasyOCR 2>/dev/null || true
  du -sh $HF 2>/dev/null | awk '{print "   models on disk: " $1}'
  table; [ $NFAIL -eq 0 ]; exit $?
fi

# ---------------------------------------------------------------- 1. owner security preflight (read-only, informational)
echo "== 1. Owner Vortex security (read-only)"
SEC=""
for f in "$SRC/spark/spark_security_check.sh" /opt/kiwi-worker/spark_security_check.sh ${OWNER_HOME:+"$OWNER_HOME/kiwi-worker-src/tools/spark_security_check.sh"} ${VORTEX_REPO:+"$VORTEX_REPO/tools/spark_security_check.sh"}; do
  [ -f "$f" ] && SEC="$f" && break
done
if [ -n "$SEC" ]; then
  EXPO="$(mktemp)"
  bash "$SEC" ${VORTEX_REPO:+"$VORTEX_REPO"} --json "$EXPO" 2>/dev/null | sed 's/^/   | /' || true
  if [ -s "$EXPO" ]; then
    while IFS='=' read -r k v; do
      case "$v" in pass) row PASS "owner:$k";; fail|warn) row WARN "owner:$k" "owner Vortex exposure (the workers' isolation does not depend on it)";; esac
    done < <(python3 -c 'import json,sys
for k,v in json.load(open(sys.argv[1])).get("checks",{}).items(): print("%s=%s"%(k,v))' "$EXPO")
  fi
  rm -f "$EXPO"
else
  row WARN owner_security "spark_security_check.sh not found (it ships with the Kiwi worker); owner exposure not checked"
fi
row INFO vortex_repo "${VORTEX_REPO:-not found (pass --vortex-repo PATH)}: hidden from the workers"

# ---------------------------------------------------------------- 2. host prerequisites
echo "== 2. Host prerequisites"
row INFO arch "$(uname -m) $(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-}")"
PY=python3
if $PY -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)'; then row PASS python "$($PY -V 2>&1)"; else die python "python3 >= 3.10 required"; fi
command -v iptables >/dev/null && row PASS iptables "$(iptables -V 2>/dev/null)" || die iptables "iptables missing (sudo apt install iptables)"
HAVE_V6=1; command -v ip6tables >/dev/null || { HAVE_V6=0; row WARN ip6tables "missing: IPv6 is closed for the workers instead"; }
TAGS="$(curl -s -m 5 $OLLAMA/api/tags || true)"
[ -n "$TAGS" ] && row PASS ollama "127.0.0.1:11434 answers ($(ollama --version 2>/dev/null | grep -o '[0-9][0-9.]*' | head -1 || echo '?'))" \
  || die ollama "Ollama is not answering on 127.0.0.1:11434 (the installer never starts or restarts it)"
tags_names() { printf '%s' "$1" | python3 -c 'import json,sys
try: print("\n".join(sorted(m.get("name","") for m in json.load(sys.stdin).get("models",[]))))
except Exception: pass'; }
has_tag() { tags_names "$TAGS" | grep -qxF -e "$1" -e "$1:latest"; }
# Price Chat's own Ollama proxy: the workers' only way to Ollama (fail closed without it)
PCODE="$(curl -s -o /dev/null -w '%{http_code}' -m 5 $PROXY/api/tags 2>/dev/null || true)"
PPID_="$(ss -Htlnp "sport = :$PROXY_PORT" 2>/dev/null | sed -n 's/.*pid=\([0-9]*\).*/\1/p' | head -1)"
POWNER="$( [ -n "$PPID_" ] && ps -o user= -p "$PPID_" 2>/dev/null | tr -d ' ' || true)"
if [ "$PCODE" = 200 ] && [ "$POWNER" = "$PROXY_USER" ]; then row PASS ollama_proxy "$PROXY answers, served by uid $PROXY_USER"
else die ollama_proxy "Price Chat's Ollama proxy is not serving $PROXY as uid $PROXY_USER (got ${PCODE:-no answer}, uid ${POWNER:-none}): install it first, from 619vortex/BRAIN: sudo bash tools/install_pricechat_proxy.sh"; fi
if command -v nvidia-smi >/dev/null; then row PASS gpu "$(nvidia-smi --query-gpu=name --format=csv,noheader | head -1)"; else row WARN gpu "nvidia-smi not found"; fi
OENV="$(systemctl show ollama -p Environment --value 2>/dev/null || true)"
row INFO ollama_env "$(printf '%s' "$OENV" | tr ' ' '\n' | grep -E '^OLLAMA_(MAX_LOADED_MODELS|NUM_PARALLEL|KEEP_ALIVE|CONTEXT_LENGTH)=' | tr '\n' ' ' || true) (read only)"

# ---------------------------------------------------------------- verification helpers
verify_isolation() {
  echo "== 4. Isolation, verified AS $U"
  rm -f $STATE/isolation.json $STATE/isolation-net.json
  systemctl start pricechat-worker-check.service >/dev/null 2>&1 || true
  if [ -s $STATE/isolation.json ]; then
    while IFS='=' read -r k v; do
      [ "$v" = pass ] && row PASS "iso:$k" || row FAIL "iso:$k" "$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["summary"][:120])' $STATE/isolation.json)"
    done < <(python3 -c 'import json,sys
for k,v in json.load(open(sys.argv[1]))["checks"].items(): print("%s=%s"%(k,v))' $STATE/isolation.json)
  else
    row FAIL iso:sandbox_check "the isolation check did not run (journalctl -u pricechat-worker-check)"
  fi
  if runuser -u $U -- env -i PATH=/usr/bin:/bin HOME=$STATE PCW_PROBES=$ETC/probes.json $OPT/venv/bin/python $OPT/isolation_check.py \
       --network-only --quiet --json $STATE/isolation-net.json; then
    row PASS iso:firewall_alone "network probes blocked by the uid firewall without the sandbox"
  else
    row FAIL iso:firewall_alone "$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["summary"][:150])' $STATE/isolation-net.json 2>/dev/null)"
  fi
  local proven=0 p
  for p in $(python3 -c 'import json,sys;print(" ".join(map(str,json.load(open(sys.argv[1]))["loopback_ports"])))' $ETC/probes.json); do
    if timeout 2 bash -c "exec 3<>/dev/tcp/127.0.0.1/$p" 2>/dev/null; then
      if runuser -u $U -- timeout 3 bash -c "exec 3<>/dev/tcp/127.0.0.1/$p" 2>/dev/null; then row FAIL "iso:port_$p" "127.0.0.1:$p reachable by $U"
      else proven=$((proven+1)); fi
    fi
  done
  [ $proven -gt 0 ] && row PASS iso:owner_ports_blocked "$proven owner loopback port(s) open for root, blocked for $U"
  # Ollama itself: open for root (and the proxy's uid), never for the workers; they get the proxy only
  if timeout 2 bash -c "exec 3<>/dev/tcp/127.0.0.1/11434" 2>/dev/null; then
    if runuser -u $U -- timeout 3 bash -c "exec 3<>/dev/tcp/127.0.0.1/11434" 2>/dev/null; then row FAIL iso:ollama_direct_blocked "127.0.0.1:11434 (Ollama itself) reachable by $U"
    else row PASS iso:ollama_direct_blocked "Ollama 11434 open for root, blocked for $U"; fi
  fi
  if runuser -u $U -- timeout 3 bash -c "exec 3<>/dev/tcp/127.0.0.1/$PROXY_PORT" 2>/dev/null; then row PASS iso:ollama_proxy "$PROXY reachable by $U"
  else row FAIL iso:ollama_proxy "$PROXY not reachable by $U"; fi
  $OPT/pricechat-firewall.sh status >/dev/null 2>&1 && row PASS iso:firewall_rules "PRICECHAT_WORKER_OUT chain active" || row FAIL iso:firewall_rules "firewall chain missing"
  if [ -S $BROKER_SOCK ] && getent group $GPU_CLIENTS >/dev/null; then
    row PASS gpu_broker "$BROKER_SOCK (group $GPU_CLIENTS); owner flag $OWNER_RUN/busy $([ -e $OWNER_RUN/busy ] && echo SET || echo clear)"
  else
    row FAIL gpu_broker "the GPU broker is not running: install it first (619vortex/BRAIN docs/platform/GPU_BROKER.md); no GPU work runs without it"
  fi
}

svc_log() { # the journal of the unit's CURRENT run only
  local inv; inv="$(systemctl show -p InvocationID --value "$1" 2>/dev/null)"
  [ -n "$inv" ] && journalctl --no-pager -o cat _SYSTEMD_INVOCATION_ID="$inv" 2>/dev/null || true
}
service_status() { # service_status UNIT PATTERN LABEL
  local unit="$1" pat="$2" i ok=0
  systemctl is-enabled --quiet "$unit" 2>/dev/null || { row INFO "$unit" "not enabled"; return 0; }
  for i in $(seq 1 30); do
    svc_log "$unit" | grep -q "$pat" && { ok=1; break; }
    sleep 2
  done
  if systemctl is-active --quiet "$unit" && [ $ok = 1 ]; then row PASS "$unit" "active, $3"
  elif systemctl is-active --quiet "$unit"; then row WARN "$unit" "active, not ready yet (journalctl -u $unit -f)"
  else row FAIL "$unit" "not running (journalctl -u $unit -n 50)"; fi
  if svc_log "$unit" | grep -qi "refused the intel token\|No intel token\|No worker token\|401 Unauthorized"; then
    row FAIL "$unit:token" "Railway refused the token: --rotate-token"
  fi
}

limits_summary() {
  local u
  for u in pricechat.slice pricechat-intel.service pricechat-images.service; do
    [ -f $SYSD/$u ] || continue
    row INFO "limits:$u" "$(systemctl show $u -p MemoryMax -p MemoryHigh -p MemorySwapMax -p CPUQuotaPerSecUSec -p OOMScoreAdjust 2>/dev/null | tr '\n' ' ')"
  done
}

# ---------------------------------------------------------------- check-only
if [ "$MODE" = check ]; then
  if installed; then
    verify_isolation
    echo "== 5. Workers"
    service_status pricechat-intel.service "intel worker .* ready" "heartbeating"
    service_status pricechat-images.service "newsdesk images ready" "claiming"
    limits_summary
  else
    row INFO not_installed "not installed yet: run without --check-only"
  fi
  table; [ $NFAIL -eq 0 ]; exit $?
fi

# ================================================================ 3. install
echo "== 3. Install"
# 3a. the user: system account, no shell, no login, own group only (GPU access comes from the picture unit, not from a group)
if ! id $U >/dev/null 2>&1; then
  useradd --system --user-group --home-dir $STATE --no-create-home --shell /usr/sbin/nologin $U
fi
for g in sudo admin wheel docker adm lxd libvirt disk video render kiwi-worker; do
  id -nG $U | tr ' ' '\n' | grep -qx $g && gpasswd -d $U $g >/dev/null 2>&1 || true
done
getent group $GPU_CLIENTS >/dev/null || die gpu_broker "group $GPU_CLIENTS missing: install the Spark GPU broker first (619vortex/BRAIN docs/platform/GPU_BROKER.md)"
usermod -aG $GPU_CLIENTS $U
row PASS user "$U (uid $(id -u $U)) groups: $(id -nG $U)"
# 3a2. The GPU broker maps tenant users by NAME when it starts (tenants.json "users"), so a user created after its last start is
# refused as "unknown_uid" (seen 2026-12-18: the proxy install restarted the broker at 11:21, this user was created after it, and the
# isolation check failed iso:gpu_broker_tenant). Ask the broker AS $U; only if it doesn't know $U, restart it once (held leases are
# restored from its state file; every tenant's limits and owner priority come from the same tenants.json) and ask again.
# Stdlib only (the same ping as spark/isolation_check.py _broker_tenant): it runs as $U after the privilege drop, where nothing from
# the source tree can be imported. One line out: the tenant name, "refused:<broker error>", or "unreachable:<reason>".
BROKER_PING_PY='import json, socket, sys
path = sys.argv[1]
try:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5.0)
        s.connect(path)
        s.sendall(b"{\"v\": 1, \"op\": \"ping\"}\n")
        buf = b""
        while not buf.endswith(b"\n") and len(buf) < 65536:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
    r = json.loads(buf or b"{}")
except (OSError, ValueError) as e:
    print("unreachable:%s at %s (%s)" % (type(e).__name__, path, e))
    sys.exit(0)
if not isinstance(r, dict):
    print("unreachable:the broker sent a non-object answer")
elif not r.get("ok"):
    print("refused:%s" % (r.get("error") or "no error given"))
else:
    print(r.get("tenant") or "unreachable:the broker answered ok without a tenant")'
broker_tenant_of() {  # stderr is kept: if setpriv or python itself fails, its message is the answer
  local out
  out="$(setpriv --reuid="$(id -u $U)" --regid="$(id -g $U)" --groups="$(getent group $GPU_CLIENTS | cut -d: -f3)" \
         env -i PATH=/usr/bin:/bin /usr/bin/python3 -I -c "$BROKER_PING_PY" "$BROKER_SOCK" 2>&1)" || true
  out="$(printf '%s' "$out" | tail -n 1)"
  echo "${out:-unreachable:no answer from the ping as $U}"
}
bt="$(broker_tenant_of)"
if [ "$bt" = refused:unknown_uid ]; then
  row INFO gpu_broker_uid "the broker started before $U existed: restarting it once so it maps uid $(id -u $U) to tenant pricechat"
  systemctl restart vortex-gpu-broker.service
  for _ in $(seq 1 30); do [ -S $BROKER_SOCK ] && break; sleep 1; done
  bt="$(broker_tenant_of)"
fi
case "$bt" in
  pricechat) ;;
  refused:*) die gpu_broker_tenant "the GPU broker refused uid $(id -u $U) (${bt#refused:}), expected tenant pricechat (check /etc/vortex-gpu/tenants.json)";;
  unreachable:*) die gpu_broker_tenant "could not ask the GPU broker as $U: ${bt#unreachable:}";;
  *) die gpu_broker_tenant "the GPU broker maps uid $(id -u $U) to tenant '$bt', expected pricechat (check /etc/vortex-gpu/tenants.json)";;
esac
row PASS gpu_broker_tenant "the broker maps $U (uid $(id -u $U)) to tenant pricechat"
install -d -o $U -g $U -m 0750 $STATE $HF $STATE/cache
install -d -o root -g $U -m 0750 $ETC
install -d -o root -g root -m 0755 $OPT

# 3b. code: root-owned, read-only to the worker
rm -rf $OPT/src.new && install -d -m 0755 $OPT/src.new
cp -r "$SRC/pricechat_worker" $OPT/src.new/pricechat_worker
find $OPT/src.new -name __pycache__ -prune -exec rm -rf {} +
rm -rf $OPT/src && mv $OPT/src.new $OPT/src
install -m 0755 "$SRC/spark/pricechat-firewall.sh" $OPT/pricechat-firewall.sh
install -m 0644 "$SRC/spark/isolation_check.py" $OPT/isolation_check.py
chown -R root:root $OPT/src $OPT/pricechat-firewall.sh $OPT/isolation_check.py; chmod -R go-w $OPT/src
git -c 'safe.directory=*' -C "$SRC" rev-parse --short=8 HEAD > $OPT/COMMIT 2>/dev/null || echo unknown > $OPT/COMMIT
row PASS code "$OPT/src (commit $(cat $OPT/COMMIT))"

# 3c. venv (its own; never the owner's)
if [ ! -x $OPT/venv/bin/pip ]; then
  rm -rf $OPT/venv
  if ! $PY -m venv $OPT/venv >/dev/null 2>&1; then
    rm -rf $OPT/venv
    { apt-get install -y python3-venv >/dev/null 2>&1 || { apt-get update >/dev/null 2>&1 && apt-get install -y python3-venv >/dev/null 2>&1; }; } || die venv "python3-venv could not be installed"
    $PY -m venv $OPT/venv || die venv "could not create $OPT/venv"
  fi
fi
$OPT/venv/bin/python -m pip install -q --upgrade pip >/dev/null 2>&1 || true
$OPT/venv/bin/pip install -q -r "$SRC/spark/requirements-intel.txt" || die deps:intel "pip install httpx failed"
row PASS deps:intel "httpx $($OPT/venv/bin/python -c 'import httpx;print(httpx.__version__)')"

WANT_IMAGES=$IMAGES
[ -f $SYSD/pricechat-images.service ] && WANT_IMAGES=1   # an update keeps the picture worker
IMAGES_OK=0
if [ $WANT_IMAGES = 1 ]; then
  cuda_ok() { $OPT/venv/bin/python -c 'import torch,sys; sys.exit(0 if torch.cuda.is_available() else 1)' 2>/dev/null; }
  if ! cuda_ok; then
    for idx in cu130 cu129 cu128; do
      echo "   installing torch + torchvision for aarch64 CUDA from download.pytorch.org/whl/$idx (~3 GB) ..."
      $OPT/venv/bin/pip install -q --upgrade torch torchvision --index-url "https://download.pytorch.org/whl/$idx" >/dev/null 2>&1 && cuda_ok && break
    done
  fi
  if cuda_ok && $OPT/venv/bin/pip install -q -r "$SRC/spark/requirements-images.txt"; then
    if $OPT/venv/bin/python -c 'import torch; x=torch.ones(64,64,device="cuda",dtype=torch.bfloat16); assert float((x@x).sum())==64**3' 2>/dev/null \
       && $OPT/venv/bin/python -c 'from diffusers import Flux2KleinPipeline, QwenImagePipeline' 2>/dev/null; then
      IMAGES_OK=1
      row PASS deps:images "torch $($OPT/venv/bin/python -c 'import torch;print(torch.__version__)') on $($OPT/venv/bin/python -c 'import torch;print(torch.cuda.get_device_name(0))' 2>/dev/null), diffusers $($OPT/venv/bin/python -c 'import diffusers;print(diffusers.__version__)')"
    else row WARN deps:images "torch/diffusers installed but the CUDA smoke test or the pipeline import failed: pictures stay off"; fi
  else
    row WARN deps:images "torch with CUDA or the picture packages did not install: pictures stay off (the intel worker is not affected)"
  fi
fi
$OPT/venv/bin/python -m compileall -q $OPT/src >/dev/null 2>&1 || true
chown -R root:root $OPT/venv; chmod -R go-w $OPT/venv

# 3d. Ollama models: what was there BEFORE Price Chat is the owner's (shared: never a num_ctx or keep_alive change on it)
SHARED="$(envget PCW_OLLAMA_SHARED_MODELS)"
if [ -z "$SHARED" ] && ! grep -q '^PCW_OLLAMA_SHARED_MODELS=' "$ENVF" 2>/dev/null; then
  SHARED="$(tags_names "$TAGS" | paste -sd, -)"
fi
PULLED="$(envget PCW_PULLED)"
INTEL_MODEL="$(envget INTEL_MODEL)"; INTEL_MODEL="${INTEL_MODEL:-$INTEL_MODEL_DEFAULT}"
EMBED_MODEL="$(envget INTEL_EMBED_MODEL)"; EMBED_MODEL="${EMBED_MODEL:-$EMBED_MODEL_DEFAULT}"
COPY_MODEL="$(envget PCW_COPY_MODEL)"; COPY_MODEL="${COPY_MODEL:-$COPY_MODEL_DEFAULT}"
MODELS="$INTEL_MODEL $EMBED_MODEL"; [ $WANT_IMAGES = 1 ] && MODELS="$MODELS $COPY_MODEL"
for m in $MODELS; do   # the proxy forwards only its allow-list (rendered from this worker.env by install_pricechat_proxy.sh)
  if python3 -I -c 'import json,sys
c = json.load(open(sys.argv[1])); m = sys.argv[2]
sys.exit(0 if any(m == a or m == a + ":latest" or a == m + ":latest" for a in c.get("allowed_models") or []) else 1)' "$PROXY_CONF" "$m" 2>/dev/null
  then row PASS "proxy_allows:$m" "on $PROXY_CONF's allow-list"
  else row FAIL "proxy_allows:$m" "not on the Ollama proxy's allow-list: re-run 619vortex/BRAIN tools/install_pricechat_proxy.sh after this"; fi
done
for m in $MODELS; do
  if has_tag "$m"; then
    case ",$SHARED," in *",$m,"*|*",$m:latest,"*) row PASS "ollama:$m" "present (shared with the owner: Ollama defaults, no keep_alive/num_ctx from us)";;
      *) row PASS "ollama:$m" "present (Price Chat's)";; esac
  elif command -v ollama >/dev/null; then
    echo "   ollama pull $m (only downloads; Ollama's settings are not touched) ..."
    if ollama pull "$m" >/dev/null 2>&1; then
      row PASS "ollama:$m" "pulled"; case ",$PULLED," in *",$m,"*) ;; *) PULLED="${PULLED:+$PULLED,}$m";; esac
    else row FAIL "ollama:$m" "could not pull (ollama pull $m)"; fi
  else row FAIL "ollama:$m" "missing and no ollama CLI to pull it"; fi
done

# 3e. settings (no secrets here) + tokens
SERVER="${SERVER:-$(envget PRICECHAT_SERVER)}"; SERVER="${SERVER:-https://api.pricechat.live}"
case "$SERVER" in https://*) ;; *) die server "must be https://";; esac
NEW="$(mktemp -p $ETC .worker.env.XXXXXX)"; chmod 0600 "$NEW"
{
  echo "# Price Chat Spark workers - written by worker/spark/install_spark_workers.sh $(date -u +%FT%TZ). No secrets in this file."
  echo "PRICECHAT_SERVER=$SERVER"
  echo "INTEL_MODEL=$INTEL_MODEL"
  echo "INTEL_EMBED_MODEL=$EMBED_MODEL"
  echo "INTEL_OLLAMA_URL=$PROXY"
  echo "PCW_OLLAMA_URL=$PROXY"
  echo "OLLAMA_URL=$PROXY"
  echo "PCW_COPY_MODEL=$COPY_MODEL"
  echo "PCW_OLLAMA_SHARED_MODELS=$SHARED"
  echo "PCW_PULLED=$PULLED"
  # Ollama's own OLLAMA_MAX_LOADED_MODELS (read, never changed): a job that would make Ollama evict a model is handed back instead
  OML="$(printf '%s' "$OENV" | tr ' ' '\n' | sed -n 's/^OLLAMA_MAX_LOADED_MODELS=//p')"
  echo "INTEL_MAX_LOADED=${OML:-3}"
  # every other key the owner set is kept as is
  if [ -f "$ENVF" ]; then
    grep -vE '^(# Price Chat Spark workers - written|$|PRICECHAT_SERVER=|INTEL_MODEL=|INTEL_EMBED_MODEL=|INTEL_OLLAMA_URL=|PCW_OLLAMA_URL=|OLLAMA_URL=|PCW_COPY_MODEL=|PCW_OLLAMA_SHARED_MODELS=|PCW_PULLED=|INTEL_MAX_LOADED=)' "$ENVF" || true
  else
    echo "# intel-only model stays warm 30 min (shared models keep the owner's settings); report only our models to Railway"
    echo "INTEL_KEEP_ALIVE=30m"
    echo "INTEL_REPORT_MODELS=own"
    echo "INTEL_GPU_NAME=NVIDIA GB10 (DGX Spark)"
    echo "INTEL_MAX_CLAIM=1"
    echo "PCW_LOG_DIR=-"
    echo "PCW_IMAGE_IDLE_UNLOAD=180"
    echo "PCW_CUDA_MEM_FRACTION=0.33"
    echo "PCW_IMAGE_TRIES=2"
  fi
} > "$NEW"
chown root:$U "$NEW"; chmod 0600 "$NEW"; mv -f "$NEW" "$ENVF"
row PASS settings "$ENVF (shared with the owner: ${SHARED:-none})"
if [ ! -s $TOK_INTEL ]; then
  echo
  echo "The INTEL token is the PC's: INTEL_WORKER_TOKEN=pci_... in worker.env next to start_intel.pyw on the PC (Railway holds"
  echo "only its SHA-256, so the Spark must use the same token)."
  ask_token "Price Chat INTEL worker token" pci_ $TOK_INTEL INTEL_WORKER_TOKEN || die token "not a pci_ token (nothing was started)"
  row PASS token:intel "stored in $TOK_INTEL (0600, never printed)"
else row PASS token:intel "kept the existing token"; fi
if [ $WANT_IMAGES = 1 ]; then
  if [ ! -s $TOK_IMAGES ]; then
    echo
    echo "The PICTURE worker token is a Brand Manager worker token (pcw_...): a new one from Admin > Brand Manager > Settings > AI >"
    echo "Workers (name it \"Spark\"), or the PC's PRICECHAT_WORKER_TOKEN from C:\\AI\\price-chat\\worker\\worker.env."
    ask_token "Price Chat AI worker token (Brand Manager)" pcw_ $TOK_IMAGES PRICECHAT_WORKER_TOKEN || die token "not a pcw_ token (nothing was started)"
    row PASS token:images "stored in $TOK_IMAGES (0600, never printed)"
  else row PASS token:images "kept the existing token"; fi
fi

# 3f. GPU admission is the broker's (no file gate any more: an earlier version's /run/spark-gate is retired) + the owner flag dir
rm -f /etc/tmpfiles.d/spark-gate.conf; rm -rf /run/spark-gate
if [ ! -f /etc/tmpfiles.d/kiwi-owner.conf ]; then   # the Kiwi installer writes the same file with the same line
  fo="${OWNER:-root}"; id "$fo" >/dev/null 2>&1 || fo=root
  printf 'd %s 0755 %s %s -\n' "$OWNER_RUN" "$fo" "$fo" > /etc/tmpfiles.d/kiwi-owner.conf
  systemd-tmpfiles --create /etc/tmpfiles.d/kiwi-owner.conf >/dev/null 2>&1 || install -d -m 0755 -o "$fo" -g "$fo" "$OWNER_RUN"
fi
row PASS gpu_broker "$U leases GPU time from $BROKER_SOCK (tenant pricechat); owner flag $OWNER_RUN/busy"

# 3g. probes + firewall config (root-written)
DNS="$(awk '/^nameserver/{print $2}' /etc/resolv.conf | tr '\n' ' ')"
case " $DNS " in *" 127.0.0.53 "*) ;; *) [ -e /run/systemd/resolve/stub-resolv.conf ] && DNS="$DNS 127.0.0.53";; esac
printf 'DNS_SERVERS="%s"\nPROXY_PORT=%s\n' "$DNS" "$PROXY_PORT" > $ETC/firewall.conf; chmod 0644 $ETC/firewall.conf
GW="$(ip route show default 2>/dev/null | awk '{print $3; exit}')"
LPORTS="$(ss -Htln 2>/dev/null | awk '{print $4}' | sed -E 's/.*:([0-9]+)$/\1/' | sort -un | grep -vxE "$PROXY_PORT|53" | tr '\n' ' ' || true)"
python3 - "$ETC/probes.json" "$OWNER_HOME" "$VORTEX_REPO" "$GW" "$LPORTS" "$DNS" "$SERVER" "$BROKER_SOCK" "$PROXY" "$OLLAMA" "$EMBED_MODEL" <<'PY'
import json, sys
out, home, repo, gw, ports, dns, api, broker, proxy, upstream, probe_model = sys.argv[1:12]
deny = [p for p in [home, repo] if p] + ([repo + "/" + n for n in (".env", "agents.json", "memory", ".git/config")] if repo else [])
deny += ["/root", "/etc/shadow", "/etc/kiwi-worker", "/var/lib/kiwi-worker"]
lan = [h for h in [gw] + dns.split() if h and not h.startswith("127.") and ":" not in h]
json.dump({"deny_read": deny, "deny_write": ["/opt/pricechat-worker", "/etc", "/usr", "/home", "/run/kiwi-owner"],
           "loopback_ports": sorted({int(p) for p in ports.split() if p.isdigit()}), "lan_hosts": lan, "api_url": api,
           "ollama_url": proxy, "ollama_upstream_url": upstream, "probe_model": probe_model,
           "state_dir": "/var/lib/pricechat-worker", "gpu_broker": broker}, open(out, "w"), indent=1)
PY
chmod 0644 $ETC/probes.json

# 3h. systemd units
DEVALLOW=""
for name in $(awk '$2 ~ /^nvidia/ {print $2}' /proc/devices 2>/dev/null | sort -u); do DEVALLOW="${DEVALLOW}DeviceAllow=char-$name rw
"; done
for d in /dev/nvidia*; do [ -c "$d" ] && DEVALLOW="${DEVALLOW}DeviceAllow=$d rw
"; done
GPUGRP=""
for d in /dev/nvidia0 /dev/nvidiactl /dev/nvidia-uvm; do
  [ -c "$d" ] || continue
  [ "$(stat -c '%a' "$d" | cut -c3)" -lt 6 ] && GPUGRP="$(stat -c '%G' "$d")"
done
FAMILIES="AF_INET AF_INET6 AF_UNIX"; [ $HAVE_V6 = 0 ] && FAMILIES="AF_INET AF_UNIX"
IPALLOW="localhost"; for ns in $DNS; do case "$ns" in 127.*) ;; *) IPALLOW="$IPALLOW $ns";; esac; done

SANDBOX="User=$U
Group=$U
WorkingDirectory=$OPT
Environment=PYTHONPATH=$OPT/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=$STATE XDG_CACHE_HOME=$STATE/cache HF_HOME=$HF HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 VORTEX_GPU_BROKER=$BROKER_SOCK PCW_OWNER_FLAG=$OWNER_RUN/busy PCW_PROBES=$ETC/probes.json
ReadWritePaths=$STATE
SupplementaryGroups=$GPU_CLIENTS
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
InaccessiblePaths=-/root -/opt/kiwi-worker -/var/lib/kiwi-worker -/etc/kiwi-worker${VORTEX_REPO:+ -$VORTEX_REPO}
PrivateTmp=yes
CapabilityBoundingSet=
AmbientCapabilities=
RestrictAddressFamilies=$FAMILIES
IPAddressDeny=10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10 fc00::/7 fe80::/10
IPAddressAllow=$IPALLOW
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM
SystemCallArchitectures=native
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
ProtectProc=invisible
KeyringMode=private
RemoveIPC=yes
UMask=0077"

cat > $SYSD/pricechat.slice <<EOF
[Unit]
Description=Price Chat AI workers on the Spark (intel + News Desk pictures): one budget inside the shared 128 GB
Before=slices.target
[Slice]
# the picture worker (48G) + the intel worker (1G) + headroom; Ollama's model memory is in ollama.service, not here
MemoryMax=52G
MemorySwapMax=0
CPUWeight=50
IOWeight=50
EOF

cat > $SYSD/pricechat-firewall.service <<EOF
[Unit]
Description=Price Chat Spark workers egress firewall (uid $U: the Price Chat Ollama proxy + DNS + HTTPS only)
Before=pricechat-intel.service pricechat-images.service pricechat-worker-check.service
After=network-pre.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$OPT/pricechat-firewall.sh apply
ExecStop=$OPT/pricechat-firewall.sh remove
[Install]
WantedBy=multi-user.target
EOF

cat > $SYSD/pricechat-worker-check.service <<EOF
[Unit]
Description=Price Chat Spark workers isolation check (runs in the workers' own sandbox, no tokens)
Requires=pricechat-firewall.service
After=pricechat-firewall.service pricechat-ollama-proxy.service
[Service]
Type=oneshot
Slice=pricechat.slice
$SANDBOX
PrivateDevices=yes
ExecStart=$OPT/venv/bin/python $OPT/isolation_check.py --quiet --json $STATE/isolation.json
EOF

cat > $SYSD/pricechat-intel.service <<EOF
[Unit]
Description=Price Chat intel worker (Railway intel jobs on the shared Ollama; outbound only)
Requires=pricechat-firewall.service pricechat-ollama-proxy.service
After=network-online.target pricechat-firewall.service pricechat-ollama-proxy.service ollama.service
Wants=network-online.target
StartLimitIntervalSec=0
[Service]
Type=simple
Slice=pricechat.slice
$SANDBOX
EnvironmentFile=$ENVF
EnvironmentFile=$TOK_INTEL
PrivateDevices=yes
MemoryDenyWriteExecute=yes
ExecStart=$OPT/venv/bin/python -m pricechat_worker.intel
Restart=always
RestartSec=30
RestartPreventExitStatus=2
TimeoutStopSec=60
KillSignal=SIGTERM
# The process is HTTP only (~100 MB). The model it uses lives in ollama.service (the owner's unit, not changed here).
MemoryHigh=768M
MemoryMax=1G
MemorySwapMax=0
CPUQuota=100%
CPUWeight=60
IOWeight=100
Nice=5
TasksMax=128
OOMScoreAdjust=300
[Install]
WantedBy=multi-user.target
EOF

if [ $WANT_IMAGES = 1 ]; then
cat > $SYSD/pricechat-images.service <<EOF
[Unit]
Description=Price Chat News Desk picture worker (FLUX.2-klein-4B / Qwen-Image-2512 on the GB10; outbound only)
Requires=pricechat-firewall.service pricechat-ollama-proxy.service
After=network-online.target pricechat-firewall.service pricechat-ollama-proxy.service ollama.service
Wants=network-online.target
StartLimitIntervalSec=0
[Service]
Type=simple
Slice=pricechat.slice
$SANDBOX
${GPUGRP:+SupplementaryGroups=$GPUGRP
}EnvironmentFile=$ENVF
EnvironmentFile=$TOK_IMAGES
Environment=HF_HUB_OFFLINE=1 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True TRITON_CACHE_DIR=$STATE/cache/triton
PrivateDevices=no
DevicePolicy=closed
${DEVALLOW}ExecStart=$OPT/venv/bin/python -m pricechat_worker.newsdesk_images
Restart=always
RestartSec=30
RestartPreventExitStatus=2
TimeoutStopSec=240
KillSignal=SIGTERM
# Qwen-Image-2512: 20B transformer stored fp8 (~20 GB) + Qwen2.5-VL-7B text encoder bf16 (~16.6 GB) + VAE + activations at
# 1536x864 + CUDA context ~= 42-45 GB peak; FLUX.2-klein-4B ~= 17 GB. One model at a time. PCW_CUDA_MEM_FRACTION caps CUDA too.
MemoryHigh=44G
MemoryMax=48G
MemorySwapMax=0
CPUQuota=400%
CPUWeight=30
IOWeight=50
IOSchedulingClass=best-effort
IOSchedulingPriority=6
Nice=10
TasksMax=512
OOMScoreAdjust=700
[Install]
WantedBy=multi-user.target
EOF
fi

systemctl daemon-reload
systemctl enable --now pricechat-firewall.service >/dev/null 2>&1 || true
systemctl restart pricechat-firewall.service || die firewall "could not apply the egress firewall (journalctl -u pricechat-firewall)"
row PASS units "pricechat.slice, pricechat-{firewall,worker-check,intel$([ $WANT_IMAGES = 1 ] && echo ,images)} installed"

# 4. verify isolation BEFORE starting anything (fail closed)
systemctl stop pricechat-intel.service pricechat-images.service 2>/dev/null || true
verify_isolation
if [ $NFAIL -gt 0 ]; then
  systemctl disable pricechat-intel.service pricechat-images.service >/dev/null 2>&1 || true
  echo; echo "!! A check FAILED. The workers were NOT started. Paste the table below back to Claude."
  table; exit 1
fi

# 5. start
echo "== 5. Workers"
systemctl enable pricechat-intel.service >/dev/null 2>&1
systemctl restart pricechat-intel.service
service_status pricechat-intel.service "intel worker .* ready" "heartbeating"
if [ $WANT_IMAGES = 1 ]; then
  if [ $IMAGES_OK = 1 ] && [ -n "$(ls -d $HF/hub/models--black-forest-labs--FLUX.2-klein-4B/snapshots/*/model_index.json 2>/dev/null)" ] \
     && [ -n "$(ls -d $HF/hub/models--Qwen--Qwen-Image-2512/snapshots/*/model_index.json 2>/dev/null)" ]; then
    systemctl enable pricechat-images.service >/dev/null 2>&1
    systemctl restart pricechat-images.service
    service_status pricechat-images.service "newsdesk images ready" "claiming"
  else
    systemctl disable --now pricechat-images.service >/dev/null 2>&1 || true
    row INFO pricechat-images "installed, NOT started: $([ $IMAGES_OK = 1 ] && echo "models missing (--download-models all), then re-run with --images" || echo "picture dependencies not working")"
  fi
fi
limits_summary
table
cat <<EOF

Price Chat Spark workers installed. Outbound HTTPS only - no inbound ports were opened. Ollama, Vortex and Kiwi were not changed.
  status     systemctl status pricechat-intel pricechat-images     logs: journalctl -u pricechat-intel -f
  stop       sudo systemctl stop pricechat-intel pricechat-images
  re-check   sudo bash $SRC/spark/install_spark_workers.sh --check-only
  pictures   sudo bash $SRC/spark/install_spark_workers.sh --images ; then --download-models all ; then --images again
  new token  sudo bash $SRC/spark/install_spark_workers.sh --rotate-token intel|images
  uninstall  sudo bash $SRC/spark/install_spark_workers.sh --uninstall
EOF
[ $NFAIL -eq 0 ]
