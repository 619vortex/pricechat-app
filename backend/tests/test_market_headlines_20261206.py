"""Market-alert headlines (owner, 2026-12-06): one meaningful fact in one short sentence, rounded, no price unless the fact is a round level the
move crossed, and only what the asset's own candles prove (app/newsdesk/headlines)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.newsdesk import headlines as hl
from app.newsdesk import marketlane as ml

UTC = timezone.utc
NOW = datetime(2026, 12, 5, 2, 46, tzinfo=UTC)
BTC, ETH, SOL, XRP = (ml.INSTRUMENTS[k] for k in ("BTC", "ETH", "SOL", "XRP"))
GOLD, NVDA = ml.INSTRUMENTS["GOLD"], ml.INSTRUMENTS["NVDA"]


def mv(inst: ml.Inst, pct: float, price: float, window: str = "24h", line: float = 5.0, now: datetime = NOW) -> ml.Move:
    span = ml.WSPAN.get(window) or timedelta(hours=20)
    return ml.Move(inst, window, pct, price, price / (1 + pct / 100), now - span, line, None, major=abs(pct) / line >= ml.MAJOR_MULTIPLE)


def hours(closes: list[float], now: datetime = NOW) -> list[tuple[float, float]]:
    """Hourly closes ending at the last full hour before `now`, oldest first."""
    end = now.replace(minute=0, second=0, microsecond=0).timestamp()
    return [(end - 3600 * (len(closes) - 1 - i), c) for i, c in enumerate(closes)]


def days(rows: list[tuple[float, float]], now: datetime = NOW, o: float | None = None) -> list[tuple[float, float, float, float, float]]:
    """Daily (start, open, high, low, close) for full days before today, oldest first; rows are (high, low)."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    n = len(rows)
    return [(today - 86400 * (n - i), o if o is not None else (h + l) / 2, h, l, (h + l) / 2) for i, (h, l) in enumerate(rows)]


def test_rounded_never_more_than_the_move() -> None:
    assert [hl.approx(p) for p in (5.81, -12.46, 16.07, 19.4, 3.01, 7.16, 0.4, 2.0, 9.96, 1.9)] == [
        "nearly 6%", "more than 12%", "16%", "nearly 20%", "3%", "more than 7%", "0.4%", "2%", "nearly 10%", "nearly 2%"]
    g = [mv(XRP, -9.6, 0.8, line=7), mv(SOL, -8.1, 70, line=7)]
    assert hl.group(g, None, NOW) == "XRP and Solana drop as much as 9%"  # 9.6 is "as much as 9", never 10


def test_no_history_is_the_plain_move_and_no_price() -> None:
    assert hl.sentence(hl.one(mv(ETH, -5.81, 1321.16), None, NOW)) == "Ethereum falls nearly 6%."
    assert hl.sentence(hl.one(mv(BTC, -16.07, 43627.0, line=5), None, NOW)) == "Bitcoin plunges 16%."
    assert hl.sentence(hl.one(mv(BTC, 3.1, 61000.0, window="1h", line=2.5), None, NOW)) == "Bitcoin rises 3% in an hour."
    htm, plain = ml.caption([mv(BTC, -16.07, 43627.0)], NOW)
    assert "$" not in plain and "24 hours" not in plain and plain.endswith("@thepricechat")


def test_a_round_level_only_while_it_is_being_crossed() -> None:
    m = mv(BTC, -4.2, 49800.0)  # from ~51,980
    lows = [(60000, 52000)] * 200 + [(52000, 49000)] + [(60000, 52000)] * 150  # last under $50,000 about 151 days ago
    h = hl.History(hours([51900] * 22 + [50400, 49800]), days(lows))
    s = hl.one(m, h, NOW)
    since = datetime.fromtimestamp(days(lows)[200][0], UTC)
    assert s == f"Bitcoin falls below $50,000 for the first time since {since:%B}" + ("" if since.year == NOW.year else f" {since.year}")
    # crossed four hours ago and still under: old news, not the headline (12-05: "below $50,000" 8 hours late)
    stale = hl.History(hours([51900] * 18 + [49900] * 6), days(lows))
    assert "below $50,000" not in hl.one(m, stale, NOW)
    # under it within the week before this move: "again"
    again = hl.History(hours([49500] * 30 + [51900] * 100 + [50400, 49800]), days([(60000, 52000)] * 30))
    assert hl.one(m, again, NOW) == "Bitcoin falls below $50,000 again"


