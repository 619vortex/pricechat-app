"""The Growth Engine's data-source registry: who each source is, where its terms are, whether its data may be used commercially in
published posts (`commercial_ok`), and the attribution line a post must carry.

Licence status (research reported 2026-11-25): cleared = Hyperliquid's public info API, alternative.me's Fear & Greed (attribution
"Fear & Greed Index: alternative.me"), EIA (public domain) and FRED's non-copyrighted series. NOT cleared: Coinbase, OKX, Binance, Bybit,
Kraken, DefiLlama, Coin Metrics, CoinGecko's free plan, Yahoo. A source that isn't cleared:
- never runs in production (`may_collect`), except a `store_only` internal rollup (liquidations) that is never surfaced, and
- a Finding that relies on it is never queued (`publishable`).
Yahoo is never used by this engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Source:
    name: str  # registry key, also mm_series.source
    label: str  # how a post names it
    terms_url: str
    commercial_ok: bool
    attribution: str
    notes: str = ""
    store_only: bool = False  # may be stored internally (never published) so its history isn't lost to pruning


SOURCES: dict[str, Source] = {s.name: s for s in (
    Source("hyperliquid", "Hyperliquid", "https://app.hyperliquid.xyz/terms", True, "Data: Hyperliquid",
           "public info API (candleSnapshot, fundingHistory, metaAndAssetCtxs); no key. Daily history starts at each perp's listing "
           "(BTC/ETH: 2023), so every record or rarity claim names that window. Terms re-read 2026-11-30: Hyperliquid Corp.'s Terms of Use "
           "(updated 15 June 2026) govern only the web Interface; they neither grant nor restrict republishing public market data from the "
           "info API (not addressed). Conditions kept: factual attribution 'Data: Hyperliquid', no logo or implied endorsement (s.3.1.1), "
           "reasonable request rates (s.3.1.8), data offered without warranty, so posts say it isn't advice (s.4.2, s.8.3)"),
    Source("alternative_me", "alternative.me", "https://alternative.me/crypto/fear-and-greed-index/", True, "Fear & Greed Index: alternative.me",
           "free with attribution, shown next to the number on graphics and in the sources line"),
    Source("derived_hl", "Price Chat (from Hyperliquid)", "https://hyperliquid.gitbook.io/hyperliquid-docs/legal", True, "Data: Hyperliquid",
           "Price Chat's own daily rollups of its Hyperliquid snapshots (ts_oi_snapshots) and breadth computed from Hyperliquid closes"),
    Source("eia", "U.S. EIA", "https://www.eia.gov/about/copyrights_reuse.php", True, "Source: U.S. Energy Information Administration",
           "public domain: 'U.S. government publications are in the public domain... You may use and/or distribute any of our data, files, "
           "databases, reports, graphs, charts'. Collector: growth.official.EiaCollector (API v2, needs the free EIA_API_KEY; skipped "
           "without it): WTI, Brent and Henry Hub spot (daily, 1-2 business-day lag), weekly crude inventories (WPSR, Wednesdays 10:30 ET) "
           "and weekly gas storage (WNGSR, Thursdays 10:30 ET). The same spot series also arrive keyless through FRED (DCOILWTICO, "
           "DCOILBRENTEU, DHHNGSP), credited to the EIA"),
    Source("fred", "FRED", "https://fred.stlouisfed.org/legal/", True, "Data: FRED, St. Louis Fed",
           "ONLY the public-domain series in FRED_PUBLIC_DOMAIN (Fed, BLS, BEA, EIA works), credited to the agency. FRED_PROHIBITED (SP500, "
           "DJIA, NASDAQCOM, VIXCLS, every ICE BofA 'BAML' series, MORTGAGE30US) is refused before any request: fred.stlouisfed.org/legal "
           "s.II bans redistributing third-party content without its owner's written permission. growth.primary.fred reads the FRED API "
           "with the optional FRED_API_KEY, else the keyless fredgraph.csv. Apps: 'This product uses the FRED(R) API but is not endorsed or "
           "certified by the Federal Reserve Bank of St. Louis.'"),
    # NOT cleared (licence research 2026-11-25): never collected in production and never surfaced in a draft
    Source("coinbase", "Coinbase Exchange", "https://www.coinbase.com/legal/market_data", False, "Data: Coinbase Exchange",
           "market-data terms forbid displaying data or derived charts/stats externally without written consent. Collector kept, disabled"),
    Source("liquidations", "OKX / Bybit / Binance liquidation feeds", "", False, "Liquidations: OKX, Bybit, Binance",
           "Price Chat's rollup of ts_liquidations (exchange WebSocket feeds). Rolled up internally only (store_only) so the history "
           "outlives the 35-day pruning; excluded from every detector", store_only=True),
    # independent market data for the shadow wire (app.intel.markets / liquidations; terms read 2026-12-19). Detection only: none is cleared to publish
    Source("gmx", "GMX", "https://docs.gmx.io", False, "Data: GMX", "public price API of a decentralised exchange; no terms that grant or refuse republishing its data were found"),
    Source("bitstamp", "Bitstamp", "https://www.bitstamp.net/api/", False, "Data: Bitstamp",
           "the API page: commercial use needs a signed Data License Agreement (partners@bitstamp.net); redistribution is possible under it"),
    Source("deribit", "Deribit", "https://www.deribit.com/kb/terms-of-service", False, "Data: Deribit", "API notice: 'personal use only'; aggregating, reselling, publishing or forwarding its data is not allowed (2021 notice, read 2026-12-19)"),
    Source("dydx", "dYdX", "https://dydx.exchange/v4-terms", False, "Data: dYdX", "the software terms don't address republishing the indexer's public trades: treated as not cleared"),
    Source("bitfinex", "Bitfinex", "https://www.bitfinex.com/legal/general/api-terms", False, "Data: Bitfinex", "it has separate Market Data Terms, not read yet: treated as not cleared"),
    # official publishers whose re-use terms are still to be read: their announcements are found in shadow, not published
    Source("census", "US Census Bureau", "https://www.census.gov/about/policies.html", True, "Source: US Census Bureau",
           "US government work (17 U.S.C. s.105); no reuse terms of its own found (2026-12-19). Never its seal, never implied endorsement"),
    Source("occ", "OCC", "https://www.occ.gov", True, "Source: OCC",
           "US government work (17 U.S.C. s.105); no reuse terms of its own found (2026-12-19). Never its seal, never implied endorsement"),
    Source("ustr", "USTR", "https://ustr.gov", True, "Source: USTR",
           "US government work (17 U.S.C. s.105); no reuse terms of its own found (2026-12-19). Never its seal, never implied endorsement"),
    Source("fdic", "FDIC", "https://www.fdic.gov", True, "Source: FDIC",
           "US government work (17 U.S.C. s.105); no reuse terms of its own found (2026-12-19). Never its seal, never implied endorsement"),
    Source("fda", "FDA", "https://www.fda.gov/about-fda/about-website/website-policies", True, "Source: FDA",
           "US government work (17 U.S.C. s.105); no reuse terms of its own found (2026-12-19). Never its seal, never implied endorsement"),
    Source("ftc", "FTC", "https://www.ftc.gov/policy-notices/website-policy", True, "Source: FTC",
           "US government work (17 U.S.C. s.105); no reuse terms of its own found (2026-12-19). Never its seal, never implied endorsement"),
    Source("doj", "US Justice Department", "https://www.justice.gov/legalpolicies", True, "Source: US Justice Department",
           "'public domain and may be copied and distributed without permission'; no seals (read 2026-12-19)"),
    Source("federal_reserve", "Federal Reserve", "https://www.federalreserve.gov/disclaimer.htm", True, "Source: Board of Governors of the Federal Reserve System",
           "H.10 and H.15 bulk files: 'in the public domain and may be copied and distributed without permission. Please cite to the Board' (read 2026-12-19)"),
    Source("ec", "European Commission", "https://commission.europa.eu/legal-notice_en", True, "Source: European Commission (CC BY 4.0)",
           "CC BY 4.0: credit and indicate changes; logos and third-party works excluded (read 2026-12-19)"),
    Source("ons", "UK Office for National Statistics", "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/", True, "Source: Office for National Statistics, Open Government Licence v3.0",
           "UK Open Government Licence; to be confirmed for each release"),
    Source("cma", "UK Competition and Markets Authority", "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/", True, "Source: CMA, Open Government Licence v3.0",
           "gov.uk: UK Open Government Licence"),
    Source("snb", "Swiss National Bank", "https://www.snb.ch", False, "Source: Swiss National Bank",
           "website terms: 'for non-commercial purposes' (read 2026-12-19)"),
    Source("rbnz", "Reserve Bank of New Zealand", "https://www.rbnz.govt.nz", False, "Source: Reserve Bank of New Zealand",
           "terms not read yet"),
    Source("riksbank", "Sveriges Riksbank", "https://www.riksbank.se", False, "Source: Sveriges Riksbank",
           "terms not read yet"),
    Source("rbi", "Reserve Bank of India", "https://www.rbi.org.in", False, "Source: Reserve Bank of India",
           "terms not read yet"),
    Source("hkma", "Hong Kong Monetary Authority", "https://www.hkma.gov.hk", False, "Source: Hong Kong Monetary Authority",
           "terms not read yet"),
    Source("fca", "FCA", "https://www.fca.org.uk", False, "Source: FCA",
           "terms not read yet"),
    Source("esma", "ESMA", "https://www.esma.europa.eu", False, "Source: ESMA",
           "terms not read yet"),
    Source("company_news", "Company newsrooms", "", False, "",
           "press releases by the companies themselves; each company's site terms apply and were not read"),
    Source("crypto_projects", "Crypto project announcements", "", False, "",
           "a protocol's or issuer's own blog, release notes, status page or DAO vote; each site's terms apply and were not read"),
    Source("crypto_research", "Crypto security and research firms", "", False, "",
           "the firm's own findings, told as theirs; terms not read yet"),
    Source("ofac", "US Treasury, OFAC", "https://ofac.treasury.gov", True, "Source: US Treasury, OFAC",
           "work of the U.S. Government (17 U.S.C. 105)"),
    Source("federal_register", "Federal Register", "https://www.federalregister.gov", True, "Source: Federal Register",
           "work of the U.S. Government (17 U.S.C. 105); the API needs no key"),
    Source("fbi", "FBI (IC3)", "https://www.ic3.gov", True, "Source: FBI (IC3)",
           "work of the U.S. Government (17 U.S.C. 105)"),
    Source("europol", "Europol", "https://www.europol.europa.eu", False, "Source: Europol",
           "terms not read yet"),
    Source("sfc", "Hong Kong SFC", "https://www.sfc.hk", False, "Source: Hong Kong SFC",
           "terms not read yet"),
    Source("vara", "Dubai VARA", "https://www.vara.ae", False, "Source: Dubai VARA",
           "terms not read yet"),
    Source("mas", "Monetary Authority of Singapore", "https://www.mas.gov.sg", False, "Source: Monetary Authority of Singapore",
           "terms not read yet"),
    Source("bitcoin_chain", "Bitcoin blockchain", "https://mempool.space", False, "Source: Bitcoin blockchain",
           "public chain data read through mempool.space; its API terms were not read"),
    Source("bea", "US BEA", "https://www.bea.gov/help/faq/147", True, "Source: U.S. Bureau of Economic Analysis",
           "read 2026-12-19: 'the information posted on this website may be used or reproduced without specific permission'; a citation is appreciated, no implied endorsement"),
    Source("okx", "OKX", "https://www.okx.com/help/api-agreement", False, "", "API agreement: personal, non-commercial only"),
    Source("bybit", "Bybit", "https://www.bybit.com/en/terms-service/", False, "", "not permitted"),
    Source("binance", "Binance", "https://www.binance.com/en/terms", False, "", "incl. data.binance.vision (CC BY-NC-SA); also blocked from Railway"),
    Source("kraken", "Kraken", "https://www.kraken.com/legal", False, "", "not permitted"),
    Source("defillama", "DefiLlama", "https://defillama.com/terms", False, "", "not permitted"),
    Source("coinmetrics", "Coin Metrics", "https://coinmetrics.io/terms", False, "", "community data: non-commercial"),
    Source("coingecko", "CoinGecko", "https://www.coingecko.com/en/api_terms", False, "Data: CoinGecko",
           "free Demo plan: not permitted; the paid Basic plan (~$35/mo) would be (owner decision)"),
    Source("yahoo", "Yahoo Finance", "https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html", False, "",
           "NEVER used by the Growth Engine (unlicensed)"),
    # Primary U.S. government sources (X originals discovery, 2026-12-17). Works of the U.S. Government are not subject to copyright
    # (17 U.S.C. 105); each agency asks for a source credit. None of them needs a key for the endpoints used.
    Source("sec_edgar", "SEC EDGAR", "https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data", True,
           "Data: SEC EDGAR filings",
           "public filings and the XBRL APIs (data.sec.gov frames / companyfacts, 13F information tables, the Form 3/4/5 data sets). Fair "
           "access: at most 10 requests a second with a User-Agent that names us (we keep to 5). Figures are what companies reported; a "
           "post says 'reported' and never adds a market price from an unlicensed feed"),
    Source("treasury", "U.S. Treasury Fiscal Data", "https://fiscaldata.treasury.gov/about-us/", True, "Data: U.S. Treasury, Fiscal Data",
           "Debt to the Penny (daily since 1993), Average Interest Rates on Treasury Securities (monthly since 2001); public domain"),
    Source("bls", "U.S. BLS", "https://www.bls.gov/opub/copyright-information.htm", True, "Data: U.S. BLS",
           "public domain ('we do ask that you cite the Bureau of Labor Statistics'); a figure we computed is never presented as BLS's own "
           "and the BLS logo is never used. Read through FRED where FRED_PUBLIC_DOMAIN lists the series, and directly by "
           "growth.official.BlsCollector (API v2 with the optional BLS_API_KEY, else the keyless v1: 25 queries a day, 10 years a query)"),
    # Official non-U.S. and multilateral sources (anomaly lane, 2026-12-17: licensing.md). Terms cleared (commercial_ok) but NOT owner-
    # confirmed: settings.confirmed_data_sources decides publication (strictest wins), so findings from them stay blocked until the owner
    # adds them there.
    Source("ecb", "ECB", "https://www.ecb.europa.eu/services/disclaimer/html/index.en.html", True, "Source: ECB (Price Chat calculations)",
           "ECB Data Portal (data-api.ecb.europa.eu), keyless: euro reference exchange rates (EXR, daily, set around 14:10 CET, since 1999) "
           "and the key policy rates (FM). Terms: 'users... may make free use of the information... When such information is distributed "
           "or reproduced, it must appear accurately and the ECB must be cited as the source'; say so when the data were modified. "
           "Reference rates are 'for information purposes only'. Collector: growth.official.EcbCollector"),
    Source("world_bank", "World Bank", "https://www.worldbank.org/en/about/legal/terms-of-use-for-datasets", True, "Source: The World Bank",
           "Commodity Price Data (the Pink Sheet), monthly averages since 1960, keyless xlsx: CC BY 4.0 ('copy, modify and distribute data "
           "in any format for any purpose, including commercial use'); credit 'Source: The World Bank' and add 'modified' when changed. "
           "Slow-moving context (monthly), not breaking news. Collector: growth.official.WorldBankCollector"),
    Source("oecd", "OECD", "https://www.oecd.org/en/about/terms-conditions.html", True, "Source: OECD (Price Chat adaptation, not an official OECD view)",
           "OECD Data Explorer SDMX API, keyless: 'You can extract from, download, copy, adapt, print, distribute, share and embed Data for "
           "any purpose, even for commercial use' (terms of 15 March 2024; content since 1 July 2024 CC BY 4.0). Third-party data inside "
           "OECD datasets are excluded, so only the OECD's own Composite Leading Indicators are collected (CPI is national statistics "
           "offices' data). A post adds 'this adaptation is not an official OECD view'. Low rate limit (about 20 requests an hour): one "
           "request per run. Collector: growth.official.OecdCollector"),
    Source("cftc", "CFTC", "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm", True, "Source: CFTC Commitments of Traders",
           "public domain (U.S. Government work), acknowledgement requested. Legacy futures-only report through the keyless Socrata API "
           "(publicreporting.cftc.gov), weekly: positions as of Tuesday, released Friday 15:30 ET. Collector: growth.official.CftcCollector"),
    Source("exchange_announcements", "Exchange announcements", "", True, "",
           "an exchange's own public listing / delisting notice, quoted as a fact with the exchange named (Terminal narrative findings)"),
)}

# Names other parts of the code (and settings.confirmed_data_sources) use for a registry source
ALIASES: dict[str, str] = {"sec edgar": "sec_edgar", "sec": "sec_edgar", "edgar": "sec_edgar", "exchange announcements": "exchange_announcements",
                           "alternative.me": "alternative_me", "u.s. eia": "eia", "us treasury": "treasury", "u.s. treasury": "treasury",
                           "fiscal data": "treasury", "u.s. bls": "bls", "world bank": "world_bank", "the world bank": "world_bank",
                           "u.s. energy information administration": "eia", "cftc commitments of traders": "cftc"}

# FRED series that are works of the U.S. Government (public domain), with the agency a post credits. FRED redistributes series from many
# owners and some are copyrighted (S&P, Dow Jones, ICE, Freddie Mac's mortgage survey, LBMA gold...): only the series listed here are used.
FRED_PUBLIC_DOMAIN: dict[str, str] = {
    "CPIAUCSL": "BLS", "CES0500000003": "BLS", "UNRATE": "BLS", "FEDMINNFRWG": "BLS",
    "APU0000708111": "BLS", "APU0000702111": "BLS", "APU0000703112": "BLS", "APU0000717311": "BLS", "APU000074714": "BLS",
    "APU000072610": "BLS", "APU0000711211": "BLS", "APU0000709112": "BLS", "APU0000FF1101": "BLS", "APU0000712311": "BLS",
    "APU0000701111": "BLS", "APU0000710212": "BLS", "APU0000711311": "BLS", "APU0000704111": "BLS", "APU0000715211": "BLS",
    "DGS10": "Federal Reserve", "DGS2": "Federal Reserve", "DGS3MO": "Federal Reserve", "FEDFUNDS": "Federal Reserve", "M2SL": "Federal Reserve",
    "DCOILWTICO": "EIA", "GASREGW": "EIA", "DHHNGSP": "EIA", "DCOILBRENTEU": "EIA",
    "DGS30": "Federal Reserve", "DFEDTARU": "Federal Reserve", "DEXUSEU": "Federal Reserve", "DEXJPUS": "Federal Reserve",
    "DTWEXBGS": "Federal Reserve",
    "A091RC1Q027SBEA": "BEA", "FDEFX": "BEA", "PSAVERT": "BEA", "GDP": "BEA",
}
# Never fetched, whatever list asks for them (licensing.md, 2026-12-17): S&P Dow Jones ("Reproduction of S&P 500 in any form is prohibited
# except with the prior written permission"), Nasdaq, Cboe, ICE BofA ("not authorized... to publish... Top Level Data"), Freddie Mac.
FRED_PROHIBITED: frozenset[str] = frozenset({"SP500", "DJIA", "NASDAQCOM", "NASDAQ100", "VIXCLS", "MORTGAGE30US", "MORTGAGE15US"})
FRED_PROHIBITED_PREFIXES = ("BAML",)  # every ICE BofA index series
# the registry source a FRED series is credited to (BLS and EIA series carry their agency's own credit)
AGENCY_SOURCE = {"BLS": "bls", "EIA": "eia", "Federal Reserve": "fred", "BEA": "fred"}


def canonical(name: str) -> str:
    """The registry key for a source name ("SEC EDGAR" -> "sec_edgar"); an unknown name comes back lower-cased."""
    k = str(name or "").strip().lower()
    return k if k in SOURCES else ALIASES.get(k, k)


def fred_public_domain(series_id: str) -> bool:
    """On the allowlist AND not a prohibited series (the prohibited list wins even if someone adds one to the allowlist)."""
    s = series_id.upper()
    return s in FRED_PUBLIC_DOMAIN and s not in FRED_PROHIBITED and not s.startswith(FRED_PROHIBITED_PREFIXES)


def get(name: str) -> Source | None:
    return SOURCES.get(canonical(name))


# The licence DECISIONS live in ONE gate, app.datasources.licence.allowed(source, use) (2026-12-17: the unified data-source layer). The data
# above stays here: it seeds the registry (app.datasources.registry). These functions keep their names and answers for every caller.


def commercial_ok(name: str) -> bool:
    """The terms research found the source usable commercially: enough to COLLECT it and to draft from it for internal review.
    Publishing needs the owner's confirmation as well (rights_missing / publish_ok: strictest wins). = licence.allowed(name, "detect")."""
    from app.datasources import licence

    return licence.allowed(name, "detect")


