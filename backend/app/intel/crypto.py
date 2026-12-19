"""Crypto news at its source (owner, 2026-12-19). Shadow: finds and documents for app.intel.wirejobs, nothing here publishes.

    exchanges   listing and delisting notices, read at the exchange (the Terminal's own parsers, plus KuCoin and Bitget), told by template
    FEEDS       protocols, stablecoin issuers, regulators and security firms: their own feeds, through the same caption and checks as official news
    incidents   networks' and exchanges' own status pages: only what they call major or critical themselves
    votes       DAO votes that have closed with their quorum, with the count
    sanctions   US Treasury actions that name a crypto address
    rules       Federal Register documents about digital assets
    filings     8-K filings about crypto by ANY company (EDGAR full-text search), not only the watched ones
    difficulty  Bitcoin's difficulty, each time it changes, by template
    leads       a web search finds pages; only a page on an institution's own site goes further. A news site's page is kept as a lead and is
                never a source, never quoted and never drafted

Market data: `reaction()` adds what the coin has done since the event, from the venues app.intel.markets may read, to the desk's own view of a
draft. It is never in the caption. OpenTape (github.com/nekt0/free-trading-apis) is a list of public addresses, not a data licence: each venue's
own terms decide, so its OKX, Binance, Kraken and DefiLlama entries are not read (registry.INTERNAL_BLOCKED)."""

from __future__ import annotations

import html
import json
import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from app.intel.official import Feed, page_text
from app.terminal import signals as SG

log = logging.getLogger(__name__)
WORDS = r"\b(crypto\w*|bitcoin|ethereum|digital assets?|virtual (asset|currenc)\w*|stablecoins?|blockchain|tokeni[sz]\w*|defi|web3)\b"
CRYPTO = re.compile(WORDS, re.I)
PRE = r"\b(rc\W?\d*|alpha|beta|testnet|devnet|custom)\b|rc\d+\b|_ci\b"


def _f(key: str, name: str, url: str, licence: str = "crypto_projects", flag: str = "", **k: Any) -> Feed:
    return Feed(key, name, url, licence, flag, topic="crypto", **k)


