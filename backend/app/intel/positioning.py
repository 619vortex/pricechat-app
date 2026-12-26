"""How speculators stand in futures (2026-12-20): the CFTC's weekly Commitments of Traders, against the market's own history since 2006.

A story is a net position that has not been this high or low for half a year or more, or a change of side after half a year. The figures are the
CFTC's; only the subtraction (long less short) and the comparison are ours. US government data, no key."""

from __future__ import annotations

import urllib.parse
from datetime import date, datetime, timedelta, timezone
from typing import Any

URL = "https://publicreporting.cftc.gov/resource/{table}.json?{q}"
FIN, GOODS = "gpe5-46if", "72hh-3qpy"  # traders in financial futures; disaggregated (commodities)
FIELDS = {FIN: ("lev_money_positions_long", "lev_money_positions_short", "Hedge funds"), GOODS: ("m_money_positions_long_all", "m_money_positions_short_all", "Money managers")}
# key: (table, CFTC contract code, name in a sentence, asset class)
MARKETS = {"GOLD": (GOODS, "088691", "gold", "metals"), "SILVER": (GOODS, "084691", "silver", "metals"), "COPPER": (GOODS, "085692", "copper", "metals"), "PLATINUM": (GOODS, "076651", "platinum", "metals"),
           "PALLADIUM": (GOODS, "075651", "palladium", "metals"), "WTI": (GOODS, "067651", "US crude oil", "energy"), "NATGAS": (GOODS, "023651", "natural gas", "energy"), "CORN": (GOODS, "002602", "corn", "goods"),
           "WHEAT": (GOODS, "001602", "wheat", "goods"), "SOY": (GOODS, "005602", "soybeans", "goods"), "COFFEE": (GOODS, "083731", "coffee", "goods"), "COCOA": (GOODS, "073732", "cocoa", "goods"),
           "SUGAR": (GOODS, "080732", "sugar", "goods"), "EUR": (FIN, "099741", "the euro", "fx"), "JPY": (FIN, "097741", "the yen", "fx"), "GBP": (FIN, "096742", "the pound", "fx"), "CHF": (FIN, "092741", "the Swiss franc", "fx"),
           "CAD": (FIN, "090741", "the Canadian dollar", "fx"), "AUD": (FIN, "232741", "the Australian dollar", "fx"), "SPX": (FIN, "13874A", "the S&P 500", "stocks"), "BTC": (FIN, "133741", "bitcoin", "crypto"),
           "UST10": (FIN, "043602", "10-year US Treasuries", "bonds")}
MIN_BACK = 180  # days
SIZE = 0.02  # of open interest: a position near zero is nobody's view


def series(fetch: Any, key: str) -> list[tuple[date, float, float]]:
    """[(day, net contracts, open interest)], oldest first, the whole history."""
    table, code, _, _ = MARKETS[key]
    a, b, _ = FIELDS[table]
    q = urllib.parse.urlencode({"$select": f"report_date_as_yyyy_mm_dd,open_interest_all,{a},{b}", "$where": f"cftc_contract_market_code='{code}'", "$order": "report_date_as_yyyy_mm_dd", "$limit": 5000})
    return [(date.fromisoformat(r["report_date_as_yyyy_mm_dd"][:10]), float(r[a]) - float(r[b]), float(r["open_interest_all"])) for r in fetch.json(URL.format(table=table, q=q)) if r.get(a) and r.get(b) and r.get("open_interest_all")]


def story(name: str, who: str, s: list[tuple[date, float, float]], today: date) -> tuple[str, dict[str, Any]] | None:
    if len(s) < 60 or (today - s[-1][0]).days > 12:
        return None
    d, v, oi = s[-1]
    n, as_of = f"{abs(v):,.0f} contracts", f"as of {d:%d %B}".replace(" 0", " ")
    side = "net long" if v > 0 else "net short"
    same = next((x for x in reversed(s[:-1]) if (x[1] > 0) == (v > 0)), None)
    if (d - (same or s[0])[0]).days >= MIN_BACK and abs(v) >= SIZE * oi:  # they changed sides
        since = f"for the first time since {same[0]:%B %Y}" if same else f"for the first time in records going back to {s[0][0]:%B %Y}"
        return f"{who} turn {side} on {name} {since}: {n} {as_of}.", {"what": "turn", "net": v, "since": str((same or s[0])[0]), "back": (d - (same or s[0])[0]).days}
    for high in (True, False):
        beyond = next((x[0] for x in reversed(s[:-1]) if (x[1] >= v if high else x[1] <= v)), None)
        back = (d - (beyond or s[0][0])).days
        if back < MIN_BACK:
            continue
        word = ("most bullish" if v > 0 else "least bearish") if high else ("most bearish" if v < 0 else "least bullish")
        since = f"since {beyond:%B %Y}" if beyond else f"in records going back to {s[0][0]:%B %Y}"
        return f"{who} are the {word} on {name} {since}: {n} {side} {as_of}.", {"what": word, "net": v, "since": str(beyond or s[0][0]), "back": back}
    return None


def finds(fetch: Any, now: datetime) -> list[dict[str, Any]]:
    out, failed = [], []
    for key, (table, _, name, cls) in MARKETS.items():
        try:
            s = series(fetch, key)
        except Exception as e:  # noqa: BLE001 - one market missing never loses the rest
            failed.append(f"{key}: {type(e).__name__}")
            continue
        got = story(name, FIELDS[table][2], s, now.date())
        if not got:
            continue
        text, ev = got
        last = s[-1][0]
        at = datetime.combine(last, datetime.min.time(), timezone.utc) + timedelta(days=(4 - last.weekday()) % 7, hours=20, minutes=30)  # released on the Friday, 15:30 in New York
        start = min(date.fromisoformat(ev["since"]) - timedelta(days=120), last - timedelta(days=400))
        rows = [(d.isoformat(), v) for d, v, _ in s if d >= start]
        out.append({"key": f"cot:{key}:{last}", "size": float(ev["back"]), "kind": "positioning", "at": min(at, now), "timed": False, "fresh": False, "major": False, "flag": "", "text": text, "sources": ["CFTC Commitments of Traders"],
                    "licences": ["cftc"], "url": "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm",
                    "trigger": {"kind": "official", "subject": f"cot:{key}", "cls": cls, "at": min(at, now).isoformat(),
                                "chart": {"type": "line", "title": f"{FIELDS[table][2]}' net position in {name} futures", "unit": "contracts", "note": f"CFTC Commitments of Traders, weekly to {last:%d %B %Y}. Above zero: net long", "rows": rows}},
                    "evidence": {**ev, "day": last.isoformat(), "open_interest": s[-1][2]}})
    if len(failed) == len(MARKETS):
        raise RuntimeError("no market's positions could be read: " + failed[0])
    return out


__all__ = ["MARKETS", "finds", "series", "story"]
