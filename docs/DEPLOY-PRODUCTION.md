# Deploying Price Chat (since 2026-11-30)

Owner, 2026-11-30: "Consolidate production branches so future deployments cannot undo previous fixes."

- **Production is the `production` branch** on GitHub (619vortex/pricechat-app). It holds everything that is live: on 2026-11-30 the
  benchmark / AI editor line (646d872), the Invite Manager panel bundle, the Telegram + X financial-relevance fixes and the Vortex page.
- **Deploy only with `scripts/deploy-production.sh`**, from a worktree on `production`. It refuses a deploy that isn't pushed, isn't
  clean, or doesn't contain `PROD_COMMIT` (Railway variable: the commit it last deployed), so a deploy can never roll a fix back.
- **New work**: branch from `production`, test, merge back into `production`, push, deploy. Never `railway up` / `vercel --prod` from a
  feature branch or another worktree: that is how the 11-30 Vortex work would have undone the hippo fix.
- Rolling back on purpose: deploy an older commit by hand (owner's decision), then reset `PROD_COMMIT` to it.
- Switches (Railway variables): TERMINAL_TG_NEWS_RULES / TERMINAL_X_NEWS_RULES (financial relevance, live), TERMINAL_MARKET_FIRST (market lane,
  preview), TERMINAL_EDITOR (AI editor, shadow), ND_APPROVED_RETRACTIONS (owner-approved deletions through Corrections).
