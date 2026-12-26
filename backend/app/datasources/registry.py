"""ONE source registry. The built-in sources come from the code registries that existed before this layer, so nothing is lost:

- app.growth.sources.SOURCES (the data-licence registry: 23 sources, their terms research, attribution and store_only flag);
- app.newsdesk.sources: FEED_LICENCE (every outlet whose terms were read) and the feed lists (DEFAULT_FEEDS, EXTRA_FEEDS,
  WORLDMONITOR_FEEDS, COMPLIANT_FEEDS), one source per outlet ("rss:<outlet>");
- app.growth.primary.COLLECTORS (the code collectors: ECB, World Bank, OECD, EIA, BLS, CFTC), attached to their source.

seed(db) writes them into the data_sources table (idempotent). For a built-in row the code stays authoritative for its terms, note,
attribution and endpoints (re-synced on every seed); the row keeps what the owner decides (enabled, owner_confirmed) and the measured
health. Sources added in Admin (builtin = False) are described by their row alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

# --- terms vocabulary ---------------------------------------------------------------------------------------------------------------
COMMERCIAL_OK, NON_COMMERCIAL, LICENCE_NEEDED, UNKNOWN = "commercial_ok", "non_commercial", "licence_needed", "unknown"
TERMS = (COMMERCIAL_OK, NON_COMMERCIAL, LICENCE_NEEDED, UNKNOWN)
KINDS = ("official", "market", "news", "discovery")
AUTH_TYPES = ("none", "header", "query", "body")  # body: a key a code collector puts in a POST body (BLS)

# Data sources whose terms forbid any use by a commercial operation, internal analysis included (licensing.md 2026-12-17 and the
# growth.sources notes): never read, not even as private evidence in an investigation. Yahoo is never used by the engine at all.
INTERNAL_BLOCKED = frozenset({"yahoo", "binance", "okx", "bybit", "kraken", "defillama", "coinmetrics", "coingecko"})
# commercial_ok=False sources whose terms ask for a paid licence or written consent rather than banning commercial use outright
NEEDS_LICENCE = frozenset({"coinbase", "coingecko", "bybit", "kraken", "defillama", "gmx", "bitstamp", "deribit", "dydx", "bitfinex", "snb", "rbnz", "riksbank", "rbi", "hkma", "fca", "esma", "company_news"})


@dataclass(frozen=True)
class SourceDef:
    """One built-in source, as the code registries describe it."""

    key: str
    name: str
    kind: str
    terms: str
    terms_url: str = ""
    attribution: str = ""
    licence_note: str = ""
    base_url: str = ""
    hosts: tuple[str, ...] = ()
    auth_type: str = "none"
    auth_param: str = ""
    auth_secret: str = ""
    env_secret: str = ""  # the Settings attribute that is the key's .env fallback (eia_api_key...)
    internal_use: bool = True
    store_only: bool = False
    publish_rule: str = "confirmed"  # confirmed: terms cleared AND owner-confirmed; terms: terms suffice (News Desk headline feeds)
    rate_limit_per_min: int = 30
    used_by: tuple[str, ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def commercial_ok(self) -> bool:
        return self.terms == COMMERCIAL_OK


# Per data source: what the code registries don't say (kind, endpoint host, auth, who uses it). Terms come from growth.sources.
_DATA_META: dict[str, dict[str, Any]] = {
    "hyperliquid": {"kind": "market", "base_url": "https://api.hyperliquid.xyz/info", "hosts": ("api.hyperliquid.xyz",), "rate": 60,
                    "used_by": ("Market Memory (growth.collect)", "market lane", "Predictions", "Originals detectors", "fact gate")},
    "alternative_me": {"kind": "market", "base_url": "https://api.alternative.me/fng/", "hosts": ("api.alternative.me",),
                       "used_by": ("Market Memory (growth.collect)",)},
    "derived_hl": {"kind": "market", "used_by": ("Market Memory breadth and open-interest rollups",)},
    "eia": {"kind": "official", "base_url": "https://api.eia.gov/v2", "hosts": ("api.eia.gov",), "auth": ("query", "api_key", "eia_api_key"),
            "used_by": ("Originals discovery (growth.official.EiaCollector)", "fact gate")},
    "fred": {"kind": "official", "base_url": "https://api.stlouisfed.org/fred", "hosts": ("api.stlouisfed.org", "fred.stlouisfed.org"),
             "auth": ("query", "api_key", "fred_api_key"), "rate": 60, "used_by": ("Originals discovery (growth.primary.fred)", "fact gate")},
    "coinbase": {"kind": "market", "base_url": "https://api.exchange.coinbase.com", "hosts": ("api.exchange.coinbase.com",),
                 "used_by": ("Market Memory (collector kept, disabled in production)",)},
    "liquidations": {"kind": "market", "used_by": ("Market Memory liquidation rollup (store_only)",)},
    "okx": {"kind": "market", "hosts": ("www.okx.com",), "used_by": ("liquidation tape (internal)",)},
    "bybit": {"kind": "market", "hosts": ("api.bybit.com",), "used_by": ("liquidation tape (internal)",)},
    "binance": {"kind": "market", "hosts": ("api.binance.com", "fapi.binance.com", "data.binance.vision"), "used_by": ("trading tools (internal)",)},
    "kraken": {"kind": "market", "hosts": ("api.kraken.com",)},
    "defillama": {"kind": "market", "hosts": ("api.llama.fi",)},
    "coinmetrics": {"kind": "market", "hosts": ("community-api.coinmetrics.io",)},
    "coingecko": {"kind": "market", "hosts": ("api.coingecko.com",)},
    "yahoo": {"kind": "market", "hosts": ("query1.finance.yahoo.com", "query2.finance.yahoo.com"),
              "used_by": ("News Desk price cross-checks (never published)",)},
    "sec_edgar": {"kind": "official", "base_url": "https://data.sec.gov", "hosts": ("data.sec.gov", "www.sec.gov", "efts.sec.gov"), "rate": 300,
                  "used_by": ("Originals discovery (filings, XBRL, 13F, Form 4)", "Terminal narrative findings", "catalyst resolver", "fact gate")},
    "treasury": {"kind": "official", "base_url": "https://api.fiscaldata.treasury.gov/services/api/fiscal_service",
                 "hosts": ("api.fiscaldata.treasury.gov",), "used_by": ("Originals discovery", "fact gate")},
    "bls": {"kind": "official", "base_url": "https://api.bls.gov/publicAPI", "hosts": ("api.bls.gov",), "auth": ("body", "registrationkey", "bls_api_key"),
            "used_by": ("Originals discovery (growth.official.BlsCollector)",)},
    "ecb": {"kind": "official", "base_url": "https://data-api.ecb.europa.eu/service/data", "hosts": ("data-api.ecb.europa.eu",),
            "used_by": ("Originals discovery (growth.official.EcbCollector)",)},
    "world_bank": {"kind": "official", "base_url": "https://www.worldbank.org/en/research/commodity-markets",
                   "hosts": ("www.worldbank.org", "thedocs.worldbank.org"), "used_by": ("Originals discovery (growth.official.WorldBankCollector)",)},
    "oecd": {"kind": "official", "base_url": "https://sdmx.oecd.org/public/rest", "hosts": ("sdmx.oecd.org",), "rate": 1,
             "used_by": ("Originals discovery (growth.official.OecdCollector)",)},
    "cftc": {"kind": "official", "base_url": "https://publicreporting.cftc.gov/resource", "hosts": ("publicreporting.cftc.gov",),
             "used_by": ("Originals discovery (growth.official.CftcCollector)",)},
    "gmx": {"kind": "market", "hosts": ("arbitrum-api.gmxinfra.io",), "used_by": ("wire detection, shadow (intel.markets)",)},
    "bitstamp": {"kind": "market", "hosts": ("www.bitstamp.net",), "used_by": ("wire detection, shadow (intel.markets)",)},
    "deribit": {"kind": "market", "hosts": ("www.deribit.com", "history.deribit.com"), "used_by": ("liquidations, shadow (intel.liquidations)",)},
    "dydx": {"kind": "market", "hosts": ("indexer.dydx.trade",), "used_by": ("liquidations, shadow (intel.liquidations)",)},
    "bitfinex": {"kind": "market", "hosts": ("api-pub.bitfinex.com",), "rate": 5, "used_by": ("liquidations, shadow (intel.liquidations)",)},
    "bea": {"kind": "official", "hosts": ("apps.bea.gov", "www.bea.gov"), "used_by": ("announcements, shadow (intel.official)",)},
    "census": {"kind": "official", "hosts": ("www.census.gov",), "used_by": ("announcements, shadow (intel.official)",)},
    "occ": {"kind": "official", "hosts": ("www.occ.gov",), "used_by": ("announcements, shadow (intel.official)",)},
    "ustr": {"kind": "official", "hosts": ("ustr.gov",), "used_by": ("announcements, shadow (intel.official)",)},
    "snb": {"kind": "official", "hosts": ("www.snb.ch",), "used_by": ("announcements, shadow (intel.official)",)},
    "fdic": {"kind": "official", "hosts": ("public.govdelivery.com",), "used_by": ("announcements, shadow (intel.official)",)},
    "fda": {"kind": "official", "hosts": ("www.fda.gov",), "used_by": ("announcements, shadow (intel.official)",)},
    "ftc": {"kind": "official", "hosts": ("www.ftc.gov",), "used_by": ("announcements, shadow (intel.official)",)},
    "doj": {"kind": "official", "hosts": ("www.justice.gov",), "used_by": ("announcements, shadow (intel.official)",)},
    "ons": {"kind": "official", "hosts": ("www.ons.gov.uk",), "used_by": ("announcements, shadow (intel.official)",)},
    "cma": {"kind": "official", "hosts": ("www.gov.uk",), "used_by": ("announcements, shadow (intel.official)",)},
    "rbnz": {"kind": "official", "hosts": ("www.rbnz.govt.nz",), "used_by": ("announcements, shadow (intel.official)",)},
    "riksbank": {"kind": "official", "hosts": ("www.riksbank.se",), "used_by": ("announcements, shadow (intel.official)",)},
    "rbi": {"kind": "official", "hosts": ("www.rbi.org.in",), "used_by": ("announcements, shadow (intel.official)",)},
    "hkma": {"kind": "official", "hosts": ("api.hkma.gov.hk",), "used_by": ("announcements, shadow (intel.official)",)},
    "fca": {"kind": "official", "hosts": ("www.fca.org.uk",), "used_by": ("announcements, shadow (intel.official)",)},
    "esma": {"kind": "official", "hosts": ("www.esma.europa.eu",), "used_by": ("announcements, shadow (intel.official)",)},
    "company_news": {"kind": "official", "hosts": ("nvidianews.nvidia.com", "ir.amd.com", "www.apple.com", "investor.lilly.com"), "used_by": ("announcements, shadow (intel.official)",)},
    "crypto_projects": {"kind": "official", "hosts": ("tether.io", "blog.ethereum.org", "bitcoincore.org", "www.getmonero.org", "blog.arbitrum.io", "blog.base.org", "aave.com", "polkadot.com", "hub.snapshot.org"), "used_by": ("crypto wire, shadow (intel.crypto)",)},
    "crypto_research": {"kind": "official", "hosts": ("blog.coinshares.com", "www.chainalysis.com", "www.trmlabs.com", "www.halborn.com"), "used_by": ("crypto wire, shadow (intel.crypto)",)},
    "ofac": {"kind": "official", "hosts": ("ofac.treasury.gov",), "used_by": ("crypto wire, shadow (intel.crypto)",)},
    "federal_register": {"kind": "official", "hosts": ("www.federalregister.gov",), "used_by": ("crypto wire, shadow (intel.crypto)",)},
    "fbi": {"kind": "official", "hosts": ("www.ic3.gov",), "used_by": ("crypto wire, shadow (intel.crypto)",)},
    "europol": {"kind": "official", "hosts": ("www.europol.europa.eu",), "used_by": ("crypto wire, shadow (intel.crypto)",)},
    "sfc": {"kind": "official", "hosts": ("www.sfc.hk",), "used_by": ("crypto wire, shadow (intel.crypto)",)},
    "vara": {"kind": "official", "hosts": ("www.vara.ae",), "used_by": ("crypto wire, shadow (intel.crypto)",)},
    "mas": {"kind": "official", "hosts": ("www.mas.gov.sg",), "used_by": ("crypto wire, shadow (intel.crypto)",)},
    "bitcoin_chain": {"kind": "market", "hosts": ("mempool.space",), "used_by": ("crypto wire, shadow (intel.crypto)",)},
    "federal_reserve": {"kind": "official", "hosts": (), "used_by": ("long history (growth.longhistory)",)},
    "ec": {"kind": "official", "hosts": ("ec.europa.eu",), "used_by": ("announcements, shadow (intel.official)",)},
    "exchange_announcements": {"kind": "discovery", "used_by": ("Terminal narrative findings",)},
}

_FEED_TERMS = {"permitted": COMMERCIAL_OK, "licence needed": LICENCE_NEEDED, "non-commercial": NON_COMMERCIAL, "unclear": UNKNOWN}


def secret_name(key: str, field_name: str = "api_key") -> str:
    """The credential-store name of a source's key: "ds.<source>.<field>" (app/security/credentials.ds_* functions)."""
    return f"ds.{key}.{field_name}"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _data_defs() -> dict[str, SourceDef]:
    from app.growth import sources as gsrc

    out: dict[str, SourceDef] = {}
    for s in gsrc.SOURCES.values():
        m = _DATA_META.get(s.name, {})
        terms = COMMERCIAL_OK if s.commercial_ok else (LICENCE_NEEDED if s.name in NEEDS_LICENCE else NON_COMMERCIAL)
        auth = m.get("auth")
        out[s.name] = SourceDef(
            key=s.name, name=s.label, kind=m.get("kind", "market"), terms=terms, terms_url=s.terms_url, attribution=s.attribution,
            licence_note=s.notes, base_url=m.get("base_url", ""), hosts=tuple(m.get("hosts", ())),
            auth_type=auth[0] if auth else "none", auth_param=auth[1] if auth else "", auth_secret=secret_name(s.name) if auth else "",
            env_secret=auth[2] if auth else "", internal_use=s.name not in INTERNAL_BLOCKED, store_only=s.store_only,
            rate_limit_per_min=int(m.get("rate", 30)), used_by=tuple(m.get("used_by", ())))
    return out


