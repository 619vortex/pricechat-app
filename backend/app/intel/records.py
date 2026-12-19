"""Historical records from a market's own complete history (2026-12-19): the highest or lowest since a date, or in all the data.

`extreme` compares like with like: a live price with daily highs and lows, an official fixing with earlier fixings. It names the last day that
was beyond today's value, so "since" is always a checked date; a history too short, stale or with a hole says nothing.

Official series (published by their own institution, not a trading venue):
    ECB euro reference rates (daily, since 1999), US Treasury par yield curve (daily, since 1990)."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone
from typing import Any

MIN_BACK = 30  # days: "highest since last week" is not a record
MAX_HOLE = 12  # days without a value inside the claimed window

ECB = "https://data-api.ecb.europa.eu/service/data/EXR/D.{ccy}.EUR.SP00.A?format=csvdata&startPeriod={start}"
TSY = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all"
       "?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv")
CCY = {"USD": "the US dollar", "JPY": "the Japanese yen", "GBP": "the British pound", "CHF": "the Swiss franc", "CNY": "the Chinese yuan", "INR": "the Indian rupee",
       "TRY": "the Turkish lira", "KRW": "the South Korean won", "BRL": "the Brazilian real"}
TENORS = {"2 Yr": "two-year", "10 Yr": "10-year", "30 Yr": "30-year"}


def extreme(value: float, history: list[tuple[date, float, float]], today: date, *, min_back: int = MIN_BACK) -> dict[str, Any] | None:
    """history: (day, high, low), oldest first, complete days only. {high: bool, since: date | None, first: date, back: days} or None."""
    past = [h for h in history if h[0] < today]
    if len(past) < 20 or (today - past[-1][0]).days > 6:
        return None
    for high in (True, False):
        beyond = next((h[0] for h in reversed(past) if (h[1] >= value if high else h[2] <= value)), None)
        start = beyond or past[0][0]
        if (today - start).days < min_back:
            continue
        days = [h[0] for h in past if h[0] >= start] + [today]
        if max((b - a).days for a, b in zip(days, days[1:])) > MAX_HOLE:
            return None
        return {"high": high, "since": beyond, "first": past[0][0], "back": (today - start).days, "days": len(days) - 1}
    return None


def words(r: dict[str, Any]) -> str:
    """"highest since 3 March 2025", or, with nothing beyond it, the data's own limit."""
    w = "highest" if r["high"] else "lowest"
    d = r["since"] or r["first"]
    return f"{w} since {d.day} {d:%B %Y}" if r["since"] else f"{w} in records going back to {d:%B %Y}"


def ecb_series(fetch: Any, ccy: str, start: str = "1999-01-04") -> list[tuple[date, float]]:
    rows = csv.DictReader(io.StringIO(fetch.text(ECB.format(ccy=ccy, start=start))))
    return sorted((date.fromisoformat(r["TIME_PERIOD"]), float(r["OBS_VALUE"])) for r in rows if r.get("OBS_VALUE") not in (None, "", "NaN"))


def treasury_year(fetch: Any, year: int) -> dict[str, list[tuple[date, float]]]:
    out: dict[str, list[tuple[date, float]]] = {k: [] for k in TENORS}
    for r in csv.DictReader(io.StringIO(fetch.text(TSY.format(y=year)))):
        d = datetime.strptime(r["Date"], "%m/%d/%Y").date()
        for k in TENORS:
            if r.get(k):
                out[k].append((d, float(r[k])))
    return {k: sorted(v) for k, v in out.items()}


def official_records(fetch: Any, now: datetime, *, years: int = 37) -> list[dict[str, Any]]:
    """Today's official fixings that are records. Each series is read whole, or back to the first day beyond today's value."""
    out, today = [], now.date()

    def check(series: list[tuple[date, float]]) -> tuple[date, float, dict[str, Any]] | None:
        if len(series) < 2 or (today - series[-1][0]).days > 4:
            return None
        d, v = series[-1]
        r = extreme(v, [(a, x, x) for a, x in series[:-1]], d)
        return (d, v, r) if r else None

    for ccy, name in CCY.items():
        s = ecb_series(fetch, ccy)
        if (hit := check(s)):
            d, v, r = hit
            out.append({"series": f"ecb:{ccy}", "day": d, "value": v, "record": r, "source": "ecb", "prev": s[-2][1],
                        "text": f"Euro {'rises' if r['high'] else 'falls'} to {v:,.4g} against {name}, its {words(r)}" if v < 100 else
                                f"Euro {'rises' if r['high'] else 'falls'} to {v:,.2f} against {name}, its {words(r)}"})
    yearly: dict[str, list[tuple[date, float]]] = {k: [] for k in TENORS}
    for y in range(today.year, today.year - years, -1):
        got = treasury_year(fetch, y)
        for k in TENORS:
            yearly[k] = got[k] + yearly[k]
        hits = {k: check(v) for k, v in yearly.items()}
        if all(h is None or h[2]["since"] for h in hits.values()):  # every tenor has met a day beyond today's value
            break
    for k, s in yearly.items():
        if (hit := check(s)):
            d, v, r = hit
            out.append({"series": f"treasury:{k}", "day": d, "value": v, "record": r, "source": "treasury", "prev": s[-2][1],
                        "text": f"US {TENORS[k]} Treasury yield {'rises' if r['high'] else 'falls'} to {v:.2f}%, its {words(r)}"})
    return [x for x in out if (x["value"] > x["prev"]) == x["record"]["high"] and x["value"] != x["prev"]]  # it moved to the record today


def price_record(router: Any, coin: str, price: float, now: datetime, years: int = 11) -> dict[str, Any] | None:
    """A live price against its own daily highs and lows, from one venue."""
    venue, rows = router.candles_with_venue(coin, "1d", now - timedelta(days=365 * years), now)
    today = now.date()
    days = [(datetime.fromtimestamp(r["t"] / 1000, tz=timezone.utc).date(), r["h"], r["l"]) for r in rows]
    r = extreme(price, [d for d in days if d[0] < today], today)
    return {**r, "venue": venue} if r else None


__all__ = ["CCY", "TENORS", "ecb_series", "extreme", "official_records", "price_record", "treasury_year", "words"]
