"""Resolve connector credentials: dashboard-saved secrets first, then .env.

This is the only module that reads secret values. Callers receive plain strings
and must never log, return or forward them (in particular: never into a prompt).
"""

import re
from dataclasses import dataclass
from functools import lru_cache

from app.config.settings import Settings, get_settings
from app.security.secrets import SecretInfo, SecretStore

# name in the store -> attribute on Settings (.env fallback)
KNOWN_SECRETS: dict[str, str] = {
    "telegram_bot_token": "telegram_bot_token",
    "telegram_api_hash": "telegram_api_hash",
    "telegram_session": "telegram_session",  # Telethon StringSession (encrypted at rest like every secret)
    "x_bearer_token": "x_bearer_token",
    "x_api_key": "x_api_key",
    "x_api_secret": "x_api_secret",
    "x_access_token": "x_access_token",
    "x_access_token_secret": "x_access_token_secret",
    # YouTube (read-only): an API key, or a Google OAuth client + the refresh token from the consent screen.
    "youtube_api_key": "youtube_api_key",
    "youtube_client_id": "youtube_client_id",
    "youtube_client_secret": "youtube_client_secret",
    "youtube_refresh_token": "youtube_refresh_token",
    # Member sign-in with X (OAuth 2.0), deliberately separate from the brand connector's keys above
    "x_member_client_id": "x_member_client_id",
    # Member sign-in with Google: a dedicated OAuth Web client (the YouTube connector keeps its own client + token)
    "google_member_client_id": "google_member_client_id",
    "google_member_client_secret": "google_member_client_secret",
    # Email sign-in codes (Resend): sending access; a full-access key also lets the owner set up the domain from the dashboard
    "resend_api_key": "resend_api_key",
    # Anthropic: the News Desk / Terminal / Trending writers and the Intelligence Engine's cloud model
    "anthropic_api_key": "anthropic_api_key",
    # News Desk image relevance check only (app/newsdesk/editor.vision); never used by any writer
    "newsdesk_vision_api_key": "newsdesk_vision_api_key",
    # The Terminal's AI editor: its cloud fallback only (app/terminal/editor, intel router editor.decide)
    "terminal_editor_api_key": "terminal_editor_api_key",
    # Kiwi AI Investment Committee: the OpenAI backend (app/committee/llm.py). A ChatGPT subscription is not an API key.
    "openai_api_key": "openai_api_key",
    "x_member_client_secret": "x_member_client_secret",
    # Combot official API key (group admin) for importing legacy Telegram reputation
    "combot_api_key": "combot_api_key",
    # Brand Manager: the TikTok app's client credentials (members' TikTok tokens are stored by app/brand_manager/tiktok.py)
    "tiktok_client_key": "tiktok_client_key",
    "tiktok_client_secret": "tiktok_client_secret",
    # Vortex trade checks: the bearer token of the owner's home AI on /api/vortex/* (app/tradingos/assist.py)
    "vortex_assist_token": "vortex_assist_token",
    # Customer Vortex jobs only (public trade checks, AI Committee): never the owner's ask (app/api/routes/vortex.py)
    "vortex_customer_token": "vortex_customer_token",
    # Affiliate partners: Surfshark's TUNE (HasOffers) Affiliate API, read-only reports of our conversions (app/partners/providers/tune.py)
    "surfshark_tune_network_id": "surfshark_tune_network_id",
    "surfshark_tune_api_key": "surfshark_tune_api_key",
}


# .env names that differ from the store name (shown to the owner and written by Settings › API keys)
ENV_NAMES: dict[str, str] = {}


def env_name(name: str) -> str:
    return ENV_NAMES.get(name, name.upper())


@lru_cache
def _store_for(path: str) -> SecretStore:
    from pathlib import Path

    return SecretStore(Path(path))


def secret_store(settings: Settings | None = None) -> SecretStore:
    settings = settings or get_settings()
    return _store_for(str(settings.secrets_file))


