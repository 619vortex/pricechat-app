"""Every word of the deeper Tamagotchi (pet.py), for both characters. GUMMY is dramatic and needy; BAKED is chilled and unimpressed."""

from __future__ import annotations

from typing import Any

BASE = {"gummy": "dramatic", "baked": "chilled"}
TRAITS = {"feed": "greedy", "heal": "delicate", "wash": "spotless", "cuddle": "cuddly", "rest": "dreamy", "slap": "cheeky", "educate": "bookish",
          "exercise": "sporty"}
BRANCH_WORD = {"foodie": "foodie", "scholar": "scholar", "athlete": "athlete", "rascal": "rascal", "sweetheart": "sweetheart", "dreamer": "dreamer"}
# the third, fourth and fifth stages of each branch
BRANCH_NAMES: dict[str, dict[str, list[str]]] = {
    "gummy": {"foodie": ["Snack GUMMY", "Gourmet GUMMY", "Galaxy Chef GUMMY"], "scholar": ["Bookworm GUMMY", "Professor GUMMY", "Galaxy Brain GUMMY"],
              "athlete": ["Gym GUMMY", "Champion GUMMY", "Galaxy Titan GUMMY"], "rascal": ["Menace GUMMY", "Supervillain GUMMY", "Galaxy Outlaw GUMMY"],
              "sweetheart": ["Softie GUMMY", "Angel GUMMY", "Galaxy Heart GUMMY"], "dreamer": ["Sleepy GUMMY", "Moon GUMMY", "Galaxy Dream GUMMY"]},
    "baked": {"foodie": ["Crumbly BAKED", "Buffet BAKED", "Cosmic Crumb"], "scholar": ["Podcast BAKED", "Armchair Expert", "Cosmic Know-It-All"],
              "athlete": ["Accidentally Fit BAKED", "Couch Champion", "Cosmic Unit"], "rascal": ["Smirking BAKED", "Professional Nuisance", "Cosmic Menace"],
              "sweetheart": ["Soft-Centred BAKED", "Emotional Support BAKED", "Cosmic Hug"], "dreamer": ["Horizontal BAKED", "Nap Master", "Cosmic Snooze"]},
}
BRANCHED = {
    "foodie": "✨ You fed him into it: {me} is now {name}. He has opinions about sauce.", "scholar": "✨ All those lessons: {me} is now {name}. He corrects people.",
    "athlete": "✨ He trained for this: {me} is now {name}. He flexed. Something squeaked.", "rascal": "✨ This is on you: {me} is now {name}. Lock the fridge.",
    "sweetheart": "✨ Loved into it: {me} is now {name}. He hugged the furniture.", "dreamer": "✨ He slept his way here: {me} is now {name}. Do not wake him.",
}
FOODS = {"pizza": ("🍕", "Pizza"), "taco": ("🌮", "Taco"), "sushi": ("🍣", "Sushi"), "donut": ("🍩", "Donut"), "banana": ("🍌", "Banana"), "cheese": ("🧀", "Cheese"),
         "broccoli": ("🥦", "Broccoli"), "noodles": ("🍜", "Noodles"), "pickle": ("🥒", "Pickle"), "cake": ("🍰", "Cake"), "egg": ("🍳", "Egg"), "kiwi": ("🥝", "Kiwi")}
LOVES = {"gummy": "😍 {food}! He wept. He's writing it a poem.", "baked": "😍 {food}. He raised an eyebrow. Both, actually. It's a first."}
HATES = {"gummy": "🤢 {food}?! He fainted onto a pillow he'd placed there earlier.", "baked": "😑 {food}. He pushed it under the cushion. Slowly. Looking at you."}
FINE = {"gummy": ["He ate it like it was his last. He says that every time.", "He inhaled it and asked who else is eating.", "He said grace, then he said seconds."],
        "baked": ["He ate it lying down. Skilled.", "He chewed at his own pace. It's still happening.", "Acceptable, he says. High praise."]}
# what each action does to his mood, on top of the engine: they are not the same bear
LIKES = {"gummy": {"wash": 4, "cuddle": 6, "rest": -1, "heal": 3, "exercise": -3}, "baked": {"wash": -2, "cuddle": 2, "rest": 6, "heal": 3, "exercise": -4}}
WANTS = {
    "gummy": {"feed": "I haven't eaten in minutes. MINUTES.", "wash": "I'm so sticky the bed came with me.", "rest": "My eyelids have resigned.",
              "cuddle": "Nobody has held me since the last person held me.", "slap": "I'm bored. Clinically.", "heal": "Nurse? NURSE? Anyone in a hat?"},
    "baked": {"feed": "The snack bowl is making an echo.", "wash": "Something smells. I'm choosing to believe it's the cushion.", "rest": "I was up for an hour. Horrible.",
              "cuddle": "Not asking for a hug. Just leaving a gap here.", "slap": "Even I'm a bit bored, and I like the ceiling.", "heal": "I feel like a Monday."},
}
CONTENT = {"gummy": "I'm fine. FINE. Don't make it weird.", "baked": "All good. Nobody move."}
WANT_CURE = {"gummy": "I have {ill}. Tell my story.", "baked": "I've got {ill}. Not a big deal. Unless you're offering."}
ASLEEP = {"gummy": "Asleep. He still feels everything.", "baked": "Asleep. You can barely tell the difference."}
NAPS = {"gummy": ["😴 GUMMY collapsed into a nap, one hand on his forehead.", "😴 GUMMY announced he'd never sleep again and was asleep by 'again'."],
        "baked": ["😴 BAKED moved from resting to napping. Experts noticed.", "😴 BAKED's eyes closed the rest of the way."]}