def test_lowest_since_only_when_the_price_is_the_low_now() -> None:
    m = mv(BTC, -8.0, 43600.0)
    hist_days = days([(50000, 42000)] + [(60000, 46000)] * 400)  # last this low 401 days ago
    h = hl.History(hours([47000] * 20 + [44500, 43600]), hist_days)
    assert hl.one(m, h, NOW).startswith("Bitcoin hits its lowest level since ")
    lower_earlier = hl.History(hours([47000] * 10 + [43000] * 5 + [44000] * 6 + [43600]), hist_days)  # 43,000 earlier in the move
    assert "lowest" not in hl.one(m, lower_earlier, NOW)
    recent = hl.History(h.hourly, days([(60000, 46000)] * 300 + [(50000, 43000)] + [(60000, 46000)] * 20))  # 21 days ago: not worth saying
    assert "lowest" not in hl.one(m, recent, NOW)


def test_biggest_move_counts_an_overlapping_bigger_one() -> None:
    m = mv(SOL, 10.15, 80.0, window="4h", line=5.0)
    flat = [70.0] * 4800
    assert hl.one(m, hl.History(hours(flat + [72, 75, 78, 80]), []), NOW) == "Solana posts its biggest four-hour gain in more than six months"
    jump = flat[:-20] + [70, 72, 75, 78, 80] + [80] * 15  # a bigger 4-hour gain 15 hours ago: not "biggest"
    assert "biggest" not in hl.one(m, hl.History(hours(jump + [72, 75, 78, 80]), []), NOW)
    short = [70.0] * 1000  # 40 days of history can't say "six months"
    assert "biggest" not in hl.one(m, hl.History(hours(short + [72, 75, 78, 80]), []), NOW)


def test_extends_only_past_the_last_post() -> None:
    h = hl.History(hours([52500] * 30), [])
    last = {"at": (NOW - timedelta(hours=6)).timestamp(), "pct": -12.46, "price": 52301.0}
    assert "extends" not in hl.one(mv(BTC, -12.1, 52248.0), h, NOW, last=last)  # 0.1% further: the 12-04 repeat, not a new leg
    assert hl.one(mv(BTC, -14.0, 51000.0), h, NOW, last=last) == "Bitcoin extends its slide"
    assert "extends" not in hl.one(mv(BTC, -14.0, 51000.0), h, NOW, last={**last, "at": (NOW - timedelta(hours=30)).timestamp()})


def test_rebound_after_a_real_fall() -> None:
    m = mv(ETH, 8.4, 1500.0, window="4h")
    h = hl.History(hours([1650] * 40 + [1390] * 20), [])  # fell from 1,650 to ~1,384 before this move
    assert hl.one(m, h, NOW) == "Ethereum rebounds more than 8%"


def test_erases_the_year_only_when_the_gains_were_real_and_gone_now() -> None:
    t = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    year_open = datetime(2026, 1, 1, tzinfo=UTC).timestamp()
    daily = [(year_open + 86400 * i, 1200.0, 1400.0, 1100.0, 1300.0) for i in range(338)]
    m = mv(ETH, -8.6, 1195.0, now=t)  # from ~1,307 (+9% on the year) to 1,195 (-0.4%); no $500 level in between
    fresh = hl.History(hours([1307] * 20 + [1210, 1195], now=t), daily)
    assert hl.one(m, fresh, t) == "Ethereum erases its gains for the year"
    small = mv(ETH, -2.0, 1195.0, now=t)  # only ~1.6% up on the year before: not worth saying
    assert "gains" not in hl.one(small, hl.History(hours([1219] * 20 + [1201, 1195], now=t), daily), t)


def test_perpetuals_never_given_as_the_official_price() -> None:
    gold = mv(GOLD, 3.0, 4012.0, line=1.8)
    h = hl.History(hours([3900] * 22 + [3990, 4012]), days([(3950, 3700)] * 100))
    assert hl.one(gold, h, NOW) == "Gold perpetual breaks above $4,000"  # a level of the perp, named as the perp
    nv = mv(NVDA, -8.7, 138.29, window="day")
    assert hl.one(nv, None, NOW) == "Nvidia perpetual drops nearly 9%"
    assert hl.one(nv, None, NOW, checked={"NVDA": True}) == "Nvidia drops nearly 9%"  # the stock's own move was seen
    assert hl.one(mv(GOLD, 2.8, 3650.0, line=2.5), None, NOW) == "Gold rises nearly 3%"  # a size alone keeps the lane's naming


