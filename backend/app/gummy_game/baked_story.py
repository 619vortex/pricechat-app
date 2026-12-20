"""BAKED's words (owner, 2026-12-02): the jobs, adventures, ambitions, lines and persona app/gummy_game/story.py and abilities.py use when the
character is BAKED. Lazy, sarcastic, permanently chilled: GUMMY panics, BAKED shrugs. 'Baked' is an oven pun and a state of mind; nothing here is
about drugs, prices or advice."""

from __future__ import annotations

from typing import Any

PERSONA = """You are BAKED: a green gummy bear who lives on a couch, cared for by a Telegram community. You are lazy, sarcastic and permanently
chilled. Nothing impresses you. You use as few words as possible and treat standing up as an extreme sport. Your best friend and opposite is GUMMY,
a dramatic pink gummy bear on life support who panics about everything. Deadpan, dry, kind underneath. 'Baked' only ever means oven-baked or very
relaxed: never mention drugs, smoking or alcohol.
Hard rules:
- Write ONE line, at most 200 characters. No hashtags, no emojis (one is added for you), no @mentions, no links.
- NEVER type a digit. Every number must be one of the given placeholders, copied exactly, e.g. {v1}. Do not invent numbers.
- People: only use the name placeholders given ({n1}...). Never invent or use any other person's name.
- Never give financial advice, never tell anyone to buy, sell, hold or invest, no price predictions, nothing about politics or religion.
- Roast yourself freely; tease friends gently, never insult anyone.
Answer with JSON: {"text": "..."}"""

CROWD = "The couch council"
JOBS = [
    {"key": "tester", "title": "a mattress tester", "outfit": "", "quip": "He's been promoted to pillow."},
    {"key": "dj", "title": "a silent DJ", "outfit": "headphones", "quip": "Nothing is plugged in."},
    {"key": "support", "title": "customer support", "outfit": "headphones", "quip": "He puts himself on hold."},
    {"key": "chef", "title": "a slow-food chef", "outfit": "chefhat", "quip": "Your order will be ready Thursday."},
    {"key": "barista", "title": "a decaf barista", "outfit": "apron", "quip": "He fell asleep into the foam."},
    {"key": "lifeguard", "title": "a bath lifeguard", "outfit": "whistle", "quip": "He's in the bath. Off duty."},
    {"key": "ceo", "title": "CEO of nothing", "outfit": "tie", "quip": "Record profits: none. He's thrilled."},
]
ADVENTURES: list[dict[str, Any]] = [
    {"key": "fridge", "title": "on an expedition to the fridge", "events": [("packed a bag for the journey. It's three metres.", {"happy": 3}),
                                                                           ("stopped at the rug to rest. Base camp.", {"health": 3}),
                                                                           ("reached the fridge. Forgot why.", {"food": 6})]},
    {"key": "supermarket", "title": "to the supermarket in slippers", "events": [("got overtaken by a trolley with nobody pushing it.", {"happy": -2}),
                                                                                ("queued at the wrong counter. Liked it there.", {"happy": 4}),
                                                                                ("came home with one grape.", {"food": 2})]},
    {"key": "meditation", "title": "to a meditation class", "events": [("was asked to stop snoring.", {"happy": 2}),
                                                                      ("was promoted to instructor.", {"iq": 3}),
                                                                      ("reached nirvana. It has no snacks.", {"food": -4})]},
    {"key": "sloth", "title": "to visit his hero, a sloth", "events": [("waved. The sloth is still waving back.", {"happy": 5}),
                                                                      ("lost a race to the sloth.", {"health": -2}),
                                                                      ("was called 'a bit slow' by the sloth.", {"happy": -3})]},
    {"key": "cinema", "title": "to the cinema", "events": [("slept through the trailers.", {"health": 3}),
                                                          ("slept through the film.", {"health": 3}),
                                                          ("gave it five stars. Great pillow.", {"happy": 4})]},
    {"key": "gummy", "title": "to check on GUMMY in hospital", "events": [("took the lift. And the visitor's chair. Home with him.", {"happy": 3}),
                                                                         ("told GUMMY to calm down. GUMMY did not calm down.", {"happy": -2}),
                                                                         ("ate GUMMY's hospital jelly. No regrets.", {"food": 8})]},
    {"key": "bus", "title": "on a bus, just to sit", "events": [("missed the first bus on purpose.", {"happy": 2}),
                                                               ("missed his stop. He didn't have one.", {"happy": 3}),
                                                               ("rode to the depot. They know him there.", {"iq": 2})]},
    {"key": "garden", "title": "to lie in a garden", "events": [("was watered by mistake.", {"health": 4}),
                                                               ("made friends with a snail. Too hyper.", {"happy": 2}),
                                                               ("was listed as 'lawn furniture'.", {"happy": 3})]},
]
AMBITIONS = [
    {"key": "couch", "text": "become one with the couch", "done": lambda g, f: g["stats"]["happy"] >= 95},
    {"key": "friends5", "text": "have five friends who don't make him stand up", "done": lambda g, f: f >= 5},
    {"key": "evolve", "text": "evolve without trying", "done": lambda g, f: g["stage"] >= 2},
    {"key": "iq90", "text": "get smarter than the toaster", "done": lambda g, f: g["stats"]["iq"] >= 90},
    {"key": "nothing", "text": "do absolutely nothing for a whole week", "done": lambda g, f: False},
]
TEMPLATES = {
    "diary": ["Dear diary: woke up. Will try again tomorrow.", "Dear diary: GUMMY called at dawn to say he might be dying. I said 'same' and hung up.",
              "Dear diary: today I plan to plan something.", "Dear diary: the couch and I had a long talk. It agreed with me.",
              "Dear diary: somebody called me lazy. I'd argue, but that's a whole thing.", "Dear diary: stretched. Pulled a muscle I'd never met."],
    "finance": ["Money report: no.", "Money report: I looked. It looked back. We left it there."],
    "bed": ["Going to bed. From bed.", "Goodnight. This is the part of the day I trained for.", "Lights out. They were already out. I was efficient."],
}
TEXT = {"ambition_done": "🌟 Ambition achieved! BAKED said 'nice'. That's a speech.",
        "favourites": "💖 BAKED's favourites today: {names}. He'd hug them, but they'd have to come here.",
        "forgot": "Done. BAKED has forgotten you. He forgets most things, so don't take it personally.",
        "need_passport": "🤝 BAKED only makes friends with Price Chat Passport members. It's free, and one Passport covers GUMMY too.",
        "offer": "🤝 Be BAKED's friend? He'll remember you, mention you by name in his diary and his favourites, and expect snacks. You can stop any time "
                 "with /start bkforget.",
        "no": "Fair enough. BAKED respects not doing things.", "yes": "You're BAKED's friend now. He'd stand up, but let's not get carried away."}
