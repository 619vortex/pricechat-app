"""The declarative collector for simple REST/JSON/CSV APIs: a source added in Admin is described by its row, no code.

A source row gives base_url (https only), auth (none / header <name> / query <param>, the value from the credential store) and
`endpoints`, each one:

    {"name": "observations",                         a-z, 0-9, _  (the tool is "<source>.<name>")
     "path": "/series/observations",                 appended to base_url; may hold {param} placeholders (URL-encoded)
     "params": [{"name": "series_id", "type": "string", "required": true, "description": "...", "default": null, "in": "query"}],
     "fixed": {"file_type": "json"},                 constant query parameters
     "format": "json" | "csv",
     "rows": "$.observations[*]",                    JSON only: where the rows are (JSONPath subset: $ .name ['name'] [n] [*])
     "fields": {"date": "date", "value": "value"},   output field -> path inside a row (dotted) or CSV column; empty = the row as is
     "series": "mysrc:{series_id}",                  optional: rows with date + value form this series (mm_series key)
     "collect": [{"series_id": "ABC"}],              optional: argument sets the scheduled collection runs
     "tool": true, "description": "..."}

Requests go through growth.primary.Fetch (pacing, retries, redaction, health). The secret is never part of a returned URL or error.
SpecCollector is the growth.primary.Collector for such a source (points(fetch) -> {series: [(date, value)]}).
"""

from __future__ import annotations

import csv
import io
import ipaddress
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from app.growth import primary

NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
PARAM = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]{0,63}$")
TYPES = ("string", "integer", "number", "boolean", "date")
FORMATS = ("json", "csv")
MAX_ROWS = 5000
_TOKEN = re.compile(r"\.([A-Za-z_][\w\-]*)|\['([^']+)'\]|\[(\d+)\]|\[\*\]")


class SpecError(ValueError):
    pass


# --- validation -----------------------------------------------------------------------------------------------------------------


def check_base_url(url: str) -> str:
    """https only, a public host name: never an IP literal in a private range, localhost or an internal name (no SSRF from Admin)."""
    u = urlsplit(str(url or "").strip())
    if u.scheme != "https" or not u.hostname:
        raise SpecError("the base URL must start with https://")
    host = u.hostname.lower()
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost", ".lan")) or "." not in host:
        raise SpecError("the base URL must be a public host")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and not ip.is_global:
        raise SpecError("the base URL must be a public host")
    if u.username or u.password:
        raise SpecError("put credentials in Auth, never in the URL")
    return f"https://{u.netloc}{u.path.rstrip('/')}"


def check_endpoint(ep: dict[str, Any]) -> dict[str, Any]:
    """A clean endpoint dict, or SpecError with what is wrong."""
    if not isinstance(ep, dict):
        raise SpecError("an endpoint is an object")
    name = str(ep.get("name") or "")
    if not NAME.match(name):
        raise SpecError("endpoint name: lower-case letters, digits and _ (max 40)")
    path = str(ep.get("path") or "")
    if path and not path.startswith("/"):
        raise SpecError("the path starts with /")
    if "://" in path or ".." in path:
        raise SpecError("the path must stay on the source's host")
    fmt = str(ep.get("format") or "json")
    if fmt not in FORMATS:
        raise SpecError(f"format: one of {', '.join(FORMATS)}")
    params = []
    for p in ep.get("params") or []:
        pn = str((p or {}).get("name") or "")
        if not PARAM.match(pn):
            raise SpecError(f"parameter name {pn!r} is not valid")
        t = str(p.get("type") or "string")
        if t not in TYPES:
            raise SpecError(f"parameter {pn}: type one of {', '.join(TYPES)}")
        where = "path" if "{" + pn + "}" in path else "query"
        params.append({"name": pn, "type": t, "required": bool(p.get("required")), "description": str(p.get("description") or "")[:300],
                       "default": p.get("default"), "in": where})
    for ph in re.findall(r"\{([^}]+)\}", path):
        if ph not in {p["name"] for p in params}:
            raise SpecError(f"the path uses {{{ph}}} but no parameter has that name")
    fixed = {str(k): str(v) for k, v in (ep.get("fixed") or {}).items()}
    for k in fixed:
        if not PARAM.match(k):
            raise SpecError(f"fixed parameter {k!r} is not valid")
    rows = str(ep.get("rows") or "$")
    if fmt == "json":
        tokens(rows)
    fields = {str(k): str(v) for k, v in (ep.get("fields") or {}).items()}
    series = str(ep.get("series") or "")
    if series and not re.fullmatch(r"[a-z0-9_]{1,24}:[A-Za-z0-9_.:\-{}]{1,60}", series):
        raise SpecError("series: '<prefix>:<id>' (letters, digits, _ . : -), placeholders allowed")
    if series and not {"date", "value"} <= set(fields):
        raise SpecError("a series needs fields 'date' and 'value'")
    collect = [dict(a) for a in (ep.get("collect") or []) if isinstance(a, dict)][:50]
    return {"name": name, "path": path, "params": params, "fixed": fixed, "format": fmt, "rows": rows, "fields": fields, "series": series,
            "collect": collect, "tool": bool(ep.get("tool", True)), "description": str(ep.get("description") or "")[:500]}


