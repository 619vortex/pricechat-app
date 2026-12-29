"""Vortex AI brand (owner, 2026-12-20): the Kiwi names seeded into rows become the new ones.

Ranks, XP rules, badges, entitlements, rank rewards and Finance items are inserted once by the app and then belong to the dashboard, so
new defaults in code never reach an existing database. Each row here is renamed only where it still holds exactly the old default; text
someone edited in the dashboard is left alone. Keys (rank, badge, entitlement, seed) never change. Data only: no table or column changes.
downgrade() puts the old words back, with the same rule.

Revision ID: 0157_vortex_ai_brand
Revises: 0156_investigations
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0157_vortex_ai_brand'
down_revision: str | None = '0156_investigations'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, key column, key, column, old default, new default)
RENAMES: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("ranks", "key", "egg", "description",
     "Every Kiwi starts here.",
     "Everyone starts here."),
    ("ranks", "key", "chick", "name",
     "Kiwi Chick",
     "Newcomer"),
    ("ranks", "key", "kiwi", "name",
     "Kiwi",
     "Member"),
    ("ranks", "key", "scout", "name",
     "Scout Kiwi",
     "Scout"),
    ("ranks", "key", "warrior", "name",
     "Warrior Kiwi",
     "Warrior"),
    ("ranks", "key", "knight", "name",
     "Knight Kiwi",
     "Knight"),
    ("ranks", "key", "royal", "name",
     "Royal Kiwi",
     "Royal"),
    ("ranks", "key", "golden", "name",
     "Golden Kiwi",
     "Golden"),
    ("ranks", "key", "legend", "name",
     "Kiwi Legend",
     "Legend"),
    ("ranks", "key", "mythic", "name",
     "Mythic Kiwi",
     "Mythic"),
    ("ranks", "key", "mythic", "description",
     "The rarest Kiwi of all.",
     "The rarest rank of all."),
    ("xp_rules", "event_type", "website.x_post_read", "description",
     "Reading one of Price Chat's X posts in your Kiwi Passport (on screen for a few seconds). Once per post, at most 10 a day. Likes, reposts and replies on X never earn XP: X doesn't allow rewards for them.",
     "Reading one of Price Chat's X posts in your Price Chat Passport (on screen for a few seconds). Once per post, at most 10 a day. Likes, reposts and replies on X never earn XP: X doesn't allow rewards for them."),
    ("xp_rules", "event_type", "referral.qualified", "description",
     "When someone you invited creates their Kiwi Passport and then completes a first verified action (by default: connecting X or Telegram, or taking part in the Price Chat Telegram). Opening your link earns nothing; inviting yourself never counts; each person counts once.",
     "When someone you invited creates their Price Chat Passport and then completes a first verified action (by default: connecting X or Telegram, or taking part in the Price Chat Telegram). Opening your link earns nothing; inviting yourself never counts; each person counts once."),
    ("badges", "key", "kiwi_recruiter", "name",
     "Kiwi Recruiter",
     "Recruiter"),
    ("badges", "key", "kiwi_ambassador", "name",
     "Kiwi Ambassador",
     "Ambassador"),
    ("badges", "key", "early_kiwi", "name",
     "Early Kiwi",
     "Early Member"),
    ("entitlements", "key", "profile_cosmetic", "description",
     "A special finish on your Kiwi Passport.",
     "A special finish on your Price Chat Passport."),
    ("entitlements", "key", "vip_access", "description",
     "Golden Kiwi perks: VIP Telegram, early content, events. Not active yet; nothing is created automatically.",
     "Golden perks: VIP Telegram, early content, events. Not active yet; nothing is created automatically."),
    ("entitlements", "key", "kiwi_vpn", "name",
     "Kiwi VPN",
     "Vortex VPN"),
    ("entitlements", "key", "kiwi_vpn", "description",
     "A private WireGuard VPN (up to 3 devices). Free for Royal Kiwis and above.",
     "A private WireGuard VPN (up to 3 devices). Free for Royal members and above."),
    ("badges", "key", "pred_sharp_kiwi", "name",
     "Sharp Kiwi",
     "Sharp Caller"),
    ("badges", "key", "pred_oracle_kiwi", "name",
     "Oracle Kiwi",
     "Oracle"),
    ("rank_rewards", "rank_key", "egg", "title",
     "Your Kiwi journey starts here",
     "Your Price Chat journey starts here"),
    ("rank_rewards", "rank_key", "egg", "description",
     "Hatch your Kiwi to unlock your first exclusive content.",
     "Reach Newcomer to unlock your first exclusive content."),
    ("rank_rewards", "rank_key", "chick", "description",
     "Exclusive beginner lessons from Price Chat: videos and guides, only for Kiwi Chicks and above.",
     "Exclusive beginner lessons from Price Chat: videos and guides, only for Newcomers and above."),
    ("rank_rewards", "rank_key", "scout", "title",
     "UNLOCK EARN — Your Kiwi Trading Bot",
     "UNLOCK EARN — Your Price Chat Trading Bot"),
    ("rank_rewards", "rank_key", "scout", "description",
     "Earn opens: the Kiwi trading bot onboarding and connecting your Hyperliquid API wallet. Paper trading first; live trading keeps every existing safeguard.",
     "Earn opens: the Price Chat trading bot onboarding and connecting your Hyperliquid API wallet. Paper trading first; live trading keeps every existing safeguard."),
    ("rank_rewards", "rank_key", "warrior", "title",
     "VORTEX REALM",
     "PRICE CHAT REALM"),
    ("rank_rewards", "rank_key", "knight", "description",
     "A one-time trading reward for Knight Kiwis with a verified Hyperliquid account. Reviewed by the Price Chat team.",
     "A one-time trading reward for Knight members with a verified Hyperliquid account. Reviewed by the Price Chat team."),
    ("fin_costs", "seed_key", "github", "notes",
     "Private repos 619vortex/pricechat-app and 619vortex/KIWIVPN (Actions: CI, Kiwi Windows builds).",
     "Private repos 619vortex/pricechat-app and 619vortex/KIWIVPN (Actions: CI, Vortex VPN Windows builds)."),
    ("fin_costs", "seed_key", "apple", "notes",
     "Kiwi VPN iPhone app (ios-client). Set the amount and the renewal date.",
     "Vortex VPN iPhone app (ios-client). Set the amount and the renewal date."),
    ("fin_costs", "seed_key", "google_play", "notes",
     "Kiwi VPN Android app (android-client).",
     "Vortex VPN Android app (android-client)."),
    ("fin_costs", "seed_key", "chrome_store", "notes",
     "Kiwi VPN Chrome extension listing.",
     "Vortex VPN Chrome extension listing."),
    ("fin_costs", "seed_key", "sslcom", "notes",
     "Signs the Kiwi VPN Windows installer (windows-client/docs/SIGNING.md). Check the plan's monthly signing limit.",
     "Signs the Vortex VPN Windows installer (windows-client/docs/SIGNING.md). Check the plan's monthly signing limit."),
    ("fin_costs", "seed_key", "nowpayments", "vendor",
     "NOWPayments (Kiwi crypto payments)",
     "NOWPayments (Vortex VPN crypto payments)"),
    ("fin_costs", "seed_key", "nowpayments", "notes",
     "Fees on Kiwi VPN crypto payments. Payments are still in test mode.",
     "Fees on Vortex VPN crypto payments. Payments are still in test mode."),
    ("fin_costs", "seed_key", "stripe", "vendor",
     "Stripe (Kiwi card payments)",
     "Stripe (Vortex VPN card payments)"),
    ("fin_costs", "seed_key", "stripe", "notes",
     "Fees on Kiwi VPN card payments, if Stripe is switched on.",
     "Fees on Vortex VPN card payments, if Stripe is switched on."),
)
# one note shared by every predictions.* rule
NOTE_OLD = "Predictor XP: never counts towards the Kiwi rank or any reward with money value."
NOTE_NEW = "Predictor XP: never counts towards the Price Chat rank or any reward with money value."


def _swap(back: bool) -> None:
    conn = op.get_bind()
    for table, key_col, key, col, old, new in RENAMES:
        t = sa.table(table, sa.column(key_col), sa.column(col))
        a, b = (new, old) if back else (old, new)
        conn.execute(sa.update(t).where(t.c[key_col] == key, t.c[col] == a).values({col: b}))
    rules = sa.table("xp_rules", sa.column("event_type"), sa.column("availability_note"))
    a, b = (NOTE_NEW, NOTE_OLD) if back else (NOTE_OLD, NOTE_NEW)
    conn.execute(sa.update(rules).where(rules.c.event_type.like("predictions.%"), rules.c.availability_note == a).values(availability_note=b))


def upgrade() -> None:
    _swap(back=False)


def downgrade() -> None:
    _swap(back=True)
