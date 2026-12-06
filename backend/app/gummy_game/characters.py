"""The characters of the game (owner, 2026-12-02: "Launch BAKED Tamagotchi ... Reuse the existing GUMMY game engine. Do not build a separate
system"). One engine, one service, one story, one chat ticker; a Character says whose rules, words, colours, stored state, players, token
and settings they work on.

    with characters.use("baked"):
        await service.tick_job(db, client, settings)

Nothing selected = GUMMY, exactly as before BAKED existed. The selection is a context variable: each request, job and asyncio task has its
own, and asyncio.to_thread carries it along, so one character's pass can never touch the other's state."""

from __future__ import annotations

import contextlib
import importlib
import json
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator

HERE = Path(__file__).parent


@dataclass(frozen=True)
class Character:
    key: str
    name: str
    prefix: str  # callback data: gg:feed
    command: str
    state_key: str  # the game's document in ex_settings
    rules_file: str
    words: str  # the module with his jobs, adventures, templates and persona
    mint: str
    market_key: str  # ex_settings: our own price samples
    trades_key: str  # ex_settings: the last transaction announced
    links: dict[str, str] = field(default_factory=dict)
    friend_start: str = "ggfriend"
    forget_start: str = "ggforget"
    site_path: str = "/earn/gummy"
    emoji: str = "🍬"
    home: str = "the Price Chat group: t.me/thepricechat"
    trade_card_color: tuple[int, int, int] | None = None
    swaps_only: bool = False  # announce buys and sells only (no transfers or liquidity), aggregated above AGGREGATE_OVER a minute

    @property
    def mint_chart(self) -> str:
        return f"https://dexscreener.com/solana/{self.mint}"


GUMMY = Character(
    key="gummy", name="GUMMY", prefix="gg:", command="/gummy", state_key="gummy_life", rules_file="rules.json", words="app.gummy_game.story",
    mint="H7bTHGb5Cvo5fGe5jBDNDPUv8KykQnzyZA3qZ8sH7yxw", market_key="earn.gummy.samples", trades_key="gummy_trades",
    links={"website": "https://gummyonsol.com/", "x": "https://x.com/gummyonsolana", "telegram": "https://t.me/thegummyonsolana",
           "dexscreener": "https://dexscreener.com/solana/H7bTHGb5Cvo5fGe5jBDNDPUv8KykQnzyZA3qZ8sH7yxw"})

# BAKED's mint was checked on 2026-12-02 against the chain (SPL Token, 6 decimals, no mint or freeze authority), CoinGecko id "baked"
# (x.com/bakedtoken, t.me/bakedissolana), Jupiter (verified) and DEX Screener (the same links). A pump.fun copy exists: ignored.
BAKED = Character(
    key="baked", name="BAKED", prefix="bk:", command="/baked", state_key="baked_life", rules_file="baked_rules.json",
    words="app.gummy_game.baked_story", mint="CQbXk942c6GPcRwtZ2WMFP5JcQ9NqbXtb8jUewBi7GoT", market_key="earn.baked.samples",
    trades_key="baked_trades",
    links={"x": "https://x.com/bakedtoken", "telegram": "https://t.me/bakedonsol",
           "dexscreener": "https://dexscreener.com/solana/CQbXk942c6GPcRwtZ2WMFP5JcQ9NqbXtb8jUewBi7GoT"},
    friend_start="bkfriend", forget_start="bkforget", site_path="/earn/baked", emoji="💚", home="t.me/bakedonsol", swaps_only=True)

ALL: dict[str, Character] = {c.key: c for c in (GUMMY, BAKED)}
_current: ContextVar[Character] = ContextVar("game_character", default=GUMMY)


def current() -> Character:
    return _current.get()


def get(key: str) -> Character:
    return ALL[key]


def other(c: Character | None = None) -> Character:
    c = c or current()
    return BAKED if c.key == "gummy" else GUMMY


@contextlib.contextmanager
def use(key: str | Character) -> Iterator[Character]:
    c = key if isinstance(key, Character) else ALL[key]
    token = _current.set(c)
    try:
        yield c
    finally:
        _current.reset(token)


@lru_cache(maxsize=None)
def _rules(file: str) -> dict[str, Any]:
    r = json.loads((HERE / file).read_text(encoding="utf-8"))
    from app.gummy_game import g2_words  # G2's achievements (the rules file's own, if it ever has them, win)

    for k, a in g2_words.ACHIEVEMENTS.get(file, {}).items():
        r.setdefault("achievements", {}).setdefault(k, a)
    return r


def rules() -> dict[str, Any]:
    return _rules(current().rules_file)


def words() -> Any:
    """His words (JOBS, ADVENTURES, TEMPLATES, PERSONA...): a module."""
    return importlib.import_module(current().words)


def abilities_words() -> Any:
    """GOALS, MISSIONS, CHALLENGES: GUMMY's live in abilities.py, anyone else's in his words module."""
    return importlib.import_module("app.gummy_game.abilities") if current().key == "gummy" else words()


def setting(settings: Any, name: str, default: Any = "") -> Any:
    """GUMMY_LIFE_MODE -> settings.gummy_life_mode; BAKED_LIFE_MODE -> settings.baked_life_mode; a setting he doesn't have = default."""
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    v = getattr(settings, f"{current().key}_{name}", None)
    return default if v is None or v == "" else v


def player_model() -> Any:
    """His caretakers' table: gg_players (GUMMY) or bk_players (BAKED). Independent records; the same Telegram id may be in both."""
    from app.models.gummy_life import BkPlayer, GgPlayer

    return GgPlayer if current().key == "gummy" else BkPlayer
