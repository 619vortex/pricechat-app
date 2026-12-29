# Deploying multi-asset Predictions

Branch `owner/release/pred-multi` = `owner/feat/market-first` (the Terminal market-first build, deployed in preview on 2026-11-29) + `owner/feat/predictions-multi`.
Since 2026-11-29 evening it also carries production: `owner/fix/reliability-1129` (Invite Manager tab, reliability pass) and `owner/fix/pred-pin`
(daily call pinned silently while open, unpinned at the lock; edit fix; players count). In live multi mode the pin moves to the
consolidated post (pinned while today's Bitcoin call is open, unpinned when it locks; never in the preview chat).
No database migration. Both features sit behind their own switches.

## What changes for members

Nothing, while `PREDICTIONS_MULTI_MODE` is off (the default): Bitcoin calls run exactly as they do today.

Owner decisions still open (docs/predictions/2026-11-29-multi-asset.md):
1. Settle on the Hyperliquid perpetual's price at each market's own closing time (recommended), with every label saying so ("Hyperliquid XYZ Gold perpetual, at the 1:30 pm New York settle").
2. Copper: leave out (recommended; too thin to settle fairly).
3. XP caps: keep (recommended).
4. QQQ: skipped (owner, 2026-11-29). It's never scheduled.

## Steps

1. Backend suite and frontend suite on this branch.
2. `railway up --service api --ci` from `D:/pc-wt/pred-release/backend`. The worktree must be linked first (copy the `D:\pc-wt\pred-pin\backend` entry in `~/.railway/config.json`). Keep `TERMINAL_MARKET_FIRST` at its current value.
3. `npx vercel --prod --yes` from `D:/pc-wt/pred-release/frontend`. Copy `.vercel/` from the market-first worktree first.
4. Preview:
   - Set `PREDICTIONS_MULTI_MODE=preview`. Every market is scheduled.
   - The consolidated post goes only to `PREDICTIONS_PREVIEW_CHAT` (the owner's chat).
   - Only `PREDICTIONS_PREVIEW_MEMBERS` see the extra markets on the site. Public pages, boards and the group stay Bitcoin-only.
5. Check:
   - The first non-crypto calls open at 13:30 UTC.
   - Each settles at its market's close.
   - The oracle is recorded within 3 minutes of each settlement (Admin › Predictions › evidence).
   - Nothing is held without a reason.
6. Live on the owner's word: `PREDICTIONS_MULTI_MODE=live`. The group's daily Bitcoin post becomes the consolidated post.

## Rollback

Set `PREDICTIONS_MULTI_MODE=off`. Bitcoin-only Predictions continue, and calls already open on other markets still lock and settle.
For a full rollback, redeploy `D:/pc-wt/pred-pin/backend` (production as of 2026-11-29 14:46 UTC, Railway 9e11bb3c).

## Timing

Avoid 13:25–13:35 UTC (the daily Predictions open) and the X experiment's slots (13:30, 17:00, 21:00 UTC) for any deploy before Dec 4.

## Community game (2026-11-29 evening)

Migration `0126_predictions_community` (pred_tg_users.anonymous, pred_votes.announced_at). Startup runs it. After it, a rollback must be
a build that knows 0126 (any later build of this branch); an older build would stop at startup on the unknown revision. To turn the
game messages off without a rollback, set `PREDICTIONS_MODE=preview`.
