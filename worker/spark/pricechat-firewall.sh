#!/usr/bin/env bash
# Egress firewall for the pricechat-worker user (uid-owner match). The same rules as the Kiwi worker's KIWI_WORKER_OUT chain
# (619vortex/BRAIN kiwi_worker/deploy/kiwi-firewall.sh), for Price Chat's own uid. Applied by pricechat-firewall.service before
# the workers start. Idempotent.
#
# The pricechat-worker uid may ONLY:
#   * reach Price Chat's own Ollama PROXY on 127.0.0.1:11436 (uid pricechat-ollama; 619vortex/BRAIN tools/install_pricechat_proxy.sh),
#     never Ollama itself on 127.0.0.1:11434 (its model-management endpoints have no auth; the proxy forwards inference only, with a
#     live GPU broker lease of tenant "pricechat", for allow-listed models)
#   * reach DNS (port 53) on the resolvers listed in /etc/pricechat-worker/firewall.conf
#   * open TCP 443 to PUBLIC addresses (api.pricechat.live; Hugging Face during the model download step)
# Everything else is REJECTED: every other loopback port (Ollama's 11434, the owner's Vortex web UI, consoles, stt_server, ...), the LAN,
# link-local, CGNAT/Tailscale ranges, multicast and any non-443 port. Nothing inbound is opened.
#
#   pricechat-firewall.sh apply | remove | status
set -euo pipefail
USER_NAME=pricechat-worker
CHAIN=PRICECHAT_WORKER_OUT
CONF=/etc/pricechat-worker/firewall.conf
PROXY_PORT=11436
DNS_SERVERS=""
[ -f "$CONF" ] && . "$CONF"

V4_PRIVATE="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10 224.0.0.0/4 0.0.0.0/8 240.0.0.0/4"
V6_PRIVATE="fc00::/7 fe80::/10 ff00::/8"

uid() { id -u "$USER_NAME"; }

apply_v4() {
  local U; U=$(uid)
  iptables -N "$CHAIN" 2>/dev/null || iptables -F "$CHAIN"
  iptables -A "$CHAIN" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
  iptables -A "$CHAIN" -o lo -d 127.0.0.1 -p tcp --dport "$PROXY_PORT" -j ACCEPT
  for ns in $DNS_SERVERS; do
    case "$ns" in *:*) continue;; esac
    iptables -A "$CHAIN" -d "$ns" -p udp --dport 53 -j ACCEPT
    iptables -A "$CHAIN" -d "$ns" -p tcp --dport 53 -j ACCEPT
  done
  iptables -A "$CHAIN" -o lo -j REJECT
  iptables -A "$CHAIN" -d 127.0.0.0/8 -j REJECT
  for net in $V4_PRIVATE; do iptables -A "$CHAIN" -d "$net" -j REJECT; done
  iptables -A "$CHAIN" -p tcp --dport 443 -j ACCEPT
  iptables -A "$CHAIN" -j REJECT
  iptables -C OUTPUT -m owner --uid-owner "$U" -j "$CHAIN" 2>/dev/null || \
    iptables -I OUTPUT 1 -m owner --uid-owner "$U" -j "$CHAIN"
}

apply_v6() {
  command -v ip6tables >/dev/null || return 0
  local U; U=$(uid)
  ip6tables -N "$CHAIN" 2>/dev/null || ip6tables -F "$CHAIN"
  ip6tables -A "$CHAIN" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
  for ns in $DNS_SERVERS; do
    case "$ns" in *:*) ;; *) continue;; esac
    ip6tables -A "$CHAIN" -d "$ns" -p udp --dport 53 -j ACCEPT
    ip6tables -A "$CHAIN" -d "$ns" -p tcp --dport 53 -j ACCEPT
  done
  ip6tables -A "$CHAIN" -o lo -j REJECT
  ip6tables -A "$CHAIN" -d ::1/128 -j REJECT
  for net in $V6_PRIVATE; do ip6tables -A "$CHAIN" -d "$net" -j REJECT; done
  ip6tables -A "$CHAIN" -p tcp --dport 443 -j ACCEPT
  ip6tables -A "$CHAIN" -j REJECT
  ip6tables -C OUTPUT -m owner --uid-owner "$U" -j "$CHAIN" 2>/dev/null || \
    ip6tables -I OUTPUT 1 -m owner --uid-owner "$U" -j "$CHAIN"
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
  apply) apply_v4; apply_v6; status ;;
  remove) remove ;;
  status) status ;;
  *) echo "usage: $0 apply|remove|status" >&2; exit 2 ;;
esac
