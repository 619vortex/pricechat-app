/** GET /api/earn/gummy (backend/app/earn/gummy_market.py state()). Every figure may be null: the page hides it. */

export type Mood = "asleep" | "stirring" | "awake" | "partying";
export const MOODS: Mood[] = ["asleep", "stirring", "awake", "partying"];

export interface GummyMarket {
  price_usd: number | null;
  market_cap_usd: number | null;
  liquidity_usd: number | null;
  volume_24h_usd: number | null;
  volume_1h_usd: number | null;
  change_24h_pct: number | null;
  buys_24h: number | null;
  sells_24h: number | null;
  buys_1h: number | null;
  sells_1h: number | null;
  trades_1h: number | null;
  pairs: number;
  main_pair: string;
  dex: string;
  holders: number | null;
  updated_at: string;
  stale: boolean;
}

export interface EarnGummyState {
  token: {
    symbol: string;
    name: string;
    chain: string;
    mint: string;
    links: { website?: string; x?: string; telegram?: string; dexscreener?: string };
  };
  market: GummyMarket | null;
  mood: Mood | null;
  chart: [number, number][]; // [unix seconds, price usd], our own samples, one a minute
  source: { name: string; url: string };
  /** GUMMY Life Support (the community's shared GUMMY in Telegram), when the game is live. */
  life?: GummyLife | null;
  /** /api/earn/baked only: his caretakers and where the two bears stand. */
  caretakers?: Caretakers | null;
  duo?: DuoView | null;
}

export interface Caretakers {
  players: number; returning: number; passport_players: number; actions: number; points: number;
  top: { username: string; points: number; title: string | null }[];
}

export interface DuoView {
  friendship: number; label: string;
  today: { kind: string; gummy: string; baked: string } | null;
  week: { scores: Record<"gummy" | "baked", Record<string, number>>; rounds: Record<string, number> } | null;
  wins: { gummy: number; baked: number }; draws: number;
}

export interface GummyLife {
  stats: { health: number; food: number; happy: number; iq: number };
  dead: boolean; cause: string | null; deaths: number; revives: number;
  stage: number; stage_name: string; condition: string; look: string; age_days: number; evo_xp: number;
  boss: { name: string; emoji: string; hp: number; max: number; ends_at: number } | null;
  mission: { text: string; progress: number; goal: number; done: boolean } | null;
  feed: string[]; asleep: boolean; play_url: string;
}

/** The backend's thresholds (gummy_market.MOODS): real DEX trades (buys + sells) in the last hour. */
export function moodOf(trades1h: number | null | undefined): Mood {
  const n = trades1h ?? 0;
  return n >= 40 ? "partying" : n >= 12 ? "awake" : n >= 3 ? "stirring" : "asleep";
}

/** GET /api/earn/gummy/wallet: GUMMY's own public Solana wallet and his PAPER (simulated) liquidity position. */
export interface GummyWalletState {
  mode: "paper" | string;
  address: string;
  explorer: string; // Solscan account link
  balances: { sol: number | null; gummy: number | null; checked_at: string | null; error: string | null };
  pool: { dex: string; pair: string; url: string; price_usd: number | null; liquidity_usd: number | null; volume_24h_usd: number | null } | null;
  paper: {
    opened_at: string; notional_usd: number; entry_price: number; price: number; value_usd: number; hodl_usd: number;
    il_pct: number; fees_usd: number; pnl_usd: number; pnl_pct: number; pool_share_pct: number; fee_rate: number;
    history: [number, number, number, number][]; // [unix seconds, value_usd, hodl_usd, fees_usd], hourly
  } | null;
  report: string | null; // GUMMY's latest 18:00 money report
  note: string;
}
