# Price Chat Predictions beyond crypto: data audit, design, deploy steps

Owner request (2026-11-29): add four categories to Predictions:
- Crypto: BTC, ETH, SOL.
- Metals: gold, silver, copper.
- Stocks and indices: S&P 500, Nasdaq 100, Nvidia, Tesla.
- Energy: WTI, Brent, natural gas.

The request also asked for:
- Audit the licensed data first. Never settle on an unverified price.
- Market hours, holidays, closes and futures rolls.
- Category filters, category leaderboards and an overall leaderboard.
- One consolidated Telegram post a day with rotating featured markets. Every call on the website.
- Predictor XP kept separate from money.
- Show the interface and the data coverage before any deployment. Don't disturb the live Predictions or the growth experiment (which runs until 2026-12-04).

Branch `owner/feat/predictions-multi` (worktree `D:/pc-wt/pred-multi`). It is based on prod `owner/feat/predictions` 4c1edbf and is **not deployed**.

## 1. Data audit

The existing licence review is `docs/growth/2026-11-25-data-licensing.md`, with its registry in `app/growth/sources.py`.

| Source | Cleared for publication | Covers |
|---|---|---|
| Hyperliquid public info API | yes | crypto perps. Also trade.xyz "xyz" HIP-3 perps for gold, silver, copper, S&P 500, XYZ100, NVDA, TSLA, WTI, Brent, natural gas. All live, with daily history since late 2025 / early 2026. |
| EIA | yes (public domain) | WTI, Brent and Henry Hub spot prices, published days late. Fine for an audit, too late to settle a daily call. |
| FRED | only non-copyrighted series | no daily S&P 500 (reproduction forbidden), no LBMA (removed 2022), copper monthly only |
| Twelve Data, Massive, Databento, ... | not bought | official exchange closes would need one of these (Twelve Data Venture $149/mo, plus index licences) |

**Consequence: no call settles on an official exchange close.** That means no NYSE closing auction, no COMEX/NYMEX/ICE settlement and no LBMA fix.

Instead, each call settles on the Hyperliquid (XYZ) perpetual's price at the underlying market's own closing or settlement time. Every label says so. While the underlying market is open, trade.xyz's oracle follows it. Their docs say: "When external markets are open, the externally-derived fair price is transmitted as the oracle price". During the cash session the S&P 500 oracle is the spot index itself. S&P DJI has licensed the S&P 500 to trade.xyz.

### Verification of every settlement

1. The settlement price is the close of the 5-minute candle that ends at the settlement time, which is the last trade before it.
2. It is read twice, at least 10 minutes apart, and both reads must match. The candle must contain trades.
3. The tick records the perpetual's oracle within 3 minutes of the settlement time. The candle must sit within **0.25%** of it.
4. If any step fails, the call is **held** for the owner. It never settles by itself. Hyperliquid keeps 5-minute candles for about 17 days, so a held call can be re-checked from the same candle.

Crypto calls are unchanged: the Hyperliquid daily close at 00:00 UTC, read twice.

### Live check (2026-11-29, read-only, last 10 sessions per market)

Every settlement reading was present and matched on a second read, except copper:

| Market | Readings | Fewest trades in the final 5 min |
|---|---|---|
| BTC / ETH / SOL (daily candle) | 10/10 | 40k+ |
| Gold | 10/10 | 11 |
| Silver | 10/10 | 53 |
| **Copper** | **9/10** | **0** (Nov 23). Usually 1–12 |
| S&P 500 | 10/10 | 297 |
| Nvidia | 10/10 | 567 |
| Tesla | 10/10 | 142 |
| XYZ100 | 10/10 | 368 |
| WTI | 10/10 | 259 |
| Brent | 10/10 | 287 |
| Natural gas | 10/10 | 73 |

### Instruments

| Asked for | Status | Why |
|---|---|---|
| BTC, ETH, SOL | ready | Hyperliquid main perps |
| Gold, silver | ready | xyz:GOLD / xyz:SILVER track XAU/USD and XAG/USD spot |
| **Copper** | **off (needs owner)** | Too thin: one print could decide a call. On if the owner accepts that, or once a COMEX settlement feed is licensed |
| S&P 500, Nvidia, Tesla | ready | xyz:SP500 / NVDA / TSLA |
| **Nasdaq 100 → QQQ** | **skipped for now (owner, 2026-11-29)** | The owner chose QQQ instead of the Nasdaq 100, then chose to skip it: Hyperliquid has no QQQ market (TQQQ had a trade in the final 5 minutes on 1 of 10 sessions). It needs a paid end-of-day feed (Twelve Data Venture, $149/mo). Listed as `needs_data`, never scheduled. xyz:XYZ100 is trade.xyz's own index, not the Nasdaq-100. It is off and is never called the Nasdaq-100 |
| WTI, Brent, natural gas | ready | xyz:CL / BRENTOIL / NATGAS track designated futures (rolled) |