def _feed_defs() -> dict[str, SourceDef]:
    from app.newsdesk import sources as nds

    feeds: dict[str, list[dict[str, Any]]] = {}
    for f in [*nds.DEFAULT_FEEDS, *nds.EXTRA_FEEDS, *nds.WORLDMONITOR_FEEDS, *nds.COMPLIANT_FEEDS]:
        name = str(f.get("name") or "").strip()
        if name:
            feeds.setdefault(name, []).append(f)
    out: dict[str, SourceDef] = {}
    for name in sorted(set(nds.FEED_LICENCE) | set(feeds)):
        lic = nds.FEED_LICENCE.get(name, nds.UNCLEAR)
        urls = sorted({str(f.get("url")) for f in feeds.get(name, []) if f.get("url")})
        tiers = sorted({int(f["tier"]) for f in feeds.get(name, []) if f.get("tier") is not None})
        key = "rss:" + _slug(name)
        out[key] = SourceDef(
            key=key, name=name, kind="news", terms=_FEED_TERMS[lic], licence_note=f"News Desk feed licence (2026-11-24 audit): {lic}",
            base_url=urls[0] if urls else "", hosts=tuple(sorted({urlsplit(u).hostname or "" for u in urls} - {""})),
            internal_use=True, publish_rule="terms", used_by=("News Desk",),
            meta={"feed_name": name, "urls": urls, "tier": tiers[0] if tiers else None, "via": nds.via(name),
                  "categories": sorted({str(f.get("category")) for f in feeds.get(name, []) if f.get("category")})})
    return out