# --- JSONPath subset ------------------------------------------------------------------------------------------------------------


def tokens(path: str) -> list[tuple[str, Any]]:
    p = path.strip()
    if not p.startswith("$"):
        p = "$." + p if p else "$"
    rest, out = p[1:], []
    while rest:
        m = _TOKEN.match(rest)
        if not m:
            raise SpecError(f"rows path {path!r}: use $ .name ['name'] [n] [*]")
        if m.group(1) is not None or m.group(2) is not None:
            out.append(("key", m.group(1) if m.group(1) is not None else m.group(2)))
        elif m.group(3) is not None:
            out.append(("idx", int(m.group(3))))
        else:
            out.append(("all", None))
        rest = rest[m.end():]
    return out


def select(doc: Any, path: str) -> list[Any]:
    """Every value the path reaches ([*] fans out)."""
    cur = [doc]
    for kind, arg in tokens(path):
        nxt: list[Any] = []
        for v in cur:
            if kind == "key" and isinstance(v, dict) and arg in v:
                nxt.append(v[arg])
            elif kind == "idx" and isinstance(v, list) and -len(v) <= arg < len(v):
                nxt.append(v[arg])
            elif kind == "all":
                nxt.extend(v if isinstance(v, list) else list(v.values()) if isinstance(v, dict) else [])
        cur = nxt
    return cur


def pick(row: Any, path: str) -> Any:
    """A dotted path inside one row ("a.b.0.c")."""
    v = row
    for part in [x for x in str(path).split(".") if x != ""]:
        if isinstance(v, dict):
            v = v.get(part)
        elif isinstance(v, list) and part.lstrip("-").isdigit() and -len(v) <= int(part) < len(v):
            v = v[int(part)]
        else:
            return None
    return v


# --- requests and parsing ---------------------------------------------------------------------------------------------------------


def _coerce(p: dict[str, Any], v: Any) -> str:
    t = p["type"]
    try:
        if t == "integer":
            return str(int(v))
        if t == "number":
            return repr(float(v))
        if t == "boolean":
            return "true" if v in (True, "true", "1", 1) else "false"
        if t == "date":
            return date.fromisoformat(str(v)[:10]).isoformat()
    except (TypeError, ValueError) as e:
        raise SpecError(f"{p['name']}: expected {t}") from e
    s = str(v)
    if len(s) > 500 or any(c in s for c in "\r\n\0"):
        raise SpecError(f"{p['name']}: value not allowed")
    return s


def build_url(src: dict[str, Any], ep: dict[str, Any], args: dict[str, Any], secret: str | None = None) -> tuple[str, dict[str, str]]:
    """(url, headers). The secret goes into the header or query parameter the source declares, never anywhere else."""
    base = check_base_url(src.get("base_url") or "")
    path, query = ep.get("path") or "", dict(ep.get("fixed") or {})
    known = {p["name"]: p for p in ep.get("params") or []}
    for k in args:
        if k not in known:
            raise SpecError(f"unknown parameter {k!r}")
    for p in known.values():
        v = args.get(p["name"], p.get("default"))
        if v is None or v == "":
            if p.get("required"):
                raise SpecError(f"{p['name']} is required")
            continue
        s = _coerce(p, v)
        if p.get("in") == "path":
            path = path.replace("{" + p["name"] + "}", quote(s, safe=""))
        else:
            query[p["name"]] = s
    headers: dict[str, str] = {}
    auth = src.get("auth_type") or "none"
    if auth != "none":
        if not secret:
            raise SpecError("this source needs a key: set it in Auth")
        if auth == "header":
            headers[str(src.get("auth_param") or "X-API-Key")] = secret
        elif auth == "query":
            query[str(src.get("auth_param") or "api_key")] = secret
    url = base + path + (("?" + urlencode(query)) if query else "")
    if urlsplit(url).hostname != urlsplit(base).hostname:
        raise SpecError("the request left the source's host")
    return url, headers


