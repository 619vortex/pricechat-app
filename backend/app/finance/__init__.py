"""Admin › Finance (owner, 2026-12-02): every running cost and the project's wallets in one place.

    service.py   cost items (owner-managed, seeded once from the repo's own records), tracked wallets, the summary
    readings.py  automatic READ-ONLY readings: Hetzner, Railway, Vercel, Solana balances, prices, AI and X spend, revenue

Nothing in Finance moves money, signs anything or stores a private key. Provider tokens stay in env vars and are never returned."""
