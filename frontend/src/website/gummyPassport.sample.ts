import type { GummyPanel, GummyPublicProfile } from "./gummyPassport";

/** SAMPLE data in the exact shape of GET /api/members/public/GUMMY and /api/members/gummy-passport, for the tests and the owner's
 *  preview only. Made-up numbers and names: nothing here is real or shown on the live site. */

const egg = { treatment: "egg", overlay: null, placeholder: null, slot: null };

export const SAMPLE_GUMMY: GummyPublicProfile = {
  username: "GUMMY",
  joined_at: "2026-12-02T08:00:00Z",
  official: true,
  rank: { level: 4, key: "scout", name: "Scout", min_xp: 400, description: "Out exploring the markets.", art: { ...egg, treatment: "none" } },
  character: {
    official: true, label: "Official character · autonomous", name: "GUMMY",
    tagline: "The first official autonomous character inside Price Chat.",
    about: "GUMMY is Price Chat's official autonomous character.",
    companion: {
      rank: { level: 4, key: "scout", name: "Scout", min_xp: 400, description: "Out exploring the markets.", art: { ...egg, treatment: "none" } },
      stage: 2, stage_name: "Degen GUMMY", evo_xp: 1480, next_stage_name: "Gigabrain GUMMY", next_at: 2500, progress: 0.32,
      stages: ["Baby GUMMY", "Toddler GUMMY", "Degen GUMMY", "Gigabrain GUMMY", "Galaxy GUMMY"],
    },
    state: {
      alive: true, condition: "hungry", cause: null, age_days: 12, deaths: 3, revives: 3,
      stats: { health: 64, food: 22, happy: 58, iq: 71 },
      feed: ["Sample: Ann fed GUMMY a whole pizza. He ate the box too.", "Sample: Bo taught GUMMY 2 + 2. He said 'wen 5'."],
      picture: "/api/earn/gummy/life.gif?2%3Ahungry", play_url: "https://t.me/thepricechat",
    },
    milestones: [
      { key: "born", name: "Born on the ward", description: "Admitted to GUMMY Life Support.", done: true },
      { key: "stage_1", name: "Toddler GUMMY", description: "Evolved.", done: true },
      { key: "stage_2", name: "Degen GUMMY", description: "Evolved.", done: true },
      { key: "stage_3", name: "Gigabrain GUMMY", description: "Evolved.", done: false },
      { key: "back", name: "Back from the dead", description: "Revived by his caretakers.", done: true },
      { key: "nine_lives", name: "Nine lives", description: "Revived 9 times.", done: false },
      { key: "week_old", name: "One week on the ward", description: "7 days.", done: true },
      { key: "boss", name: "Boss fighter", description: "Beat a boss.", done: true },
      { key: "hugged", name: "Group hugged", description: "A group hug.", done: true },
    ],
    history: [
      { day: "2026-12-12", caretakers: 23, actions: 141, items: [{ kind: "group_hugs", emoji: "🤗", label: "group hug", count: 2 }, { kind: "bosses_beaten", emoji: "🏆", label: "beat a boss", count: 1 }] },
      { day: "2026-12-11", caretakers: 18, actions: 96, items: [{ kind: "deaths", emoji: "💀", label: "died", count: 1 }, { kind: "revives", emoji: "⚡", label: "was revived", count: 1 }] },
      { day: "2026-12-10", caretakers: 15, actions: 77, items: [{ kind: "evolutions", emoji: "✨", label: "evolved", count: 1 }] },
    ],
    story: {
      personality: "A dramatic, sarcastic, hypochondriac gummy bear on life support who is completely sure he's a financial genius. He isn't.",
      diary: ["Sample: Dear diary: I dreamt I was a stablecoin. Woke up still a gummy. Devastating.",
        "Sample: Dear diary: the IV pole and I are not speaking. It knows what it did."],
      job: { title: "a DJ", quip: "His only track is the heart monitor." }, job_today: "a DJ",
      adventure_today: "to the arcade", ambition: "Reach Gigabrain before the weekend", ambitions_achieved: 2,
      adventures: ["to the beach", "to a casino (he lost his IV pole)"], memories: [],
    },
    goals: ["Sample goal: three group hugs today"],
    card_url: null,
    friends: [{ name: "AnnCare", username: "AnnCare", points: 312 }, { name: "Bo", username: null, points: 188 }],
    community: { deaths: 3, revives: 3, bosses_beaten: 4, evolutions: 2, group_hugs: 9, caretakers: 57 },
    wallet: {
      address: "SAMPLEgummyWa11etAddress1111111111111111111", explorer: "https://solscan.io/", mode: "paper",
      note: "Paper mode: his liquidity position is simulated from the real pool. Nothing is traded; no transaction is sent.",
      report: "Sample: Money report: paper gains, paper losses, paper feelings. Mostly feelings.",
      balances: { sol: 0, gummy: 0, checked_at: null },
      paper: { notional_usd: 1000, value_usd: 987.4, hodl_usd: 991.2, fees_usd: 6.1, pnl_usd: -6.5, pnl_pct: -0.65, il_pct: -0.38, opened_at: null,
        history: [[1, 1000, 1000], [2, 1004, 1005], [3, 996, 999], [4, 990, 993], [5, 987.4, 991.2]] },
    },
    caretakers: { players: 57, returning: 31, passport_players: 19, actions: 2410, points: 3820,
      top: [{ username: "AnnCare", points: 312, title: "Gummy Medic" }, { username: "CardQueen", points: 254, title: "Boss Slayer" }] },
    cosmetics: { frame: "gummy", name: "Gummy glass frame", note: "Only GUMMY has this frame." },
    welcome: null,
    excluded: ["Leaderboards", "Member counts", "XP and rank rewards", "GUMMY Welcome claims", "Referrals"],
  },
};

export const SAMPLE_PANEL: GummyPanel = {
  visible: true, mode: "preview", linked_telegram: true,
  caretaker: { points: 74, level: 3, next_level_at: 150, title: "Snack Dealer", counts: { feed: 12, heal: 4 } },
  badges: [
    { key: "gg_first_feed", achievement: "first_feed", name: "First Snack", title: "Snack Dealer", earned: true, description: "Fed GUMMY for the first time." },
    { key: "gg_kiwi", achievement: "kiwi", name: "Passport Caretaker", title: "Passport Caretaker", earned: true, description: "Looked after GUMMY with a Price Chat Passport." },
    { key: "gg_medic", achievement: "medic", name: "Gummy Medic", title: "Gummy Medic", earned: false, description: "Healed GUMMY 10 times." },
  ],
  xp_today: 4, xp_cap: 6, xp_per_tap: 2, play_url: "https://t.me/thepricechat", profile: "/u/GUMMY", welcome: null,
};