def resolve(name: str, settings: Settings | None = None) -> str | None:
    settings = settings or get_settings()
    value = secret_store(settings).get(name)
    if value:
        return value
    env = getattr(settings, KNOWN_SECRETS[name], None)
    if env is not None:
        raw = env.get_secret_value().strip()
        return raw or None
    return None


def info(name: str, settings: Settings | None = None) -> SecretInfo:
    settings = settings or get_settings()
    store = secret_store(settings)
    saved = store.saved_at(name)
    if saved is not None:
        return SecretInfo(name, True, "dashboard", saved)
    env = getattr(settings, KNOWN_SECRETS[name], None)
    if env is not None and env.get_secret_value().strip():
        return SecretInfo(name, True, "env", None)
    return SecretInfo(name, False, None, None)


# --- data-source keys (Admin › Data Sources › Auth, 2026-12-17) -------------------------------------------------------------------
# A data API's key lives in the same encrypted store under a dynamic name "ds.<source>.<field>", so adding a keyed API needs no code
# change and no Railway variable. Values are only ever read by the data layer (app/datasources, growth.primary.secret) and never returned.
DS_NAME = re.compile(r"^ds\.[a-z0-9_:-]{1,60}\.[a-z0-9_]{1,32}$")
# a built-in source's .env / Railway variable (Settings attribute), the fallback when nothing is saved in Admin
DS_ENV: dict[str, str] = {"ds.eia.api_key": "eia_api_key", "ds.bls.api_key": "bls_api_key", "ds.fred.api_key": "fred_api_key"}


def ds_name(source: str, field: str = "api_key") -> str:
    name = f"ds.{source}.{field}"
    if not DS_NAME.match(name):
        raise ValueError("invalid data-source credential name")
    return name


def ds_resolve(source: str, field: str = "api_key", settings: Settings | None = None) -> str | None:
    settings = settings or get_settings()
    name = ds_name(source, field)
    value = secret_store(settings).get(name)
    if value:
        return value
    env = getattr(settings, DS_ENV.get(name, ""), None) if name in DS_ENV else None
    if env is not None:
        raw = env.get_secret_value().strip() if hasattr(env, "get_secret_value") else str(env).strip()
        return raw or None
    return None


def ds_info(source: str, field: str = "api_key", settings: Settings | None = None) -> SecretInfo:
    settings = settings or get_settings()
    name = ds_name(source, field)
    saved = secret_store(settings).saved_at(name)
    if saved is not None:
        return SecretInfo(name, True, "dashboard", saved)
    env = getattr(settings, DS_ENV[name], None) if name in DS_ENV else None
    if env is not None and (env.get_secret_value() if hasattr(env, "get_secret_value") else str(env)).strip():
        return SecretInfo(name, True, "env", None)
    return SecretInfo(name, False, None, None)


def ds_set(source: str, field: str, value: str, settings: Settings | None = None) -> None:
    secret_store(settings or get_settings()).set(ds_name(source, field), value)


def ds_delete(source: str, field: str, settings: Settings | None = None) -> None:
    secret_store(settings or get_settings()).delete(ds_name(source, field))


def telegram_token(settings: Settings | None = None) -> str | None:
    return resolve("telegram_bot_token", settings)


@dataclass(frozen=True, slots=True)
class XCredentials:
    bearer_token: str | None
    api_key: str | None
    api_secret: str | None
    access_token: str | None
    access_token_secret: str | None

    @property
    def app_only(self) -> bool:
        return bool(self.bearer_token)

    @property
    def user_context(self) -> bool:
        return all((self.api_key, self.api_secret, self.access_token, self.access_token_secret))

    @property
    def configured(self) -> bool:
        return self.app_only or self.user_context

    def __repr__(self) -> str:  # never print values
        return f"XCredentials(app_only={self.app_only}, user_context={self.user_context})"


def x_credentials(settings: Settings | None = None) -> XCredentials:
    return XCredentials(
        resolve("x_bearer_token", settings),
        resolve("x_api_key", settings),
        resolve("x_api_secret", settings),
        resolve("x_access_token", settings),
        resolve("x_access_token_secret", settings),
    )
