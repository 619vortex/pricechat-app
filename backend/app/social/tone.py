"""Brand tone on X (owner, 2026-11-30: "stop insulting and confrontational replies immediately"). The account's reach and likes came from
replies calling people grifters, clowns, scammers and worse, which brought likes but no followers and risks X's abuse rules. Every post,
reply or quote the app sends passes this check in the action guard (app/social/guard). It can't stop posts typed directly into the X app:
those are the owner's (and the brand rule is in docs/BRAND-X.md)."""

from __future__ import annotations

import re

# insults, slurs, accusations against people, profanity: the words the account's own top "engagement" replies used, and their family
ABUSE = re.compile(
    r"\b(grifter?s?|grifting|clowns?|scam(?:mer|mers|med|ming)?|fraud(?:ster|sters)?|idiots?|stupid|morons?|dumb(?:ass)?|losers?|liars?|"
    r"retard(?:s|ed)?|whor(?:e|es|ing)|bitch(?:es)?|fuck\w*|shit\w*|asshole\w*|pathetic|shill(?:s|ing)?|"
    r"unfollow (?:this|him|her|them)|stay away from|get rekt|cope harder|ngmi)\b", re.I)


def problem(text: str | None) -> str:
    """Why this text doesn't fit the brand ("" = it does)."""
    m = ABUSE.search(text or "")
    return f"confrontational or insulting wording (\"{m.group(0)}\"): Price Chat replies with data, never with insults" if m else ""
