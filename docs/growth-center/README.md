# Price Chat Growth Center

Owner-approved 2026-11-28. Built behind `GROWTH_CENTER_MODE` (`off` by default) on top of Community Intelligence and Passport 2.0.
Nothing ships before the growth experiment ends on 4 December 2026, and only with the owner's go-ahead. The X experiment is not
touched: nothing here posts to X or changes the Originals queue.

## What it does

- **Admin › Community › Growth Center**: one page with the priority first (Telegram members becoming Passport members), daily active
  people, joins, first messages, Predictions voters, referrals and website visitors, the 7-day return with weekly cohorts, the
  community funnel, each channel's own numbers (X, YouTube, website, Telegram) and where people come from.
- **Named invite links**: one per source (YouTube, X, website, News channel, Passport, referrals). Telegram names the link on every
  join, so joins are attributed. The website's Telegram buttons switch to the "website" link automatically once it exists.
- **Joins and leaves of @thepricechat** are recorded from the updates the bot already receives (`gc_joins`).
- **Website visits, first party**: `POST /api/members/v` from the public site. No cookie, no third-party script, no IP address
  stored. A visitor is a salted hash per device per day whose salt is deleted after a day. Do Not Track and Global Privacy
  Control are honoured in the browser and on the server. A new Passport is attributed to its first visit's source.
- **One-time Passport nudge** (`GROWTH_NUDGE_MODE`): for unlinked people active on 3+ different days in the last 14 who just
  posted. A quiet reply to their own message, in the group, with a "Get my free Passport" button. It deletes itself after 10
  minutes and goes to each person once, ever.
- **Optional welcome** (`GROWTH_WELCOME_MODE`): the same kind of quiet, self-deleting reply to someone's first-ever message.
- **Weekly digest** (`GROWTH_DIGEST_MODE`): last week in numbers, the Predictions board (people already on it publicly) and one
  Passport link. In `draft` the owner posts it from the dashboard; in `live` it posts on Mondays at 14:00 UTC.

## Definitions (kept apart on purpose)

| Number | Meaning |
|---|---|
| Daily active people | Posted in @thepricechat, voted in Predictions or caused a Passport XP event that day. A linked Telegram account and its Passport are one person. |
| 7-day return | Of people whose first message was on a day at least 8 days ago, the share who posted again within 7 days. Incomplete weeks show "not yet". |
| Lifetime one-day share | Of everyone who ever posted, the share who posted on one day only. A lifetime number, never called retention. |
| Telegram → Passport | Of people who posted in the period, the share whose Telegram is linked to a Passport. |
| X | Impressions, profile visits and link clicks of our own posts (X's counts). Rates are within X only. |
| YouTube | Views and subscribers only. YouTube does not report clicks, so no click rate is shown; joins come from the YouTube link. |
| Website | Visitors and Passports created, from our own counter. |

## Pending XP: what the nudge may say

Telegram messages earn XP only after the account is linked (`app/members/verified.py`: messages since `verified_at`). An unlinked
member has no pending Telegram XP, so the nudge promises none. The only real pending XP is Predictor XP from Predictions calls,
which waits for a Passport; the nudge names it when there is some. Crediting past Telegram activity on linking would change XP
balances and ranks (which unlock money-value rewards), so it is not built and needs the owner's separate approval.

## Limits and guardrails

- Never a private message from these features. Only replies in @thepricechat, with the notification sound off.
- At most 4 bot replies an hour and 20 a day for the whole group (nudges and welcomes together), one per run.
- Never to admins, never to anyone with a moderation strike in the last 7 days. If the admin list can't be read, nobody is nudged.
- Each person gets a nudge once and a welcome once, ever. Dry mode logs who would get one and sends nothing; going live then sends
  the real one to those people first.
- Nothing here changes XP, ranks, rewards or money.

## Telegram bot permissions (@CryptoPriceChatBot in @thepricechat)

| Permission | Needed for | Required |
|---|---|---|
| Administrator in @thepricechat | Telegram only sends join and leave updates (`chat_member`) to admins | yes (already: the bot moderates) |
| Invite users via link (`can_invite_users`) | creating and revoking the named invite links | yes (worker invite links already used it) |
| Read all group messages (admin, or privacy mode off in BotFather) | seeing first messages and who is active | yes (already: the Telegram feed) |
| Delete messages | not needed for the bot's own replies; it already has it for moderation | no |
| Pin messages | only if you want the digest pinned (not built; off) | no |

The dashboard checks these live with Telegram ("Bot permissions" card) once deployed.

## Tests

- `backend/tests/test_growth_center.py`: 16 tests.
- `frontend/src/pages/GrowthCenter.test.tsx`: 4 tests.
- End to end on a copy of the production database (27 November, clock set to the snapshot): 22 checks passed. They cover the real
  numbers (4.0% of 346 monthly posters have a Passport, 57 eligible, 7-day return 43.5%, lifetime one-day 50.4%, X rates within X),
  dry and live nudges with a fake bot (one quiet group reply, never twice, deleted after 10 minutes, never a DM), conversion on
  linking, attribution of a YouTube-link join and of a new Passport's visit source, the digest, and no XP or rank changes.

## Deploy (after 4 December, with the owner's go-ahead; Passport 2.0, then Community Intelligence, then this)

1. Deploy the branch (migration 0128 is additive).
2. Railway: `GROWTH_CENTER_MODE=on`, `GROWTH_NUDGE_MODE=dry`, `GROWTH_WELCOME_MODE=off`, `GROWTH_DIGEST_MODE=draft`; append
   `growth_center.` to `SCHEDULER_ONLY_JOBS`.
3. Open the dashboard, check the permissions card, create the named links and put them in YouTube, the X bio and the News channel.
4. After a few days of the dry log, the owner switches `GROWTH_NUDGE_MODE=live` (and the welcome, if wanted).

Rollback: `GROWTH_CENTER_MODE=off` (instant: nothing is recorded, the bot sends nothing, the routes answer 404 and the website's
Telegram buttons return to the saved link).