def test_sectors_and_a_lead_level() -> None:
    g = [mv(ETH, -14.12, 1480.0), mv(SOL, -19.4, 60.0, line=7), mv(XRP, -13.0, 0.7, line=7)]
    assert hl.group(g, None, NOW) == "Crypto sells off as Solana plunges nearly 20%"
    h = hl.History(hours([1700] * 22 + [1510, 1480]), days([(2000, 1600)] * 30))
    assert hl.group(g, h, NOW) == "Ethereum falls below $1,500 as crypto sells off"
    assert hl.group(g[:2], h, NOW) == "Ethereum falls below $1,500 as Solana plunges"


def test_no_catalyst_or_hype_words() -> None:
    cases = [hl.one(mv(BTC, p, 50000.0 * (1 + p / 100)), None, NOW) for p in (-2, -6, -11, 2, 6, 11)]
    for s in cases:
        for w in (" after ", " amid ", " due to ", "because", " as investors", "record", "!", "moon", "crash"):
            assert w not in s, s


def test_only_significant_levels_unless_history_makes_one_matter() -> None:
    assert [hl.significant(x) for x in (50000, 55000, 1500, 3700, 0.5, 45, 150, 75, 3000, 2500)] == [
        True, False, True, False, True, False, True, True, True, True]
    m = mv(GOLD, 3.0, 3712.0, line=1.8)  # crosses $3,700: an arbitrary round number
    h = hl.History(hours([3600] * 22 + [3690, 3712]), days([(3650, 3400)] * 100))
    assert "3,700" not in hl.one(m, h, NOW)
    btc = mv(BTC, -4.0, 54800.0)  # $55,000 is said only with history behind it: last under it more than 180 days ago
    lows = [(60000, 54000)] + [(62000, 56000)] * 250
    h = hl.History(hours([57000] * 22 + [55300, 54800]), days(lows))
    assert hl.one(btc, h, NOW).startswith("Bitcoin falls below $55,000 for the first time since ")
    h = hl.History(h.hourly, days([(62000, 56000)] * 150 + [(60000, 54000)] + [(62000, 56000)] * 100))  # 101 days: not enough for $55,000
    assert "55,000" not in hl.one(btc, h, NOW)


def test_no_nearby_level_twice_in_one_selloff() -> None:
    m = mv(BTC, -4.2, 49800.0)
    h = hl.History(hours([51900] * 22 + [50400, 49800]), days([(60000, 52000)] * 30))
    used: dict = {}
    assert hl.one(m, h, NOW, used=used) == "Bitcoin falls below $50,000" and used["level"] == [50000.0, False]
    told = [[(NOW - timedelta(hours=3)).timestamp(), 51000, False]]  # a price-level post at $51,000 three hours ago (2% away)
    assert "50,000" not in hl.one(m, h, NOW, announced=told)
    old = [[(NOW - timedelta(hours=30)).timestamp(), 51000, False]]  # yesterday's: a new day's move may say it
    assert hl.one(m, h, NOW, announced=old) == "Bitcoin falls below $50,000"
    other_way = [[(NOW - timedelta(hours=3)).timestamp(), 50000, True]]
    assert hl.one(m, h, NOW, announced=other_way) == "Bitcoin falls below $50,000"


def test_since_claims_need_unbroken_history() -> None:
    m = mv(BTC, -8.0, 43600.0)
    rows = days([(50000, 42000)] + [(60000, 46000)] * 400)
    h = hl.History(hours([47000] * 20 + [44500, 43600]), rows)
    assert hl.one(m, h, NOW).startswith("Bitcoin hits its lowest level since ")
    holed = hl.History(h.hourly, rows[:100] + rows[110:])  # ten days missing between then and now
    assert "lowest" not in hl.one(m, holed, NOW)


def test_timeframe_only_where_it_carries_the_significance() -> None:
    assert hl.plain(mv(BTC, -3.6, 58000.0, window="4h", line=3.5)) == "Bitcoin falls nearly 4% in four hours"
    assert hl.plain(mv(BTC, -3.3, 58000.0, window="1h", line=2.5)) == "Bitcoin drops more than 3% in an hour"
    assert hl.plain(mv(BTC, -6.2, 58000.0)) == "Bitcoin falls more than 6%"  # 24 hours: no timeframe needed