FEEDS: tuple[Feed, ...] = (
    _f("tether", "Tether", "https://tether.io/feed/", every=60),
    _f("ethereum", "Ethereum Foundation", "https://blog.ethereum.org/en/feed.xml"),
    _f("bitcoincore", "Bitcoin Core", "https://bitcoincore.org/en/rss.xml"),
    _f("geth", "go-ethereum", "https://github.com/ethereum/go-ethereum/releases.atom", skip=PRE),
    _f("agave", "Solana (Agave client)", "https://github.com/anza-xyz/agave/releases.atom", skip=PRE),
    _f("rippled", "XRP Ledger (rippled)", "https://github.com/XRPLF/rippled/releases.atom", skip=PRE),
    _f("bsc", "BNB Smart Chain", "https://github.com/bnb-chain/bsc/releases.atom", skip=PRE),
    _f("cardano", "Cardano node", "https://github.com/IntersectMBO/cardano-node/releases.atom", skip=PRE),
    _f("monero", "Monero", "https://www.getmonero.org/feed.xml"),
    _f("arbitrum", "Arbitrum", "https://blog.arbitrum.io/rss/"),
    _f("base", "Base", "https://blog.base.org/rss.xml"),
    _f("aave", "Aave", "https://aave.com/blog/rss.xml"),
    _f("polkadot", "Polkadot", "https://polkadot.com/blog/rss.xml"),
    _f("galaxy", "Galaxy Digital", "https://investor.galaxy.com/rss/news-releases.xml", "company_news"),
    _f("riot", "Riot Platforms", "https://www.riotplatforms.com/feed/", "company_news"),
    # they publish their own findings: the caption must say it is theirs
    _f("coinshares", "CoinShares", "https://blog.coinshares.com/feed", "crypto_research", keep=r"fund flows", says=True),
    _f("chainalysis", "Chainalysis", "https://www.chainalysis.com/feed/", "crypto_research", says=True),
    _f("trm", "TRM Labs", "https://www.trmlabs.com/resources/blog/rss.xml", "crypto_research", says=True),
    _f("halborn", "Halborn", "https://www.halborn.com/blog/rss.xml", "crypto_research", keep=r"\b(hack|exploit|breach)\b", says=True),
    # regulators and police, crypto only
    _f("sec_crypto", "SEC", "https://www.sec.gov/news/pressreleases.rss", "rss:sec", "🇺🇸", keep=WORDS, every=60),
    _f("doj_crypto", "US Justice Department", "https://www.justice.gov/news/rss?type=press_release&m=1", "doj", "🇺🇸", keep=WORDS),
    _f("ftc_crypto", "FTC", "https://www.ftc.gov/feeds/press-release.xml", "ftc", "🇺🇸", keep=WORDS),
    _f("ic3", "FBI", "https://www.ic3.gov/PSA/RSS", "fbi", "🇺🇸", keep=WORDS + r"|\bnorth korea\w*\b"),
    _f("europol", "Europol", "https://www.europol.europa.eu/rss.xml", "europol", "🇪🇺", keep=WORDS),
    _f("sfc", "Hong Kong SFC", "https://www.sfc.hk/en/RSS-Feeds/Press-releases", "sfc", "🇭🇰", keep=WORDS),
)
STATUS = {"coinbase": ("Coinbase", "https://status.coinbase.com"), "base": ("Base", "https://status.base.org"), "circle": ("Circle", "https://status.circle.com"),
          "solana": ("Solana", "https://status.solana.com"), "sui": ("Sui", "https://status.sui.io"), "avalanche": ("Avalanche", "https://status.avax.network"),
          "polygon": ("Polygon", "https://status.polygon.technology"), "gemini": ("Gemini", "https://status.gemini.com"), "bitfinex": ("Bitfinex", "https://bitfinex.statuspage.io"),
          "hyperliquid": ("Hyperliquid", "https://hyperliquid.statuspage.io")}
SPACES = {"aavedao.eth": "Aave", "uniswapgovernance.eth": "Uniswap", "arbitrumfoundation.eth": "Arbitrum", "lido-snapshot.eth": "Lido", "ens.eth": "ENS", "gnosis.eth": "Gnosis",
          "balancer.eth": "Balancer", "cow.eth": "CoW", "1inch.eth": "1inch", "morpho.eth": "Morpho", "apecoin.eth": "ApeCoin", "stgdao.eth": "Stargate", "safe.eth": "Safe"}
# documents that don't come from a feed: what they are called, and under which licence row
STATIC: tuple[Feed, ...] = (
    *(_f(f"st:{k}", n, u, "exchange_announcements" if k in ("coinbase", "gemini", "bitfinex") else "crypto_projects") for k, (n, u) in STATUS.items()),
    *(_f(f"vote:{n.lower()}", f"{n} DAO", f"https://snapshot.org/#/{s}") for s, n in SPACES.items()),
    _f("ofac", "US Treasury (OFAC)", "https://ofac.treasury.gov/recent-actions", "ofac", "🇺🇸"),
    _f("fedreg", "Federal Register", "https://www.federalregister.gov", "federal_register", "🇺🇸"))

# a page found by search counts only on the institution's own site: host -> the feed it belongs to
SITES: dict[str, Feed] = {f.url.split("/")[2].removeprefix("www."): f for f in FEEDS if "github.com" not in f.url}
SITES.update({h: _f(f"site:{h}", n, f"https://{h}", lic, flag) for h, n, lic, flag in (
    ("circle.com", "Circle", "crypto_projects", ""), ("strategy.com", "Strategy", "company_news", ""), ("ripple.com", "Ripple", "crypto_projects", ""), ("solana.com", "Solana", "crypto_projects", ""),
    ("uniswap.org", "Uniswap", "crypto_projects", ""), ("lido.fi", "Lido", "crypto_projects", ""), ("vara.ae", "Dubai VARA", "vara", "🇦🇪"), ("mas.gov.sg", "MAS", "mas", "🇸🇬"),
    ("cftc.gov", "CFTC", "rss:cftc", "🇺🇸"), ("treasury.gov", "US Treasury", "ofac", "🇺🇸"), ("fincen.gov", "FinCEN", "ofac", "🇺🇸"), ("fca.org.uk", "FCA", "fca", "🇬🇧"),
    ("esma.europa.eu", "ESMA", "esma", "🇪🇺"), ("kraken.com", "Kraken", "exchange_announcements", ""), ("coinbase.com", "Coinbase", "exchange_announcements", ""))})
