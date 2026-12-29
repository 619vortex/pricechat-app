# Kiwi Reconnect

Owner request, 2026-12-01: twice a day, tag one quiet member of @thepricechat in the group with a natural, personalised question, to bring them back into the conversation.

**Status:** built and tested on `owner/feat/kiwi-reconnect`. Not deployed. Off by default.

## What it does

- **Schedule.** At most two tags a day, at random times inside the owner's windows. The default windows are 11:00–14:00 and 18:00–22:00 Dubai time.
  - The times are drawn once a day and kept in `kr_settings.state`.
  - A slot missed by more than 2 hours (for example, the service was down) is skipped. It is never posted late or in a burst.
- **Who can be picked.** One member, at random, from everyone who:
  - wrote at least 3 public messages in the group (`min_messages`);
  - has written nothing for 14 days or more (`inactive_days`), but less than 180 days (`max_inactive_days`; after that they have most likely gone);
  - is still in the group. The bot remembers who left, was removed or became an admin from Telegram's `chat_member` updates, and checks `getChatMember` again right before tagging;
  - is not a bot, an admin, the group posting as itself, or someone with an uncleared group-rule strike;
  - has not opted out;
  - was not tagged in the last 60 days (`cooldown_days`; the admin panel refuses anything lower).
- **The question.** Taken from reviewed templates in `app/community/reconnect.py` (`TEMPLATES`), picked at random, never the same template as the last three tags.
  - If the member talked about a coin at least twice (BTC, ETH, SOL, gold…), the question is about that coin.
  - Otherwise, if they talked about a topic at least twice (staking, airdrops, ETFs, the Fed…), it is about that topic.
  - Otherwise it is a general markets question.
  - Only their own public messages in the group are read. They are never quoted, and nothing personal is inferred.
  - The question never mentions that they have been quiet. A test checks every template for phrases like "miss you" or "where have you been".
  - The tag is a mention link (`tg://user?id=`), so it works without a @username. Names are HTML-escaped.
- **Opting out.**
  - A **🔕 Don't tag me** button under every tag. Only the person tagged can press it; anyone else gets a notice.
  - `/reconnect_off` anywhere (in the group or in a private chat), and `/reconnect_on` to undo it.
  - The admin panel's opt-out box.
  - Opting out is permanent until it is undone, and opt-out commands are answered even while the feature is off.
- **No private messages, ever, and no follow-up** when someone doesn't answer.
- **Tracking, for 7 days after each tag:**
  - did the member write again;
  - was it a reply to the tag;
  - how many messages they wrote;
  - did they "return" (`return_messages`, default 3, or more messages);
  - did they opt out.
  - After 7 days the record is final.

## Modes

`KIWI_RECONNECT_MODE` is a Railway variable:

| Mode | What happens |
|---|---|
| `off` (default) | The job `community.reconnect` isn't registered. Nothing runs. Only the opt-out commands answer. |
| `shadow` | Picks and drafts tags at the real slot times and tracks those members for 7 days. Posts nothing. Reads `getChatMember` only. The shadow picks are the **baseline**: how many quiet members come back without a tag. |
| `live` | Posts the tag in the community group. |

**Pause** in the admin panel stops new tags in any mode; tracking continues.

## Admin

**Admin › Community › Kiwi Reconnect** (`/reconnect`, owner login):
- the mode and today's slots;
- reactivation statistics, live against the shadow baseline;
- settings: windows, timezone, thresholds and pause;
- "Show 3 examples": who is eligible now and the question each would get (nothing is posted);
- the full history with what happened after each tag;
- the opt-out list, with a box to opt someone out or back in.

**API** (all admin-only, because they sit outside `/api/members/`):
- `GET /api/reconnect`
- `PUT /api/reconnect/settings`
- `POST /api/reconnect/optout`
- `GET /api/reconnect/preview`

## Data

Migration `0140_kiwi_reconnect` is additive only. It creates four tables:
- `kr_settings`: one row;
- `kr_optouts`;
- `kr_member_status`;
- `kr_tags`.

Numbering:
- It is 0138 because 0131–0139 are reserved for the Intelligence Radar branch (radar 0131–0136, Research Desk and quality work 0137–0139).
- On this branch it revises `0130_terminal_findings`. **It may need renumbering when the release candidate is assembled.** If the radar ships first, set `down_revision` to the radar branch's last revision.

## Code

- `app/community/reconnect.py`: the logic.
- `app/models/reconnect.py`: the tables.
- `app/api/routes/reconnect.py`: the admin API.
- Hooks in `app/telegram/ingestion.py`: the commands, the button and `chat_member` updates.
- The job in `app/jobs.py`, every 5 minutes.
- The setting in `app/config/settings.py`.
- Frontend: `frontend/src/pages/ReconnectAdmin.tsx`.
- Tests: `backend/tests/test_kiwi_reconnect_20261201.py` (11, including one through the real bot update loop with the fake Telegram) and `frontend/src/pages/ReconnectAdmin.test.tsx`.

## Deploying (owner's decision)

1. Merge after the release candidate is assembled, with the migration renumbered if needed. Deploy with `KIWI_RECONNECT_MODE` unset (off). Check that `/reconnect` loads.
2. Review the wording in `TEMPLATES`, and the examples from "Show 3 examples".
3. Set `KIWI_RECONNECT_MODE=shadow` for a week. That gives the baseline, and the history shows exactly who would have been tagged and with what question.
4. Set `KIWI_RECONNECT_MODE=live`.

The bot must stay an admin of the group to receive `chat_member` updates. It already is, for the group rules.

## Rollback

- Set `KIWI_RECONNECT_MODE=off`, or press Pause. That takes effect at once (the variable needs a restart).
- The tables are additive. Leaving them in place is harmless; `downgrade()` drops them.
- Removing the hooks needs a code rollback. With the mode off they only answer `/reconnect_off` and `/reconnect_on`, and record membership changes.


**Release candidate 2026-12-01:** the migration is `0138_kiwi_reconnect`, after `0137_radar_research` (branch owner/release/rc-2026-12-01).
