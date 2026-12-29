"""Conversion providers. Each returns a SyncResult; it never writes the database itself (sync.py does), so a new partner on a known
platform needs only a pt_partners row with that provider and its secrets.

A field a provider doesn't report is None in a ConversionIn, never 0: the dashboard shows "not reported", not a made-up zero.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class ConversionIn:
    provider_id: str
    status: str  # pending / approved / rejected / unknown (sync.py turns approved -> rejected into "reversed")
    payout: float | None = None
    sale_amount: float | None = None
    currency: str | None = None
    provider_offer_id: str | None = None
    offer_name: str | None = None
    placement: str | None = None  # aff_sub
    token: str | None = None  # aff_sub2
    click_id: str | None = None
    converted_at: datetime | None = None


@dataclass
class SyncResult:
    connected: bool
    conversions: list[ConversionIn] = field(default_factory=list)
    stats: dict[str, Any] | None = None  # what the partner reports in aggregate (e.g. its own click count), None when unavailable
    error: str | None = None
    calls: int = 0
