"""One ranking for every story (owner, 2026-12-03): Trending Topics, Radar early themes, News Desk events and manual submissions that tell
the same story are ONE candidate with one score, and its stage. Only our permitted, non-Telegram sources feed it.

Signals (all shown on the dashboard): which sources, how many independent ones (different owners: app/pulse/verify.owner_of), how many
major outlets, which inputs carry it, and the growth rate (momentum points per hour, new independent sources per hour).

score (0-100) = 0.6 x the strongest input's own score (Trending's topic score, the radar's strength x 100, the desk's virality, 60 for a
                    manual submission)
              + 6 per independent reliable source (at most 5 counted: +30)
              + 4 per further input that carries the same story (Trending AND the Radar AND the desk: agreement)
              + up to 10 for acceleration (new independent sources per hour in the last hour x 4, plus a fifth of the momentum's speed-up)

Stage (thresholds below, tested in tests/test_pulse_20261203.py):
- mainstream: broad coverage (>= MAINSTREAM_INDEPENDENT independent sources or >= MAINSTREAM_MAJORS major outlets) and growth flattening
  (no more new sources per hour than before, momentum no longer speeding up). Broad but still speeding up: accelerating.
- accelerating: >= ACCEL_MIN_INDEPENDENT independent sources and the growth rate itself rising (more new sources per hour in the last hour
  than in the two before, or >= ACCEL_NEW_SOURCES_2H new sources in 2 hours, or momentum speeding up by >= ACCEL_MOMENTUM points an hour).
- emerging: few sources (<= EMERGING_MAX_INDEPENDENT independent) and growing from a low base (momentum or sources rising in the last hour,
  or first seen within the last hour).
- steady: none of these (some coverage, not growing): followed, never recommended ahead of a growing story.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

MAINSTREAM_INDEPENDENT = 5
MAINSTREAM_MAJORS = 3
ACCEL_MIN_INDEPENDENT = 2
ACCEL_NEW_SOURCES_2H = 2
ACCEL_MOMENTUM = 5.0  # points per hour faster than before
EMERGING_MAX_INDEPENDENT = 2
MANUAL_MOMENTUM = 60.0
ORIGIN_NAMES = {"trending": "Trending Topics", "radar": "the Radar", "desk": "the News Desk", "manual": "your submission"}


@dataclass(frozen=True)
class Rates:
    m1: float  # momentum points per hour, last hour
    m0: float  # momentum points per hour, the two hours before
    r1: float  # new independent sources per hour, last hour
    r0: float  # new independent sources per hour, the two hours before
    new_2h: int  # new independent sources in the last 2 hours
    span_h: float  # hours of history


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _at(points: list[list[Any]], when: datetime) -> tuple[float, int] | None:
    """The newest point at or before `when`: (momentum, independent)."""
    best = None
    for p in points:
        t = _aware(datetime.fromisoformat(p[0]))
        if t <= when:
            best = (float(p[1]), int(p[2]) if len(p) > 2 else 0)
    return best


def rates(points: list[list[Any]], now: datetime) -> Rates:
    if not points:
        return Rates(0.0, 0.0, 0.0, 0.0, 0, 0.0)
    cur = _at(points, now) or (float(points[-1][1]), int(points[-1][2]) if len(points[-1]) > 2 else 0)
    first = _aware(datetime.fromisoformat(points[0][0]))
    h1 = _at(points, now - timedelta(hours=1)) or (float(points[0][1]), int(points[0][2]) if len(points[0]) > 2 else 0)
    h3 = _at(points, now - timedelta(hours=3)) or (float(points[0][1]), int(points[0][2]) if len(points[0]) > 2 else 0)
    span = max(0.0, (now - first).total_seconds() / 3600)
    h2 = _at(points, now - timedelta(hours=2)) or (float(points[0][1]), int(points[0][2]) if len(points[0]) > 2 else 0)
    return Rates(m1=cur[0] - h1[0], m0=(h1[0] - h3[0]) / 2, r1=float(cur[1] - h1[1]), r0=(h1[1] - h3[1]) / 2, new_2h=cur[1] - h2[1], span_h=round(span, 2))


def stage(independent: int, majors: int, r: Rates, first_seen: datetime, now: datetime) -> str:
    accelerating = r.r1 > r.r0 or r.new_2h >= ACCEL_NEW_SOURCES_2H or r.m1 >= r.m0 + ACCEL_MOMENTUM
    if independent >= MAINSTREAM_INDEPENDENT or majors >= MAINSTREAM_MAJORS:
        flattening = r.r1 <= r.r0 and r.m1 < r.m0 + ACCEL_MOMENTUM
        return "mainstream" if flattening else "accelerating"
    if independent >= ACCEL_MIN_INDEPENDENT and accelerating:
        return "accelerating"
    if independent <= EMERGING_MAX_INDEPENDENT and (r.m1 > 0 or r.r1 > 0 or _aware(first_seen) >= now - timedelta(hours=1)):
        return "emerging"
    return "steady"


def score(momenta: list[float], independent: int, n_origins: int, r: Rates) -> float:
    base = 0.6 * max(momenta or [0.0])
    accel = min(10.0, max(0.0, r.r1 * 4 + max(0.0, r.m1 - r.m0) / 5))
    return round(min(100.0, base + 6 * min(independent, 5) + 4 * max(0, n_origins - 1) + accel), 1)


def majors(names: list[str]) -> int:
    from app.trending import rank
    from app.trending.sensitive import outlet_key

    main = {outlet_key(m) for m in rank.MAINSTREAM}
    return len({outlet_key(n) for n in names if outlet_key(n) in main})


def why(st: str, independent: int, names: list[str], major_n: int, r: Rates, origins: list[str], momentum: float) -> str:
    """Why it's trending, in one plain sentence built from the signals."""
    parts = []
    if independent:
        parts.append(f"{independent} independent source{'s' if independent != 1 else ''} ({', '.join(names[:3])}{'…' if len(names) > 3 else ''})")
    else:
        parts.append("no independent source yet")
    if r.new_2h > 0:
        parts.append(f"{r.new_2h} new in the last 2 hours")
    if major_n:
        parts.append(f"{major_n} major outlet{'s' if major_n != 1 else ''}")
    if abs(r.m1) >= 1:
        parts.append(f"momentum {'+' if r.m1 > 0 else ''}{r.m1:.0f} in the last hour (now {momentum:.0f})")
    seen = ", ".join(ORIGIN_NAMES.get(o, o) for o in dict.fromkeys(origins))
    label = {"emerging": "Emerging", "accelerating": "Accelerating", "mainstream": "Already mainstream", "steady": "Steady"}.get(st, st)
    return f"{label}: {'; '.join(parts)}; seen in {seen}."[:400]
