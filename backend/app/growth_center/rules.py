"""Price Chat Growth Center, measurement only: every definition and threshold in one place (owner-approved 2026-11-28; measurement-only
build approved 2026-12-07).

MEASUREMENT ONLY. This build never posts, replies, DMs, nudges, welcomes or publishes a digest, and nothing here changes XP, ranks,
rewards or money. The only Telegram calls it can make are reads (the bot's own rights) and creating or revoking a named invite link
when an admin clicks a button in the dashboard. There is no AI over group-message content: messages are only counted (who posted on
which day), never read for meaning (production rule since 2026-12-03).
"""

from datetime import timedelta

MEASUREMENT_ONLY = True  # structural: app/growth_center has no send path; tests/test_growth_center.py proves no bot send is ever made

# --- acquisition sources: one named Telegram invite link each, for @thepricechat ------------------------------------------------
# key: (label, where the link goes, who puts it there)
#   placed: "owner"     the owner pastes the link there himself
#           "automatic" the app uses it by itself once it exists
#           "hook"      ready to read with growth_center.service.link_for(db, key); the place that would use it is not wired yet
SOURCES: dict[str, tuple[str, str, str]] = {
    "terminal": ("Terminal (news channel)", "Paste it into @Pricechatupdates: the channel description and any post that invites people "
                                             "to the group.", "owner"),
    "tg_ads": ("Telegram Ads", "Paste it as the destination link of your Telegram Ads campaigns.", "owner"),
    "x": ("X", "Paste it into the X profile bio and into X posts that invite people to the group.", "owner"),
    "website": ("Website", "Used automatically: the website's Telegram buttons switch to this link once it exists.", "automatic"),
    "battles": ("Market Battles", "Ready for the Market Battles posts (link_for(db, \"battles\")). Not wired in while Market Battles "
                                  "development is frozen.", "hook"),
    "gummy": ("GUMMY", "Ready for the GUMMY bot's messages (link_for(db, \"gummy\")). Not wired into the game yet.", "hook"),
    "baked": ("BAKED", "Ready for the BAKED bot's messages (link_for(db, \"baked\")). Not wired into the game yet.", "hook"),
    "referral": ("Referrals", "Ready for member referral pages and share text (link_for(db, \"referral\")). Not wired in yet.", "hook"),
}
UNATTRIBUTED = "unattributed"  # a join without one of our named links (the public @ link, a forwarded link, an old link ...)
UNATTRIBUTED_LABEL = "No named link"
LINK_PREFIX = "pc-"  # Telegram link names: pc-terminal, pc-x, pc-website ... (Telegram allows 32 characters)

# --- the per-source funnel ----------------------------------------------------------------------------------------------------
ACTIVE_MIN_DAYS = 3  # "active": posted on at least this many different days ...
ACTIVE_WINDOW = timedelta(days=14)  # ... within this long after joining
DAY30_FROM = timedelta(days=23)  # "still active day 30": posted at least once between day 23 and day 30 after joining
DAY30_TO = timedelta(days=30)
PASSPORT_WINDOW = timedelta(days=14)  # lessons only: linked a Passport within this long after joining
FAST_FIRST_POST = timedelta(hours=24)  # lessons only: a "fast" first message comes within a day of joining

DEFINITIONS = {
    "acquired": "People who joined @thepricechat in the period, as Telegram reported it to the bot: through one of our named links, or "
                "without one (\"No named link\"). Bots are not counted. Each person is counted once, under the link of their first join.",
    "active7": "People who, in the last 7 days, posted in @thepricechat, voted in Predictions or caused a Passport XP event. A linked "
               "Telegram account and its Passport count as one person.",
    "tg_to_passport": "Of the people who posted in @thepricechat in the last 30 days, the share whose Telegram account is linked to a "
                      "Passport.",
    "return7": "Of the people whose first-ever message in the group was 8 to 35 days ago, the share who posted again on a later day within "
               "7 days of it.",
    "joins": "People whose first recorded join came through this link.",
    "still_members": "Of those, people whose latest recorded join or leave is a join.",
    "posted": "Of those, people who posted at least one message in the group after joining.",
    "active3": f"Of those who joined at least {ACTIVE_WINDOW.days} days ago, people who posted on {ACTIVE_MIN_DAYS} or more different days "
               f"within their first {ACTIVE_WINDOW.days} days.",
    "passport": "Of those, people whose Telegram account has been linked to a Passport (at any time).",
    "day30": "Of those who joined at least 30 days ago, people who posted at least once between day 23 and day 30 after joining. "
             "\"not yet\" when nobody from this link is that old yet.",
}

# --- lessons ------------------------------------------------------------------------------------------------------------------
MIN_SAMPLE = 20  # people per group: below this, no lesson is proposed and no verdict is given (insufficient_data)
LESSON_LOOKBACK = timedelta(days=56)  # the generators read this much history
LESSON_GAP_POINTS = 10.0  # a comparison lesson needs at least this many percentage points of difference
TREND_GAP_POINTS = 5.0  # the week-over-week 7-day return lesson needs at least this
VERDICT_WINDOW = timedelta(days=28)  # baseline = this long before "I applied this"; after = the same length after it
VERDICT_Z = 1.96  # two-proportion z-test, two-sided 95%: improved / worse only beyond this; otherwise no_change
DISMISS_QUIET = timedelta(days=30)  # a dismissed lesson is not proposed again for this long
LESSON_STATUSES = ("proposed", "applied", "improved", "no_change", "worse", "insufficient_data")
METRICS = {  # name: (what it measures, days a person needs before they count)
    "join_to_active3": (f"share of joiners active on {ACTIVE_MIN_DAYS}+ days in their first {ACTIVE_WINDOW.days}", ACTIVE_WINDOW.days),
    "join_to_passport": (f"share of joiners who linked a Passport within {PASSPORT_WINDOW.days} days", PASSPORT_WINDOW.days),
    "first_post_24h": ("share of joiners who posted within 24 hours of joining", 1),
    "return_7d": ("share of first-time posters who posted again within 7 days", 8),
}

# --- first-party website analytics --------------------------------------------------------------------------------------------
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

# --- Telegram bot permissions the measurement needs (read live from Telegram) ---------------------------------------------------
PERMISSIONS = [  # (key, what Telegram calls it, needed for, required?)
    ("is_admin", "Administrator in @thepricechat", "receiving join and leave updates (Telegram only sends them to admins)", True),
    ("can_invite_users", "Invite users via link", "creating the named invite links when you click Create links", True),
    ("can_read_all_group_messages", "Group privacy off (BotFather), or administrator", "counting who posts on which day (already needed "
                                                                                      "by the Telegram feed)", True),
]
