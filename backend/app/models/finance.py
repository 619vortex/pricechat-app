"""Admin › Finance (owner, 2026-12-02): the running costs and the project's crypto wallets in one place. See app/finance.

Nothing here moves money or holds a key: a cost item is what the owner pays somewhere else, a wallet is a public address read from
Solana's public RPC."""

from datetime import date

from sqlalchemy import Date, Float, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin


class FinCost(IdMixin, TimestampMixin, Base):
    """One thing Price Chat pays for. amount None = not known yet (the page says "set the amount"); never a guessed price.
    `reading` names the automatic reading that measures this vendor (hetzner, vercel, ai, x, railway, gummy_welcome): when that reading
    works, its figure counts in the run-rate instead of the amount typed here, so nothing is counted twice. `seed_key` marks the rows
    the first visit added from the repo's own records, so a deleted seed row never comes back."""

    __tablename__ = "fin_costs"

    vendor: Mapped[str] = mapped_column(String(80), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    project: Mapped[str] = mapped_column(String(24), nullable=False)
    amount: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="USD", nullable=False)
    cadence: Mapped[str] = mapped_column(String(12), nullable=False)
    next_renewal: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default="active", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    billing_url: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    reading: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    seed_key: Mapped[str | None] = mapped_column(String(40), unique=True)


class FinWallet(IdMixin, TimestampMixin, Base):
    """A wallet the owner tracks: its public address only. The GUMMY welcome treasury is shown too without a row here (it comes from
    the GUMMY welcome settings)."""

    __tablename__ = "fin_wallets"

    label: Mapped[str] = mapped_column(String(80), nullable=False)
    chain: Mapped[str] = mapped_column(String(12), default="solana", nullable=False)
    address: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    purpose: Mapped[str] = mapped_column(String(200), default="", nullable=False)
