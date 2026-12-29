"""Admin › Data Sources (/api/admin/datasources/*): admin-only (not on admin_auth's public list; the global admin guard applies).

GET    /admin/datasources                      every source: kind, licence class, enabled, health, last success, series count, used by
GET    /admin/datasources/{key}                one source: auth status (never a value), endpoints, health, series, licence, tools
POST   /admin/datasources                      add a declarative REST/JSON/CSV source (starts disabled; enabling needs a passing test)
PUT    /admin/datasources/{key}                update a source added in Admin (built-in sources are defined in code)
PUT    /admin/datasources/{key}/credential     save its key in the encrypted credential store ("ds.<key>.<field>"); never returned
DELETE /admin/datasources/{key}/credential     forget the saved key (a .env / Railway value, if any, applies again)
POST   /admin/datasources/{key}/test           call one endpoint: status, latency and a sample of at most 20 rows
POST   /admin/datasources/{key}/inspect        the same sample plus the detected fields / series and the stored series
POST   /admin/datasources/{key}/enabled        enable / disable
POST   /admin/datasources/{key}/confirm        OWNER ONLY: confirm (or withdraw) redistribution rights; recorded with who and when. It feeds
                                               the publish gate as described in app/datasources/licence.py (terms must be cleared too)
Nothing here publishes. A test or inspect request goes through the licence gate (use "investigate"): sources whose terms forbid any
use are never called.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import Field
from sqlalchemy import func, select

from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.datasources import health, licence, registry, spec, tools
from app.models.datasources import DataSource
from app.security import admin_auth, credentials

router = APIRouter(prefix="/admin/datasources", tags=["datasources"])

KEY = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
SAMPLE_ROWS = 20
SAMPLE_FIELDS = 20

# The request "Test connection" makes for a built-in source (a cheap, representative read through the investigator's own tool).
def _ago(days: int) -> str:
    return (datetime.now(timezone.utc).date() - timedelta(days=days)).isoformat()


BUILTIN_TESTS: dict[str, tuple[str, Any]] = {
    "fred": ("fred.series", lambda: {"id": "DGS10", "start": _ago(30)}),
    "ecb": ("ecb.fx", lambda: {"pair": "USD", "start": _ago(30)}),
    "sec_edgar": ("sec.filings", lambda: {"ticker": "AAPL", "since": _ago(120)}),
    "treasury": ("treasury.avg_rate", lambda: {"start": _ago(400)}),
    "eia": ("eia.series", lambda: {"id": "PET.RWTC.D", "start": _ago(30)}),
    "bls": ("bls.series", lambda: {"id": "CUUR0000SA0", "start": _ago(400)}),
    "cftc": ("cftc.cot", lambda: {"market": "gold", "start": _ago(60)}),
    "oecd": ("oecd.series", lambda: {"id": "CLI.USA", "start": _ago(400)}),
    "world_bank": ("world_bank.series", lambda: {"id": "GOLD", "start": _ago(400)}),
    "hyperliquid": ("market_memory.candles", lambda: {"symbol": "BTC", "interval": "1h"}),
    "derived_hl": ("market_memory.open_interest", lambda: {"symbol": "BTC", "start": _ago(30)}),
}


def _settings(runtime: Any) -> Any:
    return runtime.settings


def _ensure(db: Any) -> None:
    """Seed the built-in rows (idempotent) and fold any pending health notes in."""
    registry.seed(db)
    health.flush(db)


def _series_counts(db: Any) -> dict[str, int]:
    from app.models.market_memory import MmSeries

    try:
        return {s: int(n) for s, n in db.execute(select(MmSeries.source, func.count(func.distinct(MmSeries.series))).group_by(MmSeries.source))}
    except Exception:  # noqa: BLE001
        return {}


def _feed_health(db: Any) -> dict[str, dict[str, Any]]:
    """The News Desk's own per-feed health (nd_settings.state.feed_health), by outlet key: the only health record feeds have."""
    from app.models.newsdesk import NdSettings

    try:
        s = db.get(NdSettings, 1)
    except Exception:  # noqa: BLE001
        return {}
    feeds = (((s.state or {}) if s else {}).get("feed_health") or {}).get("feeds") or {}
    out: dict[str, dict[str, Any]] = {}
    for url, h in feeds.items():
        k = registry.feed_key(h.get("name"))
        agg = out.setdefault(k, {"feeds": [], "last_success_at": None, "error_streak": 0, "last_error": None})
        agg["feeds"].append({"url": url, **{x: h.get(x) for x in ("items", "newest", "problem", "fails", "last_ok", "checked")}})
        if h.get("last_ok") and (agg["last_success_at"] is None or h["last_ok"] > agg["last_success_at"]):
            agg["last_success_at"] = h["last_ok"]
        if h.get("problem"):
            agg["last_error"] = h["problem"]
            agg["error_streak"] = max(agg["error_streak"], int(h.get("fails") or 0))
    return out


