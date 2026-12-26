"""Copies of the API that must never act (the DGX Spark migration, docs/migration/SPARK_MIGRATION.md, 2026-12-18).

Two kinds of process hold a copy of production's data but must not publish, send or buy anything:

  * STANDBY_REPLICA=true: the API on a RESTORED copy of the database (migration stage S1). It proves that the code boots, the migrations
    apply and health is green, and it is measured. It runs NO background job (app/scheduler/instance.py refuses it) and may not
    talk to ANY non-loopback host: every outbound httpx request (Telegram, X, TikTok, Hyperliquid, OpenAI, S3, the outlets...) fails
    before a byte leaves the process.
  * SCHEDULER_NODE_ROLE=intel (stage S3): the Spark's data-collection node. It runs only an allow-listed set of store-only collector
    jobs (instance.ROLE_JOBS) and may read public data, but every PUBLISHING host is refused (Telegram, X, TikTok, Discord, ...).
    Publishing stays on Railway, the single publisher (newsaudit plan2/lease_review.md).

The refusal sits under every HTTP client in the codebase (about 80 places build their own httpx client): `install()` wraps
httpx.Client.send and httpx.AsyncClient.send, which every request, stream and upload goes through, and requests.Session.send (the
Hyperliquid SDK, which signs orders). The refusal is an
httpx.TransportError subclass, so callers treat it like "the network is down", which they all already handle.

This is one layer of several. The others are outside Python: the standby's environment has no publishing credentials and its own
APP_ENCRYPTION_KEY (so secrets sealed in the restored database cannot be opened), systemd's IPAddressDeny=any for the unit, and a uid
egress firewall (docs/migration/spark/). Default off: on Railway and on the PC nothing here does anything.
"""

from __future__ import annotations

import ipaddress
import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# Hosts whose API publishes, sends or posts on Price Chat's behalf. The intel node may not reach them; the standby reaches nothing.
PUBLISH_HOSTS = frozenset({
    "api.telegram.org",
    "api.x.com", "api.twitter.com", "upload.twitter.com", "upload.x.com",
    "open.tiktokapis.com", "open-api.tiktok.com",
    "discord.com", "discordapp.com",
    "graph.facebook.com", "graph.instagram.com",
    "api.resend.com",  # member e-mail
    "api.nowpayments.io",  # payments
})
# Endpoints that act with money on a host the collectors also read: Hyperliquid's reads are POST /info, while orders, transfers and
# withdrawals are signed POST /exchange. Only the latter is refused on the intel node.
ORDER_ENDPOINTS = frozenset({("api.hyperliquid.xyz", "/exchange"), ("api.hyperliquid-testnet.xyz", "/exchange")})
_LOOPBACK_NAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost"})


class PublishingRefused(httpx.TransportError):
    """Raised instead of sending: this process is a standby replica or the intel node (the message names which, never a URL)."""


def mode(settings: Any = None) -> str | None:
    """'standby', 'intel' or None (a normal process: Railway's platform, the PC, tests)."""
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    if bool(getattr(settings, "standby_replica", False)):
        return "standby"
    if (getattr(settings, "scheduler_node_role", "") or "").strip().lower() == "intel":
        return "intel"
    return None


def _is_loopback(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _publish_host(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in PUBLISH_HOSTS)


def _intel_refuses(request: httpx.Request) -> bool:
    host = (request.url.host or "").lower().rstrip(".")
    path = request.url.path.rstrip("/")
    return _publish_host(host) or any(host == h and path.endswith(p) for h, p in ORDER_ENDPOINTS)


def refusal(request: httpx.Request, current: str | None) -> str | None:
    """Why this request may not leave this process (None: it may). No URL, no query, no token in the text."""
    if current is None:
        return None
    host = request.url.host or ""
    if current == "standby":
        if _is_loopback(host):
            return None
        return f"standby replica: outbound requests are refused ({host})"
    if current == "intel" and _intel_refuses(request):
        return f"intel node: publishing is Railway's job ({host})"
    return None


_installed: dict[str, Any] = {}


def install(settings: Any = None) -> str | None:
    """Wrap httpx's send when this process is a standby replica or the intel node. Idempotent. Returns the mode (None: not installed)."""
    current = mode(settings)
    if current is None or _installed:
        return _installed.get("mode") if _installed else current
    sync_send, async_send = httpx.Client.send, httpx.AsyncClient.send

    def guarded_send(self: httpx.Client, request: httpx.Request, *args: Any, **kwargs: Any) -> httpx.Response:
        why = refusal(request, current)
        if why:
            raise PublishingRefused(why, request=request)
        return sync_send(self, request, *args, **kwargs)

    async def guarded_async_send(self: httpx.AsyncClient, request: httpx.Request, *args: Any, **kwargs: Any) -> httpx.Response:
        why = refusal(request, current)
        if why:
            raise PublishingRefused(why, request=request)
        return await async_send(self, request, *args, **kwargs)

    httpx.Client.send = guarded_send  # type: ignore[method-assign]
    httpx.AsyncClient.send = guarded_async_send  # type: ignore[method-assign]
    _installed.update(mode=current, sync=sync_send, async_=async_send)
    try:  # the Hyperliquid SDK (orders) uses `requests`, not httpx
        import requests
    except ImportError:  # pragma: no cover - requests ships with the SDK
        requests = None  # type: ignore[assignment]
    if requests is not None:
        req_send = requests.Session.send

        def guarded_requests_send(self: Any, prepared: Any, **kwargs: Any) -> Any:
            why = refusal(httpx.Request(prepared.method or "GET", prepared.url), current)
            if why:
                raise requests.ConnectionError(f"PublishingRefused: {why}")
            return req_send(self, prepared, **kwargs)

        requests.Session.send = guarded_requests_send  # type: ignore[method-assign]
        _installed["requests"] = req_send
    logger.warning("%s: outbound %s refused in-process (app/standby.py)", "STANDBY REPLICA" if current == "standby" else "INTEL NODE",
                   "requests to every non-loopback host are" if current == "standby" else "publishing requests are")
    return current


def uninstall() -> None:
    """Tests only: restore httpx's own send."""
    if _installed:
        httpx.Client.send = _installed["sync"]  # type: ignore[method-assign]
        httpx.AsyncClient.send = _installed["async_"]  # type: ignore[method-assign]
        if "requests" in _installed:
            import requests

            requests.Session.send = _installed["requests"]  # type: ignore[method-assign]
        _installed.clear()


def status() -> dict[str, Any]:
    """For the health page: which guard is active (no secrets)."""
    return {"mode": _installed.get("mode")}