QUERIES = ("crypto exchange hack stolen funds statement", "stablecoin issuer announcement", "protocol exploit post-mortem", "spot crypto ETF approval", "bitcoin treasury company purchase",
           "mainnet upgrade activation date", "crypto enforcement action", "stablecoin regulation final rule", "exchange delisting announcement", "bridge exploit funds recovered")

IMPORTANCE = """
This is crypto news. importance: a hack above $10 million, a major exchange or network halted, a new law or a large enforcement or sanctions case, a stablecoin issuer ending
support for a network, a public company buying or selling $100 million of a coin 7-9; an upgrade of a main network with its date, a vote that moves more than $10 million or
changes a large protocol's fees, weekly fund flows 6-7; partnerships, product tips, small companies, supplier renewals, parameter changes, minor software versions 1-4."""


# --- exchanges ------------------------------------------------------------------------------------------------------------------------

DERIVATIVE = re.compile(r"\b(perpetuals?|perps?|futures|margin(ed)?|options?|copy|bots?|loans?|convert|earn|staking|pre-?market|index|stocks?|equit\w+|leveraged|simple|trading pairs?)\b", re.I)
PERMITTED_TAIL = re.compile(r"(?:delist|remove|list)(?:ing|s|ed)?\s+((?:[A-Z0-9]{2,12}(?:\s*,\s*|\s*(?:and|&)\s*)?)+)(?:\s+on\b|\s*\(|\s*$)")
COINS = {"USDT", "USDC", "USD", "EUR", "KRW", "FDUSD", "AMA", "UTC", "VIP", "API", "NFT"}


def tickers(title: str) -> list[str]:
    """Every asset the notice names: "(EGLD)", or the plain list in "Will Delist ABC, DEF on 2026-12-30"."""
    got = SG.TICKER_PAREN.findall(title)
    if not got and (m := PERMITTED_TAIL.search(title)):
        got = re.findall(r"[A-Z0-9]{2,12}", m.group(1))
    return [t for t in dict.fromkeys(got) if t not in COINS and not t.isdigit()][:6]


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _kucoin(d: dict[str, Any]) -> list[dict[str, Any]]:
    if str(d.get("code")) != "200000":
        raise ValueError(f"KuCoin code {d.get('code')}")
    return [{"venue": "KuCoin", "title": a.get("annTitle") or "", "url": a.get("annUrl"), "at": SG._ms(a.get("cTime"))} for a in (d.get("data") or {}).get("items") or []]


def _bitget(d: dict[str, Any]) -> list[dict[str, Any]]:
    if str(d.get("code")) != "00000":
        raise ValueError(f"Bitget code {d.get('code')}")
    return [{"venue": "Bitget", "title": a.get("annTitle") or "", "url": a.get("annUrl"), "at": SG._ms(a.get("cTime"))} for a in d.get("data") or []]


def _terminal(parse: Callable[[dict[str, Any]], list[dict[str, Any]]]) -> Callable[[dict[str, Any]], list[dict[str, Any]]]:
    def read(d: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"venue": s["facts"]["exchange"], "title": s["facts"].get("original_title") or s["title"].split(": ", 1)[-1], "url": s["url"], "at": s["at"], "kind": s["facts"]["type"],
                 "tickers": s["facts"].get("tickers")} for s in parse(d)]
    return read


