# Investigator tools contract (data-source layer, 2026-12-17)

Code: `backend/app/datasources/tools.py`. Tests: `backend/tests/test_datasources.py`.
The investigation loop codes against this interface only. The tools are generated from the data-source registry
(`app/datasources/registry.py`), so a source added in Admin › Data Sources becomes a tool with no code change.

## Interface

```python
from app.datasources.tools import list_tools, call_tool, Budget, recipe_for

list_tools(use: str = "investigate", *, db=None, settings=None) -> list[ToolSpec]
call_tool(name: str, args: dict, *, budget: Budget | int | dict | None, db=None, settings=None, fetch=None) -> ToolResult
```

`db`, `settings` and `fetch` are optional. Pass `db` from a job so health is written in your transaction. `fetch` is a
`growth.primary.Fetch`, used by tests.

### ToolSpec

| field | type | meaning |
|---|---|---|
| `name` | str | `"<source>.<endpoint>"`, e.g. `fred.series`. Stable; use it in `call_tool`. |
| `description` | str | For the model. If the source is not cleared for publication, it ends with `[<licence_class>: internal evidence only, never cited in a post]`. |
| `parameters` | dict | JSON Schema with `type: object`, `properties`, `required` and `additionalProperties: false`. Dates are `{"type": "string", "format": "date"}` (YYYY-MM-DD, inclusive). |
| `source_key` | str | Registry key of the source (`fred`, `sec_edgar`, `hyperliquid`, `<admin key>`). |
| `licence_class` | str | One of `cleared`, `commercial_ok_unconfirmed`, `non_commercial`, `licence_needed`, `unknown`. |

`list_tools(use)` returns only tools that meet all three conditions:
1. the source is enabled in Admin;
2. `licence.allowed(source, use)` is true;
3. the source's API key is set, if it needs one.

`use="investigate"` is the default. `use="publish"` lists only tools whose data may be cited.

### ToolResult

| field | type | meaning |
|---|---|---|
| `ok` | bool | |
| `data` | dict \| None | See the shape below. Compact JSON that fits the budget. |
| `rows_count` | int | Rows returned by the source **before** truncation. |
| `source_key` | str | The source the data is **credited** to. This can differ from the tool's own source: `fred.series` for `CPIAUCSL` is credited to `bls`. |
| `url` | str | The request, with keys redacted (`api_key=***`). `market_memory:<series>` for reads from our own store. |
| `fetched_at` | str \| None | ISO UTC time of the actual read. A cached result keeps its original time. |
| `licence_class` | str | Licence class of `source_key` at call time. Store it with the evidence. |
| `recipe` | dict | How to recompute any number. See below. |
| `error` | str \| None | Why `ok` is false. Never contains a secret. |

Shape of `data`:

```json
{"rows": [...], "omitted": 8, "kept": "newest" | "first",
 "summary": {"first": "...", "last": "...", "field": "value", "last_value": 4.15, "min": ..., "max": ...},
 "note": "units / meaning"}
```

How truncation works:
- Time series keep their newest rows.
- Lists (filings, search hits, MTS lines) keep their first rows.
- `summary` is always computed over **all** rows.

`call_tool` never raises for a tool, argument, licence, rate-limit or network problem. It returns `ok: false` with an `error`.

### Budget

```python
Budget(max_calls=30, max_chars=6000, max_rows=200, calls=0)
```

- Pass the same `Budget` object to every call of one investigation. `calls` counts the calls made with it, cached ones
  included.
- After `max_calls`, a call returns `error: "budget exhausted (N calls)"`.
- An `int` means `max_chars`. A `dict` sets the fields by name.

### Recipes (recomputing a number)

`result["recipe"]` has these keys:

```json
{"each": <growth.factcheck recipe template>, "tool": "<name>", "args": {...}, "numeric": false?}
```

The template has placeholders such as `"{date}"` and `"{start}"`. `recipe_for(result, row, field=None)` fills them from a
result row and returns a concrete recipe for `growth.factcheck.Source(fetch).eval(recipe)`.

| tool | template (per row) |
|---|---|
| `fred.series` | `{"src": "fred", "id": ID, "date": "{date}"}` |
| `ecb.fx`, `ecb.series`, `world_bank.series`, `oecd.series`, `eia.series`, `bls.series` | `{"src": "obs", "key": "<prefix>:<id>", "date": "{date}"}` |
| `cftc.cot` | per field: `spec_net` gives `obs cot:<code>:net`; `open_interest` gives `obs cot:<code>:oi` |
| `treasury.debt` / `treasury.avg_rate` | `{"src": "tsy_debt" \| "tsy_rate", "date": "{date}"}` |
| `treasury.mts_outlays` | `{"src": "mts", "fy": FY, "line": "{line}"}` |
| `sec.companyfacts` | `{"src": "xbrl", "cik": CIK, "concept": C, "start": "{start}", "end": "{end}", "unit": U}` |
| `market_memory.candles` 1d | `close` gives `{"src": "hl", "coin": COIN, "date": "{date}"}` |
| `market_memory.candles` intraday | `close` gives `{"src": "hl_candle", "coin": COIN, "interval": IV, "t": "{t_ms}"}` (new in factcheck) |
| `market_memory.funding` / `open_interest` | `{"src": "series", "key": ..., "date": "{date}", "stored": true}` |
| Admin source with a `series` | `{"src": "obs", "key": "<key>:<id>", "date": "{date}"}`. The fact gate re-reads it through the declarative endpoint (`spec.reread`). |
| `sec.filings`, `edgar.search`, Admin endpoints without a series | `numeric: false`. These are documents, not numbers. |

