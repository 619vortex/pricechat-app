"""Application settings. All configuration and secrets come from environment / .env."""

from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.telegram import destinations
PROJECT_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = PROJECT_ROOT / "data"
SEED_DIR = Path(__file__).resolve().parents[2] / "seeds"  # backend/seeds, wherever the backend folder is deployed

_LOCAL = ("localhost", "127.0.0.1", "0.0.0.0", "[::1]")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Price Chat"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = f"sqlite:///{(DATA_DIR / 'price_chat.db').as_posix()}"

    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    # Model layer. Only app.providers.factory interprets provider names and provider-specific keys.
    llm_provider: str = "ollama"
    llm_model: str = "llama3.1:8b"
    llm_temperature: float = 0.7
    llm_timeout_seconds: float = 120.0
    # Strong-tier (e.g. gemma3:27b) background analysis: loading the model can take a while.
    llm_strong_timeout_seconds: float = Field(300.0, ge=30)

    embedding_provider: str = "ollama"  # "none" disables semantic retrieval
    embedding_model: str = "nomic-embed-text"

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_keep_alive: str = "30m"

    # IANA zone for "today"/"yesterday" (e.g. Asia/Dubai). Empty = this computer's zone.
    timezone: str = ""

    # Agent runtime
    conversation_window: int = Field(20, ge=2, le=200)  # recent messages sent with each request
    memory_recall_limit: int = Field(6, ge=0, le=50)
    memory_prompt_char_budget: int = Field(4000, ge=500, le=50000)
    # Cosine similarity a memory needs to count as a meaning match. Calibrated for nomic-embed-text;
    # re-check it if you change EMBEDDING_MODEL.
    retrieval_min_similarity: float = Field(0.60, ge=0.0, le=1.0)

    seed_file: Path = SEED_DIR / "price_chat.json"

    # Task → model routing tiers (see app/ai/routing.py; per-task overrides are set in the dashboard)
    model_tier_fast: str = "llama3.1:8b"
    model_tier_strong: str = "gemma3:27b"

    # Telegram (official Bot API). The token is a secret: .env only, never logged or sent to the browser.
    telegram_bot_token: SecretStr | None = None
    telegram_api_base: str = "https://api.telegram.org"
    telegram_long_poll_seconds: int = Field(10, ge=0, le=50)
    telegram_listen_seconds: int = Field(90, ge=0, le=600)  # each ingest run keeps long-polling this long (0 = one batch, the old way)

    # Background jobs
    scheduler_enabled: bool = True
    job_telegram_ingest_seconds: int = Field(20, ge=5)
    job_community_process_seconds: int = Field(60, ge=10)
    job_community_topics_seconds: int = Field(300, ge=30)
    job_summary_recent_seconds: int = Field(10800, ge=300)
    job_summary_daily_seconds: int = Field(3600, ge=300)
    job_memory_extraction_seconds: int = Field(1800, ge=300)
    job_opportunities_seconds: int = Field(3600, ge=300)
    job_knowledge_reindex_seconds: int = Field(1800, ge=300)

    # Community intelligence tuning (similarities calibrated for nomic-embed-text)
    community_topic_similarity: float = Field(0.75, ge=0, le=1)
    community_question_similarity: float = Field(0.80, ge=0, le=1)
    community_topic_min_messages: int = Field(3, ge=2)
    community_topic_min_participants: int = Field(2, ge=1)
    community_recurring_min_asks: int = Field(2, ge=2)
    community_summary_min_messages: int = Field(8, ge=1)

    # Secrets saved from the dashboard (Windows DPAPI-encrypted). .env values above/below are the fallback.
    secrets_file: Path = DATA_DIR / "secrets.dpapi"

    # X (official X API v2). Credentials can be saved from the dashboard instead of .env.
    x_bearer_token: SecretStr | None = None
    # YouTube (read-only, official Data API v3). Usually entered on the dashboard (YouTube page) instead.
    youtube_api_key: SecretStr | None = None
    youtube_client_id: SecretStr | None = None
    youtube_client_secret: SecretStr | None = None
    # "Sign in with Google" for members: its own OAuth Web client (falls back to the YouTube client when unset).
    # Authorized redirect URI: {members_public_url}/api/members/auth/google/callback
    google_member_client_id: SecretStr | None = None
    google_member_client_secret: SecretStr | None = None
    youtube_refresh_token: SecretStr | None = None
    youtube_api_base: str = "https://www.googleapis.com/youtube/v3"
    google_auth_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_token_url: str = "https://oauth2.googleapis.com/token"
    # Must match the redirect URI registered on the Google OAuth client (only for the OAuth option).
    youtube_redirect_uri: str = "http://127.0.0.1:8000/api/youtube/oauth/callback"
    dashboard_url: str = "http://127.0.0.1:5173/admin"  # where the internal dashboard lives (behind the admin login)
    # Community members (website sign-in). ONE canonical public address (scheme + host + port, no trailing slash):
    # the website redirects other hosts (e.g. localhost) to it, and the member OAuth callbacks are derived from it:
    #   {members_public_url}/api/members/auth/google/callback  and  {members_public_url}/api/members/auth/x/callback
    # Register exactly those on the Google OAuth client and the X app. Use the real https address once deployed.
    members_public_url: str = "http://127.0.0.1:5173"
    # The Kiwi VPN browser extension(s) allowed to use /api/members/vpn/browser. A Chrome Web Store listing gets its own id: add it here.
    vpn_extension_origins: list[str] = ["chrome-extension://gfajopjikiojbdlgmimbcmcnffbnjpfi"]
    # The one store-review account (app/vpn/reviewer.py). All three or it stays off. Until: YYYY-MM-DD, UTC.
    vpn_reviewer_email: str = ""
    vpn_reviewer_password_hash: SecretStr | None = None
    vpn_reviewer_until: str = ""
    # Vortex Realm online: the WebSocket URL the game connects to (the API host itself: Vercel's proxy carries no WebSockets).
    # Empty = derived from the ticket request's own host.
    realm_ws_url: str = ""
    # Only if a provider must use a different callback than the derived one (normally leave empty).
    member_google_redirect_uri: str | None = None
    member_x_redirect_uri: str | None = None
    member_session_days: int = Field(30, ge=1, le=365)
    # Passwordless email sign-in (members/email_login.py). Codes are sent through Resend (resend.com); the API key is
    # saved encrypted on Settings › API keys (or RESEND_API_KEY). The sender's domain must be verified at Resend.
    resend_api_key: SecretStr | None = None
    # Kiwi VPN payments (app/vpn/billing.py). Without both keys of a provider, that way of paying is simply off.
    nowpayments_api_key: SecretStr | None = None
    nowpayments_ipn_secret: SecretStr | None = None
    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    # Off (the default): payments switched on in Admin reach only the owner (signed in to Admin) and named testers, so the first
    # real payment can be verified end to end before anyone else can pay (docs/hardening/FIRST-PAYMENT.md). The owner sets
    # VPN_PAYMENTS_PUBLIC=true on Railway only after that.
    vpn_payments_public: bool = False
    # Who gets Kiwi VPN free while Admin has both payments and the trial off (app/vpn/community.py). community (the default):
    # only Passports linked to a Telegram account that is in the community group; everyone: every signed-in Passport.
    vpn_free_scope: str = Field("community", pattern="^(community|everyone)$")
    vpn_community_group: str = ""  # the group checked; empty = predictions_group (@thepricechat)
    # Kiwi VPN in the Telegram bot (app/vpn/tg.py, owner 2026-12-17): off = the old /vpn text (config links, never a key in
    # Telegram) | preview = the /vpn dashboard for the owner and VPN testers only, the daily promo to the owner's private chat |
    # live = everyone, the promo in the community group.
    vpn_telegram_mode: str = Field("off", pattern="^(off|preview|live)$")
    vpn_promo_utc_hour: int = Field(14, ge=0, le=23)  # the vpn.promo job posts once a day from this UTC hour
    # The public promo's numbers (owner 2026-12-18: nothing rather than zero or a made-up figure when the data is too small): fewer
    # genuine registered members than this and the card shows no numbers at all; fewer genuine users today than min_active and
    # the "used today" figure is left out. Genuine = not the owner, testers or review seats (app/vpn/launch.py internal()).
    vpn_promo_min_users: int = Field(10, ge=1)
    vpn_promo_min_active: int = Field(5, ge=1)
    # Kiwi Services in the bot (owner 2026-12-17, app/kiwi/): off | preview (the owner and VPN testers) | live (everyone)
    kiwi_services_mode: str = Field("off", pattern="^(off|preview|live)$")
    # The AI services the owner approved for the public ("ai,sec,docs"): each opens by itself once a real request has been answered end to
    # end in production (app/kiwi/launch.py). Empty = none.
    kiwi_launch: str = ""
    # The website's chat bubble: a read-only preview of the PUBLIC Telegram group (first names only). Off = no bubble.
    website_chat_enabled: bool = True
    # Private S3-compatible bucket (Railway bucket: endpoint, region, key id, secret, name), named after the retired card
    # Portfolio that introduced it: the nightly database backup (services/db_backup.py) and Brand Manager media use it.
    # Without a bucket, development stores files under portfolio_upload_dir.
    portfolio_bucket: str | None = None
    portfolio_s3_endpoint: str | None = None
    portfolio_s3_region: str | None = None
    portfolio_s3_key_id: SecretStr | None = None
    portfolio_s3_secret: SecretStr | None = None
    portfolio_upload_dir: Path = DATA_DIR / "uploads"
    anthropic_api_key: SecretStr | None = None
    # Kiwi AI Investment Committee (app/committee). Backend: auto | vortex | router | anthropic | openai | rules. Model names
    # for the paid backends come from here only (none hardcoded); keys from ANTHROPIC_API_KEY / OPENAI_API_KEY or the store.
    committee_backend: str = "auto"
    committee_model_fast: str = ""
    committee_model_deep: str = ""
    committee_model_synth: str = ""
    committee_costs: str = ""  # JSON {"model": [usd per 1M input tokens, per 1M output]} over the built-in table
    committee_daily_limit: int = Field(3, ge=0, le=1000)  # runs per Telegram user / member a day
    committee_daily_limit_ranked: int = Field(10, ge=0, le=1000)  # Passport members at / above the boost Kiwi Rank
    committee_max_concurrent: int = Field(2, ge=1, le=20)
    committee_daily_calls: int = Field(300, ge=0)
    committee_daily_usd: float = Field(2.0, ge=0)
    committee_call_timeout_seconds: float = Field(90.0, ge=5)
    openai_api_key: SecretStr | None = None
    email_from: str = "Price Chat <login@pricechat.live>"
    email_code_minutes: int = Field(10, ge=3, le=30)
    # Telegram's Login Widget needs a public domain (BotFather /setdomain); locally members link Telegram by
    # pressing Start on a one-time bot link instead. Turn this off once the widget is set up on the real domain.
    members_telegram_deeplink: bool = True
    x_api_key: SecretStr | None = None
    x_api_secret: SecretStr | None = None
    # MEMBER sign-in with X (OAuth 2.0 + PKCE). Separate from the @pricechat brand connector above: this only proves
    # "this X account belongs to me" for a community member. Client ID/secret from the X app's "OAuth 2.0 Client ID".
    x_member_client_id: SecretStr | None = None
    x_member_client_secret: SecretStr | None = None  # empty for a public (native) client
    # Connect X asks for read-only access unless this is on. Turn it on only once the X app's "App permissions" is "Read and
    # write": asking a Read-only app for tweet.write makes X refuse the sign-in ("You weren't able to give access to the App").
    # Off, members still reply / repost on X itself (the buttons open the post) and the XP is still verified by reading.
    x_member_write: bool = False
    x_oauth2_authorize_url: str = "https://x.com/i/oauth2/authorize"
    x_oauth2_token_url: str = "https://api.x.com/2/oauth2/token"
    x_oauth2_revoke_url: str = "https://api.x.com/2/oauth2/revoke"
    # Combot (official API v5, group admin's API key) for legacy Telegram reputation
    combot_api_key: SecretStr | None = None
    # Surfshark's affiliate platform (TUNE / HasOffers) Affiliate API: the network id and the affiliate API key (Admin › System › API keys)
    surfshark_tune_network_id: SecretStr | None = None
    surfshark_tune_api_key: SecretStr | None = None
    # --- Brand Manager (docs/BRAND_MANAGER.md): the AI social media manager, TikTok first ---
    # TikTok app (developers.tiktok.com): Client key + Client secret saved on Settings › API keys (or TIKTOK_CLIENT_KEY /
    # TIKTOK_CLIENT_SECRET). Redirect URI to register: {members_public_url}/api/brand-manager/tiktok/callback
    tiktok_client_key: SecretStr | None = None
    tiktok_client_secret: SecretStr | None = None
    # Vortex trade checks (/help <trade>): the bearer Vortex (the owner's home AI) uses on /api/vortex/*. Set in Admin › Trading OS.
    vortex_assist_token: SecretStr | None = None
    # Customer Vortex jobs (Kiwi Services, 2026-12-17): this token claims only PUBLIC jobs (trade checks, AI Committee calls), never the
    # owner's own Admin ask. VORTEX_PUBLIC_ON_OWNER_TOKEN is off since 2026-12-20 (owner decision): customer jobs never reach the
    # owner's personal Vortex. With no customer worker around, /help answers with the computed numbers and the committee with its rules.
    vortex_customer_token: SecretStr | None = None
    vortex_public_on_owner_token: bool = False
    # Hyperliquid bot closes (manual close, /closeall, the emergency close of a position without a stop): the IOC limit's distance
    # from the mark. Reduce-only, so a wide bound can't open or flip a position; too tight and a close in a fast market isn't filled.
    trading_close_slippage: float = Field(0.03, ge=0.005, le=0.1)  # TRADING_CLOSE_SLIPPAGE
    # Earn › Arbitrage › Lunch Bot (paper only: reads pump.fun launches and Solana accounts, never signs anything)
    lunch_bot_enabled: bool = True
    solana_rpc_url: str = "https://api.mainnet-beta.solana.com"
    pumpportal_api_key: SecretStr | None = None  # optional: PumpPortal trade-by-trade feed (a key funded with 0.02 SOL)
    tiktok_auth_url: str = "https://www.tiktok.com/v2/auth/authorize/"
    tiktok_api_base: str = "https://open.tiktokapis.com"
    # video.publish only when the app's Content Posting API has Direct Post enabled (TikTok rejects the sign-in otherwise)
    tiktok_scopes: str = "user.info.basic,user.info.profile,user.info.stats,video.list,video.upload"
    # Where TikTok pulls finished videos from (PULL_FROM_URL): this URL prefix must be verified in the TikTok app
    bm_media_base_url: str = "https://api.pricechat.live"
    bm_lease_seconds: int = Field(900, ge=60, le=7200)  # a worker's claim on a job; progress reports extend it
    bm_tick_seconds: int = Field(60, ge=15, le=3600)
    bm_max_video_mb: int = Field(120, ge=5, le=1024)
    bm_worker_bootstrap_sha256: str | None = None  # sha256 of a worker token kept on the worker machine (see queue.worker_for)
    # --- Terminal Intelligence Engine channel (app/intel; docs/intelligence/2026-11-25-terminal-intelligence-engine.md §4.1) ---
    # OFF by default: with intel_enabled False nothing is enqueued, the intel.tick job isn't even registered, no paid call is made.
    intel_enabled: bool = False
    intel_daily_usd_cap: float = Field(3.0, ge=0)  # the shared AI ledger's hard daily cap (owner approved $3/day); over it: rules
    intel_worker_token_sha256: str | None = None  # sha256 of the PC's pci_ token (python -m app.intel.tokens); the token stays on the PC
    # owner, 2026-12-17 (Milestone 1): a second pci_ token, for the Spark, that may claim intel.think jobs ONLY (app/intel/channel.py)
    intel_think_token_sha256: str | None = None
    # The investigation loop (app/intel/investigate.py): off = the intel.investigate job isn't registered and the market lane's hook does
    # nothing; shadow = cases open from detections, the loop investigates, verifies and drafts for Admin review. NOTHING publishes in any
    # mode. Production needs the owner's OK to switch it on.
    intel_investigate: str = Field("off", pattern="^(off|shadow)$")
    # The fast wire (app/intel/wirejobs.py): off = neither job is registered. shadow = it stores drafts for review; it has no way to publish
    intel_wire: str = Field("off", pattern="^(off|shadow)$")
    growth_history_enabled: bool = False  # growth.history (app/growth/longhistory.py): once a day, 10 to 60 years of official series
    # which investigations a model may plan (owner, 2026-12-18): "events" = releases and market moves, where "why did it move?" is the
    # question (the 2026-12-18 shadow run: on the 63 statistics findings the model changed no post); "all" = every case; "off" = none.
    # Detection, the figures, the writing and the verification stay deterministic whatever this says.
    intel_ai_scope: str = Field("events", pattern="^(events|all|off)$")
    intel_cloud_model: str = "claude-haiku-5-5"  # intel.analyze when the PC can't (offline, timeout, breaking cloud-first)
    intel_breaking_cloud_first: bool = True  # breaking: cloud answers; the PC (if online) gets a shadow copy for comparison
    intel_embed_dim: int = Field(768, ge=16, le=4096)  # nomic-embed-text v1.5
    intel_tick_seconds: int = Field(15, ge=5, le=600)
    combot_api_base: str = "https://api.combot.org/v5"
    job_combot_sync_seconds: int = Field(6 * 3600, ge=900)
    x_access_token: SecretStr | None = None
    x_access_token_secret: SecretStr | None = None
    x_api_base: str = "https://api.x.com"
    x_account_username: str = ""
    # X bills per resource read (pay-per-use). Local guard rails on top of the console spending limit.
    # Local estimate per X write request (X does not report per-request charges through the API).
    x_write_cost_estimate_usd: float = Field(0.015, ge=0)  # X's price for a post with no link ("Post: Create")
    # X's price for a post whose text has a link ("Post: Create (with URL)", docs.x.com/x-api/getting-started/pricing, read 2026-12-05).
    # The client charges this, not the plain estimate, whenever a post's text contains a URL (News Desk posts carry the article link).
    x_write_url_cost_usd: float = Field(0.200, ge=0)
    # The News Desk (app/newsdesk). The model only rewrites headlines, and only with an Anthropic key; without one, posts are the attributed headline.
    newsdesk_model: str = "claude-haiku-5-5"
    # The Visual Editor's image check (app/newsdesk/editor.vision), owner 2026-11-19: entirely separate from the caption writers above.
    # Off unless the owner turns it on (NEWSDESK_VISION_ENABLED=true): no paid call without approval. It reads ONLY its own key
    # (newsdesk_vision_api_key, env or Admin › Settings › API keys), never anthropic_api_key, so enabling it never changes how
    # captions are written, and adding a writer key never turns the image check on.
    newsdesk_vision_enabled: bool = False
    newsdesk_vision_api_key: SecretStr | None = None
    newsdesk_vision_model: str = "claude-haiku-5-5"
    # Terminal Intelligence Engine Phase 0 (app/intel/gate): the shared semantic gate in SHADOW. When on, both lanes record what the
    # semantic gate would decide next to their current newsworthy decision (table intel_shadow); it never changes a publish, hold or
    # reject. Off: no extra work at all. No model is called by it (the analyser is plugged in separately; none by default).
    intel_shadow_enabled: bool = False
    # Growth Engine (app/growth; docs/growth/2026-11-25-original-intelligence-growth-engine.md). Both OFF by default: with them off the
    # jobs aren't even registered. growth_collect_enabled: G0 Market Memory collectors (public Hyperliquid, Coinbase Exchange, alternative.me
    # only: sources whose licence isn't cleared never run in production, app/growth/sources.py). growth_enabled: G1 detectors + the Admin
    # Originals approval queue. Nothing here publishes: an approved draft is only marked approved; the owner posts it by hand.
    growth_enabled: bool = False
    growth_collect_enabled: bool = False
    # Admin › Data Sources: scheduled collection of the sources added in Admin (app/datasources/collect.py). Off: not even registered.
    datasources_collect_enabled: bool = False
    growth_drafts_per_format: int = Field(5, ge=1, le=10)  # drafts kept per format per generation run
    growth_max_drafts_per_run: int = Field(15, ge=1, le=50)
    # owner, 2026-12-17 (X originals, PROPOSAL, app/growth/discovery): off = nothing runs; shadow = the daily discovery job reads the primary
    # public-domain sources (FRED public-domain series, Treasury, SEC EDGAR), runs every detector, the fact gate (every figure recomputed
    # from a fresh read of its source), the originality rubric and the licence gate, and queues the interesting candidates as pending Growth
    # drafts (the approval-only Originals queue, mirrored in Terminal Findings); slate = the generic band too. Never publishes in any mode.
    originals_discovery: str = Field("off", pattern="^(off|shadow|slate)$")
    # Routing of approved discovery originals (PROPOSAL, owner decides each, both off): originals_price_updates=approved lets Terminal
    # Findings post an approved, eligible discovery original (with its own chart) to Price Updates; off = it refuses. originals_x=approved
    # only records X eligibility today (no X originals lane exists yet; it needs its own owner OK).
    originals_price_updates: str = Field("off", pattern="^(off|approved)$")
    originals_x: str = Field("off", pattern="^(off|approved)$")
    # Free official-data keys for the discovery collectors (app/growth/official.py; never logged, redacted from every stored URL). EIA's
    # API v2 needs one: without it the EIA collector skips quietly (logged once). BLS and FRED work without one (BLS v1 / FRED's keyless
    # fredgraph.csv); a key only raises their limits (BLS v2: 500 queries a day, 20 years a query).
    eia_api_key: SecretStr | None = None
    bls_api_key: SecretStr | None = None
    fred_api_key: SecretStr | None = None
    # The User-Agent every sec.gov / data.sec.gov request sends (SEC fair access asks for the company name and a contact address). Not a
    # secret; an env var so the owner can set the monitored mailbox.
    sec_user_agent: str = "PriceChatNewsDesk/1.0 (+https://pricechat.live)"
    growth_verify_sources: bool = True  # G2: a finding's stored inputs are re-read from their source before it is drafted (app/growth/verify.py)
    # Price Chat Predictions (app/predictions): free daily / weekly market calls for XP (never money). The feature flag:
    # off: nothing runs and every member route answers 404. preview: the full experience, but the group posts go to
    # predictions_preview_chat (a private test chat) and the Passport tab shows only to predictions_preview_members; live: the community group.
    predictions_mode: str = Field("off", pattern="^(off|preview|live)$")
    # Kiwi Reconnect (app/community/reconnect.py): off = the job isn't registered; shadow = picks and drafts, posts nothing; live = tags
    # one quiet member at a time in the community group, twice a day at most
    kiwi_reconnect_mode: str = Field("off", pattern="^(off|shadow|live)$")
    # GUMMY Welcome (app/members/gummy_welcome.py): off = nothing anywhere; preview = only the owner/admins see the card (website with the
    # admin cookie, Telegram from the owner's linked chat) and group prompts are only logged as shadow; live = prompts and the card for everyone.
    # Token claims stay closed in every mode until an admin activates distribution (funded treasury, budget, rules).
    gummy_welcome_mode: str = Field("off", pattern="^(off|preview|live)$")
    # GUMMY Life Support (app/gummy_game): off = nothing; preview = only in the owner's private chat; live = the community group.
    gummy_life_mode: str = Field("off", pattern="^(off|preview|live)$")
    # GUMMY on the Kiwi Passport (app/members/gummy_passport.py): off = nothing (the game runs as before); preview = only the owner/admins
    # see GUMMY's official profile and the new Passport pieces (game XP, badges, missions only for the owner's linked Telegram); live = everyone.
    gummy_passport_mode: str = Field("off", pattern="^(off|preview|live)$")
    gummy_life_chat: str = ""
    # GUMMY's story (app/gummy_game/story.py): off | shadow (decided + written + logged, nothing posted or changed) | live
    gummy_story_mode: str = Field("off", pattern="^(off|shadow|live)$")
    # GUMMY's own wallet + PAPER liquidity (app/gummy_game/wallet.py): off | paper (no transaction can be sent in this mode)
    gummy_tips_mode: str = Field("off", pattern="^(off|shadow|live)$")  # GUMMY tips top active members real GUMMY (app/gummy_game/tips.py)
    gummy_wallet_mode: str = Field("off", pattern="^(off|paper)$")  # where the game message lives (e.g. @thegummyonsolana); empty = the Price Chat community group
    # GUMMY buys and sells announced in a Telegram chat (app/earn/gummy_trades.py): empty = off
    gummy_trades_chat: str = ""
    gummy_trades_min_usd: float = 0.0  # owner, 2026-12-02: every buy and sell, whatever the size
    # BAKED (app/gummy_game/characters.py): the same game as GUMMY with his own settings. life: off | preview | live (live posts nothing until
    # the launch check passes: token, market, Telegram rights). Rewards: prepared only (shadow: who would have earned them); no send mode exists.
    baked_life_mode: str = Field("off", pattern="^(off|preview|live)$")
    baked_life_chat: str = "@bakedonsol"
    # the deeper Tamagotchi (app/gummy_game/pet.py), each character by himself: off | live
    gummy_x_mode: str = Field("off", pattern="^(off|shadow|live)$")  # GUMMY's own X account (app/gummy_game/x_life.py), apart from Price Chat's
    gummy_x_username: str = "gummyonsolana"  # the only account that can be connected there
    gummy_pet_mode: str = Field("off", pattern="^(off|live)$")
    # the room they live in: rubbish, a plant, repairs, decorations (app/gummy_game/home.py, part of the pet): off | live
    gummy_home_mode: str = Field("off", pattern="^(off|live)$")
    baked_home_mode: str = Field("off", pattern="^(off|live)$")
    # GUMMY vs BAKED, the daily match (app/gummy_game/versus.py): off | live
    versus_mode: str = Field("off", pattern="^(off|live)$")
    # the GUMMY VS BAKED Tamagotchi League (app/gummy_game/league.py); while live it replaces versus and the old weekly match: off | live
    league_mode: str = Field("off", pattern="^(off|live)$")
    # the strategic League rules (app/gummy_game/strategy.py), only while league_mode is live: off | preview (counted, shown to the owner only) | live
    league_strategy: str = Field("off", pattern="^(off|preview|live)$")
    # GUMMY_ART_STYLE: classic (art.py) or pixel (pixel_art.py, owner-approved 2026-12-04); one variable switches back
    gummy_art_style: str = Field("classic", pattern="^(classic|pixel)$")
    # shared bear XP, permanent levels and the care menus (app/gummy_game/levels.py, care.py), both bears: off | live
    bear_levels_mode: str = Field("off", pattern="^(off|live)$")
    # simple mode for both bears (app/gummy_game/simple.py, owner 2026-12-17): Feed · Play · Wash · Hug, no numbers in the game, situations: off | live
    game_simple: str = Field("off", pattern="^(off|live)$")
    # the Telegram Ads onboarding funnel (app/gummy_game/ads.py): off | preview (only the owner's Telegram) | live
    tg_ads_mode: str = Field("off", pattern="^(off|preview|live)$")
    # daily care goals (app/gummy_game/goals.py): off | prepare (goals, no claims) | live (claims while the treasury is funded and verified)
    gummy_goals_mode: str = Field("off", pattern="^(off|prepare|live)$")
    baked_goals_mode: str = Field("off", pattern="^(off|prepare|live)$")
    baked_pet_mode: str = Field("off", pattern="^(off|live)$")
    baked_story_mode: str = Field("off", pattern="^(off|shadow|live)$")
    baked_passport_mode: str = Field("off", pattern="^(off|preview|live)$")
    baked_trades_chat: str = ""
    baked_trades_min_usd: float = 0.0
    baked_tips_mode: str = Field("off", pattern="^(off|shadow)$")
    # The comedy desk (app/gummy_game/comedy.py), both characters: off | shadow (written and logged, nothing posted) | live
    comedy_mode: str = Field("off", pattern="^(off|shadow|live)$")
    gummy_welcome_rpc_url: str = ""  # a Solana RPC for payouts (a paid one is more reliable); empty = the public mainnet-beta endpoint
    predictions_group: str = destinations.COMMUNITY  # app/telegram/destinations.py; a retired handle falls back to it
    predictions_preview_chat: str = ""  # chat id of the private test group or the owner's own chat with the bot
    predictions_preview_members: str = ""  # comma-separated Passport usernames who see the tab in preview

    @field_validator("predictions_group")
    @classmethod
    def _not_a_retired_chat(cls, v: str) -> str:
        # 2026-11-28: PREDICTIONS_GROUP pointed at @cryptopricechat (the community's old name, now someone else's channel) and the
        # first live call could not be posted. A retired or empty value can never be used: the community group is.
        return destinations.COMMUNITY if (not (v or "").strip() or destinations.problem(v)) else v.strip()
    predictions_site_url: str = "https://pricechat.live"
    # Predictions beyond crypto (app/predictions/markets.py). off: Bitcoin only, exactly as launched. preview: every instrument is
    # scheduled, but only preview members (and the preview chat, which gets the consolidated daily post) see anything but Bitcoin;
    # public pages, boards and the group are unchanged. live: everyone, and the group's daily post becomes the consolidated one.
    predictions_multi_mode: str = Field("off", pattern="^(off|preview|live)$")
    predictions_multi_assets: str = ""  # comma-separated instrument keys; empty = every "ready" instrument
    # Native Telegram polls instead of the custom buttons (app/predictions/polls.py). off: buttons. preview: polls go to the preview chat
    # only. live: the group gets one non-anonymous poll per call (choices visible to the group after the lock; owner, 2026-11-29).
    predictions_tg_polls: str = Field("off", pattern="^(off|preview|live)$")
    # lock times in each reader's own time zone (Telegram date-time entities): off until the owner has checked /timecheck on real
    # Telegram apps (owner, 2026-12-01: "Verify local-time rendering on actual Telegram clients"); off = "20:00 UTC" text
    predictions_local_times: str = Field("off", pattern="^(off|on)$")
    # Market Battles (app/predictions/battles.py, owner-approved 2026-12-05): one six-market battle a day (NYSE close to next close)
    # plus preset two-way specials from the admin. off: nothing. preview: runs fully, but posts only to predictions_preview_chat and the
    # Passport shows it only to predictions_preview_members (the group keeps the old calls). live: the battle post goes where
    # Predictions posts, and the old higher / lower calls are no longer posted to Telegram (history and tables stay).
    predictions_battles: str = Field("off", pattern="^(off|preview|live)$")
    # owner 2026-12-29: the GUMMY/BAKED games and Market Battles are removed (see _games_removed); their pages, jobs and menus with them
    games_removed: bool = True
    # Spam guard (app/telegram/spamguard.py, owner 2026-12-29): in these groups only, delete Chinese-language spam and scam ads from
    # people who aren't admins or known members; nothing else is read or stored there. off | shadow (logged only) | live
    spam_guard_mode: str = Field("live", pattern="^(off|shadow|live)$")
    spam_guard_chats: str = "@thegummyonsolana,@bakedonsol"
    # Growth Center (app/growth_center), MEASUREMENT ONLY (owner, 2026-12-07): off: nothing is recorded and every route answers 404.
    # on: joins per named invite link, first-party website visits (no tracker, no cookie, no IP), the per-source funnel and lessons.
    # There is no setting that makes it post, reply, nudge, welcome or send a digest: this build has no send path at all.
    growth_center_mode: str = Field("off", pattern="^(off|on)$")
    # Group captcha (owner, 2026-12-26; app/community/captcha.py): on: a person joining the community group is muted until they tap
    # "I'm human"; no tap in time and they are removed (ban + unban at once, so they can join again). off: joins are left alone.
    community_captcha: str = Field("on", pattern="^(off|on)$")
    community_captcha_seconds: int = Field(180, ge=30, le=3600)
    # Affiliate partners (owner, 2026-12-27; app/partners). PARTNERS_TELEGRAM_MODE: the promo every 12 hours (pinned silently) and the
    # thank-you for a confirmed partner sign-up, both in the COMMUNITY GROUP only (never the news channel). off: nothing is sent; preview:
    # the owner's private chat only; live: the group. PARTNERS_WELCOME_MODE: the welcome after a new member passes the captcha (same
    # three modes). Jobs partners.sync / partners.promo also need adding to SCHEDULER_ONLY_JOBS in production.
    partners_telegram_mode: str = Field("off", pattern="^(off|preview|live)$")
    partners_welcome_mode: str = Field("off", pattern="^(off|preview|live)$")
    job_newsdesk_seconds: int = Field(300, ge=60)
    job_newsdesk_telegram_seconds: int = Field(180, ge=60)
    # The Terminal market-first switch (owner, 2026-11-29; app/newsdesk/marketlane + tgformat). Telegram only: X is never affected.
    # off: as before. preview: market alerts and the new-format copy of each channel post go to the owner's chat; the channel is unchanged.
    # live: the market lane posts to the channel, news needs a market link, one branded format, no link previews, no public source lists.
    terminal_market_first: str = Field("off", pattern="^(off|preview|live)$")
    # owner, 2026-12-03 URGENT ("restore news-first; disable MARKET_FIRST; about three routine market alerts a day, correlated moves combined"):
    # the market lane's own switch, apart from market-first. "" = follow TERMINAL_MARKET_FIRST (as before); off | preview | live.
    terminal_market_alerts: str = Field("", pattern="^(|off|preview|live)$")
    # owner, 2026-12-03 URGENT: "Publish significant verified breaking news on both Telegram and X." on: a SIGNIFICANT story confirmed by two
    # outlets goes at once (at most 4 a day, 2 in six hours) instead of waiting for the next slot. off: only MAJOR events break (11-23 rule).
    newsdesk_significant_breaking: str = Field("off", pattern="^(off|on)$")
    # owner, 2026-11-18 ("better news, not more news"): the audience gate (events._newsworthy -> newsworthy.judge) on every News Desk
    # release, breaking and flexible pacing alike, and again before each platform delivers a released news story or update. enforce: a
    # REJECT holds the story (reason recorded on the event and in nd_validation). shadow: measured and recorded, never holds anything
    # (how production ran, by accident, from 2026-11-23 e3b8373 / 12-08 7ec5344 until this fix). Unset = enforce.
    newsdesk_newsworthy_gate: str = Field("shadow", pattern="^(enforce|shadow)$")
    # owner, 2026-11-30 (hippo post, Telegram 245): the market-first NEWS rules and format live on the channel on their own, without the market
    # lane posting (TERMINAL_MARKET_FIRST stays preview for the lane). Telegram only.
    terminal_tg_news_rules: str = Field("off", pattern="^(off|live)$")
    # owner, 2026-11-30: the same financial-relevance filter on the News Desk's X posts (not Trending Topics or the X pilot: the growth
    # experiment is untouched)
    terminal_x_news_rules: str = Field("off", pattern="^(off|live)$")
    # owner, 2026-11-30 (approved as an exception to the freeze): Terminal's original findings queue (app/terminal/findings): collect on/off;
    # publish: off, or telegram (each finding still needs the owner's approval; never X)
    terminal_findings: str = Field("off", pattern="^(off|on)$")
    terminal_findings_publish: str = Field("off", pattern="^(off|telegram)$")
    # owner, 2026-11-30: market posts built on data not cleared for publication (Yahoo prices, exchange liquidation feeds) are held
    # (paused) on both platforms; the market lane and findings use cleared Hyperliquid data
    terminal_uncleared_market_data: str = Field("live", pattern="^(live|paused)$")
    # owner, 2026-12-01 ("if u watch watcherguru u see exactly how they announce price movements"): the market lane's Watcher Guru-style
    # price-level posts (app/newsdesk/pricelevels): "JUST IN: Bitcoin falls under $60,000". Runs inside the lane, so TERMINAL_MARKET_FIRST must
    # be preview or live. preview: to the owner's chat. live: to the channel only when TERMINAL_MARKET_FIRST is live too (else still a preview),
    # and the lane's non-major percent posts on the same markets stop. perps: off = crypto only; on = also metals, oil, S&P 500 and stocks,
    # always named as Hyperliquid perps ("Gold perp"), never as the official price.
    terminal_levels_format: str = Field("off", pattern="^(off|preview|live)$")
    terminal_levels_perps: str = Field("off", pattern="^(off|on)$")
    # owner, 2026-11-30: X follower-conversion audit (app/social/x_conversion): on = the job logs the report (read only; one ~$0.01 profile read)
    x_conversion_report: str = Field("off", pattern="^(off|on)$")
    # X engagement learning (app/social/x_learning.py): on = a daily read-only analysis of every own X post from stored snapshots, logged
    # as JSON parts, and the AI editor's shadow pattern weights kept in ex_settings "x_learning". Spends nothing.
    x_learning_report: str = Field("off", pattern="^(off|on)$")
    # owner, 2026-11-30: Community Radar's embeddings: local (the configured embedding provider) or pc (the owner's PC AI worker over the
    # intel channel, after every other job: app/community/pc_embedder)
    community_embedder: str = Field("local", pattern="^(local|pc)$")
    # 2026-12-03, Telegram's terms (app/community/ai_consent.py): AI reads OTHER people's group messages only with their per-chat
    # consent, always (no setting turns that gate off). community_ai_consent: on = members can give it (/aiconsent shows the wording and
    # an Allow button); off = nobody can (/aiwithdraw always works). community_ai_reuse: on = chat-derived AI data may be used OUTSIDE its
    # chat (memory extraction into the agent's knowledge, content opportunities and their ranking, Telegram x X cross-signals, the
    # community lines in X opportunities / replies / drafts, preference learning on topics, the Intelligence Radar's community items).
    # off (default) = none of that. Turn it on only after the consent wording (ai_consent.VERSION) covers that use.
    community_ai_consent: str = Field("off", pattern="^(off|on)$")
    community_ai_reuse: str = Field("off", pattern="^(off|on)$")
    # owner, 2026-12-01: the Intelligence Radar (app/radar): off, or shadow = remember, thread, find narratives and contradictions (job
    # newsdesk.radar; AI on the owner's PC only, after the AI editor). Internal: nothing it finds is ever published.
    radar_mode: str = Field("off", pattern="^(off|shadow)$")
    # owner, 2026-12-01: radar claims and their supporting metadata are kept 5 years, subject to source permissions: "Name:days,..." lists
    # sources whose terms allow less (their headline and link are removed from a claim after that many days)
    radar_source_retention: str = ""
    # owner, 2026-12-01: the Viral Radar (app/radar/viral). Shadow scoring of X posts Terminal already reads costs nothing; discovery reads
    # (topical searches with author follower counts) stay off until the owner turns them on, inside their own daily cap, the account's X
    # budget and the posting reserve
    viral_radar_reads: str = Field("off", pattern="^(off|on)$")
    viral_radar_daily_usd: float = Field(0.5, ge=0, le=5)
    # targeted (2026-12-01): search X only for the radar's most valuable subjects, inside the existing $30/month; sectors: the old rotation
    viral_radar_mode: str = Field("targeted", pattern="^(targeted|sectors)$")
    viral_radar_monthly_usd: float = Field(8.0, ge=0, le=15)
    # owner, 2026-11-30: "do not publish market data without confirmed redistribution rights". Only findings whose every source is listed
    # here can be approved for publication. Hyperliquid's terms don't address it, so it stays out until the owner confirms the rights.
    confirmed_data_sources: str = "SEC EDGAR,exchange announcements,alternative_me,eia,fred"
    # owner, 2026-11-30 (app/social/x_engagement): read = replies to our posts and the engagement numbers (read only, on now for a baseline);
    # test = the next experiment's question variants and drafted replies to genuine comments (approval only), from after December 4
    x_engagement_read: str = Field("off", pattern="^(off|on)$")
    x_engagement_test: str = Field("off", pattern="^(off|on)$")
    # owner-approved retractions run once in production through app/newsdesk/corrections (preview -> token -> execute, audited):
    # "<event id>:<action>+<action>;..." e.g. "1500:tg_delete+x_delete"
    nd_approved_retractions: str = ""
    # Community › Invite Manager (app/invite_manager/relay): SHA-256 of the desktop Invite Manager's panel-link token (the token is only on the PC)
    invite_manager_pc_token_sha256: str = ""
    job_market_lane_seconds: int = Field(60, ge=30)
    # The Terminal benchmark (owner, 2026-11-29; app/terminal/benchmark): reads other desks' PUBLIC Telegram previews (t.me/s, no login,
    # ~1 request a minute in all) and compares their coverage with ours. Never posts, never reads X. off: nothing runs; on: it measures.
    terminal_benchmark: str = Field("off", pattern="^(off|on)$")
    # Reading Telegram's public web previews (t.me/s: the benchmark desks, the OKX and Bybit announcement channels). Owner, 2026-12-03: paused
    # pending clarification of Telegram's terms ("Telegram additionally prohibits data scraping ..."). off: no t.me/s request is made, and the
    # AI editor's prompts and lessons carry no benchmark-desk data. on: as before.
    telegram_preview_reads: str = Field("off", pattern="^(off|on)$")
    # OKX and Bybit announcement APIs for the Terminal's exchange signals. off (default, 2026-12-03): their API terms are not cleared for
    # commercial use (app/growth/sources: OKX "personal, non-commercial only", Bybit "not permitted"); the owner decides. on: read them.
    exchange_notice_apis: str = Field("off", pattern="^(off|on)$")
    job_benchmark_seconds: int = Field(300, ge=120)
    # Telegram Pulse (owner, 2026-12-03; app/pulse). PULSE_MODE: off | shadow (records what WOULD be published, never sends) | approval
    # (drafts wait for the owner; only an explicit approval sends). No automatic mode. PULSE_OWN_METRICS (subscriber and reaction counts
    # of our channel through the Bot API) and PULSE_OWN_VIEWS (views / forwards of our own posts through the Telethon account): off until
    # the Telegram terms question is clarified (owner, 2026-12-03). PULSE_TG_SIGNALS: other channels' engagement, not built (placeholder).
    pulse_mode: str = Field("off", pattern="^(off|shadow|approval)$")
    pulse_own_metrics: str = Field("off", pattern="^(off|on)$")
    pulse_own_views: str = Field("off", pattern="^(off|on)$")
    pulse_tg_signals: str = Field("off", pattern="^(off|on)$")
    # Pulse drafts by the paid model writer (Anthropic). off (default, owner 2026-12-03 "no additional spending"): the free rules writer.
    pulse_model_drafts: str = Field("off", pattern="^(off|on)$")
    job_pulse_seconds: int = Field(300, ge=120)
    job_pulse_metrics_seconds: int = Field(900, ge=300)
    # The AI editor (owner, 2026-11-29; app/terminal/editor): the model decides what is worth publishing, deterministic rules verify. off |
    # shadow (records what it would publish and when; News Desk and Trending publish as before). Publishing authority is not wired yet.
    terminal_editor: str = Field("off", pattern="^(off|shadow)$")
    # Reader learning (owner, 2026-12-03; app/newsdesk/readers): lessons from the owner's Telegram Statistics imports. off | shadow (computed,
    # validated on the older/newer halves and reported; no effect on any decision) | live (kept lessons add a small, bounded preference among
    # already-eligible slot stories and are shown to the AI editor). Never a filter, never above the accuracy and verification gates.
    editor_reader_learning: str = Field("shadow", pattern="^(off|shadow|live)$")
    job_editor_seconds: int = Field(60, ge=30)
    # The AI editor's publishing pipeline (owner, 2026-11-30: "behind a disabled switch ... No autonomous publishing until approved. Keep X
    # untouched"; app/terminal/edpublish): off | telegram. Even "telegram" is refused for the first 7 days of shadow. There is no X option.
    terminal_editor_publish: str = Field("off", pattern="^(off|telegram)$")
    # The AI editor's own cloud key (env or Admin › Settings › API keys), used ONLY for editor.decide when the PC can't answer; under the
    # intel ledger's daily cap and the editor's own $1/day. Without it the shared anthropic_api_key is used if present, else stories wait for the PC.
    terminal_editor_api_key: SecretStr | None = None
    # Primary intelligence for the editor (app/terminal/signals): SEC 8-Ks, exchange announcements and listings, market signals. Runs with the editor.
    job_signals_seconds: int = Field(120, ge=60)
    # 2026-11-29: repetitive owner alerts (slow jobs, feeds, slots, brand, VPN traffic) wait for one daily health digest;
    # critical ones stay immediate (app/alerts.is_digest). false = every alert immediate, as before
    owner_alert_digest: bool = True
    # 2026-12-27 (owner: "one concise daily executive report at 10 AM Dubai"): executive = the only scheduled owner message is the 06:00 UTC
    # executive report (app/terminal/dailyops); only the critical allow-list (app/alerts.CRITICAL_KEYS) is sent at once; everything else,
    # the editor / findings / X growth reports and the health digest go to the Admin dashboard. legacy = every report and alert as before
    owner_report: str = Field("executive", pattern="^(executive|legacy)$")
    # Trending Topics (app/trending): scan + publish tick, and Reddit's app-only OAuth (optional; without it Reddit is off unless the
    # owner opts in to the public JSON endpoints in Admin). The writer uses newsdesk_model.
    job_trending_seconds: int = Field(300, ge=120)
    reddit_client_id: str = ""
    reddit_client_secret: SecretStr | None = None
    # Owner's caps across ALL X activity (2026-11-18, "never raise"): $5 a day, $30 a month. Enforced here too, so an environment edit
    # can't lift them; lower values are fine.
    x_daily_budget_usd: float = Field(1.0, ge=0, le=5.0)
    x_monthly_budget_usd: float = Field(20.0, ge=0, le=30.0)
    # Admin › Finance (app/finance, owner 2026-12-02): optional READ-ONLY provider tokens for the automatic cost readings. Absent =
    # that reading says what to connect and the manual cost item counts instead. Never returned by any API.
    hcloud_token: SecretStr | None = None  # HCLOUD_TOKEN: a Hetzner Cloud project token (a Read-only one is enough)
    railway_api_token: SecretStr | None = None  # RAILWAY_API_TOKEN: an account or workspace token (railway.com/account/tokens)
    railway_project_id: str = ""  # RAILWAY_PROJECT_ID: Railway sets it inside its own containers
    vercel_token: SecretStr | None = None  # VERCEL_TOKEN: a token with access to the team's billing
    vercel_team_id: str = ""  # VERCEL_TEAM_ID: the team the frontend belongs to (empty = the token's own account)

    # More background jobs
    job_x_ingest_seconds: int = Field(900, ge=60)
    job_x_own_seconds: int = Field(900, ge=120)  # Read & Earn: Price Chat's own new X posts
    # X performance history (app/social/x_history): a metrics curve (~1 h, 6 h, 24 h, 72 h, 7 d after publishing) for every Price Chat X
    # post, plus an hourly own-account follower snapshot. Read-only owned reads ($0.001 a post, ids batched 100 per request); it never
    # spends into the posting reserve (terminal/xintel.protect_posting) and has its own daily cap. X_PERF_HISTORY_ENABLED=false turns it off
    # (the old once-a-day newsdesk.metrics / newsdesk.trending_metrics reads then run again).
    x_perf_history_enabled: bool = True
    x_perf_history_daily_usd: float = Field(0.5, ge=0, le=5)
    job_x_history_seconds: int = Field(600, ge=300)
    job_x_followers_seconds: int = Field(3600, ge=1800)
    job_x_opportunities_seconds: int = Field(1800, ge=300)
    job_cross_signals_seconds: int = Field(900, ge=120)
    job_topic_merge_seconds: int = Field(3600, ge=300)
    job_opportunity_rank_seconds: int = Field(1800, ge=300)
    job_approvals_expire_seconds: int = Field(600, ge=60)
    job_members_verify_seconds: int = Field(600, ge=60)  # Kiwi XP from verified Telegram / X activity
    job_youtube_sync_seconds: int = Field(900, ge=120)  # new uploads appear on the website within this interval
    # Background jobs that must NOT run here (comma list or JSON list), e.g. "telegram.ingest,x.ingest" on a laptop
    # while production reads Telegram and X. Telegram allows ONE reader per bot token.
    scheduler_disabled_jobs: str = ""
    # The opposite: when set, ONLY these jobs run here (comma list; an entry ending in "." is a prefix, e.g. "newsdesk." on
    # production while the laptop keeps Telegram / AI work). Combined with the above.
    scheduler_only_jobs: str = ""
    # Which process may run background jobs at all (app/scheduler/instance.py, 2026-12-17). Production needs none of these: on Railway
    # its own project/service/environment ids are authorised in code. SCHEDULER_NODE_ROLE (platform | intel; intel = the Spark's
    # collector node, an allow-listed job set and no publishing) works only with SCHEDULER_NODE_TOKEN whose sha256 is listed in SCHEDULER_NODE_TOKEN_SHA256. SCHEDULER_RAILWAY_ALLOW:
    # extra authorised Railway services, "project:service:environment" (comma list).
    scheduler_node_role: str = ""
    scheduler_node_token: SecretStr | None = None
    scheduler_node_token_sha256: str = ""
    scheduler_railway_allow: str = ""
    # One running scheduler per database (app/scheduler/lease.py). Off: no lease (an emergency switch, not for normal use).
    scheduler_lease: bool = True
    # A STANDBY REPLICA (the DGX Spark migration, docs/migration/SPARK_MIGRATION.md, 2026-12-18): a copy of the API on a restored
    # database that must never act. True: no background job, no watchdog, and every outbound HTTP request to a non-loopback host is
    # refused in-process (app/standby.py), so nothing can be published, sent or bought from it. Default off: never set on Railway.
    standby_replica: bool = False

    @property
    def disabled_jobs(self) -> set[str]:
        return {j.strip() for j in self.scheduler_disabled_jobs.replace(";", ",").split(",") if j.strip()}

    def jobs_off(self, names: Iterable[str]) -> set[str]:
        """Every job that must not run on this server: the disabled list, the retired jobs (app/scheduler/retired.py), plus everything
        outside the only-list."""
        from app.scheduler.retired import RETIRED_JOBS

        names = list(names)
        only = [j.strip() for j in self.scheduler_only_jobs.replace(";", ",").split(",") if j.strip()]
        off = set(self.disabled_jobs) | {n for n in names if n in RETIRED_JOBS}
        if only:
            off |= {n for n in names if not any(n == j or (j.endswith(".") and n.startswith(j)) for j in only)}
        return off

    # --- production safety ----------------------------------------------------------------------------------
    # Owner login for the internal dashboard and every admin API. Required in production; optional locally (when
    # ADMIN_PASSWORD_HASH is set locally, the local dashboard asks for it too). Make the hash with:
    #   python -m app.security.admin_auth hash
    admin_username: str | None = None
    admin_password_hash: SecretStr | None = None
    admin_session_hours: int = Field(12, ge=1, le=24 * 30)
    # Encrypts stored secrets and members' X tokens where Windows DPAPI isn't available (production on Linux).
    # A Fernet key: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    app_encryption_key: SecretStr | None = None
    # Key rotation: the old key(s), comma-separated, still accepted for decrypting; new values always use the key above.
    # While set, startup re-encrypts everything under the new key (app/security/rekey.py). Remove once that's done.
    app_encryption_key_previous: SecretStr | None = None
    # Client addresses for rate limits (app/security/client_ip.py). PROXY_SHARED_SECRET: the same long random value in
    # Railway and in Vercel's project env; Vercel's /api rewrite sends it as x-pc-edge, and only then is Vercel's report of
    # the visitor believed; other callers are keyed on the address Railway's edge saw (right-most X-Forwarded-For).
    # Unset: the old, forgeable left-most entry is kept (and startup warns).
    # Comma-separate old,new while rotating. TRUSTED_PROXY_HOPS: how many right-most X-Forwarded-For entries our own
    # proxies append (Railway's edge: 1).
    proxy_shared_secret: SecretStr | None = None
    trusted_proxy_hops: int = Field(1, ge=1, le=5)

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() == "production"

    @property
    def admin_auth_required(self) -> bool:
        return self.is_production or bool(self.admin_password_hash and self.admin_password_hash.get_secret_value().strip())

    @model_validator(mode="after")
    def _games_removed(self) -> "Settings":
        """Owner 2026-12-29: "remove the market battles ... remove gummy and baked game as well". While GAMES_REMOVED is on (the
        default) every GUMMY/BAKED game switch and Market Battles read "off" whatever the environment says. Off again = back as configured."""
        if self.games_removed:
            for name in type(self).model_fields:
                if (name.startswith(("gummy_", "baked_")) and name.endswith("_mode")) or name in ("league_mode", "predictions_battles"):
                    object.__setattr__(self, name, "off")
        return self

    @model_validator(mode="after")
    def _production_requirements(self) -> "Settings":
        """In production nothing silently falls back to a local address or a throwaway location: the app refuses to
        start, naming what's missing (names only, never values)."""
        if not self.is_production:
            return self
        problems: list[str] = []
        explicit = self.model_fields_set
        for name in ("members_public_url", "dashboard_url", "cors_origins", "database_url"):
            if name not in explicit:
                problems.append(f"{name.upper()} must be set")
        for name, value in (("MEMBERS_PUBLIC_URL", self.members_public_url), ("DASHBOARD_URL", self.dashboard_url)):
            if any(h in value for h in _LOCAL) or not value.startswith("https://"):
                problems.append(f"{name} must be the public https address")
        if not self.cors_origins or any(any(h in o for h in _LOCAL) or not o.startswith("https://") for o in self.cors_origins):
            problems.append("CORS_ORIGINS must list only public https origins")
        if not self.admin_username or not (self.admin_password_hash and self.admin_password_hash.get_secret_value().strip()):
            problems.append("ADMIN_USERNAME and ADMIN_PASSWORD_HASH must be set")
        if not (self.app_encryption_key and self.app_encryption_key.get_secret_value().strip()):
            problems.append("APP_ENCRYPTION_KEY must be set")
        if problems:
            raise ValueError("Production configuration incomplete: " + "; ".join(problems))
        self.members_public_url = self.members_public_url.rstrip("/")
        if "youtube_redirect_uri" not in explicit:
            self.youtube_redirect_uri = f"{self.members_public_url}/api/youtube/oauth/callback"
        if "secrets_file" not in explicit and self.database_url.startswith("sqlite:///"):
            # next to the database, on the persistent volume
            self.secrets_file = Path(self.database_url.removeprefix("sqlite:///")).parent / "secrets.json"
        return self

    @property
    def telegram_configured(self) -> bool:
        from app.security.credentials import telegram_token

        return telegram_token(self) is not None


@lru_cache
def get_settings() -> Settings:
    return Settings()
