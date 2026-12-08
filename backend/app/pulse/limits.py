"""The adaptive publication limit (owner, 2026-12-03: "not a fixed 4 a day or a fixed 60-minute gap").

Whether a candidate may go NOW is decided from
(a) its strength: the story's unified score (app/pulse/ranking: momentum, independent sources, agreement between inputs, acceleration),
(b) how busy the channel is: posts by ALL lanes in the last hour and the last 3 hours, and minutes since the last post,
(c) how recent comparable posts (Pulse's own) did against the channel's baseline, once measured (neutral before: app/pulse/metrics),
(d) hard safety ceilings per rolling 3 h and 24 h, for the channel as a whole and for Pulse, that no strength can pass.
A strong story can go soon after another post; a weak one waits (and is re-checked) or is skipped. Every decision has its reason and is
logged by the caller (pl_decisions). The Telegram lane's own caps (app/newsdesk/telegram.over_limit) still apply when anything is sent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# (d) hard ceilings: never exceeded, whatever the story
CHANNEL_3H = 5  # every lane together, rolling 3 hours
CHANNEL_24H = 18  # every lane together, rolling 24 hours
PULSE_3H = 2  # Pulse's own posts, rolling 3 hours
PULSE_24H = 6  # Pulse's own posts, rolling 24 hours
FLOOR = 40.0  # below this strength a candidate never goes
BASE_NEED = 50.0  # the bar on a quiet channel
PER_POST_1H = 12.0  # each post in the last hour raises the bar
PER_POST_3H = 4.0  # each post in the last 3 hours raises it a little
VERY_RECENT = 10.0  # minutes: right after another post the bar is much higher
RECENT = 30.0
WAIT_BAND = 20.0  # within this of the bar: wait and re-check; further below: skip
MIN_COMPARABLE = 3  # comparable posts measured before performance counts


@dataclass(frozen=True)
class Load:
    last_1h: int = 0  # all lanes
    last_3h: int = 0
    last_24h: int = 0
    pulse_3h: int = 0
    pulse_24h: int = 0
    minutes_since_last: float | None = None



def performance_adjustment(perf: dict[str, Any] | None) -> tuple[float, str]:
    """(points added to the bar, why). perf: {"ratio": comparable median / channel median, "n": comparable posts}. Neutral until measured."""
    if not perf or perf.get("ratio") is None or int(perf.get("n") or 0) < MIN_COMPARABLE:
        return 0.0, "performance: not measured yet (neutral)"
    r = float(perf["ratio"])
    adj = max(-10.0, min(15.0, (1.0 - r) * 20.0))
    return round(adj, 1), f"performance: comparable posts at {r:.2f}x the channel's baseline ({int(perf['n'])} posts): bar {adj:+.1f}"


def decide(strength: float, load: Load, perf: dict[str, Any] | None = None) -> dict[str, Any]:
    """{"ok", "action": publish | wait | skip, "reason", "need", "strength", "inputs"}."""
    inputs = {"strength": strength, "load": load.__dict__, "perf": perf or None,
              "ceilings": {"channel_3h": CHANNEL_3H, "channel_24h": CHANNEL_24H, "pulse_3h": PULSE_3H, "pulse_24h": PULSE_24H}}

    def out(ok: bool, action: str, reason: str, need: float | None = None) -> dict[str, Any]:
        return {"ok": ok, "action": action, "reason": reason, "need": need, "strength": strength, "inputs": inputs}

    # (d) hard ceilings first: no strength passes them
    if load.last_3h >= CHANNEL_3H:
        return out(False, "wait", f"hard ceiling: {load.last_3h} channel posts in the last 3 hours (at most {CHANNEL_3H})")
    if load.last_24h >= CHANNEL_24H:
        return out(False, "wait", f"hard ceiling: {load.last_24h} channel posts in 24 hours (at most {CHANNEL_24H})")
    if load.pulse_3h >= PULSE_3H:
        return out(False, "wait", f"hard ceiling: {load.pulse_3h} Pulse posts in the last 3 hours (at most {PULSE_3H})")
    if load.pulse_24h >= PULSE_24H:
        return out(False, "wait", f"hard ceiling: {load.pulse_24h} Pulse posts in 24 hours (at most {PULSE_24H})")
    if strength < FLOOR:
        return out(False, "skip", f"too weak: strength {strength:.0f} (never below {FLOOR:.0f})")
    # (b) how busy the channel is
    need = BASE_NEED + PER_POST_1H * load.last_1h + PER_POST_3H * load.last_3h
    why = [f"{load.last_1h} posts in 1 h, {load.last_3h} in 3 h"]
    if load.minutes_since_last is not None and load.minutes_since_last < VERY_RECENT:
        need += 25.0
        why.append(f"last post {load.minutes_since_last:.0f} min ago")
    elif load.minutes_since_last is not None and load.minutes_since_last < RECENT:
        need += 10.0
        why.append(f"last post {load.minutes_since_last:.0f} min ago")
    # (c) how comparable posts did
    adj, perf_why = performance_adjustment(perf)
    need = round(min(100.0, need + adj), 1)
    why.append(perf_why)
    detail = "; ".join(why)
    # (a) the story's strength against the bar
    if strength >= need:
        return out(True, "publish", f"publish: strength {strength:.0f} ≥ bar {need:.0f} ({detail})", need)
    if strength >= need - WAIT_BAND:
        return out(False, "wait", f"wait: strength {strength:.0f} < bar {need:.0f} now ({detail}); re-checked on the next run", need)
    return out(False, "skip", f"skip: strength {strength:.0f} far below bar {need:.0f} ({detail})", need)
