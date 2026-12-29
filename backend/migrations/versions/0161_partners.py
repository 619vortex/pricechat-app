"""Affiliate partners (owner, 2026-12-27): Surfshark as the first official partner, Hyperliquid alongside, ready for more. Additive.

Tables pt_partners, pt_offers (seeded), pt_clicks, pt_conversions, pt_announcements, pt_promo_posts; two member columns
(partner_thanks: opt-in to being thanked by name, default off; partner_token: opaque id used only while opted in).

Revision ID: 0161_partners
Revises: 0160_group_captcha_off
"""

from collections.abc import Sequence
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision: str = '0161_partners'
down_revision: str | None = '0160_group_captcha_off'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "pt_partners",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("slug", sa.String(32), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("allowed_hosts", sa.String(255), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_pt_partners"),
        sa.UniqueConstraint("slug", name="uq_pt_partners_slug"),
    )
    op.create_table(
        "pt_offers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("partner_id", sa.Integer(), nullable=False),
        sa.Column("slug", sa.String(32), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("blurb", sa.String(255), nullable=False, server_default=""),
        sa.Column("url", sa.String(500), nullable=False, server_default=""),
        sa.Column("use_referral_setting", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("tracking", sa.String(16), nullable=False, server_default="none"),
        sa.Column("provider_offer_id", sa.String(32)),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_pt_offers"),
        sa.ForeignKeyConstraint(["partner_id"], ["pt_partners.id"], name="fk_pt_offers_partner_id_pt_partners", ondelete="CASCADE"),
        sa.UniqueConstraint("slug", name="uq_pt_offers_slug"),
    )
    op.create_table(
        "pt_clicks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("at", TS, nullable=False),
        sa.Column("offer_id", sa.Integer(), nullable=False),
        sa.Column("placement", sa.String(32), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("click_id", sa.String(24), nullable=False),
        sa.Column("token", sa.String(24)),
        sa.PrimaryKeyConstraint("id", name="pk_pt_clicks"),
        sa.ForeignKeyConstraint(["offer_id"], ["pt_offers.id"], name="fk_pt_clicks_offer_id_pt_offers", ondelete="CASCADE"),
        sa.UniqueConstraint("click_id", name="uq_pt_clicks_click_id"),
    )
    op.create_index("ix_pt_clicks_at", "pt_clicks", ["at"])
    op.create_index("ix_pt_clicks_offer_at", "pt_clicks", ["offer_id", "at"])
    op.create_table(
        "pt_conversions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("partner_id", sa.Integer(), nullable=False),
        sa.Column("offer_id", sa.Integer()),
        sa.Column("provider_id", sa.String(64), nullable=False),
        sa.Column("provider_offer_id", sa.String(32)),
        sa.Column("offer_name", sa.String(128)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("payout", sa.Float()),
        sa.Column("sale_amount", sa.Float()),
        sa.Column("currency", sa.String(8)),
        sa.Column("placement", sa.String(32)),
        sa.Column("token", sa.String(24)),
        sa.Column("click_id", sa.String(64)),
        sa.Column("converted_at", TS),
        sa.Column("first_seen_at", TS, nullable=False),
        sa.Column("status_changed_at", TS, nullable=False),
        sa.Column("history", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_pt_conversions"),
        sa.ForeignKeyConstraint(["partner_id"], ["pt_partners.id"], name="fk_pt_conversions_partner_id_pt_partners", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["offer_id"], ["pt_offers.id"], name="fk_pt_conversions_offer_id_pt_offers", ondelete="SET NULL"),
        sa.UniqueConstraint("partner_id", "provider_id", name="uq_pt_conversions_partner_provider"),
    )
    op.create_index("ix_pt_conversions_at", "pt_conversions", ["converted_at"])
    op.create_table(
        "pt_announcements",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("conversion_id", sa.Integer(), nullable=False),
        sa.Column("at", TS, nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("named", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("message_id", sa.BigInteger()),
        sa.PrimaryKeyConstraint("id", name="pk_pt_announcements"),
        sa.ForeignKeyConstraint(["conversion_id"], ["pt_conversions.id"], name="fk_pt_announcements_conversion_id_pt_conversions",
                                ondelete="CASCADE"),
        sa.UniqueConstraint("conversion_id", "mode", name="uq_pt_announcements_conversion_mode"),
    )
    op.create_table(
        "pt_promo_posts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("variant", sa.String(32), nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("chat_id", sa.String(64), nullable=False),
        sa.Column("message_id", sa.BigInteger()),
        sa.Column("sent_at", TS, nullable=False),
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("unpinned_at", TS),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.PrimaryKeyConstraint("id", name="pk_pt_promo_posts"),
    )
    op.create_index("ix_pt_promo_posts_sent", "pt_promo_posts", ["sent_at"])
    with op.batch_alter_table("members") as b:
        b.add_column(sa.Column("partner_thanks", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("partner_token", sa.String(24)))
    op.create_index("ix_members_partner_token", "members", ["partner_token"], unique=True)

    now = datetime.now(timezone.utc)
    partners = sa.table("pt_partners", sa.column("id", sa.Integer), sa.column("slug", sa.String), sa.column("name", sa.String),
                        sa.column("provider", sa.String), sa.column("allowed_hosts", sa.String), sa.column("enabled", sa.Boolean),
                        sa.column("sort", sa.Integer), sa.column("created_at", TS), sa.column("updated_at", TS))
    offers = sa.table("pt_offers", sa.column("partner_id", sa.Integer), sa.column("slug", sa.String), sa.column("name", sa.String),
                      sa.column("blurb", sa.String), sa.column("url", sa.String), sa.column("use_referral_setting", sa.Boolean),
                      sa.column("tracking", sa.String), sa.column("provider_offer_id", sa.String), sa.column("enabled", sa.Boolean),
                      sa.column("sort", sa.Integer), sa.column("created_at", TS), sa.column("updated_at", TS))
    op.bulk_insert(partners, [
        {"id": 1, "slug": "surfshark", "name": "Surfshark", "provider": "tune", "allowed_hosts": "get.surfshark.net,surfshark.com",
         "enabled": True, "sort": 0, "created_at": now, "updated_at": now},
        {"id": 2, "slug": "hyperliquid", "name": "Hyperliquid", "provider": "hyperliquid", "allowed_hosts": "app.hyperliquid.xyz",
         "enabled": True, "sort": 1, "created_at": now, "updated_at": now},
    ])
    op.bulk_insert(offers, [
        {"partner_id": 1, "slug": "surfshark-vpn", "name": "Surfshark VPN", "blurb": "A VPN for your phone, laptop and more, from Surfshark.",
         "url": "https://get.surfshark.net/SH5wL", "use_referral_setting": False, "tracking": "none", "provider_offer_id": None,
         "enabled": True, "sort": 0, "created_at": now, "updated_at": now},
        {"partner_id": 1, "slug": "surfshark-antiscam", "name": "Surfshark Anti-Scam",
         "blurb": "Helps flag scam websites and suspicious links before you open them.",
         "url": "https://get.surfshark.net/aff_c?offer_id=2069&aff_id=50293", "use_referral_setting": False, "tracking": "tune",
         "provider_offer_id": "2069", "enabled": True, "sort": 1, "created_at": now, "updated_at": now},
        {"partner_id": 2, "slug": "hyperliquid", "name": "Hyperliquid", "blurb": "Trade perps on Hyperliquid: our code takes 4% off your fees.",
         "url": "", "use_referral_setting": True, "tracking": "none", "provider_offer_id": None,
         "enabled": True, "sort": 2, "created_at": now, "updated_at": now},
    ])


def downgrade() -> None:
    op.drop_index("ix_members_partner_token", table_name="members")
    with op.batch_alter_table("members") as b:
        b.drop_column("partner_token")
        b.drop_column("partner_thanks")
    op.drop_index("ix_pt_promo_posts_sent", table_name="pt_promo_posts")
    op.drop_table("pt_promo_posts")
    op.drop_table("pt_announcements")
    op.drop_index("ix_pt_conversions_at", table_name="pt_conversions")
    op.drop_table("pt_conversions")
    op.drop_index("ix_pt_clicks_offer_at", table_name="pt_clicks")
    op.drop_index("ix_pt_clicks_at", table_name="pt_clicks")
    op.drop_table("pt_clicks")
    op.drop_table("pt_offers")
    op.drop_table("pt_partners")