def _health_view(r: DataSource, feeds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    h = dict(r.health or {})
    h.pop("latencies", None)
    if r.kind == "news" and r.key in feeds:
        f = feeds[r.key]
        h = {**h, "last_success_at": f["last_success_at"], "error_streak": f["error_streak"], "last_error": f["last_error"], "feeds": f["feeds"],
             "measured_by": "News Desk feed reader"}
    state = "unknown"
    if h.get("last_success_at") or h.get("last_error"):
        streak = int(h.get("error_streak") or 0)
        state = "error" if streak >= 3 else "warn" if streak > 0 or health.rate_limited(r.health) else "ok"
    h["state"] = state
    h["rate_limited"] = health.rate_limited(r.health)
    return h


def _auth_view(r: DataSource, settings: Any) -> dict[str, Any]:
    if r.auth_type == "none" or not r.auth_secret.startswith("ds."):
        return {"type": r.auth_type, "param": r.auth_param, "secret_name": "", "configured": None, "source": None, "saved_at": None}
    src, _, fld = r.auth_secret[3:].rpartition(".")
    i = credentials.ds_info(src, fld, settings)
    env = (r.meta or {}).get("env_secret") or ""
    return {"type": r.auth_type, "param": r.auth_param, "secret_name": r.auth_secret, "field": fld, "configured": i.configured, "source": i.source,
            "saved_at": i.saved_at.isoformat() if i.saved_at else None, "env_name": env.upper() if env else None}


def _licence_view(r: DataSource, settings: Any) -> dict[str, Any]:
    env = licence.env_confirmed(settings)
    d = registry.get(r.key)
    rule = d.publish_rule if d else "confirmed"
    return {"terms": r.terms, "licence_class": licence.licence_class(r.key, settings), "note": r.licence_note, "terms_url": r.terms_url,
            "attribution": r.attribution, "publish_rule": rule, "owner_confirmed": bool(r.owner_confirmed), "confirmed_by": r.confirmed_by or None,
            "confirmed_at": r.confirmed_at.isoformat() if r.confirmed_at else None, "env_confirmed": r.key in env,
            "uses": {u: licence.decide(r.key, u, settings).__dict__ for u in licence.USES}}


def _summary(r: DataSource, settings: Any, counts: dict[str, int], feeds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    h = _health_view(r, feeds)
    meta = r.meta or {}
    return {"key": r.key, "name": r.name, "kind": r.kind, "builtin": r.builtin, "enabled": r.enabled, "terms": r.terms,
            "licence_class": licence.licence_class(r.key, settings), "owner_confirmed": bool(r.owner_confirmed),
            "health": {"state": h["state"], "last_success_at": h.get("last_success_at"), "last_error": h.get("last_error"),
                       "error_streak": h.get("error_streak") or 0, "p50_ms": h.get("p50_ms"), "rate_limited": h["rate_limited"]},
            "series_count": counts.get(r.key, 0), "used_by": meta.get("used_by") or [], "auth_type": r.auth_type,
            "endpoints": len(r.endpoints or []), "collectors": meta.get("collectors") or []}


@router.get("")
def list_sources(db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _ensure(db)
    db.commit()
    s = _settings(runtime)
    counts, feeds = _series_counts(db), _feed_health(db)
    rows = registry.rows(db)
    return {"sources": [_summary(r, s, counts, feeds) for r in rows], "kinds": list(registry.KINDS), "licence_classes": list(licence.LICENCE_CLASSES),
            "env_confirmed": sorted(licence.env_confirmed(s)), "tools": len(tools.list_tools("investigate", db=db, settings=s))}


def _get(db: Any, key: str) -> DataSource:
    r = registry.row(db, key)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown data source")
    return r


def _series_of(db: Any, key: str) -> list[dict[str, Any]]:
    from app.models.market_memory import MmSeries

    q = (select(MmSeries.series, func.count(), func.min(MmSeries.day), func.max(MmSeries.day)).where(MmSeries.source == key)
         .group_by(MmSeries.series).order_by(MmSeries.series).limit(500))
    return [{"key": k, "points": int(n), "first_day": a.isoformat() if a else None, "last_day": b.isoformat() if b else None} for k, n, a, b in db.execute(q)]


@router.get("/{key}")
def detail(key: str, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _ensure(db)
    db.commit()
    s = _settings(runtime)
    r = _get(db, key)
    feeds = _feed_health(db)
    all_tools = tools._builtin_tools() + tools._spec_tools(db)
    states = {x.key: x for x in registry.rows(db)}
    mine = []
    for t in all_tools:
        if t.source_key != key:
            continue
        why = tools._available(t, states, s, "investigate")
        mine.append({**tools._spec(t, s, "investigate"), "available": why is None, "why_not": why})
    meta = r.meta or {}
    return {**_summary(r, s, _series_counts(db), feeds), "base_url": r.base_url, "terms_url": r.terms_url, "attribution": r.attribution,
            "schedule_seconds": r.schedule_seconds, "rate_limit_per_min": r.rate_limit_per_min, "internal_use": r.internal_use,
            "endpoints_detail": r.endpoints or [], "auth": _auth_view(r, s), "health_detail": _health_view(r, feeds), "licence": _licence_view(r, s),
            "series": _series_of(db, key), "tools": mine, "meta": {k: v for k, v in meta.items() if k != "env_secret"},
            "last_test": meta.get("last_test"), "test_available": r.kind == "news" or key in BUILTIN_TESTS or bool(r.endpoints)}


class EndpointIn(StrictInput):
    name: str = Field(min_length=1, max_length=40)
    path: str = Field("", max_length=300)
    params: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    fixed: dict[str, str] = Field(default_factory=dict)
    format: str = Field("json", pattern="^(json|csv)$")
    rows: str = Field("$", max_length=200)
    fields: dict[str, str] = Field(default_factory=dict)
    series: str = Field("", max_length=90)
    collect: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    tool: bool = True
    description: str = Field("", max_length=500)


class SourceIn(StrictInput):
    key: str = Field(min_length=2, max_length=41)
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field("discovery", pattern="^(official|market|news|discovery)$")
    base_url: str = Field(min_length=8, max_length=500)
    terms_url: str = Field("", max_length=500)
    auth_type: str = Field("none", pattern="^(none|header|query)$")
    auth_param: str = Field("", max_length=64)
    endpoints: list[EndpointIn] = Field(default_factory=list, max_length=30)
    schedule_seconds: int = Field(0, ge=0, le=30 * 86400)
    rate_limit_per_min: int = Field(30, ge=1, le=600)
    terms: str = Field("unknown", pattern="^(commercial_ok|non_commercial|licence_needed|unknown)$")
    licence_note: str = Field("", max_length=4000)
    attribution: str = Field("", max_length=200)
    internal_use: bool = True


class SourceUpdate(StrictInput):
    name: str | None = Field(None, min_length=1, max_length=120)
    kind: str | None = Field(None, pattern="^(official|market|news|discovery)$")
    base_url: str | None = Field(None, min_length=8, max_length=500)
    terms_url: str | None = Field(None, max_length=500)
    auth_type: str | None = Field(None, pattern="^(none|header|query)$")
    auth_param: str | None = Field(None, max_length=64)
    endpoints: list[EndpointIn] | None = Field(None, max_length=30)
    schedule_seconds: int | None = Field(None, ge=0, le=30 * 86400)
    rate_limit_per_min: int | None = Field(None, ge=1, le=600)
    terms: str | None = Field(None, pattern="^(commercial_ok|non_commercial|licence_needed|unknown)$")
    licence_note: str | None = Field(None, max_length=4000)
    attribution: str | None = Field(None, max_length=200)
    internal_use: bool | None = None


def _clean(values: dict[str, Any]) -> dict[str, Any]:
    """Validate a declarative source's fields (400 with the reason)."""
    out = dict(values)
    try:
        if "base_url" in out:
            out["base_url"] = spec.check_base_url(out["base_url"])
        if "endpoints" in out:
            eps = [spec.check_endpoint(e if isinstance(e, dict) else e.model_dump()) for e in out["endpoints"]]
            names = [e["name"] for e in eps]
            if len(set(names)) != len(names):
                raise spec.SpecError("endpoint names must be unique")
            out["endpoints"] = eps
    except spec.SpecError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    if out.get("auth_type") == "header" and not re.fullmatch(r"[A-Za-z][A-Za-z0-9\-]{1,63}", out.get("auth_param") or ""):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Auth: give the header name (e.g. X-API-Key)")
    if out.get("auth_type") == "query":
        p = out.get("auth_param") or ""
        from app.growth.primary import redact

        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_\-]{0,63}", p) or redact(f"?{p}=SECRET") == f"?{p}=SECRET":
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Auth: the query parameter must be a key name the logs redact (api_key, apikey, key, "
                                "token, access_token, auth, secret...)")
    return out


@router.post("")
def create(payload: SourceIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _ensure(db)
    key = payload.key.strip().lower()
    if not KEY.match(key):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Key: lower-case letters, digits and _ (it becomes the series prefix and the tool name)")
    if key in tools.RESERVED_KEYS or registry.get(key) is not None or registry.row(db, key) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "That key is taken")
    v = _clean(payload.model_dump())
    r = DataSource(key=key, name=v["name"], kind=v["kind"], builtin=False, base_url=v["base_url"], terms_url=v["terms_url"], auth_type=v["auth_type"],
                   auth_param=v["auth_param"] if v["auth_type"] != "none" else "", auth_secret=registry.secret_name(key) if v["auth_type"] != "none" else "",
                   endpoints=v["endpoints"], schedule_seconds=v["schedule_seconds"], rate_limit_per_min=v["rate_limit_per_min"], terms=v["terms"],
                   licence_note=v["licence_note"], attribution=v["attribution"], internal_use=v["internal_use"], owner_confirmed=False,
                   confirmed_by="", enabled=False, health={}, meta={"used_by": [], "added_in_admin": True})
    db.add(r)
    db.commit()
    licence.load_overlay(db)
    return detail(key, db, runtime)


@router.put("/{key}")
def update(key: str, payload: SourceUpdate, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    r = _get(db, key)
    if r.builtin:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Built-in sources are defined in code; only enable/disable and the owner's licence "
                            "confirmation are set here")
    v = {k: x for k, x in payload.model_dump(exclude_unset=True).items() if x is not None}
    if "auth_type" in v or "auth_param" in v:  # auth is checked as a pair
        v.setdefault("auth_type", r.auth_type)
        v.setdefault("auth_param", r.auth_param)
    v = _clean(v)
    changed_request = any(k in v for k in ("base_url", "endpoints", "auth_type", "auth_param"))
    for k, x in v.items():
        setattr(r, k, x)
    r.auth_secret = registry.secret_name(key) if r.auth_type != "none" else ""
    if r.auth_type == "none":
        r.auth_param = ""
    if changed_request:  # a changed request must pass its test again before it runs
        r.meta = {**(r.meta or {}), "last_test": None}
        r.enabled = False
    db.commit()
    licence.load_overlay(db)
    return detail(key, db, runtime)


class CredentialIn(StrictInput):
    field: str = Field("api_key", pattern="^[a-z0-9_]{1,32}$")
    value: str = Field(min_length=1, max_length=4096)


@router.put("/{key}/credential")
def set_credential(key: str, payload: CredentialIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    r = _get(db, key)
    if r.auth_type == "none" or not r.auth_secret:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This source takes no key")
    field = r.auth_secret.rpartition(".")[2]
    if payload.field != field:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"This source's key field is {field}")
    value = payload.value.strip()
    if not value or any(c in value for c in "\r\n\0"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The key must be one line and not empty")
    credentials.ds_set(key, field, value, runtime.settings)
    return {"auth": _auth_view(r, runtime.settings)}


@router.delete("/{key}/credential")
def delete_credential(key: str, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    r = _get(db, key)
    if r.auth_type == "none" or not r.auth_secret:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This source takes no key")
    credentials.ds_delete(key, r.auth_secret.rpartition(".")[2], runtime.settings)
    return {"auth": _auth_view(r, runtime.settings)}


class TestIn(StrictInput):
    endpoint: str | None = Field(None, max_length=40)
    args: dict[str, Any] | None = None


def _trim(rows: list[Any]) -> list[Any]:
    out = []
    for row in rows[:SAMPLE_ROWS]:
        if isinstance(row, dict):
            out.append({k: (v if not isinstance(v, str) else v[:300]) for k, v in list(row.items())[:SAMPLE_FIELDS]})
        else:
            out.append(row)
    return out


def _probe(r: DataSource, db: Any, settings: Any, body: TestIn) -> dict[str, Any]:
    """One request to the source. Built-in: its representative tool; added in Admin: the chosen endpoint; a news feed: its first feed."""
    import time

    from app.growth import primary

    if not licence.allowed(r.key, "investigate", settings):
        return {"ok": False, "status": None, "ms": None, "url": "", "rows_count": 0, "sample": [], "error":
                f"not called: {licence.decide(r.key, 'investigate', settings).reason} ({r.terms})"}
    if r.kind == "news":
        urls = (r.meta or {}).get("urls") or []
        if not urls:
            return {"ok": False, "status": None, "ms": None, "url": "", "rows_count": 0, "sample": [], "error": "no feed address on record"}
        f = tools._new_fetch()
        t0 = time.monotonic()
        try:
            text = f.text(urls[0])
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "status": None, "ms": round((time.monotonic() - t0) * 1000, 1), "url": urls[0], "rows_count": 0, "sample": [],
                    "error": primary.redact(str(e))[:300]}
        titles = re.findall(r"<title[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", text, re.S | re.I)[1:]
        sample = [{"title": re.sub(r"\s+", " ", t).strip()[:200]} for t in titles]
        return {"ok": bool(sample), "status": 200, "ms": round((time.monotonic() - t0) * 1000, 1), "url": urls[0], "rows_count": len(sample),
                "sample": _trim(sample), "error": None if sample else "the feed answered but has no items"}
    if r.builtin:
        if r.key not in BUILTIN_TESTS:
            return {"ok": False, "status": None, "ms": None, "url": "", "rows_count": 0, "sample": [], "error": "no test request is defined for this source"}
        name, args = BUILTIN_TESTS[r.key]
        t0 = time.monotonic()
        res = tools.call_tool(name, body.args if body.args is not None else args(), budget=tools.Budget(max_rows=SAMPLE_ROWS, max_chars=20000),
                              db=db, settings=settings)
        rows = (res["data"] or {}).get("rows") if res["ok"] else []
        return {"ok": res["ok"], "status": 200 if res["ok"] else None, "ms": round((time.monotonic() - t0) * 1000, 1), "url": res["url"], "tool": name,
                "rows_count": res["rows_count"], "sample": _trim(list(reversed(rows or []))), "error": res["error"], "recipe": res["recipe"]}
    eps = [spec.check_endpoint(e) for e in (r.endpoints or [])]
    if not eps:
        return {"ok": False, "status": None, "ms": None, "url": "", "rows_count": 0, "sample": [], "error": "add an endpoint first"}
    ep = next((e for e in eps if e["name"] == body.endpoint), None) if body.endpoint else eps[0]
    if ep is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown endpoint")
    args = body.args if body.args is not None else (ep["collect"][0] if ep["collect"] else {})
    res = spec.run(tools._new_fetch(), spec.as_src(r), ep, args, settings)
    return {"ok": res.ok, "status": res.status, "ms": res.ms, "url": res.url, "endpoint": ep["name"], "rows_count": len(res.rows),
            "sample": _trim(res.rows), "error": res.error or None, "_rows": res.rows, "_ep": ep, "_args": args}


def _record_test(db: Any, r: DataSource, out: dict[str, Any]) -> None:
    r.meta = {**(r.meta or {}), "last_test": {"at": datetime.now(timezone.utc).isoformat(), "ok": bool(out["ok"]), "rows": out["rows_count"],
                                             "error": out.get("error")}}
    health.flush(db)
    db.commit()


@router.post("/{key}/test")
def test(key: str, body: TestIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _ensure(db)
    r = _get(db, key)
    out = _probe(r, db, runtime.settings, body)
    _record_test(db, r, out)
    return {k: v for k, v in out.items() if not k.startswith("_")}


@router.post("/{key}/inspect")
def inspect(key: str, body: TestIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    _ensure(db)
    r = _get(db, key)
    out = _probe(r, db, runtime.settings, body)
    _record_test(db, r, out)
    rows = out.pop("_rows", None)
    ep, args = out.pop("_ep", None), out.pop("_args", {})
    detected = spec.detect(rows if rows is not None else out.get("sample") or [])
    series = []
    if rows is not None and ep is not None and ep.get("series"):
        for k, pts in spec.points(rows, ep, args).items():
            series.append({"key": k, "points": len(pts), "first_day": pts[0][0].isoformat() if pts else None,
                           "last_day": pts[-1][0].isoformat() if pts else None, "last_value": pts[-1][1] if pts else None})
    return {**out, "detected": detected, "series_preview": series, "stored_series": _series_of(db, key)}


class EnabledIn(StrictInput):
    enabled: bool


@router.post("/{key}/enabled")
def set_enabled(key: str, body: EnabledIn, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    r = _get(db, key)
    if body.enabled and not r.builtin and not ((r.meta or {}).get("last_test") or {}).get("ok"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Run a passing Test first: a source added in Admin is enabled only after its test succeeds")
    r.enabled = body.enabled
    db.commit()
    licence.load_overlay(db)
    return detail(key, db, runtime)


class ConfirmIn(StrictInput):
    confirmed: bool
    note: str = Field("", max_length=500)


@router.post("/{key}/confirm")
def confirm(key: str, body: ConfirmIn, request: Request, db: DbSession, runtime: Runtime) -> dict[str, Any]:
    """The owner confirms (or withdraws) redistribution rights for a source. Recorded with who and when. Effect on publishing: the source
    joins the effective confirmed set (licence.effective_confirmed); it becomes publishable only if its terms are also cleared."""
    owner = admin_auth.current(db, request.cookies.get(admin_auth.COOKIE))
    if owner is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the signed-in owner can confirm a licence")
    r = _get(db, key)
    d = registry.get(key)
    if d is not None and d.publish_rule == "terms":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "News feeds have no confirmation step: their outlet terms decide")
    r.owner_confirmed = body.confirmed
    r.confirmed_by = owner.username[:64]
    r.confirmed_at = datetime.now(timezone.utc)
    r.meta = {**(r.meta or {}), "confirmations": ([*((r.meta or {}).get("confirmations") or []),
                                                    {"confirmed": body.confirmed, "by": owner.username[:64], "at": r.confirmed_at.isoformat(),
                                                     "note": body.note}])[-20:]}
    db.commit()
    licence.load_overlay(db)
    out = detail(key, db, runtime)
    eff = licence.allowed(key, "publish", runtime.settings)
    out["effect"] = ("publishable: terms cleared and confirmed" if eff else
                     "recorded, but NOT publishable: " + licence.decide(key, "publish", runtime.settings).reason)
    return out
