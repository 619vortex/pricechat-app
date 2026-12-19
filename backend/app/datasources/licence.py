"""ONE licence gate for every lane: allowed(source, use).

It replaces the logic of the four registries that each decided part of it (growth.sources, terminal.findings' re-parse of
CONFIRMED_DATA_SOURCES, the News Desk's FEED_LICENCE / feeds_policy check, terminal.edpublish's outlet check). Their DATA stays where it
was (it seeds app/datasources/registry.py); their functions now call this module. Every existing source gets the same decision as before
(tests/test_datasources_licence_equivalence.py compares old and new across every registered source).

Uses (strictest wins; an unknown source is refused for every use except `internal` outside production, as before):

    internal     may be collected / stored / read internally. Data sources: the terms permit commercial use, or the source is store_only
                 (the liquidation rollup), or this is not production (research, the local backfill); Yahoo never. News feeds: yes.
                 (= the old growth.sources.may_collect)
    detect       a detector may build a draft from it for internal review: terms cleared (= the old growth.sources.commercial_ok)
    publish      a post may use it. Data sources: terms cleared AND owner-confirmed (= the old growth.sources.rights_missing).
                 News feeds: the outlet's terms permit commercial reuse with credit (= the old FEED_LICENCE == "permitted").
    investigate  the investigator may read it as private evidence (never cited): the source's internal_use flag. Blocked for the sources
                 whose terms forbid any commercial use (registry.INTERNAL_BLOCKED: Yahoo, Binance, OKX, Bybit, Kraken, DefiLlama,
                 Coin Metrics, CoinGecko free) and for unknown sources.

How owner confirmation flows into `publish` (data sources only; feeds have no confirmation step):

    effective_confirmed = CONFIRMED_DATA_SOURCES (the env var, canonical keys, exactly as before)
                        ∪ { key : data_sources.owner_confirmed = true }   (Admin › Data Sources › Licence › Confirm, owner only)
    publish(key)        = terms(key) == commercial_ok  AND  key ∈ effective_confirmed

So confirming in Admin can never make a source publishable whose terms research did not clear it, and un-confirming in Admin cannot
override the env var (the owner removes it from CONFIRMED_DATA_SOURCES on Railway for that). The Admin confirmations are read from the
table with a 30-second cache; if the table can't be read, only the env var counts (strictest).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from app.datasources import registry
from app.datasources.registry import COMMERCIAL_OK

log = logging.getLogger(__name__)

USES = ("internal", "detect", "publish", "investigate")
LICENCE_CLASSES = ("cleared", "commercial_ok_unconfirmed", "non_commercial", "licence_needed", "unknown")
TTL_SECONDS = 30.0


# --- the Admin overlay (owner confirmations and sources added in Admin) ----------------------------------------------------------


@dataclass(frozen=True)
class Custom:
    """A source added in Admin (builtin = False): its row is its whole definition."""

    key: str
    terms: str
    internal_use: bool
    enabled: bool


_lock = threading.Lock()
_overlay: dict[str, Any] = {"at": -1e18, "confirmed": frozenset(), "custom": {}}


def invalidate() -> None:
    with _lock:
        _overlay.update({"at": -1e18, "confirmed": frozenset(), "custom": {}})


def set_overlay(confirmed: set[str] | frozenset[str], custom: dict[str, Custom] | None = None) -> None:
    """Install the overlay directly (after a write in the same process, and in tests)."""
    with _lock:
        _overlay.update({"at": time.monotonic(), "confirmed": frozenset(confirmed), "custom": dict(custom or {})})


def load_overlay(db: Any) -> None:
    from sqlalchemy import select

    from app.models.datasources import DataSource

    conf: set[str] = set()
    custom: dict[str, Custom] = {}
    for r in db.execute(select(DataSource.key, DataSource.builtin, DataSource.owner_confirmed, DataSource.terms, DataSource.internal_use,
                               DataSource.enabled)):
        if r.owner_confirmed:
            conf.add(r.key)
        if not r.builtin:
            custom[r.key] = Custom(r.key, r.terms, bool(r.internal_use), bool(r.enabled))
    set_overlay(conf, custom)


def _overlay_now() -> dict[str, Any]:
    if time.monotonic() - _overlay["at"] < TTL_SECONDS:
        return _overlay
    try:
        from app.db.session import SessionLocal

        with SessionLocal() as db:
            load_overlay(db)
    except Exception as e:  # noqa: BLE001 - no table yet / database busy: the env var alone (strictest)
        log.debug("data_sources overlay unavailable: %s", e)
        with _lock:
            _overlay.update({"at": time.monotonic() - TTL_SECONDS + 5.0, "confirmed": frozenset(), "custom": {}})
    return _overlay


# --- resolution ------------------------------------------------------------------------------------------------------------------


def key_of(source: str) -> str:
    """A source's registry key: "rss:..." keys as they are, a data-source name through growth.sources.canonical ("SEC EDGAR" -> "sec_edgar")."""
    s = str(source or "")
    if s.startswith(("rss:", "rss?:")):
        return s
    from app.growth import sources as gsrc

    return gsrc.canonical(s)