def redact_url(url: str, src: dict[str, Any], secret: str | None) -> str:
    out = primary.redact(url)
    if secret:
        out = out.replace(secret, "***").replace(quote(secret, safe=""), "***")
    return out


def parse(content: bytes, ep: dict[str, Any]) -> list[dict[str, Any]]:
    """The endpoint's rows, with its field picks applied (at most MAX_ROWS)."""
    fields = ep.get("fields") or {}
    if ep.get("format") == "csv":
        text = content.decode("utf-8-sig", "replace")
        raw = list(csv.DictReader(io.StringIO(text)))[:MAX_ROWS]
        return [{k: r.get(v) for k, v in fields.items()} if fields else dict(r) for r in raw]
    try:
        doc = json.loads(content)
    except ValueError as e:
        raise SpecError("the response is not JSON") from e
    got = select(doc, ep.get("rows") or "$")
    if len(got) == 1 and isinstance(got[0], list) and (ep.get("rows") or "$").strip() in ("$", ""):
        got = got[0]
    out = []
    for r in got[:MAX_ROWS]:
        if fields:
            out.append({k: pick(r, v) for k, v in fields.items()})
        else:
            out.append(r if isinstance(r, dict) else {"value": r})
    return out


def _day(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, (int, float)) and v > 10_000_000:  # epoch seconds or milliseconds
        return datetime.fromtimestamp(v / 1000 if v > 10_000_000_000 else v, tz=timezone.utc).date()
    s = str(v).strip()
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        pass
    for fmt in ("%Y%m%d", "%m/%d/%Y", "%Y-%m"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _num(v: Any) -> float | None:
    try:
        x = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return x if x == x else None


def series_key(ep: dict[str, Any], args: dict[str, Any]) -> str:
    key = str(ep.get("series") or "")
    for k, v in args.items():
        key = key.replace("{" + k + "}", re.sub(r"[^A-Za-z0-9_.:\-]", "_", str(v)))
    return key


def points(rows: list[dict[str, Any]], ep: dict[str, Any], args: dict[str, Any]) -> dict[str, list[tuple[date, float]]]:
    """{series key: [(date, value)]} when the endpoint declares a series (rows without a date or a number are skipped)."""
    if not ep.get("series"):
        return {}
    pts: dict[date, float] = {}
    for r in rows:
        d, v = _day(r.get("date")), _num(r.get("value"))
        if d is not None and v is not None:
            pts[d] = v
    return {series_key(ep, args): sorted(pts.items())}


def detect(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """What Inspect suggests from a sample: the date-like and numeric fields (shallow), so the owner can map them."""
    dates, nums, seen = [], [], 0
    keys: list[str] = []
    for r in rows[:50]:
        if isinstance(r, dict):
            seen += 1
            for k in r:
                if k not in keys:
                    keys.append(k)
    for k in keys:
        vals = [r.get(k) for r in rows[:50] if isinstance(r, dict) and r.get(k) not in (None, "")]
        if not vals:
            continue
        if sum(_day(v) is not None and not isinstance(v, (int, float)) for v in vals) >= 0.6 * len(vals):
            dates.append(k)
        elif sum(_num(v) is not None for v in vals) >= 0.6 * len(vals):
            nums.append(k)
    return {"fields": keys[:60], "date_fields": dates, "numeric_fields": nums, "rows_seen": seen,
            "suggested": {"date": dates[0], "value": nums[0]} if dates and nums else None}


@dataclass
class Result:
    ok: bool
    url: str  # redacted
    rows: list[dict[str, Any]] = field(default_factory=list)
    status: int | None = None
    ms: float | None = None
    error: str = ""


def secret_for(src: dict[str, Any], settings: Any = None) -> str | None:
    name = str(src.get("auth_secret") or "")
    if (src.get("auth_type") or "none") == "none" or not name.startswith("ds."):
        return None
    from app.security import credentials

    source, _, fld = name[3:].rpartition(".")
    try:
        return credentials.ds_resolve(source, fld, settings)
    except ValueError:
        return None


def run(fetch: primary.Fetch, src: dict[str, Any], ep: dict[str, Any], args: dict[str, Any], settings: Any = None) -> Result:
    """One request to one endpoint, parsed. Never raises for a source problem: the Result says what went wrong (redacted)."""
    import time

    secret = secret_for(src, settings)
    try:
        url, headers = build_url(src, ep, args, secret)
    except SpecError as e:
        return Result(False, "", error=str(e))
    shown = redact_url(url, src, secret)
    t0 = time.monotonic()
    try:
        content = fetch.bytes(url, headers) if headers else fetch.bytes(url)
        rows = parse(content, ep)
    except (primary.FetchError, SpecError) as e:
        msg = str(e)
        if secret:
            msg = msg.replace(secret, "***")
        m = re.search(r"HTTP (\d{3})", msg)
        return Result(False, shown, status=int(m.group(1)) if m else None, ms=round((time.monotonic() - t0) * 1000, 1),
                      error=primary.redact(msg.replace(url, shown))[:300])
    return Result(True, shown, rows, 200, round((time.monotonic() - t0) * 1000, 1))


def as_src(row: Any) -> dict[str, Any]:
    """The dict spec functions read, from a DataSource row (or a dict)."""
    if isinstance(row, dict):
        return row
    return {"key": row.key, "base_url": row.base_url, "auth_type": row.auth_type, "auth_param": row.auth_param, "auth_secret": row.auth_secret}


class SpecCollector(primary.Collector):
    """growth.primary.Collector for a declarative source: collects every endpoint that declares a series, for each `collect` argument set."""

    def __init__(self, row: Any) -> None:
        self.row = row
        self.source = row.key if not isinstance(row, dict) else row["key"]
        self.prefix = self.source
        self.errors: list[str] = []

    def points(self, fetch: primary.Fetch) -> dict[str, list[tuple[date, float]]]:
        src = as_src(self.row)
        eps = self.row.endpoints if not isinstance(self.row, dict) else self.row.get("endpoints", [])
        out: dict[str, list[tuple[date, float]]] = {}
        for raw in eps or []:
            try:
                ep = check_endpoint(raw)
            except SpecError as e:
                self.errors.append(f"{raw.get('name') if isinstance(raw, dict) else '?'}: {e}")
                continue
            if not ep["series"]:
                continue
            for args in ep["collect"] or ([{}] if "{" not in ep["series"] else []):
                res = run(fetch, src, ep, args)
                if not res.ok:
                    self.errors.append(f"{ep['name']} {args}: {res.error}")
                    continue
                for k, v in points(res.rows, ep, args).items():
                    if v:
                        out[k] = v
        return out


def reread(fetch: Any, key: str) -> list[tuple[date, float]] | None:
    """The fact gate's fresh re-read of a series collected by a declarative source ("<source>:<id>"): the endpoint whose series template
    produces this key is called again with the matching arguments. None when no Admin source produces it."""
    prefix = key.split(":", 1)[0]
    try:
        from app.db.session import SessionLocal

        from app.datasources import registry

        with SessionLocal() as db:
            row = registry.row(db, prefix)
            if row is None or row.builtin:
                return None
            src, eps = as_src(row), list(row.endpoints or [])
    except Exception:  # noqa: BLE001
        return None
    for raw in eps:
        try:
            ep = check_endpoint(raw)
        except SpecError:
            continue
        if not ep["series"]:
            continue
        for args in ep["collect"] or [{}]:
            if series_key(ep, args) == key:
                res = run(fetch, src, ep, args)
                if not res.ok:
                    raise ValueError(f"{key}: {res.error}")
                return points(res.rows, ep, args).get(key, [])
    return None
