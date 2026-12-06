"""Words for the care menus and the shared levels (owner, 2026-12-05). The numbers are in care.py and levels.py and are the same for both
bears; only these words, the foods and the animations differ. GUMMY is dramatic, competitive and emotional; BAKED is lazy, relaxed and
sarcastic. {n} is the person's name."""

from __future__ import annotations

# option key: bear: (emoji, name, reaction for the picture, the line)
OPTIONS: dict[str, dict[str, tuple[str, str, str, str]]] = {
    "snack": {"gummy": ("🍌", "Banana", "eat-banana", "{n} fed GUMMY a banana. He peeled it like he was unveiling a statue of himself."),
              "baked": ("🧀", "Cheese", "eat-cheese", "{n} handed BAKED some cheese. He ate it without sitting up. Skill.")},
    "meal": {"gummy": ("🍜", "Noodles", "eat-noodles", "{n} served noodles. GUMMY slurped so loudly the neighbours applauded. He bowed."),
             "baked": ("🌮", "Taco", "eat-taco", "{n} brought a taco. Half went in BAKED, half in the sofa. The sofa is happy too.")},
    "healthy": {"gummy": ("🥦", "Broccoli", "yuck-broccoli", "{n} fed GUMMY broccoli. He is calling his lawyer. The lawyer is also GUMMY."),
                "baked": ("🍳", "Egg", "eat-egg", "{n} served an egg. BAKED stared at it until it felt judged, then ate it.")},
    "treat": {"gummy": ("🍩", "Donut", "eat-donut", "{n} gave GUMMY a donut. Sugar rush! He challenged the plant to a race and lost."),
              "baked": ("🥒", "Pickle", "eat-pickle", "{n} gave BAKED a 3 a.m. pickle at 3 p.m. He respects the chaos.")},
    "fav": {"gummy": ("🍣", "Sushi", "yum-sushi", "{n} served sushi. GUMMY cried real tears. “Finally, someone understands my talent.”"),
            "baked": ("🍕", "Pizza", "yum-pizza", "{n} served pizza. BAKED made a noise we cannot print. Best day of his week.")},
    "feast": {"gummy": ("🎂", "Victory feast", "yum-cake", "{n} brought a victory cake. GUMMY gave a 40-minute speech before the first bite."),
              "baked": ("🎂", "Not-birthday cake", "yum-cake", "{n} brought a cake. Nobody has a birthday. BAKED declared it his. Again.")},
    "cuddle": {"gummy": ("🫂", "Cuddle", "cuddle", "{n} cuddled GUMMY. He will say he allowed it. He is holding on very tight."),
               "baked": ("🫂", "Cuddle", "cuddle", "{n} cuddled BAKED. He fell asleep mid-hug. That is a compliment.")},
    "ball": {"gummy": ("🎾", "Ball", "play", "{n} threw the ball. GUMMY caught it and ran a lap of honour. Nobody was keeping score. He was."),
             "baked": ("🎾", "Ball", "play", "{n} threw the ball. BAKED watched it roll away. “It will come back.” It did not.")},
    "puzzle": {"gummy": ("🧩", "Puzzle", "read", "{n} gave GUMMY a puzzle. He lost to 12 pieces and demanded a recount."),
               "baked": ("🧩", "Puzzle", "read", "{n} gave BAKED a puzzle. He solved it lying down and told nobody. Smug.")},
    "dance": {"gummy": ("🕺", "Dance-off", "dance", "{n} started a dance-off. GUMMY won. He was the only contestant. Still thrilled."),
              "baked": ("🕺", "Dance-off", "gym", "{n} started a dance-off. BAKED moved one finger. “To the beat,” he says.")},
    "special": {"gummy": ("🎤", "Talent show", "pose", "{n} hosted GUMMY's talent show. He juggled, sang and wept. Standing ovation, from himself."),
                "baked": ("🎬", "Couch movie", "nap", "{n} put on a movie. BAKED saw the first four minutes. Five stars.")},
    "adventure": {"gummy": ("🌟", "Red carpet", "cheer", "{n} rolled out a red carpet. GUMMY signed autographs for the plant."),
                  "baked": ("🗺", "Snack quest", "cheer", "{n} led BAKED on a snack quest. They reached the fridge. Legends.")},
    "wipe": {"gummy": ("🧽", "Quick wipe", "wash", "{n} wiped GUMMY's face. “Careful! This face is my brand.”"),
             "baked": ("🧽", "Quick wipe", "wash", "{n} wiped BAKED's face and found crumbs from last season.")},
    "bath": {"gummy": ("🛁", "Bubble bath", "wash", "{n} ran a bubble bath. GUMMY sang a power ballad. The bubbles left."),
             "baked": ("🛁", "Bubble bath", "wash", "{n} ran a bath. BAKED floated for 20 minutes without moving. Peak BAKED.")},
    "teeth": {"gummy": ("🪥", "Brush teeth", "wash", "{n} brushed GUMMY's teeth. He is practising his winning smile in the mirror."),
              "baked": ("🪥", "Brush teeth", "wash", "{n} brushed BAKED's teeth. He lay back like the dentist owes him money.")},
    "spa": {"gummy": ("🧖", "Bubble spa", "wash", "{n} booked GUMMY a spa. Cucumbers on his eyes. He is narrating his own relaxation."),
            "baked": ("♨️", "Steam nap", "wash", "{n} set up a steam nap. BAKED has never been so busy relaxing.")},
}

