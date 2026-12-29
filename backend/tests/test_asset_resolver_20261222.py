"""P0 2026-12-22: "FC ANT 4h" answered with seven unrelated DEX tokens and their contracts instead of a forecast.

Realistic community requests through the real routing (tradingos.bot.fc_command, chartcmd.parse) and the real resolver
(tradingos.venues.resolve), on a stand-in market: Hyperliquid perpetuals, exchange pairs (one of them a delisted coin's frozen
pair) and DEX pools (look-alike tokens sharing a ticker, and one deep token that owns its ticker)."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.tradingos import bot, chartcmd, tickers, venues
from app.tradingos.venues import Listing

HL = {"BTC": 2e9, "ETH": 9e8, "SOL": 3e8, "HYPE": 2e8, "DOGE": 1e8, "XRP": 1.2e8, "LINK": 4e7, "AVAX": 3e7, "SUI": 6e7,
      "kPEPE": 5e7, "TRUMP": 2e7, "FARTCOIN": 3e7, "ANIME": 2e6, "AAVE": 3e7, "ADA": 5e7, "LTC": 2e7, "TON": 1e7, "ENA": 4e7,
      "SPX": 5e5, "DYDX": 12_000.0, "BRETT": 900.0}  # SPX = the SPX6900 coin; DYDX and BRETT: Hyperliquid perps nobody trades
EX = {  # base -> [(venue, kind, volume)]
    "ANT": [("binance", "spot", 31.85), ("binance", "perp", 10.0), ("bybit", "perp", 0.0)],  # Aragon: delisted, frozen pairs
    "PAXG": [("okx", "spot", 6e6), ("binance", "spot", 9e6)],
    "KAS": [("okx", "spot", 4e6), ("bybit", "spot", 3e6)],
    "PENGU": [("okx", "spot", 2e7)],
    "DYDX": [("okx", "spot", 3e6), ("binance", "spot", 8e6)],
    "XAUT": [("okx", "spot", 1.5e6)],
    "OLDCOIN": [("okx", "spot", 120.0)],
    "DEADC": [("binance", "spot", 31.85), ("binance", "perp", 10.0)],
    "BTC": [("okx", "spot", 9e8), ("binance", "spot", 2e9)],
}
DEX = {  # base -> [(network, address, liquidity, volume)]
    "ANT": [("eth", "0x" + "a1" * 20, 90_000, 4_000), ("bsc", "0x" + "b2" * 20, 60_000, 9_000), ("solana", "So1" + "x" * 40, 40_000, 2_000),
            ("base", "0x" + "c3" * 20, 30_000, 1_000), ("eth", "0x" + "d4" * 20, 25_000, 500), ("bsc", "0x" + "e5" * 20, 20_000, 300),
            ("solana", "So2" + "y" * 40, 15_000, 100)],
    "DEADC": [("eth", "0x" + "1a" * 20, 90_000, 4_000), ("bsc", "0x" + "2b" * 20, 60_000, 9_000), ("base", "0x" + "3c" * 20, 30_000, 1_000)],
    "BRETT": [("base", "0x" + "f6" * 20, 8_000_000, 3_000_000), ("eth", "0x" + "a7" * 20, 30_000, 2_000)],
    "PNUT": [("solana", "So3" + "z" * 40, 900_000, 400_000), ("solana", "So4" + "w" * 40, 700_000, 300_000)],
    "TINY": [("base", "0x" + "b8" * 20, 400_000, 20_000)],
}


XYZ = {"ANT": 7.2e8, "NVDA": 2e8, "SP500": 2.6e8, "TSLA": 2e7, "CL": 6e7, "SILVER": 4.4e7, "GOLD": 4.3e7, "EUR": 3.3e6,
       "SPCX": 6.4e7, "DEADSTOCK": 1_000.0}  # trade.xyz (live volumes 2026-12-22, rounded); DEADSTOCK: a market nobody trades


class MD:
    def markets(self):
        return 0.0, {c.upper(): SimpleNamespace(coin=c, mark=1.0, change_24h=1.0, day_volume=v) for c, v in HL.items()}

    def xyz_markets(self):
        return 0.0, {f"XYZ:{c}": SimpleNamespace(coin=f"xyz:{c}", mark=1.0, change_24h=1.0, day_volume=v) for c, v in XYZ.items()}


@pytest.fixture(autouse=True)
def market(monkeypatch):
    def scan(vs, base, quote, vns, kinds):
        out = [Listing(venue=v, kind=k, base=base, quote=quote, symbol=base + quote, price=1.0, change_24h=0.0, volume_24h=vol)
               for v, k, vol in EX.get(base.upper(), []) if v in vns and k in kinds]
        return out, {}

    def pools(vs, sym, source):
        if source != "geckoterminal":
            return []
        rows = DEX.get((sym.base or "").upper(), [])
        if sym.address:
            rows = [r for b in DEX.values() for r in b if r[1].lower() == sym.address.lower()]
        return [Listing(venue="dex", kind="spot", base=(sym.base or "X").upper() if not sym.address else next(k for k, b in DEX.items() if r in b),
                        quote="USD", symbol="pool" + r[1][-6:], price=1.0, change_24h=0.0, volume_24h=r[3], network=r[0], dex="uniswap",
                        token_address=r[1], pool_name="pool", liquidity=r[2]) for r in rows]

    monkeypatch.setattr(venues, "_exchange_scan", scan)
    monkeypatch.setattr(venues, "_dex_pools", pools)


def route(text: str) -> str | None:
    return bot.fc_command(text)


def resolve(command: str) -> Any:
    """The market a routed command charts, or the exception the member is answered with."""
    args = command.split()[1:]
    if command.startswith("/fc") and not any(chartcmd._timeframe(a.lower()) for a in args[1:]):
        args.append("4h")  # what the /fc handler does (bot.handle_command)
    req = chartcmd.parse(args)
    try:
        return req.tf, venues.resolve(req.symbol, MD(), None)
    except (venues.NotFound, venues.Ambiguous) as e:
        return req.tf, e


# --- the reported request, and the rule behind it ---------------------------------------------------------------------------------

def test_fc_ant_4h_charts_the_actively_traded_ant_not_dex_look_alikes_or_a_frozen_pair():
    cmd = route("FC ANT 4h")
    assert cmd == "/fc ANT 4h"
    tf, got = resolve(cmd)
    assert tf == "4h" and isinstance(got, Listing)
    assert (got.venue, got.symbol) == ("hyperliquid", "xyz:ANT") and got.label.startswith("trade.xyz")


def test_a_dead_ticker_with_only_dex_look_alikes_gets_one_short_question_without_contracts():
    tf, got = resolve(route("FC DEADC 4h"))
    assert tf == "4h" and isinstance(got, venues.Unclear) and not isinstance(got, venues.Ambiguous)
    text = str(got)
    assert "$DEADC" in text and "0x" not in text  # no contract list
    assert "inactive" in text and len(text) < 400


def test_a_trade_xyz_market_nobody_trades_is_not_charted():
    _, got = resolve("/fc DEADSTOCK")
    assert isinstance(got, venues.Unclear)


def test_a_frozen_exchange_pair_is_never_the_answer_for_a_plain_ticker():
    _, got = resolve("/fc OLDCOIN")
    assert isinstance(got, venues.Unclear)


def test_a_named_exchange_is_still_honoured_even_when_thin():
    _, got = resolve("/fc ANT binance")
    assert isinstance(got, Listing) and got.venue == "binance"


def test_a_deep_dex_token_that_owns_its_ticker_is_charted_and_look_alikes_are_not():
    _, got = resolve("/fc BRETT")
    assert isinstance(got, Listing) and got.venue == "dex" and got.liquidity == 8_000_000
    _, got = resolve("/fc PNUT")  # two deep tokens share it: ask, don't pick
    assert isinstance(got, venues.Unclear)
    _, got = resolve("/fc TINY")  # one token, but thin trading: ask
    assert isinstance(got, venues.Unclear)


def test_a_contract_address_still_reaches_its_dex_token():
    _, got = resolve("/fc " + "0x" + "a1" * 20)
    assert isinstance(got, Listing) and got.token_address == "0x" + "a1" * 20


# --- 50+ community requests ---------------------------------------------------------------------------------------------------------
# (what they type, the routed command or None for ordinary chat, the timeframe, what it resolves to: a venue:base, or "ask")
CASES = [
    ("FC ANT 4h", "/fc ANT 4h", "4h", "hyperliquid:ANT"),
    ("fc anthropic 1h", "/fc anthropic 1h", "1h", "hyperliquid:ANT"),
    ("fc nvda", "/fc nvda", "4h", "hyperliquid:NVDA"),
    ("fc nvidia 1d", "/fc nvidia 1d", "1d", "hyperliquid:NVDA"),
    ("fc tesla 4h", "/fc tesla 4h", "4h", "hyperliquid:TSLA"),
    ("FC TSLA", "/fc TSLA", "4h", "hyperliquid:TSLA"),
    ("fc spx", "/fc spx", "4h", "ask"),
    ("fc spx hl", "/fc spx hl", "4h", "hyperliquid:SPX"),
    ("fc dydx 1h", "/fc dydx 1h", "1h", "okx:DYDX"),
    ("fc dydx hl", "/fc dydx hl", "4h", "hyperliquid:DYDX"),
    ("fc sp500 1d", "/fc sp500 1d", "1d", "hyperliquid:SP500"),
    ("fc oil 4h", "/fc oil 4h", "4h", "hyperliquid:CL"),
    ("fc silver", "/fc silver", "4h", "hyperliquid:SILVER"),
    ("fc spacex", "/fc spacex", "4h", "hyperliquid:SPCX"),
    ("fc eurusd 1h", "/fc eurusd 1h", "1h", "hyperliquid:EUR"),
    ("fc tesal", "/fc tesal", "4h", "hyperliquid:TSLA"),
    ("fc nvidiaa 4h", "/fc nvidiaa 4h", "4h", "hyperliquid:NVDA"),
    ("fc qwxzv", "/fc qwxzv", "4h", "ask"),
    ("fc deadc", "/fc deadc", "4h", "ask"),
    ("fc btc", "/fc btc", "4h", "hyperliquid:BTC"),
    ("FC BTC 4h", "/fc BTC 4h", "4h", "hyperliquid:BTC"),
    ("fc $BTC 1h", "/fc BTC 1h", "1h", "hyperliquid:BTC"),
    ("fc btcusdt 15m", "/fc btcusdt 15m", "15m", "okx:BTC"),
    ("fc bitcoin", "/fc bitcoin", "4h", "hyperliquid:BTC"),
    ("fc bitcon 4h", "/fc bitcon 4h", "4h", "hyperliquid:BTC"),
    ("forecast eth 1d", "/fc eth 1d", "1d", "hyperliquid:ETH"),
    ("Forecast ethereum daily", "/fc ethereum daily", "1d", "hyperliquid:ETH"),
    ("fc etherium", "/fc etherium", "4h", "hyperliquid:ETH"),
    ("eth fc 4h", "/fc eth 4h", "4h", "hyperliquid:ETH"),
    ("sol fc", "/fc sol", "4h", "hyperliquid:SOL"),
    ("fc solana 1h", "/fc solana 1h", "1h", "hyperliquid:SOL"),
    ("fc solanna", "/fc solanna", "4h", "hyperliquid:SOL"),
    ("fc for btc on 4h", "/fc btc 4h", "4h", "hyperliquid:BTC"),
    ("fc btc 4 hours", "/fc btc 4hours", "4h", "hyperliquid:BTC"),
    ("fc btc 4hr", "/fc btc 4hr", "4h", "hyperliquid:BTC"),
    ("fc btc h4", "/fc btc h4", "4h", "hyperliquid:BTC"),
    ("fc btc 1 day", "/fc btc 1day", "1d", "hyperliquid:BTC"),
    ("fc btc weekly", "/fc btc weekly", "1w", "hyperliquid:BTC"),
    ("fc btc 15 mins", "/fc btc 15mins", "15m", "hyperliquid:BTC"),
    ("fc hype", "/fc hype", "4h", "hyperliquid:HYPE"),
    ("fc hyperliquid 1h", "/fc hyperliquid 1h", "1h", "hyperliquid:HYPE"),
    ("FC DOGE", "/fc DOGE", "4h", "hyperliquid:DOGE"),
    ("fc dogecoin 1h", "/fc dogecoin 1h", "1h", "hyperliquid:DOGE"),
    ("fc xrp", "/fc xrp", "4h", "hyperliquid:XRP"),
    ("fc ripple 4h", "/fc ripple 4h", "4h", "hyperliquid:XRP"),
    ("fc link", "/fc link", "4h", "hyperliquid:LINK"),
    ("fc chainlink d1", "/fc chainlink d1", "1d", "hyperliquid:LINK"),
    ("fc avax 1h", "/fc avax 1h", "1h", "hyperliquid:AVAX"),
    ("fc sui 15m", "/fc sui 15m", "15m", "hyperliquid:SUI"),
    ("fc pepe", "/fc pepe", "4h", "hyperliquid:kPEPE"),
    ("fc trump 1h", "/fc trump 1h", "1h", "hyperliquid:TRUMP"),
    ("fc fartcoin", "/fc fartcoin", "4h", "hyperliquid:FARTCOIN"),
    ("fc ada", "/fc ada", "4h", "hyperliquid:ADA"),
    ("fc cardano 4h", "/fc cardano 4h", "4h", "hyperliquid:ADA"),
    ("fc litecoin", "/fc litecoin", "4h", "hyperliquid:LTC"),
    ("fc ton", "/fc ton", "4h", "hyperliquid:TON"),
    ("fc gold", "/fc gold", "4h", "okx:PAXG"),
    ("fc xau 1d", "/fc xau 1d", "1d", "okx:PAXG"),
    ("fc kas", "/fc kas", "4h", "okx:KAS"),
    ("fc kaspa 1h", "/fc kaspa 1h", "1h", "okx:KAS"),
    ("fc pengu", "/fc pengu", "4h", "okx:PENGU"),
    ("fc brett 1h", "/fc brett 1h", "1h", "dex:BRETT"),  # its Hyperliquid perp is dead; the deep Base token owns the ticker
    ("fc pnut", "/fc pnut", "4h", "ask"),
    ("fc tiny", "/fc tiny", "4h", "ask"),
    ("fc oldcoin", "/fc oldcoin", "4h", "ask"),
    ("fc ant", "/fc ant", "4h", "hyperliquid:ANT"),
    ("fc ANT 1d", "/fc ANT 1d", "1d", "hyperliquid:ANT"),
    ("forcast btc", "/fc btc", "4h", "hyperliquid:BTC"),
    ("fc btc please", "/fc btc", "4h", "hyperliquid:BTC"),
    ("fc eth chart 1h", "/fc eth 1h", "1h", "hyperliquid:ETH"),
    # ordinary chat is left alone
    ("fc barcelona won again lol", None, None, None),
    ("fc is the best bot", None, None, None),
    ("forecast looks bad today guys", None, None, None),
    ("i think eth fc is wrong", None, None, None),
]


@pytest.mark.parametrize("text,routed,tf,want", CASES, ids=[c[0] for c in CASES])
def test_community_request(text, routed, tf, want):
    assert route(text) == routed
    if routed is None:
        return
    got_tf, got = resolve(routed)
    assert got_tf == tf
    if want == "ask":
        assert isinstance(got, venues.Unclear), got
        assert "0x" not in str(got)
        return
    venue, base = want.split(":")
    assert isinstance(got, Listing), got
    assert (got.venue, got.base.upper()) == (venue, base.upper())


def test_there_are_at_least_fifty_requests():
    assert len(CASES) >= 50


def test_suggestions_name_recognisable_markets():
    assert "BTC" in venues.suggestions("BTCC", MD())
    assert all(not s.startswith("0x") for s in venues.suggestions("ANT", MD()))


def test_spx_asks_between_the_coin_and_the_index_with_both_names():
    _, got = resolve("/fc SPX")
    assert isinstance(got, venues.Unclear)
    assert "$SPX" in str(got) and "$SP500" in str(got) and "0x" not in str(got)
