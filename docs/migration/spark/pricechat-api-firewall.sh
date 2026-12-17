#!/usr/bin/env bash
# Egress firewall for the pricechat-api user (the Price Chat API STANDBY replica on the DGX Spark, 2026-12-18).
# Applied by pricechat-api-firewall.service before the standby starts. Idempotent. The same uid-owner pattern as the workers'
# PRICECHAT_WORKER_OUT chain (worker/spark/pricechat-firewall.sh), but stricter: a standby needs NO outbound connection at all.
#
# The pricechat-api uid may ONLY answer connections made to it (ESTABLISHED/RELATED: the replies of the API on 127.0.0.1).
# Every NEW outbound connection is REJECTED: the internet, DNS, the LAN, Ollama, the owner's Vortex UI, every other loopback port.
# Nothing inbound is opened (the API binds 127.0.0.1 only).
#
#   pricechat-api-firewall.sh apply | remove | status
set -euo pipefail
USER_NAME=pricechat-api
CHAIN=PRICECHAT_API_OUT

uid() { id -u "$USER_NAME"; }

apply_one() { # apply_one iptables|ip6tables
  local t="$1" U; U=$(uid)
  command -v "$t" >/dev/null || return 0
  "$t" -N "$CHAIN" 2>/dev/null || "$t" -F "$CHAIN"
  "$t" -A "$CHAIN" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
  "$t" -A "$CHAIN" -j REJECT
  "$t" -C OUTPUT -m owner --uid-owner "$U" -j "$CHAIN" 2>/dev/null || "$t" -I OUTPUT 1 -m owner --uid-owner "$U" -j "$CHAIN"
}

remove() {
  local U; U=$(uid 2>/dev/null || echo "")
  for t in iptables ip6tables; do
    command -v $t >/dev/null || continue
    [ -n "$U" ] && while $t -D OUTPUT -m owner --uid-owner "$U" -j "$CHAIN" 2>/dev/null; do :; done
    $t -F "$CHAIN" 2>/dev/null || true
    $t -X "$CHAIN" 2>/dev/null || true
  done
}

status() {
  local U; U=$(uid)
  iptables -C OUTPUT -m owner --uid-owner "$U" -j "$CHAIN" 2>/dev/null || { echo "v4 MISSING"; exit 1; }
  echo "v4 active ($(iptables -S "$CHAIN" | wc -l) rules)"
  if command -v ip6tables >/dev/null; then
    ip6tables -C OUTPUT -m owner --uid-owner "$U" -j "$CHAIN" 2>/dev/null || { echo "v6 MISSING"; exit 1; }
    echo "v6 active ($(ip6tables -S "$CHAIN" | wc -l) rules)"
  fi
}

case "${1:-}" in
  apply) apply_one iptables; apply_one ip6tables; status ;;
  remove) remove ;;
  status) status ;;
  *) echo "usage: $0 apply|remove|status" >&2; exit 2 ;;
esac