KUCOIN = "https://api.kucoin.com/api/v3/announcements?lang=en_US&pageSize=20&annType="
BITGET = "https://api.bitget.com/api/v2/public/annoucements?language=en_US&annType="
NOTICES: tuple[tuple[str, str, Callable[[dict[str, Any]], list[dict[str, Any]]]], ...] = (
    ("OKX", SG.ANN_FEEDS["okx"][1], _terminal(SG.okx_signals)), ("OKX", SG.ANN_FEEDS["okx"][2], _terminal(SG.okx_signals)),
    ("Bybit", SG.ANN_FEEDS["bybit"][1], _terminal(SG.bybit_signals)), ("Bybit", SG.ANN_FEEDS["bybit"][2], _terminal(SG.bybit_signals)),
    ("Upbit", SG.UPBIT_ANN, _terminal(SG.upbit_signals)), ("Binance", SG.BINANCE_ANN, _terminal(SG.binance_signals)),
    ("Binance", SG.BINANCE_ANN.replace("catalogId=48", "catalogId=161"), _terminal(SG.binance_signals)),  # its delisting notices
    ("KuCoin", KUCOIN + "new-listings", _kucoin), ("KuCoin", KUCOIN + "delistings", _kucoin), ("Bitget", BITGET + "coin_listings", _bitget), ("Bitget", BITGET + "symbol_delisting", _bitget))


def exchange_finds(fetch: Any, now: datetime, back: timedelta) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """(one find per notice about a coin's own spot market, {exchange: why it could not be read}). Perpetuals, margin pairs and campaigns are
    left out: there are dozens a day and they are not news."""
    out: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}
    for venue, url, parse in NOTICES:
        try:
            rows = parse(fetch.json(url))
        except Exception as e:  # noqa: BLE001 - one exchange down never hides the others
            errors[f"ex:{venue.lower()}"] = f"{type(e).__name__}: {e}"[:140]
            continue
        for r in rows:
            title, at = " ".join(str(r["title"]).split()), r["at"]
            names = r.get("tickers") or tickers(title)
            ending = bool(re.search(r"delist|remov|거래지원 종료", title, re.I))
            if at is None or not now - back <= at <= now + timedelta(minutes=5) or not names or DERIVATIVE.search(title) or SG.NOISE.search(title):
                continue
            kind = "delisting" if ending else r.get("kind") or SG.exchange_kind(title) or ("listing" if re.search(r"\blist(s|ed|ing)?\b", title, re.I) else "")
            if kind not in ("listing", "delisting"):
                continue
            future = venue == "Upbit" or bool(re.search(r"\b(will|to)\b", title, re.I))
            verb = ("to list" if future else "lists") if kind == "listing" else ("to delist" if future else "delists")
            m = re.search(r"\((\d{1,2})/(\d{1,2}) \d\d:\d\d\)", title) if venue == "Upbit" and ending else None  # the day trading ends, in Korean time
            when = f" on {datetime(2000, int(m[1]), int(m[2])):%B} {int(m[2])}" if m and 1 <= int(m[1]) <= 12 and 1 <= int(m[2]) <= 29 else ""
            key = f"exch:{venue.lower()}:{kind}:{'-'.join(sorted(names))};"
            out.setdefault(key, {"key": key, "size": float(len(names)), "kind": "exchange", "at": at, "found": datetime.now(timezone.utc), "fresh": True, "major": False, "text": f"{venue} {verb} {_and(names)}{when}.", "sources": [venue],
                                 "licences": ["exchange_announcements"], "url": r["url"], "coin": names[0] if len(names) == 1 else "",
                                 "trigger": {"kind": "official", "subject": f"ex:{venue.lower()}", "cls": "crypto", "photo": "", "at": at.isoformat()},
                                 "evidence": {"title": title, "written_by": "template from the exchange's own notice", "refused_drafts": []}})
    return list(out.values()), errors


# --- documents: items for wirejobs' queue, each with its own text ---------------------------------------------------------------------