def confirmed(settings: Any = None) -> set[str]:
    """The sources the owner confirmed redistribution rights for, as registry keys: settings.confirmed_data_sources (owner 2026-11-30) plus
    the confirmations made in Admin › Data Sources (app.datasources.licence.effective_confirmed)."""
    from app.datasources import licence

    return licence.effective_confirmed(settings)


def rights_missing(names: list[str] | tuple[str, ...] | set[str], settings: Any = None) -> list[str]:
    """THE licence gate for publication, one rule for every lane (Growth Originals, Terminal findings, the X originals lane, Price Updates):
    a source may be published only when the terms research cleared it (commercial_ok) AND the owner confirmed it (confirmed_data_sources).
    Strictest wins; an unknown source blocks. Returns the names that block publication ([] = publishable). = licence.rights_missing."""
    from app.datasources import licence

    return licence.rights_missing(names, settings)


def publish_ok(names: list[str] | tuple[str, ...] | set[str], settings: Any = None) -> bool:
    return bool(names) and not rights_missing(names, settings)


def status(name: str, settings: Any = None) -> str:
    """'publishable' | 'awaiting owner confirmation' (terms OK, not confirmed) | 'blocked' (terms don't allow it) | 'unknown'."""
    from app.datasources import licence

    return licence.status(name, settings)


def may_collect(name: str, settings: Any = None) -> bool:
    """A collector may run: always outside production (research, the local backfill); in production only for a cleared source (or the
    store_only liquidation rollup). Yahoo never. = licence.allowed(name, "internal")."""
    from app.datasources import licence

    return licence.allowed(name, "internal", settings)


def publishable(names: list[str] | tuple[str, ...] | set[str]) -> bool:
    return bool(names) and all(commercial_ok(n) for n in names)


def attribution(names: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    out: list[str] = []
    for n in names:
        s = SOURCES.get(canonical(n))
        if s and s.attribution and s.attribution not in out:
            out.append(s.attribution)
    return out


def labels(names: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    out: list[str] = []
    for n in names:
        s = SOURCES.get(canonical(n))
        lab = s.label if s else n
        if lab not in out:
            out.append(lab)
    return out


def registry(settings: Any = None) -> list[dict[str, Any]]:
    return [{"name": s.name, "label": s.label, "terms_url": s.terms_url, "commercial_ok": s.commercial_ok, "attribution": s.attribution,
             "notes": s.notes, "status": status(s.name, settings)} for s in SOURCES.values()]
