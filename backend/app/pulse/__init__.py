"""Telegram Pulse (owner, 2026-12-03): measure our own announcement channel, and find significant trends worth a post there.

First stage, owner-approved:
- own-channel measurement (app/pulse/metrics): subscribers hourly, reaction counts on our posts (Bot API message_reaction_count), views
  and forwards of our own posts through the Telethon account (PULSE_OWN_VIEWS, off until the owner's terms check), snapshots at about
  1 h / 6 h / 24 h / 72 h, lanes compared;
- candidates (app/pulse/engine): Trending Topics, Radar early themes, News Desk events the Terminal's relevance filters skipped and the
  owner's manual submissions, each through scope (app/pulse/scope), verification (app/pulse/verify), our own draft and every existing
  accuracy gate (app/pulse/draft) and an adaptive publication limit (app/pulse/limits);
- PULSE_MODE off | shadow (computes and records what WOULD be published, never sends) | approval (queues each draft for the owner; only
  the owner's explicit approval sends it, through the existing Telegram lane send path). There is no automatic mode in this stage.
Other channels' engagement is NOT collected (app/pulse/signals is an inert placeholder until the owner's terms check).
"""