Two recipe types cannot be recomputed fresh:
- `series` with `stored: true` is Price Chat's own stored value. The fact gate cannot re-read it from a fresh source yet,
  so treat it as context.
- `numeric: false` is a document. Cite its URL.

## Built-in tools

| tool | source | notes |
|---|---|---|
| `fred.series(id, start?, end?)` | fred (credited to bls/eia/fred) | Public-domain allowlist only. `SP500`, `DJIA`, `NASDAQCOM`, `VIXCLS`, `BAML*` and `MORTGAGE*` are refused. |
| `ecb.fx(pair, start?, end?)` | ecb | `USD`, `EURUSD` or `USD/EUR`. The value is units per 1 EUR. |
| `ecb.series(id, start?, end?)` | ecb | Reference rates and the ECB policy rates. |
| `world_bank.series(id, start?, end?)` | world_bank | Pink Sheet, monthly. |
| `oecd.series(id, start?, end?)` | oecd | CLI for USA/CHN/DEU/JPN/GBR/G7. The OECD allows about 20 requests an hour. |
| `eia.series(id, start?, end?)` | eia | Listed only when an EIA key is set (Admin or `EIA_API_KEY`). |
| `bls.series(id, start?, end?)` | bls | CPI components. Keyless v1 allows 25 queries a day; the cache lasts 6 h. |
| `cftc.cot(market, start?, end?)` | cftc | Code or name: gold, silver, copper, WTI, natural gas, euro, yen, bitcoin. |
| `treasury.debt(start?, end?)`, `treasury.avg_rate(start?, end?)`, `treasury.mts_outlays(fy)` | treasury | |
| `sec.companyfacts(ticker, concept, unit?, since?)` | sec_edgar | Newest filing per period. An unknown concept returns similar names. |
| `sec.filings(ticker, forms?, since?)` | sec_edgar | Newest first. Includes 8-K items and the document URL. |
| `edgar.search(q, forms?, since?, until?)` | sec_edgar | EDGAR full-text search (exact phrase). The default window is the last 30 days. |
| `market_memory.candles(symbol, interval?, start?, end?)` | hyperliquid | `1d` comes from Market Memory; `5m`/`15m`/`1h`/`4h` come from Hyperliquid. `GOLD`, `SILVER`, `SPX` and `NDX` map to the XYZ perps. |
| `market_memory.funding(symbol, ...)` | hyperliquid | Daily mean funding (stored). |
| `market_memory.open_interest(symbol, ...)` | derived_hl | Daily open-interest rollup (stored). |

Adding a source in Admin › Data Sources adds one tool per endpoint: `<key>.<endpoint>`. Its parameters come from the
endpoint's `params`. Its source starts with licence `unknown` and internal use only. It is listed only after it is enabled,
and it can only be enabled after a test passes.

## Policy applied to every call

The checks run in this order:

1. **Unknown tool.**
2. **Budget.**
3. **Argument validation** against the schema: unknown arguments, types, enums, patterns and dates are refused.
4. **Source enabled.**
5. **Licence gate.** `licence.allowed(source_key, "investigate")`:
   - Internal analysis is allowed for every source whose terms do not forbid all use. That includes sources not cleared for
     publishing, for example Hyperliquid (not yet confirmed) and the liquidation rollup.
   - Blocked from everything: Yahoo, Binance, OKX, Bybit, Kraken, DefiLlama, Coin Metrics and CoinGecko (free plan), as
     `registry.INTERNAL_BLOCKED` records from licensing.md. Unknown sources are blocked too.
   - If the result is credited to another source, that source must pass the gate as well.
6. **Key set.**
7. **Cache.** In-process, per tool and arguments. The TTL is 60 s to 6 h depending on the tool. A cache hit is re-cut to the
   caller's budget.
8. **Rate limit.** The source's `rate_limit_per_min` (Admin), plus any open `Retry-After` from a 429 recorded in health.
9. **Request** through `growth.primary.Fetch`:
   - per-host pacing shared across calls;
   - 4 retries on 429 and 5xx;
   - key redaction;
   - every response recorded in the source's health (success, error, latency, 429).

Tools only read public APIs and Price Chat's own Market Memory. No tool writes, publishes, or reaches Vortex or any private
service.

## Licence: what "cleared" means and how confirmation flows

`licence.allowed(source, use)` has four uses: `internal`, `detect`, `publish` and `investigate`. The gate works as follows:

```
effective_confirmed = CONFIRMED_DATA_SOURCES (env)  ∪  {data_sources.owner_confirmed = true}  (Admin › Licence › Confirm, owner only)
publish(data source) = terms == commercial_ok  AND  key ∈ effective_confirmed
publish(news feed)   = outlet terms permit commercial reuse (FEED_LICENCE "permitted"); feeds have no confirmation step
licence_class        = cleared if publish else commercial_ok_unconfirmed | non_commercial | licence_needed | unknown
```

What a confirmation can and cannot do:
- Confirming in Admin never makes a source publishable if its terms research did not clear it.
- Withdrawing in Admin cannot override the env var.
- Admin confirmations are read with a 30 s cache. If the table can't be read, only the env var counts.

An investigation must still store `licence_class` with each piece of evidence. The publisher re-checks
`licence.allowed(source, "publish")` at send time.
