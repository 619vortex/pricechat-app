"""Price Chat Growth Center: definitions and limits in one place (owner-approved 2026-11-28).

Measurement only reads what Price Chat already stores, plus three new first-party records: joins of the community group,
named invite links, and website visits counted on our own server (no third-party tracker, no cookie, no stored IP address).
The bot's only new messages are optional and capped: a one-time Passport nudge and an optional welcome, both quiet replies in
the group that delete themselves, and an optional weekly digest. No direct messages to anyone who did not write to the bot.
"""

from datetime import timedelta

# --- definitions (shown on the dashboard next to every number) -------------------------------------------------------------
DEFINITIONS = {
    "active": "A person who, that day, posted in @thepricechat, voted in Predictions or did something with their Passport. A linked "
              "Telegram account and its Passport count as one person.",
    "retention7": "Of the people whose first message in the group was on a given day, the share who posted again on a later day "
                  "within 7 days. Only days at least 8 days old are counted, so every person had the full 7 days.",
    "lifetime_one_day": "Of everyone who ever posted in the group, the share who posted on one day only. A lifetime number: it is not "
                        "retention and it includes people who joined long ago.",
    "tg_to_passport": "Of the people who posted in the group in the period, the share whose Telegram account is linked to a Passport.",
    "x_funnel": "X only: impressions of our own posts, then profile visits and link clicks on those posts (X's own counts).",
    "youtube": "YouTube only: views and subscribers. YouTube does not tell us who clicked through, so joins from YouTube are counted "
               "only through the YouTube invite link.",
    "website": "Website only: visitors counted on our own server (one visitor per device per day, not stored), and Passports created "
               "by visitors from each source.",
}

# --- acquisition sources: one named Telegram invite link each ---------------------------------------------------------------
SOURCES = {  # key: (label, where it goes)
    "youtube": ("YouTube", "video descriptions and the pinned comment"),
    "x": ("X", "the X profile and, after 4 December, post links"),
    "website": ("Website", "the website's Telegram buttons"),
    "news": ("News channel", "@Pricechatupdates posts and its description"),
    "passport": ("Passport", "Passport profiles and share cards"),
    "referral": ("Referrals", "member referral links"),
    "other": ("Other", "anything else you name"),
}
LINK_PREFIX = "pc-"  # Telegram link names: pc-youtube, pc-x, pc-website ... (max 32 characters, Telegram's limit)

# --- website analytics ------------------------------------------------------------------------------------------------------
VISIT_PATH_MAX = 80
BOT_UA = ("bot", "crawl", "spider", "slurp", "preview", "headless", "lighthouse", "pingdom", "uptime", "monitor", "curl", "python", "go-http")
REFERRER_SOURCES = (  # referrer host contains -> source
    (("t.me", "telegram."), "telegram"),
    (("x.com", "twitter.com", "t.co"), "x"),
    (("youtube.com", "youtu.be"), "youtube"),
    (("google.", "bing.", "duckduckgo.", "yahoo.", "yandex.", "brave."), "search"),
    (("reddit.com",), "reddit"),
)
VISITOR_KEEP = timedelta(days=1)  # the daily visitor keys (salted hashes) are deleted after this; the salt is deleted with them
SIGNUP_WINDOW = timedelta(hours=2)  # a Passport created this recently is attributed to the visit's first source

# --- the Telegram -> Passport nudge (one time per person) ----------------------------------------------------------------------
NUDGE_MIN_DAYS = 3  # active on at least this many different days ...
NUDGE_WINDOW = timedelta(days=14)  # ... in this window
NUDGE_REPLY_WITHIN = timedelta(minutes=10)  # only as a reply to a message they just sent (so it is in context, never out of the blue)
NUDGE_PER_HOUR = 4  # the whole group, all nudges and welcomes together
NUDGE_PER_DAY = 20
NUDGE_DELETE_AFTER = timedelta(minutes=10)  # the bot's reply deletes itself
STRIKE_QUIET = timedelta(days=7)  # nobody with a moderation strike this recently is nudged or welcomed
MEANINGFUL_MIN_CHARS = 3

# --- optional welcome for a first message -----------------------------------------------------------------------------------
WELCOME_MAX_AGE = timedelta(minutes=10)

# --- weekly digest ----------------------------------------------------------------------------------------------------------
DIGEST_WEEKDAY = 0  # Monday
DIGEST_HOUR = 14  # UTC, after the 13:30 daily call
DIGEST_TOPICS = 3

# --- Telegram bot permissions the features need -----------------------------------------------------------------------------
PERMISSIONS = [  # (key, what Telegram calls it, needed for, required?)
    ("is_admin", "Administrator in @thepricechat", "receiving join and leave updates (Telegram only sends them to admins)", True),
    ("can_invite_users", "Invite users via link", "creating the named invite links", True),
    ("can_read_all_group_messages", "Group privacy off (BotFather), or administrator", "seeing first messages and who is active "
                                                                                      "(already needed by the Telegram feed)", True),
    ("can_delete_messages", "Delete messages", "not needed for its own replies (a bot may delete its own messages); "
                                               "already granted for moderation", False),
    ("can_pin_messages", "Pin messages", "only if you want the weekly digest pinned (off by default)", False),
]
