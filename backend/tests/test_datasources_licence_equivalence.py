"""The ONE licence gate (app.datasources.licence) gives every existing source the same decision as the four registries did before it.

The OLD functions below are frozen copies of the code this layer replaced (growth/sources.py commercial_ok / confirmed / rights_missing /
publish_ok / status / may_collect / publishable, terminal/findings.confirmed_sources, newsdesk/sources.feeds_for's "compliant" check and
terminal/edpublish's FEED_LICENCE == PERMITTED check, as of 734f039 + x-original). Every registered source name, alias and label, plus
unknown names, is compared across production / not production and several CONFIRMED_DATA_SOURCES values.
"""

from __future__ import annotations

import itertools
from types import SimpleNamespace
from typing import Any

import pytest

from app.datasources import licence, registry
from app.growth import sources as gsrc
from app.newsdesk import sources as nds


@pytest.fixture(autouse=True)
def _no_admin_overlay():
    licence.set_overlay(set())  # no Admin confirmations: the comparison is about the code registries + the env var
    yield
    licence.invalidate()


# --- frozen OLD logic ----------------------------------------------------------------------------------------------------------


def old_commercial_ok(name: str) -> bool:
    s = gsrc.SOURCES.get(gsrc.canonical(name))
    return bool(s and s.commercial_ok)


def old_confirmed(settings: Any) -> set[str]:
    raw = str(getattr(settings, "confirmed_data_sources", "") or "")
    return {gsrc.canonical(x) for x in raw.split(",") if x.strip()}


def old_rights_missing(names: list[str], settings: Any) -> list[str]:
    ok = old_confirmed(settings)
    return [str(n) for n in names if not (old_commercial_ok(n) and gsrc.canonical(n) in ok)]


def old_publish_ok(names: list[str], settings: Any) -> bool:
    return bool(names) and not old_rights_missing(names, settings)


def old_status(name: str, settings: Any) -> str:
    s = gsrc.SOURCES.get(gsrc.canonical(name))
    if s is None:
        return "unknown"
    if not s.commercial_ok:
        return "blocked"
    return "publishable" if gsrc.canonical(name) in old_confirmed(settings) else "awaiting owner confirmation"


def old_may_collect(name: str, settings: Any) -> bool:
    if name == "yahoo":
        return False
    if old_commercial_ok(name) or (gsrc.SOURCES.get(gsrc.canonical(name)) and gsrc.SOURCES[gsrc.canonical(name)].store_only):
        return True
    return not bool(getattr(settings, "is_production", False))


def old_publishable(names: list[str]) -> bool:
    return bool(names) and all(old_commercial_ok(n) for n in names)


def old_feed_permitted(name: Any) -> bool:
    return nds.FEED_LICENCE.get(str(name or "").strip(), nds.UNCLEAR) == nds.PERMITTED


def old_feeds_for_compliant(stored: list[dict[str, Any]]) -> list[dict[str, Any]]:
    stored = [f for f in stored if f.get("url") not in nds.RETIRED_FEEDS]
    out, have = [], set()
    for f in [*stored, *nds.EXTRA_FEEDS, *nds.WORLDMONITOR_FEEDS, *nds.COMPLIANT_FEEDS]:
        if f.get("url") not in have and old_feed_permitted(f.get("name")):
            have.add(f.get("url"))
            out.append(f)
    return out


# --- the inputs -----------------------------------------------------------------------------------------------------------------

PROD_VALUE = "SEC EDGAR,exchange announcements,alternative_me,eia,fred"  # settings.py default = production's value (prod_config_redacted)
CONFIRMED_VALUES = (PROD_VALUE, "", "hyperliquid,bls,ecb", " SEC EDGAR , eia ,FRED,unknownsrc,Yahoo", "coinbase,binance,liquidations,derived_hl")
UNKNOWN = ("Reuters", "", "foo", "SEC", "Yahoo Finance", "U.S. EIA", "Hyperliquid", "HYPERLIQUID", "rss:nonsense", "World Bank ")


def all_names() -> list[str]:
    names = set(gsrc.SOURCES) | {s.label for s in gsrc.SOURCES.values()} | set(gsrc.ALIASES) | set(gsrc.ALIASES.values()) | set(UNKNOWN)
    for v in CONFIRMED_VALUES:
        names |= {x for x in v.split(",")}
    return sorted(names)


def settings_variants() -> list[Any]:
    return [SimpleNamespace(confirmed_data_sources=v, is_production=p) for v in CONFIRMED_VALUES for p in (True, False)]


