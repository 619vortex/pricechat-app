"""The random situations of simple mode (situations.py): GUMMY dramatic, competitive and a show-off; BAKED lazy, relaxed and smug. Short, no
money, tokens or trading, nobody real. Each: (key, the question, (button 0, button 1), (outcome 0, outcome 1), (picture 0, picture 1)); the
pictures are existing reactions of the pixel renderer."""

from __future__ import annotations

SITUATIONS: dict[str, list[tuple[str, str, tuple[str, str], tuple[str, str], tuple[str, str]]]] = {
    "gummy": [
        ("mic", "🎤 GUMMY found a microphone and is “warming up”. The neighbours are packing.", ("🎤 Give him the stage", "🔌 Unplug it"),
         ("The chat gave GUMMY the stage. He sang for 40 minutes. The plant gave a standing ovation (it fell over).",
          "The chat unplugged it. GUMMY performed anyway, a cappella, louder."), ("pose", "zap")),
        ("portrait", "🖼 GUMMY wants his portrait painted. Of himself. Twelve of them.", ("🖼 Paint all twelve", "✏️ A stick figure"),
         ("The chat painted all twelve. His room is a gallery for the day. Leaving costs a compliment.",
          "The chat drew a stick figure. GUMMY framed it and calls it “raw”."), ("pose", "cheer")),
        ("race", "🏃 GUMMY has challenged the plant to a race. Again.", ("🌱 Back the plant", "🍬 Back GUMMY"),
         ("The chat backed the plant. The plant won. GUMMY demands a rematch.",
          "The chat backed GUMMY. He won and ran a lap of honour round the plant."), ("faint", "cheer")),
        ("postcard", "📨 BAKED sent GUMMY a postcard: “Having a lie-down. Wish you were quieter.”", ("✍️ Reply with a speech", "😤 Ignore him"),
         ("The chat helped GUMMY reply: a three-page speech. BAKED is using it as a blanket.",
          "The chat ignored BAKED. Dramatically. GUMMY made sure everyone saw."), ("read", "pose")),
        ("mirror", "🪞 GUMMY has been staring at the mirror for an hour. He says it's research.", ("🪞 Let him be", "🙈 Cover the mirror"),
         ("The chat let him be. GUMMY has rated himself ten out of ten. Twice.",
          "The chat covered the mirror. GUMMY is now posing in a spoon."), ("pose", "faint")),
        ("medal", "🏅 GUMMY made himself a medal. He wants a ceremony.", ("🎺 Hold the ceremony", "🥉 Give him bronze"),
         ("The chat held the ceremony. GUMMY cried through his own anthem.",
          "The chat gave him bronze. GUMMY fainted, then awarded himself gold for bravery."), ("cheer", "faint")),
        ("play", "🎭 GUMMY wants to stage a play about his life. Three acts. No interval.", ("🎟 Buy a ticket", "✂️ Cut it to one act"),
         ("The chat bought tickets. GUMMY played every part. The reviews, also by GUMMY, are glowing.",
          "The chat cut it to one act. GUMMY did it in slow motion, so it lasted just as long."), ("dance", "pose")),
        ("fridge", "💪 GUMMY says he can lift the fridge. He has stretched for twenty minutes.", ("💪 Let him try", "🍩 Offer a snack"),
         ("The chat let him try. The fridge didn't move. GUMMY says it moved on the inside.",
          "The chat offered a snack. GUMMY took it “for strength” and forgot about the fridge."), ("gym", "eat-donut")),
        ("shoot", "📸 GUMMY wants a photo shoot. He has brought fourteen outfits.", ("📸 Shoot them all", "👕 One outfit only"),
         ("The chat shot all fourteen. GUMMY picked the first one. Obviously.",
          "The chat allowed one outfit. GUMMY is wearing all fourteen at once."), ("pose", "dance")),
        ("contest", "🏆 GUMMY entered himself in a contest. He's the only entrant. And the judge.", ("👏 Let him win", "🤔 Ask for a recount"),
         ("The chat let him win. His acceptance speech is still going.",
          "The chat asked for a recount. GUMMY lost to himself and is very confused."), ("cheer", "faint")),
    ],
    "baked": [
        ("couch", "🛋 BAKED has been on the couch so long the couch has started paying rent.", ("🤝 Let it pay", "🧹 Flip the couch"),
         ("The chat let the couch pay. BAKED is now a landlord. He's never been more tired.",
          "The chat flipped the couch. BAKED is now on the floor in exactly the same position."), ("nap", "zap")),
        ("pizza", "🍕 A pizza is two metres away. BAKED is weighing his options.", ("🚶 Make him walk", "🛝 Build a slide"),
         ("The chat made him walk. He'll get there by Thursday.", "The chat built a slide. The pizza came to him. Legend."), ("gym", "yum-pizza")),
        ("remote", "📺 The remote is lost. BAKED won't move until it's found.", ("🔍 Search the sofa", "📺 Watch the static"),
         ("The chat searched the sofa: three remotes, a sock and last season's crumbs.",
          "The chat chose the static. BAKED calls it “the best episode yet”."), ("sweep", "nap")),
        ("gift", "🎁 GUMMY sent BAKED a gift: a framed photo of GUMMY.", ("🖼 Hang it", "🛏 Use it as a pillow"),
         ("The chat hung it up. GUMMY now watches BAKED nap.", "The chat made it a pillow. BAKED says: “Honestly, comfy.”"), ("read", "nap")),
        ("sock", "🧦 BAKED lost a sock three days ago. He's decided it's a look.", ("🔎 Find the sock", "🧦 Lose the other one"),
         ("The chat found the sock. It was on his foot. The whole time.", "The chat lost the other one too. BAKED says it's “balanced” now."),
         ("sweep", "cheer")),
        ("jog", "🏃 Someone suggested BAKED go for a jog.", ("🏃 Make him jog", "🛋 Defend his honour"),
         ("The chat made him jog. He jogged to the fridge and called it a marathon.",
          "The chat defended him. BAKED nodded once and went back to sleep. Victory."), ("gym", "nap")),
        ("popcorn", "🍿 BAKED has popcorn and a big decision: a movie or a nap.", ("🎬 A movie", "😴 A nap"),
         ("The chat chose a movie. BAKED napped through it. Five stars.", "The chat chose a nap. BAKED put a movie on to nap to. Efficient."),
         ("eat-cheese", "nap")),
        ("phone", "📞 BAKED's phone is ringing. It's across the room.", ("📞 Answer it for him", "🤷 Let it ring"),
         ("The chat answered it. The couch wanted a review. BAKED gave it ten out of ten.",
          "The chat let it ring. BAKED says if it's important, it'll come to him."), ("read", "nap")),
        ("yoga", "🧘 BAKED has started yoga. So far he has mastered lying down.", ("🧘 Teach him a pose", "🛏 Lying down counts"),
         ("The chat taught him a pose. He did it lying down. The teacher is impressed.",
          "The chat agreed: lying down counts. BAKED is now a yoga master. Of one pose."), ("gym", "nap")),
        ("taco", "🌮 BAKED wants a taco. The taco shop is open. BAKED is not.", ("🛵 Order delivery", "🌮 Make one together"),
         ("The chat ordered delivery. BAKED tipped the driver with a compliment.",
          "The chat made one together. BAKED supervised from the couch. Best taco ever."), ("yum-taco", "eat-taco")),
    ],
}
ASK = "What happens next? Vote, then see in 30 min."
VOTED = "🗳 You voted “{label}”. Find out in 30 minutes!"
ALREADY = "🗳 You've voted already: “{label}”."
CLOSED = "🗳 That vote is over. See what happened above!"
