"""TUNE (HasOffers) Affiliate API: read-only reports of our conversions. Surfshark's affiliate program runs on TUNE; any other partner
on TUNE can use this provider with its own two secrets.

  GET https://{NetworkId}.api.hasoffers.com/Apiv3/json?Target=Affiliate_Report&Method=getConversions&NetworkId=..&api_key=..
      fields[]=Stat.id ... filters[Stat.datetime][conditional]=GREATER_THAN_OR_EQUAL_TO&filters[Stat.datetime][values]=YYYY-MM-DD
      limit / page; answer {"response": {"status": 1, "data": {"data": [{"Stat": {...}, "Offer": {...}}], "page", "pageCount"}, "errors"}}

The network decides which fields an affiliate may see (conversion status needs "Conversion Access"; currency may be off): a field that
isn't in the answer is None here, never 0. Rate limit: 50 calls per 10 s for the whole network, shared with every affiliate, so the job
runs hourly, pages politely and backs off when TUNE answers "API usage exceeded rate limit". TUNE reports times in the network's own
timezone; they are stored as UTC (the network timezone isn't exposed to affiliates).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from app.partners.providers import ConversionIn, SyncResult

log = logging.getLogger(__name__)

FIELDS = ("Stat.id", "Stat.ad_id", "Stat.datetime", "Stat.conversion_status", "Stat.approved_payout", "Stat.payout", "Stat.sale_amount",
          "Stat.currency", "Stat.offer_id", "Offer.name", "Stat.affiliate_info1", "Stat.affiliate_info2", "Stat.source")
PAGE = 200
MAX_PAGES = 25
RETRIES = 3
LOOKBACK = timedelta(days=60)  # refunds within 30 days and a hold of 30+: a conversion's status can still change this long after
STATUSES = {"approved": "approved", "pending": "pending", "rejected": "rejected"}

Get = Callable[[str, list[tuple[str, str]]], dict[str, Any]]


class RateLimited(Exception):
    pass


class TuneError(Exception):
    pass


def _http_get(url: str, params: list[tuple[str, str]]) -> dict[str, Any]:
    import httpx

    r = httpx.get(url, params=params, timeout=30)
    if r.status_code == 429:
        raise RateLimited("HTTP 429")
    r.raise_for_status()
    return r.json()


def _num(x: Any) -> float | None:
    if x is None or (isinstance(x, str) and not x.strip()):
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _txt(x: Any, n: int) -> str | None:
    s = str(x).strip() if x is not None else ""
    return s[:n] or None


def _when(x: Any) -> datetime | None:
    try:
        return datetime.strptime(str(x)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def parse_row(row: dict[str, Any]) -> ConversionIn | None:
    st, of = row.get("Stat") or {}, row.get("Offer") or {}
    pid = _txt(st.get("id") or st.get("ad_id"), 64)
    if not pid:
        return None
    raw = str(st.get("conversion_status") or "").strip().lower()
    approved = _num(st.get("approved_payout"))
    return ConversionIn(
        provider_id=pid, status=STATUSES.get(raw, "unknown"),
        payout=approved if approved is not None else _num(st.get("payout")),
        sale_amount=_num(st.get("sale_amount")), currency=_txt(st.get("currency"), 8),
        provider_offer_id=_txt(st.get("offer_id"), 32), offer_name=_txt(of.get("name"), 128),
        placement=_txt(st.get("affiliate_info1"), 32), token=_txt(st.get("affiliate_info2"), 24),
        click_id=None, converted_at=_when(st.get("datetime")))


def _call(get: Get, url: str, params: list[tuple[str, str]], sleep: Callable[[float], None]) -> dict[str, Any]:
    """One API call, retried with a growing wait when TUNE says the shared rate limit was exceeded."""
    for attempt in range(RETRIES + 1):
        try:
            body = get(url, params)
        except RateLimited:
            body = {"response": {"status": -1, "errors": [{"publicMessage": "API usage exceeded rate limit"}]}}
        resp = (body or {}).get("response") or {}
        errors = resp.get("errors") or []
        msg = " ".join(str(e.get("publicMessage") or e.get("message") or e) if isinstance(e, dict) else str(e) for e in errors)
        if resp.get("status") == 1 and not errors:
            return resp.get("data") or {}
        if "rate limit" in msg.lower() and attempt < RETRIES:
            sleep(10.0 * (attempt + 1))
            continue
        raise RateLimited(msg) if "rate limit" in msg.lower() else TuneError(msg[:200] or "TUNE answered without data")
    raise RateLimited("API usage exceeded rate limit")


def fetch(network_id: str, api_key: str, now: datetime, get: Get | None = None, sleep: Callable[[float], None] = time.sleep,
          lookback: timedelta = LOOKBACK) -> SyncResult:
    get = get or _http_get
    url = f"https://{network_id}.api.hasoffers.com/Apiv3/json"
    base = [("Target", "Affiliate_Report"), ("Method", "getConversions"), ("NetworkId", network_id), ("api_key", api_key),
            *[("fields[]", f) for f in FIELDS],
            ("filters[Stat.datetime][conditional]", "GREATER_THAN_OR_EQUAL_TO"),
            ("filters[Stat.datetime][values]", (now - lookback).strftime("%Y-%m-%d")),
            ("sort[Stat.datetime]", "asc"), ("limit", str(PAGE))]
    out: list[ConversionIn] = []
    calls = 0
    page, pages = 1, 1
    try:
        while page <= pages and page <= MAX_PAGES:
            data = _call(get, url, [*base, ("page", str(page))], sleep)
            calls += 1
            rows = data.get("data") or []
            if isinstance(rows, dict):  # TUNE sometimes keys rows by id
                rows = list(rows.values())
            out += [c for c in (parse_row(r) for r in rows if isinstance(r, dict)) if c is not None]
            try:
                pages = int(data.get("pageCount") or 1)
            except (TypeError, ValueError):
                pages = 1
            page += 1
            if page <= pages:
                sleep(0.5)  # polite: the limit is shared by the whole network
    except (RateLimited, TuneError) as e:
        return SyncResult(connected=True, conversions=out, error=f"{type(e).__name__}: {e}"[:200], calls=calls)
    except Exception as e:  # noqa: BLE001 - network trouble: reported, never raised into the job loop with the key in it
        return SyncResult(connected=True, conversions=out, error=type(e).__name__, calls=calls)
    return SyncResult(connected=True, conversions=out, calls=calls)


def credentials(prefix: str) -> tuple[str, str] | None:
    """(network id, api key) from the encrypted store / env, e.g. prefix "surfshark_tune"; None when either is missing."""
    from app.security.credentials import KNOWN_SECRETS, resolve

    nid, key = f"{prefix}_network_id", f"{prefix}_api_key"
    if nid not in KNOWN_SECRETS or key not in KNOWN_SECRETS:
        return None
    a, b = resolve(nid), resolve(key)
    if not a or not b:
        return None
    a = a.strip()
    if not a.replace("-", "").replace("_", "").isalnum():  # it becomes part of a host name
        return None
    return a, b.strip()