# --- the comparison -------------------------------------------------------------------------------------------------------------


def test_every_registered_source_gets_the_same_decision_as_before() -> None:
    names, diffs, checked = all_names(), [], 0
    for s in settings_variants():
        assert gsrc.confirmed(s) == old_confirmed(s)
        for n in names:
            pairs = {
                "commercial_ok": (gsrc.commercial_ok(n), old_commercial_ok(n)),
                "rights_missing": (gsrc.rights_missing([n], s), old_rights_missing([n], s)),
                "publish_ok": (gsrc.publish_ok([n], s), old_publish_ok([n], s)),
                "status": (gsrc.status(n, s), old_status(n, s)),
                "may_collect": (gsrc.may_collect(n, s), old_may_collect(n, s)),
                "publishable": (gsrc.publishable([n]), old_publishable([n])),
                "radar_cleared": (n.lower() in licence.effective_confirmed(s), n.lower() in old_confirmed(s)),  # radar/claims.py, research.py
                "gate_publish": (licence.allowed(n, "publish", s), not old_rights_missing([n], s)),
                "gate_detect": (licence.allowed(n, "detect", s), old_commercial_ok(n)),
                "gate_internal": (licence.allowed(n, "internal", s), old_may_collect(n, s)),
            }
            for what, (new, old) in pairs.items():
                checked += 1
                if new != old:
                    diffs.append((what, n, s.confirmed_data_sources, s.is_production, new, old))
    # The one deliberate difference: the old may_collect compared the RAW name with "yahoo", so "Yahoo" (capitalised) was collectable
    # outside production. The gate canonicalises first: Yahoo is never used under any spelling (stricter; production is unchanged).
    assert {d[:2] for d in diffs} <= {("may_collect", "Yahoo"), ("gate_internal", "Yahoo")}, diffs[:10]
    assert all(d[3] is False and d[4] is False and d[5] is True for d in diffs)
    assert checked > 5000


def test_multi_source_lists_and_the_terminal_wrappers_match() -> None:
    from app.terminal import findings as tf

    names = [n for n in all_names() if n][:40]
    for s in settings_variants():
        assert tf.confirmed_sources(s) == old_confirmed(s)
        for combo in itertools.combinations(names, 2):
            assert gsrc.rights_missing(list(combo), s) == old_rights_missing(list(combo), s)
            assert gsrc.publish_ok(list(combo), s) == old_publish_ok(list(combo), s)
            fake = SimpleNamespace(sources=list(combo))
            assert tf.rights_missing(fake, s) == old_rights_missing(list(combo), s)  # type: ignore[arg-type]
        assert gsrc.publish_ok([], s) is False and gsrc.rights_missing([], s) == []


def test_every_news_feed_gets_the_same_decision_as_before() -> None:
    feed_names = set(nds.FEED_LICENCE) | {f["name"] for f in [*nds.DEFAULT_FEEDS, *nds.EXTRA_FEEDS, *nds.WORLDMONITOR_FEEDS, *nds.COMPLIANT_FEEDS]}
    variants = feed_names | {f" {n} " for n in feed_names} | {n.lower() for n in feed_names} | {n.upper() for n in feed_names} | {"Reuters", "", "AP"}
    for n in sorted(variants):
        assert licence.allowed(registry.feed_key(n), "publish") == old_feed_permitted(n), n  # newsdesk feeds_for + terminal/edpublish
    assert licence.allowed(registry.feed_key(None), "publish") is False


def test_feeds_for_compliant_is_unchanged() -> None:
    stored = [*nds.DEFAULT_FEEDS, {"name": "Reuters", "url": "https://example.com/reuters.xml"}, {"name": "bbc", "url": "https://example.com/bbc"},
              {"name": "SEC Statements", "url": "https://www.sec.gov/news/statements.rss"},
              {"name": "MarketWatch", "url": next(iter(nds.RETIRED_FEEDS))}]
    assert nds.feeds_for(stored, {"feeds_policy": "compliant"}) == old_feeds_for_compliant(stored)
    assert nds.feeds_for([], {"feeds_policy": "compliant"}) == old_feeds_for_compliant([])


def test_edpublish_credit_uses_the_same_outlets() -> None:
    from app.terminal import edpublish

    for name in sorted(set(nds.FEED_LICENCE) | {"Reuters", " BBC ", "SEC"}):
        d = SimpleNamespace(sources=[{"name": name, "tier": 2, "kind": "news"}])
        assert (edpublish._credit(d) is not None) == old_feed_permitted(name), name  # type: ignore[arg-type]