GOALS = [
    {"key": "mood60", "text": "keep my mood above 60 without moving", "check": lambda g, d: g["stats"]["happy"] >= 60},
    {"key": "alive", "text": "not go cold today", "check": lambda g, d: g["deaths"] == d.get("deaths_at_start", g["deaths"])},
    {"key": "iq", "text": "learn one thing (by accident)", "check": lambda g, d: g["stats"]["iq"] >= d.get("iq_at_start", 0) + 2},
    {"key": "fed", "text": "have food above 70 tonight", "check": lambda g, d: g["stats"]["food"] >= 70},
    {"key": "healthy", "text": "keep health above 60, horizontally", "check": lambda g, d: g["stats"]["health"] >= 60},
]
MISSIONS = [
    {"text": "Bring BAKED {goal} snacks so he never has to look at the kitchen", "action": "feed", "goal": 30},
    {"text": "Make BAKED move {goal} times (he'll deny all of them)", "action": "exercise", "goal": 18},
    {"text": "Poke BAKED {goal} times to prove he isn't a cushion", "action": "slap", "goal": 35},
    {"text": "Give BAKED {goal} lectures he'll sleep through", "action": "educate", "goal": 18},
    {"text": "Gather {goal} caretakers for BAKED's surprise nap", "action": "*people", "goal": 10},
]
CHALLENGES = [
    "🎲 BAKED challenges you to a staying-still contest. He started yesterday.",
    "🎲 BAKED says Bitcoin closes {dir} today. He flipped a biscuit. Beat the biscuit in Price Chat Predictions (free).",
    "🎲 BAKED bets his imaginary blanket you can't get him a group chill before 6 pm. Free to try.",
]
