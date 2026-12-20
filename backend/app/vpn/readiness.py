"""KiwiVPN's "Live readiness" checklist (owner, 2026-12-18): can VPN_TELEGRAM_MODE go to live, from what the server really knows.

Read only: every check reads the database and the settings (the last 5-minute sync, Admin's VPN settings, the funnel). Nothing
calls an agent or Telegram. Each check is {"key", "label", "status": pass | warn | fail | info, "detail"}; the list is "ready" when no
check fails. Warnings are things the owner should know before going live but that don't break a member's journey.

The owner's personal WireGuard on Helsinki (wg0, client1) is never touched or read: customers are on wg1 (UDP 51821). The check
"shared_port" fails if the Helsinki agent ever reports any other port, i.e. if it were pointed at wg0 (vpn.sync removes peers it
doesn't own, so that would delete client1).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.models.vpn import VpnDevice, VpnServer

LAUNCH_COUNTRIES = {"DE": "Germany", "FI": "Finland", "US": "United States"}  # the launch locations (owner 12-17 DE+FI; Spark confirmed US online 12-18)
REQUIRED_COUNTRIES = ("DE", "FI")  # must be public for the launch; the US is welcome but optional
SHARED_HOSTS = {"2.29.149.29": 51821}  # agent host -> the only WireGuard port it may report (Helsinki: customers on wg1, never wg0)
SYNC_STALE = timedelta(minutes=15)  # three missed 5-minute syncs
CAP_GB = 50  # what the bot and the promo promise
MAX_DEVICES = 3
SUGGESTED_CAPACITY = 150  # devices per 1-vCPU server for the first launch weeks (docs/kiwi/VPN_GO_LIVE.md)
JOBS = ("vpn.sync", "vpn.community", "vpn.promo")


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _c(key: str, label: str, status: str, detail: str) -> dict[str, str]:
    return {"key": key, "label": label, "status": status, "detail": detail}


def _ago(at: datetime | None, now: datetime) -> str:
    if at is None:
        return "never"
    s = int((now - at).total_seconds())
    return f"{s // 60} min ago" if s < 7200 else f"{s // 3600} h ago" if s < 172800 else f"{s // 86400} days ago"


def checks(db: Session, now: datetime | None = None, report: dict[str, Any] | None = None) -> dict[str, Any]:
    from app.kiwi import registry
    from app.vpn import community, launch
    from app.vpn import service as vpn
    from app.vpn import tg

    now = now or utcnow()
    st = get_settings()
    s = vpn.settings(db)
    out: list[dict[str, str]] = []

    m = tg.mode()
    out.append(_c("mode", "Telegram mode", "pass" if m == "live" else "warn" if m == "preview" else "fail",
                  {"live": "VPN_TELEGRAM_MODE=live: every member can use /vpn.", "preview": "VPN_TELEGRAM_MODE=preview: only you and testers see /vpn.",
                   "off": "VPN_TELEGRAM_MODE=off: the bot has no Vortex VPN."}[m]))
    km = registry.mode()
    if km != "off":
        ok = registry.stored_status(db, "vpn") == "available"  # Admin's switch; the bot's mode is the check above
        out.append(_c("services_vpn", "Vortex VPN in Vortex AI Services", "pass" if ok else "fail",
                      "Public (available)." if ok else "Not public in Admin › Vortex AI Services: the promo never posts a Vortex VPN day."))
    out.append(_c("open", "Access open", "pass" if s.enabled else "fail",
                  "Vortex VPN is open." if s.enabled else "Closed in Admin › Vortex VPN: members' devices stay off."))
    scope = vpn.community_only()
    mfree = vpn.members_free(s)
    out.append(_c("community_free", "Members get access", "pass" if mfree else "fail",
                  "Payments are off: verified @thepricechat members get the monthly allowance, no payment, no trial, no end date."
                  + (" (The trial switch is on: it only affects people outside the group, on the website.)" if s.trial_enabled else "")
                  if mfree else ("Payments are live: members would need to pay." if scope else
                                 "VPN_FREE_SCOPE is not 'community': access isn't limited to group members.")))
    group = community.group()
    out.append(_c("group", "Community group", "pass" if group else "fail", group or "VPN_COMMUNITY_GROUP / PREDICTIONS_GROUP is empty."))
    cap = s.monthly_cap_gb
    out.append(_c("cap", "Monthly data cap", "pass" if cap == CAP_GB else "warn" if cap > 0 else "fail",
                  f"{cap} GB per member." + ("" if cap in (0, CAP_GB) else f" The bot and the promo say {cap} GB; the plan was {CAP_GB} GB.")
                  if cap > 0 else f"Not set (0 = unlimited) although the bot promises {CAP_GB} GB: set {CAP_GB} in Admin › Vortex VPN › Limits."))
    out.append(_c("devices", "Devices per member", "pass" if 0 < s.max_devices <= MAX_DEVICES else "warn",
                  f"Up to {s.max_devices}." + ("" if s.max_devices <= MAX_DEVICES else f" More than {MAX_DEVICES} uses capacity fast.")))

    # locations and servers
    servers = list(db.scalars(select(VpnServer).order_by(VpnServer.id)))
    public = [v for v in servers if v.enabled and not v.testers_only]
    countries = {(v.country_code or "").upper() for v in public}
    missing = [LAUNCH_COUNTRIES[c] for c in REQUIRED_COUNTRIES if c not in countries]
    extra = sorted(c for c in countries if c not in LAUNCH_COUNTRIES)
    out.append(_c("locations", "Launch locations", "fail" if missing else "warn" if extra else "pass",
                  (f"Missing: {', '.join(missing)}. " if missing else "") +
                  f"Public now: {', '.join(sorted(countries)) or 'none'}." +
                  (f" Also public: {', '.join(extra)} (members can pick it; set Testers only if it isn't part of the launch)." if extra else "")))
    rows = {r["id"]: r for r in (report or {}).get("bandwidth", {}).get("servers", [])}
    counts = vpn.device_counts(db)
    last_hs = dict(db.execute(select(VpnDevice.server_id, func.max(VpnDevice.last_handshake)).group_by(VpnDevice.server_id)).all())
    internal = launch.internal(db, now)
    for v in public:
        seen = _aware(v.last_seen)
        fresh = v.online and seen is not None and now - seen <= SYNC_STALE
        h = rows.get(v.id, {})
        up = h.get("uptime_24h")
        detail = f"last sync {_ago(seen, now)}" + (f", uptime 24 h {round(up * 100, 1)}%" if isinstance(up, (int, float)) else "")
        if v.last_error:
            detail += f", last error: {v.last_error[:80]}"
        out.append(_c(f"sync:{v.id}", f"{v.name}: synced", "pass" if fresh and not v.fail_streak else "fail" if not fresh else "warn", detail + "."))
        n = counts.get(v.id, 0)
        share = n / v.capacity if v.capacity else 1.0
        out.append(_c(f"capacity:{v.id}", f"{v.name}: capacity", "fail" if share >= 1 else "warn" if share >= 0.9 or v.capacity > SUGGESTED_CAPACITY else "pass",
                      f"{n} of {v.capacity} devices." + (f" Suggested at launch: at most {SUGGESTED_CAPACITY} on a 1-vCPU server." if v.capacity > SUGGESTED_CAPACITY else "")))
        hs = _aware(last_hs.get(v.id))
        out.append(_c(f"handshake:{v.id}", f"{v.name}: last handshake", "info", f"{_ago(hs, now)} (any device on this server)."))
        if not v.traffic_included_gb:
            out.append(_c(f"traffic:{v.id}", f"{v.name}: traffic allowance", "warn",
                          "Not set: the bandwidth alert can't warn before the provider's included traffic runs out (Hetzner: 20000 GB)."))
        host = (v.agent_url or "").split("//")[-1].split(":")[0]
        if host in SHARED_HOSTS:
            want = SHARED_HOSTS[host]
            out.append(_c(f"shared_port:{v.id}", f"{v.name}: customers on wg1", "pass" if v.listen_port == want else "fail",
                          f"WireGuard port {v.listen_port} (customers' wg1 is {want}; your personal wg0 is never read)."
                          if v.listen_port == want else f"The agent reports port {v.listen_port}, not wg1's {want}: stop and check before going live."))
    out.append(_c("agent_version", "Agent versions", "info",
                  "The agents don't report a version yet (their status call has no version field); health comes from the 5-minute sync."))

    # the owner's own real-phone test: a device made through the bot by the owner, with a handshake, in each launch country
    done = set()
    for v_id, created_via, acct, hs in db.execute(select(VpnDevice.server_id, VpnDevice.created_via, VpnDevice.account_id, VpnDevice.last_handshake)):
        v = next((x for x in servers if x.id == v_id), None)
        if v is not None and created_via == "bot" and acct in internal["accounts"] and hs is not None:
            done.add((v.country_code or "").upper())
    want = [c for c in LAUNCH_COUNTRIES if c in countries]  # every public launch location
    todo = [LAUNCH_COUNTRIES[c] for c in want if c not in done]
    out.append(_c("owner_test", "Your real-phone test", "pass" if want and not todo else "warn",
                  "A phone set up through /vpn connected in " + ", ".join(LAUNCH_COUNTRIES[c] for c in want) + "."
                  if not todo else f"No handshake yet from a phone you set up through /vpn in: {', '.join(todo)}."))

    # jobs on this server
    off = st.jobs_off(list(JOBS)) if st.scheduler_enabled else set(JOBS)
    bad = [j for j in ("vpn.sync", "vpn.community") if j in off]
    out.append(_c("jobs", "Background jobs", "fail" if bad else "warn" if "vpn.promo" in off else "pass",
                  ("Not running here: " + ", ".join(sorted(off)) + ".") if off else "vpn.sync, vpn.community and vpn.promo run here."))
    from app.alerts import owner_chat

    chat = owner_chat(db)
    out.append(_c("owner_chat", "Owner alert chat", "pass" if chat else "warn",
                  "Set: server alerts and the preview promo reach you." if chat else "Not set: server alerts and the preview promo go nowhere."))
    from app.vpn import promo

    reg = (report or {}).get("registered", {}).get("eligible")
    out.append(_c("promo_numbers", "Promo numbers", "info",
                  f"Shown once {promo.min_users()} genuine members are registered (now {reg if reg is not None else '?'}); "
                  f"'used today' once {promo.min_active()} used it that day. Never a zero, never an estimate."))
    return {"ready": not any(c["status"] == "fail" for c in out), "checks": out}