BY_KEY = {f.key: f for f in (*FEEDS, *STATIC, *SITES.values())}


def _item(feed: Feed, at: datetime, title: str, url: str, document: str, *, timed: bool = True, **k: Any) -> dict[str, Any]:
    return {"feed": feed, "at": at, "title": " ".join(title.split())[:300], "url": url, "summary": "", "timed": timed, "document": " ".join(document.split())[:9000], **k}


def incidents(fetch: Any, now: datetime, back: timedelta, seen: set[str]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    out, errors = [], {}
    for k, (name, base) in STATUS.items():
        try:
            rows = fetch.json(f"{base}/api/v2/incidents.json")["incidents"]
        except Exception as e:  # noqa: BLE001
            errors[f"st:{k}"] = f"{type(e).__name__}: {e}"[:140]
            continue
        for i in rows:
            at = datetime.fromisoformat(i["created_at"].replace("Z", "+00:00")).astimezone(timezone.utc)
            url = i.get("shortlink") or f"{base}/incidents/{i['id']}"
            if i.get("impact") not in ("major", "critical") or not now - back <= at <= now or url in seen or re.search(r"testnet|sandbox|sepolia|fuji|devnet", i["name"], re.I):
                continue
            ups = sorted(i.get("incident_updates") or [], key=lambda u: u["created_at"])
            log_ = " ".join(f"{u['created_at'][:16].replace('T', ' ')} {u['status']}: {html.unescape(re.sub(r'<[^>]+>', ' ', u.get('body') or ''))}" for u in ups)
            out.append(_item(BY_KEY[f"st:{k}"], at, f"{name}: {i['name']}", url,
                             f"{name} status page. Incident: {i['name']}. Impact, as {name} rates it: {i['impact']}. State now: {i['status']}. Updates, times as published: {log_}"))
    return out, errors


VOTES = ('{proposals(first:40,orderBy:"end",orderDirection:desc,where:{state:"closed",space_in:%s}){id title body end scores_state choices scores scores_total quorum link space{id}}}')


def votes(fetch: Any, now: datetime, back: timedelta, seen: set[str]) -> list[dict[str, Any]]:
    """Closed votes whose count is final and whose quorum was met. The document says what kind of vote it is and gives the count."""
    got = fetch.post("https://hub.snapshot.org/graphql", {"query": VOTES % json.dumps(list(SPACES))})
    out = []
    for p in (got.get("data") or {}).get("proposals") or []:
        at, name = datetime.fromtimestamp(int(p["end"]), timezone.utc), SPACES.get(p["space"]["id"])
        total = float(p.get("scores_total") or 0)
        if not name or p.get("scores_state") != "final" or total <= 0 or total < float(p.get("quorum") or 0) or not now - back <= at <= now or p["link"] in seen:
            continue
        top = max(range(len(p["scores"])), key=lambda i: p["scores"][i])
        title = re.sub(r"^\s*(\[[^\]]{1,20}\]\s*)+", "", p["title"])
        share = p["scores"][top] / total * 100
        body = re.sub(r"https?://\S+|[#*_>`|]", " ", p.get("body") or "")
        out.append(_item(BY_KEY[f"vote:{name.lower()}"], at, f"{name} DAO vote: {title}", p["link"],
                         f"{name} DAO vote on Snapshot, closed {at:%d %B %Y}. Proposal: {title}. Result: the option \"{p['choices'][top]}\" won with {share:.1f}% of the votes cast. "
                         f"{'This was a preliminary vote; a binding one follows. ' if re.search(r'ARFC|temp', p['title'], re.I) else ''}The proposal says: {body}"))
    return out


def sanctions(fetch: Any, now: datetime, back: timedelta, seen: set[str]) -> list[dict[str, Any]]:
    """The Treasury's sanctions notices that list a digital currency address; the others are not this desk's."""
    raw = fetch.text("https://ofac.treasury.gov/recent-actions")
    out = []
    for path, day, title in dict.fromkeys(re.findall(r'href="(/recent-actions/(\d{8})(?:_\d+)?)"[^>]*>([^<]{5,300})<', raw)):
        at, url = datetime.strptime(day, "%Y%m%d").replace(tzinfo=timezone.utc), "https://ofac.treasury.gov" + path
        if now - back - timedelta(days=1) > at or url in seen:
            continue
        text = page_text(fetch.text(url))
        coins = re.findall(r"Digital Currency Address - ([A-Z]{2,6})", text)
        if not coins:
            continue
        out.append(_item(BY_KEY["ofac"], at, html.unescape(title), url, f"US Treasury, OFAC. {html.unescape(title)}. The notice lists {len(coins)} digital currency addresses ({', '.join(dict.fromkeys(coins))}). {text}", timed=False))
    return out


def rules(fetch: Any, now: datetime, back: timedelta, seen: set[str]) -> list[dict[str, Any]]:
    since = (now - back).date().isoformat()
    got = fetch.json("https://www.federalregister.gov/api/v1/documents.json?conditions[term]=%22digital+asset%22+%7C+%22crypto+asset%22+%7C+stablecoin&conditions[type][]=RULE&conditions[type][]=PRORULE&conditions[type][]=NOTICE"
                     f"&conditions[publication_date][gte]={since}&order=newest&per_page=40&fields[]=title&fields[]=abstract&fields[]=html_url&fields[]=publication_date&fields[]=type&fields[]=agency_names")
    out = []
    for d in got.get("results") or []:
        at = datetime.fromisoformat(d["publication_date"]).replace(tzinfo=timezone.utc)
        if d["html_url"] in seen or not CRYPTO.search(d["title"] if d["type"] == "Notice" else f"{d['title']} {d.get('abstract') or ''}") or at > now:
            continue
        who = ", ".join(d.get("agency_names") or [])
        out.append(_item(BY_KEY["fedreg"], at, d["title"], d["html_url"], f"{who}. {d['type']}: {d['title']}. Published in the Federal Register. {d.get('abstract') or ''}", timed=False))
    return out


EDGAR_WORDS = ("bitcoin", "ether", "digital asset treasury", "stablecoin", "solana")
EDGAR_ITEMS = {"1.01": "material agreement", "1.05": "cybersecurity incident", "2.01": "completed acquisition or sale", "3.02": "sale of shares", "7.01": "disclosure", "8.01": "other event"}
MENTIONS = 4  # a filing that names crypto once in its boilerplate is about something else


def filings(fetch: Any, now: datetime, back: timedelta, seen: set[str]) -> list[dict[str, Any]]:
    """8-Ks from the last days whose text is about crypto, whoever filed them. The time is the SEC's acceptance time."""
    found: dict[str, dict[str, Any]] = {}
    for w in EDGAR_WORDS:
        url = f"https://efts.sec.gov/LATEST/search-index?q=%22{w.replace(' ', '%20')}%22&forms=8-K&dateRange=custom&startdt={(now - back).date()}&enddt={now.date()}"
        for h in fetch.json(url)["hits"]["hits"]:
            accn, doc = h["_id"].split(":", 1)
            s = h["_source"]
            if not set(s.get("items") or ()) & set(EDGAR_ITEMS) or s.get("form") != "8-K":
                continue
            x = found.setdefault(accn, {"cik": int(s["ciks"][0]), "name": s["display_names"][0], "items": s["items"], "docs": {}})
            x["docs"][doc] = str(s.get("file_type") or "")
    out = []
    for accn, x in found.items():
        page = f"https://www.sec.gov/Archives/edgar/data/{x['cik']}/{accn.replace('-', '')}/"
        best = sorted(x["docs"], key=lambda d: (not x["docs"][d].startswith("EX-99"), x["docs"][d] != "8-K"))[0]
        url = page + best
        if url in seen:
            continue
        try:
            text = page_text(fetch.text(url))
            if len(re.findall(WORDS, text, re.I)) < MENTIONS:
                continue
            r = fetch.json(f"https://data.sec.gov/submissions/CIK{x['cik']:010d}.json")["filings"]["recent"]
            at = datetime.fromisoformat(r["acceptanceDateTime"][r["accessionNumber"].index(accn)].replace("Z", "+00:00"))
        except Exception as e:  # noqa: BLE001 - read again on the next pass
            log.info("crypto: filing %s: %s", accn, type(e).__name__)
            continue
        m = re.match(r"(.+?)\s+\((?!CIK)([A-Z.-]{1,6})[,)]", x["name"])
        name = re.sub(r"\s*\(.*$", "", x["name"]).strip()
        tick = m[2] if m else ""
        what = [EDGAR_ITEMS[i] for i in x["items"] if i in EDGAR_ITEMS]
        key = f"8k:{tick or x['cik']}"
        if now - back <= at <= now:
            out.append(_item(Feed(key, f"{name} 8-K, SEC", url, "sec_edgar", "", topic="crypto"), at, f"{name} 8-K: {', '.join(what)}", url, text, ticker=tick, name=name))
    return out


# --- the chain itself -----------------------------------------------------------------------------------------------------------------


def difficulty_finds(fetch: Any, now: datetime, back: timedelta) -> list[dict[str, Any]]:
    """Bitcoin's newest difficulty change, with how it compares over the last year. Rows: [time, block, difficulty, ratio to the one before]."""
    rows = sorted(fetch.json("https://mempool.space/api/v1/mining/difficulty-adjustments/1y"), key=lambda r: r[1])
    if len(rows) < 2:
        return []
    (_, h0, d0, *_), (t, height, d, *_) = rows[-2:]
    at, pct = datetime.fromtimestamp(t, timezone.utc), (d / d0 - 1) * 100
    if height % 2016 or height - h0 != 2016 or not now - back <= at <= now or abs(pct) < 0.1:
        return []
    top = " It is the highest in at least a year." if len(rows) > 20 and d > max(r[2] for r in rows[:-1]) else ""
    return [{"key": f"chain:btc-difficulty:{height};", "size": abs(pct), "kind": "chain", "at": at, "found": datetime.now(timezone.utc), "fresh": True, "major": False, "coin": "BTC",
             "text": f"Bitcoin mining difficulty {'rises' if pct > 0 else 'falls'} {abs(pct):.1f}% to {d / 1e12:.1f} trillion at block {height:,}.{top}", "sources": ["Bitcoin blockchain"], "licences": ["bitcoin_chain"],
             "url": f"https://mempool.space/block/{height}", "trigger": {"kind": "official", "subject": "btc-difficulty", "cls": "crypto", "photo": "", "at": at.isoformat()},
             "evidence": {"title": f"block {height}", "difficulty": d, "before": d0, "written_by": "template from the chain", "refused_drafts": []}}]


# --- search, for leads only -----------------------------------------------------------------------------------------------------------

DAY = re.compile(r"\b(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?,? (20\d\d)\b|\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2}),? (20\d\d)\b|\b(20\d\d)-(\d\d)-(\d\d)\b")


def page_day(text: str) -> datetime | None:
    """The date a page gives itself, near its top."""
    m = DAY.search(text[:1500])
    if not m:
        return None
    try:
        if m[7]:
            return datetime(int(m[7]), int(m[8]), int(m[9]), tzinfo=timezone.utc)
        return datetime.strptime(f"{m[1] or m[5]} {m[2] or m[4]} {m[3] or m[6]}", "%d %b %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def site_of(url: str) -> Feed | None:
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    return next((f for h, f in SITES.items() if host == h or host.endswith("." + h)), None) if url.startswith("https://") else None


LISTS = re.compile(r"/(tags?|categor(y|ies)|topics?|authors?|archives?|search|page)(/|$)|^/?$|^/(blog|news|newsroom|press|pressroom|press-releases)/?$", re.I)  # a list of articles, not one


def leads(web: Any, st: dict[str, Any], now: datetime, back: timedelta, seen: set[str]) -> list[dict[str, Any]]:
    """Two questions a pass. `web` has search(q), rest() (the engine may stop until the next pass) and read(urls, seconds): the Spark's SearXNG and Crawl4AI. Pages on an institution's own site
    with a date inside the window become items; everything else is only noted in st["leads"]."""
    n = int(st.get("query") or 0)
    st["query"] = n + 2
    hits: dict[str, dict[str, Any]] = {}
    asked = [r | {"q": q} for q in (QUERIES[n % len(QUERIES)], QUERIES[(n + 1) % len(QUERIES)]) for r in web.search(f"{q} {now:%B %Y}")]
    web.rest()
    for r in asked:
        if str(r.get("url") or "").startswith("https://") and CRYPTO.search(f"{r.get('title') or ''} {r.get('content') or ''}"):
            hits.setdefault(r["url"], r)
    known = {x["url"] for x in st.get("leads") or []}
    own = [u for u in hits if site_of(u) and not LISTS.search(urlsplit(u).path) and u not in seen and u not in known][:8]
    pages = {p["url"]: p["text"] for p in web.read(own, 60)} if own else {}
    out, noted = [], []
    for u, r in hits.items():
        if u in known or u in seen:
            continue
        f, text, title = site_of(u), pages.get(u, ""), " ".join(html.unescape(str(r.get("title") or "")).split())[:200]
        at = page_day(text)
        if f and at and len(text) > 400 and now - back - timedelta(days=1) <= at <= now and CRYPTO.search(text):
            out.append(_item(f, at, title, u, text, timed=False))
            why = "read at the institution"
        else:
            why = "not an institution's own page: a lead only" if not f else "a list of articles, not one" if LISTS.search(urlsplit(u).path) else "past the page limit of this pass" if u not in own else "could not be read" if not text else "no date on the page" if at is None else "older than three days"
        noted.append({"url": u, "title": title, "q": r["q"], "why": why, "at": now.isoformat()})
    st["leads"] = [*(st.get("leads") or []), *(x for x in noted if x["why"] != "past the page limit of this pass")][-300:]
    return out


# --- the market next to the news ------------------------------------------------------------------------------------------------------

NAMES = {"bitcoin": "BTC", "ethereum": "ETH", "solana": "SOL", "xrp": "XRP", "ripple": "XRP", "bnb": "BNB", "cardano": "ADA", "avalanche": "AVAX", "chainlink": "LINK", "uniswap": "UNI", "aave": "AAVE", "sui": "SUI",
         "monero": "XMR", "polkadot": "DOT", "dogecoin": "DOGE", "litecoin": "LTC", "zcash": "ZEC", "hyperliquid": "HYPE", "near": "NEAR", "cosmos": "ATOM"}


def coin_in(text: str) -> str:
    """The one coin a line is about; "" when it names none or several."""
    got = {c for w, c in NAMES.items() if re.search(rf"\b{w}\b", text, re.I if w != "near" else 0)}
    return got.pop() if len(got) == 1 else ""


def reaction(router: Any, f: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """What the coin has done since the event, on one venue and a second one. For the desk, never for the caption."""
    coin = f.get("coin") or coin_in(f["text"])
    start = max(f["at"], now - timedelta(hours=72))
    if not coin or now - start < timedelta(minutes=5):
        return None
    try:
        a = router.change(coin, start, now)
        if a is None:
            return None
        b = router.confirm(coin, a, start, now)
    except Exception as e:  # noqa: BLE001 - no price is no reason to lose the news
        log.info("crypto: no price for %s: %s", coin, type(e).__name__)
        return None
    return {"coin": coin, "pct": round(a["pct"], 2), "venue": a["venue"], "confirmed_by": b["venue"] if b else "", "since": start.isoformat()}


__all__ = ["BY_KEY", "FEEDS", "IMPORTANCE", "QUERIES", "SITES", "difficulty_finds", "exchange_finds", "filings", "incidents", "leads", "page_day", "reaction", "rules", "sanctions", "site_of", "tickers", "votes"]