_BUILTINS: dict[str, SourceDef] | None = None
_FEED_KEY: dict[str, str] = {}
_HOSTS: dict[str, str] = {}


def builtins() -> dict[str, SourceDef]:
    """Every built-in source by key (built once per process from the code registries)."""
    global _BUILTINS
    if _BUILTINS is None:
        data, feeds = _data_defs(), _feed_defs()
        assert not set(data) & set(feeds)
        allb = {**data, **feeds}
        _FEED_KEY.clear()
        _FEED_KEY.update({d.meta["feed_name"]: k for k, d in feeds.items()})
        _HOSTS.clear()
        for k, d in data.items():  # data sources first: a host shared with a feed (www.sec.gov) belongs to the data source
            for h in d.hosts:
                _HOSTS.setdefault(h, k)
        _BUILTINS = allb
    return _BUILTINS


def get(key: str) -> SourceDef | None:
    return builtins().get(key)


def feed_key(name: str | None) -> str:
    """The registry key of a News Desk outlet by its exact display name (stripped), as FEED_LICENCE is keyed. An outlet the audit never
    named gets a key no source has, so the gate treats it as unknown (blocked), exactly as licence_of() returned "unclear"."""
    builtins()
    n = str(name or "").strip()
    return _FEED_KEY.get(n) or f"rss?:{n}"


