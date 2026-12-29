# Price Chat Growth Center (measurement only)

Owner-approved 2026-11-28; this measurement-only build approved 2026-12-07. Built on production (140a973) from the Growth Center
branch (25f6eb6 + 87df864) without Passport 2.0 or Community Intelligence. Behind `GROWTH_CENTER_MODE` (`off` by default).

## Measurement only: what it never does

- It never posts, replies, DMs, nudges, welcomes or publishes a digest. The original branch's one-time Passport nudge, welcome
  reply and weekly digest are **removed**, with their switches (`GROWTH_NUDGE_MODE`, `GROWTH_WELCOME_MODE`, `GROWTH_DIGEST_MODE` no
  longer exist) and their tables. There is no setting that can turn a send on.
- `app/growth_center` contains no Telegram send, reply, edit, delete or pin call. `tests/test_growth_center.py` checks this
  structurally (the source files) and by running the whole feature (job, listener, dashboard, lessons, links) against a fake bot
  that records every call: zero sends; the only calls are `createChatInviteLink` (on the admin's button), `getMe` and
  `getChatMember` (the permissions card).
- The hourly job gets no Telegram client at all.
- Nothing changes XP, ranks, rewards or money. No paid API. No AI: group messages are only counted (who posted on which day), never
  read for meaning (production rule since 2026-12-03).

## What it does

- **Joins and leaves of @thepricechat** are recorded from the updates the bot already receives (`gc_joins`), with the invite link
  Telegram names on each join.
- **Named invite links, one per source** (`rules.SOURCES`). Created only when an admin clicks **Create links** in the dashboard
  (never at startup, never by the job). One live link per source; Revoke is there too.
- **Per-source table**: link (copyable), joined, still members, posted at least once, active on 3+ days within their first 14,
  linked a Passport, still active at day 30 ("not yet" when nobody from that source is old enough). Definitions live in
  `rules.DEFINITIONS` and are shown under the table.
- **Headline**: acquired members (named links + "No named link"), active members (7 days), Telegram → Passport (30 days), 7-day
  return. No raw message totals or other vanity counters.
- **First-party website visits** (`POST /api/members/v`): no cookie, no third-party script, no IP stored (a daily salted key whose
  salt is deleted after a day); Do Not Track and Global Privacy Control honoured. A new Passport is attributed to its visit's source.
- **Lessons** (below).
- **Conversion on Passport linking**: when a Telegram account is linked (`members.service.link_identity`), its recorded joins get
  `linked_at` (never raises; nothing while off). Accounts linked earlier are found through `linked_identities` too.

## Sources and where each link goes

| Source | Key | Where the link goes | Who puts it there |
|---|---|---|---|
| Terminal (news channel) | `terminal` | @Pricechatupdates description and posts that invite people | the owner pastes it |
| Telegram Ads | `tg_ads` | destination link of Telegram Ads campaigns | the owner pastes it |
| X | `x` | X bio and X posts | the owner pastes it |
| Website | `website` | the website's Telegram buttons | automatic, once the link exists (`website.py` `_with_join`) |
| Market Battles | `battles` | battle posts | hook ready, not wired (battles are frozen) |
| GUMMY | `gummy` | GUMMY bot messages | hook ready, not wired |
| BAKED | `baked` | BAKED bot messages | hook ready, not wired |
| Referrals | `referral` | member referral pages / share text | hook ready, not wired |
| No named link | `unattributed` | joins without one of our links | — |

**The hook**: `from app.growth_center import service as gc; gc.link_for(db, "battles")` returns the live link, or `None` while
`GROWTH_CENTER_MODE` is off or no link was created. It never raises. Where it would go (not changed in this build):

- Market Battles: `app/predictions/telegram.py` `battle_caption()` (the battle post's text), e.g. a "Join the chat" line with
  `gc.link_for(db, "battles") or "https://t.me/thepricechat"`. Only once the owner unfreezes battles development.
- GUMMY / BAKED: where the games point people at the group: `app/gummy_game/characters.py` (`home`, "t.me/thepricechat"),
  `app/gummy_game/service.py` (the "only in the group" reply and `play_url`). Use `link_for(db, "gummy")` / `link_for(db, "baked")`
  with the current link as the fallback.
- Referrals: the member referral share text/page (app/members referral code), with `link_for(db, "referral")`.

## Lessons

`gc_lessons`, `app/growth_center/lessons.py`. Deterministic rules over first-party data (no LLM). Each lesson has a plain statement
with its numbers, the sample size of every group, the period, a suggested action, the metric that will judge it, and a status:
`proposed | applied | improved | no_change | worse | insufficient_data`.

Generators (each runs over the last 56 days; a lesson appears only when every group compared has at least **20 people**):

1. **Best source** by joiners active on 3+ of their first 14 days (needs 2+ named sources with 20+ matured joiners and a 10-point
   gap). Judged by the same share over all joiners.
2. **Worst source**, same comparison. Judged on that source's joiners.
3. **Joins but no Passport**: a source (or "No named link") with 20+ joiners, none linked within 14 days. Judged by that source's
   join → Passport (14 days).
4. **7-day return trend**: last complete week of first-time posters against the week before (20+ each, 5-point change).
5. **First-message timing**: joiners who post within 24 h of joining against those who post later, by return within 7 days of
   that first message (20+ each, fast group 10+ points higher). Judged by the share of joiners posting within 24 h.

A still-proposed lesson is refreshed every hour and withdrawn when the data no longer supports it. A dismissed one stays away for
30 days. Applied lessons and verdicts are never rewritten by the generators.

**Verdict**: the admin clicks "I applied this" (`applied_at`). Baseline = the metric over the 28 days before `applied_at`; after =
the 28 days after, counted once those people had the time the metric needs (e.g. 14 days for "active"). Fewer than 20 people on
either side → `insufficient_data`. Otherwise a two-proportion z-test: `improved` / `worse` only beyond 1.96 (two-sided 95%), else
`no_change`. All thresholds are in `rules.py`.

## Routes

- `POST /api/members/v` (public): a page view. 204 always.
- Owner login: `GET /api/growth-center/overview?period=30|90|0`, `GET /api/growth-center/permissions`, `POST /api/growth-center/links`
  (`{}` = every missing source, or `{"source": "x"}`), `DELETE /api/growth-center/links/{id}`, `GET /api/growth-center/lessons`,
  `POST /api/growth-center/lessons/refresh`, `POST /api/growth-center/lessons/{id}/applied`, `POST /api/growth-center/lessons/{id}/dismiss`.
- All answer 404 while `GROWTH_CENTER_MODE=off` (the visit counter answers 204 and records nothing).

## Telegram bot permissions (@CryptoPriceChatBot in @thepricechat)

| Permission | Needed for |
|---|---|
| Administrator | join and leave updates (`chat_member`) only go to admins (already: the bot moderates) |
| Invite users via link | creating the named links (worker invite links already use it) |
| Read all group messages | counting who posts on which day (already: the Telegram feed) |

The dashboard checks these live ("Bot permissions" card).

## Deploy (owner's go-ahead)

1. Deploy (migration `0150_growth_center`, after `0149_gg_activity`; additive: 7 new tables).
2. Railway: `GROWTH_CENTER_MODE=on`, and **append `growth_center.` to `SCHEDULER_ONLY_JOBS`** (prod runs only the listed jobs; the
   job `growth_center.tick` is registered only when the mode is on).
3. Admin › Community › Growth Center: check the permissions card, click **Create links**, then paste the Terminal, X and Telegram Ads
   links where the table says. The website switches by itself.

Rollback: `GROWTH_CENTER_MODE=off` (instant: nothing is recorded, the routes answer 404, the website's Telegram buttons return to the
saved link, `link_for` returns None).

## Tests

- `backend/tests/test_growth_center.py`
- `frontend/src/pages/GrowthCenter.test.tsx`