WOKEN = {"gummy": "He woke up and gasped. He was awake already.", "baked": "He opened one eye. That's all you get."}
SLEPT_OFF = {"gummy": "🌤️ GUMMY slept off the {ill}. He's calling it a miracle.", "baked": "🌤️ The {ill} got bored of BAKED and left."}
CURED = {"gummy": "🎉 CURED! {names} beat GUMMY's {ill}. He'd already planned the funeral.", "baked": "🎉 CURED! {names} beat BAKED's {ill}. He says 'cheers'."}
BIRTHDAY = {"gummy": "🎉 BIRTHDAY! GUMMY is {n} gummy {years} old. He's crying in the good way. Everyone who taps today is a guest.",
            "baked": "🎉 BIRTHDAY! BAKED is {n} gummy {years} old. He'll celebrate once he finds the energy. Everyone who taps today is a guest."}
WELCOME_BACK = {"gummy": "He saw you come back and knocked over the drip.", "baked": "He noticed you were back. He kept your spot warm."}
HELLO = {"gummy": "He lit up when he saw you.", "baked": "He nodded at you. He doesn't nod at people."}
THINKS_NEW = {"gummy": "Who's this? Are they staying? Please say they're staying.", "baked": "Haven't met. No rush."}
THINKS = {
    "gummy": {"feed": "Brings food. My favourite kind of person.", "heal": "Saved my life. Often. I let them.", "wash": "They know where I'm sticky.",
              "cuddle": "Best arms on the ward.", "rest": "Tucks me in. I pretend I'm asleep.", "slap": "We have a complicated friendship.",
              "educate": "Thinks I'm clever. Don't tell them.", "exercise": "Makes me run. I forgive them. Slowly."},
    "baked": {"feed": "Brings snacks. Never asks questions. Perfect.", "heal": "Fluffs my couch. I'd move for them. Slightly.", "wash": "Washes me. We don't discuss it.",
              "cuddle": "Good hugger. Low admin.", "rest": "Gets it.", "slap": "Pokes me. I allow it.", "educate": "Talks a lot. Nice voice to nap to.",
              "exercise": "Keeps trying to move me. I admire the hope."},
}
TRAIT_LINES: dict[str, dict[str, list[str]]] = {
    "gummy": {"greedy": ["Then he checked your pockets."], "delicate": ["He asked for a second opinion."], "spotless": ["He polished himself afterwards."],
              "cuddly": ["He didn't let go for a while."], "dreamy": ["He stared out of the window about it."], "cheeky": ["He winked. Both eyes."],
              "bookish": ["He cited a source."], "sporty": ["He did a lap of the bed."]},
    "baked": {"greedy": ["He's still looking at your sandwich."], "delicate": ["He requested a softer cushion."], "spotless": ["He smells of lavender and denial."],
              "cuddly": ["He leaned on you a bit. Don't mention it."], "dreamy": ["He thanked you in his sleep."], "cheeky": ["He smirked for a full minute."],
              "bookish": ["He said 'well, actually'."], "sporty": ["He lifted the remote. Twice."]},
}
IDLE: dict[str, list[tuple[str, str]]] = {
    "gummy": [("faint", "🎭 GUMMY fainted dramatically, checked who was watching, and fainted again."), ("play", "🎭 GUMMY raced his own IV pole. The pole won."),
              ("pose", "🎭 GUMMY rehearsed his last words. They're now eleven pages."), ("read", "🎭 GUMMY read his own chart and gasped at the plot."),
              ("cuddle", "🎭 GUMMY hugged a pillow and asked it to be honest."), ("dance", "🎭 GUMMY danced with the drip stand. They're very close now."),
               ("dance", "🎭 GUMMY did his big number. He took eleven bows.")],
    "baked": [("faint", "🎭 BAKED slid off the couch. He lives there now."), ("pose", "🎭 BAKED changed position. Photographers were not told."),
              ("eat", "🎭 BAKED found a crumb from last week. Vintage, he says."), ("read", "🎭 BAKED read one page of a book and called it a series."),
              ("play", "🎭 BAKED pushed a ball off the couch and watched it consider its life."),
               ("dance", "🎭 BAKED danced. One shoulder. Then he sat down."), ("dance", "🎭 BAKED heard a song he likes and almost stood up.")],
}
ILLNESS: dict[str, dict[str, Any]] = {
    "sticky": {"name": "sticky fever", "emoji": "🍯", "cure": {"wash": 2, "heal": 1}, "mark": "s",
               "gummy": "🍯 GUMMY has sticky fever. He's attached to three nurses.", "baked": "🍯 BAKED has sticky fever. The couch is coming with him."},
    "sugar": {"name": "sugar crash", "emoji": "🍭", "cure": {"rest": 1, "exercise": 1, "heal": 1}, "mark": "z",
              "gummy": "🍭 GUMMY ate too much and is vibrating. Sugar crash in three, two...", "baked": "🍭 BAKED has a sugar crash. From the outside, no change."},
    "hiccups": {"name": "hiccups", "emoji": "🫧", "cure": {"slap": 2, "cuddle": 1}, "mark": "h",
                "gummy": "🫧 GUMMY has the hiccups. He thinks each one is the end.", "baked": "🫧 BAKED has the hiccups. It's the most he's moved today."},
    "sniffles": {"name": "sniffles", "emoji": "🤧", "cure": {"heal": 2, "feed": 1}, "mark": "n",
                 "gummy": "🤧 GUMMY sneezed and has asked for a priest.", "baked": "🤧 BAKED has the sniffles. He's blowing his nose on a cushion."},
    "wobble": {"name": "wobbles", "emoji": "🌀", "cure": {"cuddle": 2, "rest": 1}, "mark": "w",
               "gummy": "🌀 GUMMY has the wobbles. He's jelly with feelings.", "baked": "🌀 BAKED has the wobbles. He calls it dancing."},
}
DREAMS: dict[str, dict[str, str]] = {
    "buffet": {"text": "a buffet that apologises for being small", "mark": "1"}, "flying": {"text": "flying, but the cape has a meeting", "mark": "2"},
    "stars": {"text": "stars that know his name", "mark": "2"}, "hug": {"text": "one very long hug with a queue", "mark": "3"},
    "exam": {"text": "an exam about soup", "mark": "4"}, "chase": {"text": "being chased by a polite sock", "mark": "5"}, "bath": {"text": "an ocean with a plug", "mark": "6"},
}
DREAM_OF = {"feed": "buffet", "cuddle": "hug", "educate": "exam", "exercise": "chase", "wash": "bath", "rest": "stars", "slap": "chase", "heal": "flying"}
DREAM_TOLD = {"gummy": "GUMMY dreamt of {dream}. He's telling everyone.", "baked": "BAKED dreamt of {dream}. He rates it 'fine'."}
# need: community totals; without one: given by an event (birthday, discovery, generation)
OUTFITS: dict[str, dict[str, Any]] = {
    "flower": {"name": "a flower crown", "need": {"cuddle": 25}}, "scarf": {"name": "a woolly scarf", "need": {"wash": 25}},
    "nightcap": {"name": "a nightcap", "need": {"rest": 25}}, "moustache": {"name": "a fake moustache", "need": {"educate": 40}},
    "headphones": {"name": "big headphones", "need": {"slap": 60}}, "whistle": {"name": "a coach's whistle", "need": {"exercise": 40}},
    "apron": {"name": "a tiny apron", "need": {"feed": 80}}, "shades": {"name": "sunglasses", "need": {"cures": 5}}, "cape": {"name": "a cape", "need": {"bosses": 3}},
    "chefhat": {"name": "a chef's hat"}, "party": {"name": "a party hat"}, "wizard": {"name": "a wizard hat"}, "crown": {"name": "the family crown"},
    # only a League champion has these (league.py)
    "champ_belt": {"name": "the champion's belt"}, "champ_laurel": {"name": "the golden laurel"}, "champ_medal": {"name": "the giant medal"},
    "champ_robe": {"name": "the champion's robe"},
}
# from the bear, when somebody finishes their daily goals (about what they do most)
CONGRATS: dict[str, dict[str, list[str]]] = {
    "gummy": {"feed": ["{name}, you fed me so well I wrote you into my will. It's a spoon."], "heal": ["{name}, you saved my life before lunch. I've told the nurses to stand."],
              "wash": ["{name}, I'm so clean I can see my feelings."], "cuddle": ["{name}, I've decided you're a blanket. It's the highest rank."],
              "rest": ["{name}, I slept so well I forgot to be dying."], "slap": ["{name}, you slapped me AND did your chores. I don't know who I am."],
              "educate": ["{name}, thanks to you I can spell 'dramatic'. D-R-M."], "exercise": ["{name}, I ran. I'd like it on my headstone, with a drawing."]},
    "baked": {"feed": ["{name}, good snacks. I'd stand up and clap, but you know."], "heal": ["{name}, the couch has never been fluffier. You're in the will. It's all cushions."],
              "wash": ["{name}, I smell of lemons. I don't hate it."], "cuddle": ["{name}, nice leaning. Same time tomorrow."],
              "rest": ["{name}, you helped me do nothing properly. That takes skill."], "slap": ["{name}, you poked me and did the work. Balanced. Like a good nap."],
              "educate": ["{name}, I remember one word of what you taught me. It was 'pillow'."], "exercise": ["{name}, I moved. You saw it. Nobody will believe us."]},
}