def source_for_url(url: str) -> str | None:
    """The data source a request URL belongs to (by host), for health accounting; None for a host no source declares."""
    builtins()
    host = (urlsplit(url).hostname or "").lower()
    return _HOSTS.get(host)


def collectors_of(key: str) -> list[str]:
    """The code collectors (growth.primary.COLLECTORS prefixes) that feed this source."""
    try:
        from app.growth import primary
    except Exception:  # noqa: BLE001
        return []
    return sorted(p for p, c in primary.COLLECTORS.items() if c.source == key)


# --- the table ------------------------------------------------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _row_fields(d: SourceDef) -> dict[str, Any]:
    """The columns the code owns for a built-in row."""
    return {"name": d.name[:120], "kind": d.kind, "terms": d.terms, "terms_url": d.terms_url[:500], "attribution": d.attribution[:200],
            "licence_note": d.licence_note, "base_url": d.base_url[:500], "internal_use": d.internal_use, "auth_type": d.auth_type,
            "auth_param": d.auth_param, "auth_secret": d.auth_secret, "rate_limit_per_min": d.rate_limit_per_min}


def seed(db: Any) -> dict[str, int]:
    """Insert every built-in source that has no row yet and re-sync the code-owned columns of the existing ones (idempotent). The
    owner's choices on a row (enabled, owner_confirmed, confirmed_by/at) and its health are never touched."""
    from sqlalchemy import select

    from app.models.datasources import DataSource

    have = {r.key: r for r in db.scalars(select(DataSource).where(DataSource.builtin.is_(True)))}
    added = updated = 0
    for key, d in builtins().items():
        meta = {**d.meta, "used_by": list(d.used_by), "store_only": d.store_only, "publish_rule": d.publish_rule,
                "collectors": collectors_of(key), "hosts": list(d.hosts), "env_secret": d.env_secret}
        row = have.get(key)
        if row is None:
            db.add(DataSource(key=key, builtin=True, endpoints=[], schedule_seconds=0, owner_confirmed=False, confirmed_by="", enabled=True,
                              health={}, meta=meta, **_row_fields(d)))
            added += 1
            continue
        changed = False
        for col, val in {**_row_fields(d), "meta": meta}.items():
            if getattr(row, col) != val:
                setattr(row, col, val)
                changed = True
        updated += changed
    db.flush()
    return {"added": added, "updated": updated, "total": len(builtins())}


def row(db: Any, key: str) -> Any:
    from sqlalchemy import select

    from app.models.datasources import DataSource

    return db.scalar(select(DataSource).where(DataSource.key == key))


def rows(db: Any) -> list[Any]:
    from sqlalchemy import select

    from app.models.datasources import DataSource

    return list(db.scalars(select(DataSource).order_by(DataSource.kind, DataSource.name)))
