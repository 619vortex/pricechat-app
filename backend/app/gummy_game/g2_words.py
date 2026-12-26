"""G2's player-visible lines (owner, 2026-12-05: serious illness and cooperative recovery, one daily care score, a weekly trophy). Kept apart from
pet_words.py and the rules files, which the art-and-text pass owns. GUMMY is dramatic, ambitious, emotional and competitive; BAKED is lazy,
relaxed, sarcastic and funny. The numbers are the same for both bears (pet.py, league.py); only the words differ."""

from __future__ import annotations

# --- serious illness ---------------------------------------------------------------------------------------------------------------------------

CRITICAL = {
    "gummy": "🏥 GUMMY is seriously ill. Nobody has looked after him for hours, and he's gone quiet, which for GUMMY is an emergency. "
             "He needs {n} different people to nurse him back: Feed, Play, Wash or 💊 Cure.",
    "baked": "🏥 BAKED is seriously ill. He stopped complaining, and that's how we knew. "
             "He needs {n} different people to nurse him back: Feed, Play, Wash or 💊 Cure.",
}
THOUGHT = {  # the caption's first line while he's critical (one per hour, in turn)
    "gummy": ("Tell my fans I loved them. All of them. Even the quiet ones.", "I can see a light. Oh. It's the fridge.",
              "I'm being very brave about this. Somebody notice."),
    "baked": ("I'm not lazy. I'm ill. I know it looks the same.", "Can't get up. For once it's not a choice.", "If someone brings soup, I'll allow it."),
}
TOGETHER = "🏥 Nurse him back together: {k}/{n} people"
STEP = "🏥 You're nursing him: {k}/{n} people. {more}"
MORE_ONE = "One more person and he pulls through!"
MORE = "{left} more people and he pulls through."
ALREADY = "🏥 You're already nursing him ({k}/{n}). Someone else has to help now."
SAVED = {
    "gummy": "🎉 GUMMY PULLED THROUGH! Thank you, {names}. He's writing each of you a speech, with an interval.",
    "baked": "🎉 BAKED pulled through. Thank you, {names}. He'd stand up to thank you, but let's not push it.",
}
ACHIEVEMENTS = {  # merged into each bear's rules "achievements" (characters.rules); counted in the player's counts["saved"]
    "rules.json": {"saved": {"name": "Lifesaver", "title": "Lifesaver", "need": {"saved": 1}}},
    "baked_rules.json": {"saved": {"name": "Couch Medic", "title": "Couch Medic", "need": {"saved": 1}}},
}

# --- the daily care score and the weekly trophy -------------------------------------------------------------------------------------------------

SCORE_LINE = "⚔️ Care today: 🍬 GUMMY {gummy} · BAKED 💚 {baked}"
WEEK_TAIL = " · 🏆 week {gummy}–{baked}"
DAY_WIN = "🏆 {winner} won the day! Yesterday's care score: 🍬 GUMMY {gummy} · BAKED 💚 {baked}. “{quote}”"
DAY_DRAW = "🏆 Yesterday was a draw: 🍬 GUMMY {gummy} · BAKED 💚 {baked}. Nobody wears the crown."
WEEK_SO_FAR = " This week: GUMMY {gummy} · BAKED {baked}."
WEEK_WIN = "🏆 WEEK OVER! {winner} wins the week, {a} to {b} days, and holds the trophy until next Monday. “{quote}”"
WEEK_WIN_POINTS = ("🏆 WEEK OVER! {a} each, so the care points decide: {winner} {pa} to {pb}. He holds the trophy until next Monday. "
                   "“{quote}”")
WEEK_SHARED = "🏆 WEEK OVER! A perfect tie: {a} won and {pa} points each. They share the trophy this week."
WEEK_QUOTE = {
    "gummy": {"win": "I'd like to thank my nurses, my drip and, reluctantly, BAKED.", "lose": "I'll be gracious. Publicly. Next week it's mine."},
    "baked": {"win": "Put it next to the couch. Not on me. Next to me.", "lose": "GUMMY can carry it. It looks heavy."},
}

RULES = ("📜 <b>How GUMMY VS BAKED works</b>\n\n"
         "Every day each bear gets one care score out of 100, counted 07:00 to midnight Dubai while he's awake. The rules are the same for "
         "both bears.\n"
         "💗 {care} how well he's looked after: his four needs (food, fun, clean, love), averaged minute by minute\n"
         "🤝 {together} how many different people looked after him, against his own group's usual day. One person tapping ten times counts "
         "once, so a small group has the same chance as a big one.\n\n"
         "The higher score wins the day. Most days won Monday to Sunday wins the week (equal days: more points; still equal: they share "
         "it), and the winner holds the 🏆 trophy for the next week.\n"
         "Left alone for hours, a bear can become seriously ill (never at night, never lost for good): {nurses} different people nurse him "
         "back.\n\n")
END = "Your own daily goals and their fixed reward don't depend on who wins. Nothing can be bought, bet or traded for points."

ADVICE = {
    "nobody": "Nobody has looked after him yet today. One care counts you in.",
    "care": "His bars are the score: do whatever is lowest.",
    "together": "{n} different people looked after him today; a full day for his group is {t}. Bring one more.",
}
LEAD = {
    "gummy": {"care": "I'm looked after {me} to BAKED's {them}. I'd call that a standing ovation.",
              "together": "{me}% of my people turned up. BAKED got {them}%. Popularity is a burden I carry."},
    "baked": {"care": "Care: me {me}, GUMMY {them}. I just lay here and let it happen.",
              "together": "{me}% of my people showed up. GUMMY's at {them}%. I didn't even invite them."},
}
TRAIL = {
    "gummy": {"care": "BAKED is better looked after ({them} to {me}). He doesn't even move. How.",
              "together": "BAKED's crowd is {them}%, mine {me}%. I've started fainting near the door."},
    "baked": {"care": "GUMMY's better looked after ({them} to {me}). Someone feed me, I guess.",
              "together": "GUMMY's people turned up ({them}% to {me}%). Mine are resting. Like me."},
}