MENU_TITLE = {"feed": "🍽 Feed {me}", "play": "🎾 Play with {me}", "wash": "🧼 Wash {me}", "tidy": "🧹 Tidy {me}'s room"}
MENU_HINT = "Pick one. Anyone can. Each button shows what it does and the shared XP it earns now."
NOT_NEEDED = "not needed"
TIDY_LABEL = {"clean": "🧹 Pick up rubbish ({k})", "water": "💧 Water the plant", "fix": "🔧 Fix {thing}"}

PLAYED_OUT = {"gummy": "GUMMY has had all the fun and love he can take. He's signing autographs instead. No XP.",
              "baked": "BAKED has had enough fun for one day. Possibly a week. No XP."}
SPOTLESS = {"gummy": "GUMMY is spotless. He's admiring his reflection. No XP.", "baked": "BAKED is clean enough. His words. No XP."}
ROOM_CLEAN = "The room is spotless. Nothing to tidy."
LOCKED = "That unlocks at level {lv}. Keep looking after him!"
GUARD = "{name} is choosing {what} right now. Pick one of those too, or try again in {s} s."
MENU_WORD = {"feed": "food", "play": "a game", "wash": "a wash", "tidy": "a job"}
USELESS = "He doesn't need that right now, so nothing happened (no XP, no wait)."
RESTING = "{name} rests for you for {m} more min."
GAINED = "✨ +{x} shared XP for {me} (level {lv})"
NO_GAIN = "He didn't need that, so no shared XP."
GOOD_DAY = {"gummy": "🌈 A good day! GUMMY was well looked after all day: +{x} XP. He's drafting a thank-you speech.",
            "baked": "🌈 A good day! BAKED was well looked after all day: +{x} XP. He'd clap, but effort."}

LEVEL_UP = {"gummy": "🎉 LEVEL {lv}! GUMMY is screaming. Unlocked: {what}.", "baked": "🎉 Level {lv}. BAKED opened one eye. Unlocked: {what}."}
EVOLVED = {"gummy": "🌟 EVOLUTION! Level {lv}: GUMMY became {form}! Unlocked: {what}.",
           "baked": "🌟 Evolution. Level {lv}: BAKED became {form}. He'd like it noted he did nothing. Unlocked: {what}."}

# level: (what, GUMMY's version, BAKED's version). What each level gives (levels.py makes it so).
UNLOCKS: dict[int, tuple[str, str, str]] = {
    2: ("a rug for his room", "a heart rug", "a pizza rug"),
    3: ("his second form and a favourite food", "Sushi", "Pizza"),
    4: ("an outfit", "sunglasses", "sunglasses"),
    5: ("a new way to play", "Talent show", "Couch movie"),
    6: ("his branch form and a victory dance on every level-up", "victory dance", "slow clap"),
    7: ("a spa in Wash", "Bubble spa", "Steam nap"),
    8: ("furniture", "a star podium", "a beanbag"),
    9: ("a feast in Feed", "Victory feast", "Not-birthday cake"),
    10: ("his third form and a sparkle", "glitter", "a crumb halo"),
    11: ("an outfit", "a wizard hat", "a wizard hat"),
    12: ("a neon sign", "a STAR neon sign", "a ZZZ neon sign"),
    13: ("an adventure in Play", "Red carpet", "Snack quest"),
    14: ("a colour shimmer", "rainbow shimmer", "golden shimmer"),
    15: ("his Galaxy form and stars in his room", "Galaxy form", "Cosmic form"),
    16: ("an outfit", "a cape", "a cape"),
    17: ("furniture", "an arcade machine", "a hammock"),
    18: ("fireworks on every level-up", "fireworks", "fireworks"),
    19: ("an outfit", "a golden crown", "a golden crown"),
    20: ("his Legendary form", "Legendary GUMMY", "Legendary BAKED"),
}
LATER = ("a new trinket for his shelf", "a new trinket for his shelf")  # every level from 21 (pixel_levels.room draws them)

HOW_TO = {  # a callback popup: under 200 characters
    "gummy": "🍬 Feed, Play, Wash and Tidy each open a few choices. Each shows what it does and its XP. He only gives XP for what he needs. "
             "The gold bar is his level: shared, never lost.",
    "baked": "💚 Feed, Play, Wash and Tidy each open a few choices. Each shows what it does and its XP. He only pays XP for what he needs. "
             "The gold bar is his level. Shared. Never lost.",
}