## 2. Market hours, holidays, closes, rolls (`app/predictions/markets.py`)

- **Settlement times (New York):**
  - Stocks and the index: 4:00 pm (1:00 pm on an early close).
  - Gold 1:30 pm, silver 1:25 pm, copper 1:00 pm.
  - WTI, Brent and gas 2:30 pm.
  - DST is handled by `zoneinfo`. For example, 4 pm is 21:00 UTC in December and 20:00 UTC in July.
- **Open and lock:**
  - Every call opens at 13:30 UTC.
  - It locks 2 hours before its settlement, or at 20:00 UTC if that is earlier. Gold locks at 16:30 UTC, energy at 17:30, stocks at 19:00 (winter). Crypto is unchanged at 20:00.
- **Reference:** the previous trading day's price at the same moment. Monday's Nvidia call is against Friday's 4 pm price.
- **Calendar:**
  - Stocks: full NYSE days, plus early closes, which settle at 1 pm.
  - Metals and energy: full NYSE days only. US holidays and early-close days have no call.
  - Holidays are loaded for 2026–2027. After that the calendar fails closed: no call opens until the list is extended.
- **Futures rolls (WTI, Brent, gas, copper):**
  - trade.xyz shifts the contract weights 20% a day on business days 5–10 of a roll month, in the evening.
  - Business days 6–11 of a roll month have no call, because their windows would mix two contracts.
  - trade.xyz's two doc pages disagree (days 5–9 vs 5–10). The wider reading is used.
- Members see the reason for a missing call on the site ("futures roll: no call while the contract changes").

## 3. Product

- **Website (/predictions and the Passport tab):**
  - Category chips: All · Crypto · Metals · Stocks & indices · Energy.
  - Bitcoin keeps its big card, and every other market gets a compact card with ▲/▼.
  - Markets without a call today are listed with the reason.
  - Overall and per-category boards for week, month and all time, with the same points and minimums.
- **Telegram:**
  - Still **one post a day**. Once live, it is the consolidated post: Bitcoin plus 2 featured markets from two different categories, rotating by day. At weekends it shows Ether and Solana.
  - Each market has its own buttons, plus a link to every call on the site.
  - Reminders stay one a day (Bitcoin). The Monday weekly Bitcoin range call is unchanged.
- **XP:** all prediction XP stays in the `predictor` ledger category, which never reaches the Kiwi rank or any reward with money value. The rules (caps included) are unchanged. Owner decision below.
- **Admin › Predictions:**
  - New "Markets and data coverage" card: each instrument, its source, its status and the next 14 days.
  - A link to today's consolidated post image. Create-by-hand takes a market.
  - API: `/api/predictions/coverage` and `/api/predictions/preview/digest(.png)`.

## 4. Flag and deploy

`PREDICTIONS_MULTI_MODE` = off | preview | live (default off). `PREDICTIONS_MULTI_ASSETS` holds an optional comma-separated list. Naming a needs-owner market there is the owner's approval for it.

- **off:** Bitcoin only, exactly as now. No extra API reads (the oracle is never read). Verified by test.
- **preview:**
  - Every market is scheduled, and the preview chat (the owner's DM) gets the consolidated post.
  - The preview Passport sees everything.
  - The public site, the group and the public boards still show Bitcoin only.
- **live:** everyone sees every market. The group's Bitcoin daily post becomes the consolidated post.

No migration is needed: the consolidated post's state lives in the Bitcoin call's `evidence` JSON. Rollback is `PREDICTIONS_MULTI_MODE=off`.

Order, **after 2026-12-04** and only with the owner's go-ahead:
1. Merge this branch into the stack (Passport 2.0 / Community Intelligence / Growth Center are based on fed66d9 + 4c1edbf).
2. Deploy with the flag off.
3. Set preview.
4. After a few clean settlements, set live.