def _settings(settings: Any) -> Any:
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    return settings


def env_confirmed(settings: Any = None) -> set[str]:
    """CONFIRMED_DATA_SOURCES as registry keys (the exact parse growth.sources.confirmed always did)."""
    raw = str(getattr(_settings(settings), "confirmed_data_sources", "") or "")
    return {key_of(x) for x in raw.split(",") if x.strip()}


def effective_confirmed(settings: Any = None) -> set[str]:
    """The owner-confirmed sources: the env var ∪ the Admin confirmations (see the module docstring)."""
    return env_confirmed(settings) | set(_overlay_now()["confirmed"])


@dataclass(frozen=True)
class Decision:
    ok: bool
    reason: str
    licence_class: str


def _terms_and_flags(key: str) -> tuple[str | None, registry.SourceDef | None, Custom | None]:
    d = registry.get(key)
    if d is not None:
        return d.terms, d, None
    c = _overlay_now()["custom"].get(key)
    if c is not None:
        return c.terms, None, c
    return None, None, None


def licence_class(source: str, settings: Any = None) -> str:
    """cleared | commercial_ok_unconfirmed | non_commercial | licence_needed | unknown (what Admin and every ToolSpec show)."""
    key = key_of(source)
    terms, d, _c = _terms_and_flags(key)
    if terms is None:
        return "unknown"
    if terms == COMMERCIAL_OK:
        if d is not None and d.publish_rule == "terms":
            return "cleared"
        return "cleared" if key in effective_confirmed(settings) else "commercial_ok_unconfirmed"
    return terms


def decide(source: str, use: str, settings: Any = None) -> Decision:
    if use not in USES:
        raise ValueError(f"unknown use {use!r} (one of {', '.join(USES)})")
    key = key_of(source)
    terms, d, c = _terms_and_flags(key)
    cls = licence_class(key, settings)
    if terms is None:
        if use == "internal" and not bool(getattr(_settings(settings), "is_production", False)):
            return Decision(True, "unknown source: allowed outside production only", "unknown")
        return Decision(False, "unknown source", "unknown")
    cleared = terms == COMMERCIAL_OK
    news = d is not None and d.publish_rule == "terms"
    if use == "internal":
        if key == "yahoo":
            return Decision(False, "Yahoo is never used", cls)
        if news or cleared or (d is not None and d.store_only):
            return Decision(True, "terms permit it" if cleared else "internal only", cls)
        if c is not None:  # added in Admin: the owner's internal-use flag decides (a new API defaults to internal only)
            return Decision(c.internal_use, "internal only" if c.internal_use else f"terms: {terms}", cls)
        if bool(getattr(_settings(settings), "is_production", False)):
            return Decision(False, f"terms: {terms}; not collected in production", cls)
        return Decision(True, "outside production (research)", cls)
    if use == "detect":
        return Decision(cleared, "terms cleared" if cleared else f"terms: {terms}", cls)
    if use == "publish":
        if not cleared:
            return Decision(False, f"terms: {terms}", cls)
        if news:
            return Decision(True, "outlet terms permit reuse with credit", cls)
        if key in effective_confirmed(settings):
            return Decision(True, "terms cleared and owner-confirmed", cls)
        return Decision(False, "awaiting owner confirmation", cls)
    # investigate
    internal = d.internal_use if d is not None else bool(c and c.internal_use)
    return Decision(internal, "private evidence only" if internal and cls != "cleared" else ("allowed" if internal else "terms forbid any use"), cls)


def allowed(source: str, use: str, settings: Any = None) -> bool:
    """THE licence gate: may `source` be used for `use` (internal | detect | publish | investigate)?"""
    return decide(source, use, settings).ok


def rights_missing(names: list[str] | tuple[str, ...] | set[str], settings: Any = None) -> list[str]:
    """The names that block publication ([] = publishable): allowed(name, "publish") for every name, strictest wins."""
    return [str(n) for n in names if not allowed(str(n), "publish", settings)]


def status(source: str, settings: Any = None) -> str:
    """'publishable' | 'awaiting owner confirmation' | 'blocked' | 'unknown' (the wording Admin › Originals always showed)."""
    key = key_of(source)
    terms, _d, _c = _terms_and_flags(key)
    if terms is None:
        return "unknown"
    if terms != COMMERCIAL_OK:
        return "blocked"
    return "publishable" if allowed(key, "publish", settings) else "awaiting owner confirmation"
