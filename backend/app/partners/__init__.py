"""Affiliate partners (owner, 2026-12-27): Surfshark as Price Chat's first official partner, Hyperliquid beside it, reusable for more.

  registry   partners and offers (pt_partners / pt_offers), the owner's settings (ex_settings "partners.*"), tracked links
  clicks     /api/go/{offer}: count a click (nothing personal), 302 to the offer on an allow-listed host with tracking params
  providers  where conversions come from: tune (any TUNE / HasOffers network, Surfshark's), hyperliquid (the existing snapshots)
  sync       the hourly partners.sync job: provider -> pt_conversions (status history), then announce
  announce   the thank-you in the community group for a confirmed partner sign-up (anonymous unless the member opted in)
  promo      the partners.promo job: a rotating support message every 12 hours in the community group, pinned silently
  welcome    the welcome after a new member passes the captcha (batched, auto-deleted)
  stats      Admin › Partners numbers and the executive report line. A number the partner doesn't report is None, never 0.

Nothing here ever posts to the news channel. Every Telegram send respects PARTNERS_TELEGRAM_MODE / PARTNERS_WELCOME_MODE (default off).
"""
