import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PredictionsTab, type Battle, type BattlePlayer, type PredOverview, type PredQuestion } from "./predictions";

/** TEST FIXTURES: made-up calls, prices and players. */
const q = (over: Partial<PredQuestion> = {}): PredQuestion => ({
  id: 5, kind: "daily", type: "direction", asset: "BTC", title: "Will Bitcoin close today higher?",
  options: [{ key: "up", label: "Higher" }, { key: "down", label: "Lower" }], ref_price: 61840, settle_day: "2026-11-28",
  opens_at: "2026-11-28T13:30:00+00:00", locks_at: new Date(Date.now() + 3_600_000).toISOString(), settles_at: "2026-11-29T00:00:00+00:00",
  status: "open", outcome: null, settle_price: null, void_reason: "", calls: 212, split: null, my_call: null, xp: { play: 2, right: 8 },
  source: "Hyperliquid BTC perpetual, daily close (00:00 UTC)", ...over,
});
const data = (over: Partial<PredOverview> = {}): PredOverview => ({
  open: [q()], recent: [q({ id: 4, status: "settled", outcome: "up", settle_price: 61840, split: { up: 0.58, down: 0.42 } })], signed_in: true,
  rules: { xp: "Predictor XP never counts towards the Price Chat rank or any reward with money value." },
  stats: { calls: 41, decided: 40, right: 26, accuracy: 0.65, accuracy_after: 10, streak: 4, best_streak: 9, xp: 312, pending_xp: 0,
    level: { level: 3, name: "Caller", xp: 312, floor: 150, next_at: 400, next_name: "Sharp Caller" }, week_position: 18, week_players: 642, linked: true },
  history: [{ question_id: 4, kind: "daily", title: "x", settle_day: "2026-11-27", call: "Higher", outcome: "Higher", result: "right", status: "settled", settle_price: 61840, via: "telegram" }],
  ...over,
});

let calls: string[] = [];
function serve() {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${input}${init?.body ? " " + String(init.body) : ""}`);
    if (String(input).includes("/vote")) return new Response(JSON.stringify({ question: q({ my_call: "up", calls: 213 }) }), { status: 200, headers: { "Content-Type": "application/json" } });
    return new Response(JSON.stringify({ period: "week", min_calls: 3, players: 1, rows: [{ position: 1, name: "kiwiwhale", points: 86, right: 7, decided: 7, calls: 7, accuracy: 1 }], me: null }),
      { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Passport › Predictions", () => {
  it("shows today's call with the split hidden, the record and the Predictor level", async () => {
    serve();
    render(<PredictionsTab data={data()} reload={async () => {}} />);
    await settle();
    expect(screen.getByTestId("call-daily").textContent).toContain("Will Bitcoin close today higher?");
    expect(screen.getByTestId("call-daily").textContent).toContain("split shown at the lock");
    expect(screen.getByTestId("call-daily").textContent).not.toContain("58%");
    expect(screen.getByText("Caller")).toBeTruthy();
    expect(screen.getByText("65%")).toBeTruthy();
    expect(screen.getByText("#18")).toBeTruthy();
    expect(screen.getByText("kiwiwhale")).toBeTruthy();
    expect(screen.getByText(/Higher 58%/)).toBeTruthy();  // a locked / settled call shows its split
  });

  it("one tap makes the call through the shared API and marks it", async () => {
    serve();
    render(<PredictionsTab data={data()} reload={async () => {}} />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /Higher/ }));
    await settle();
    expect(calls.some((c) => c.startsWith("POST /api/members/predictions/5/vote") && c.includes('"option":"up"'))).toBe(true);
    expect(screen.getByRole("button", { name: /Higher ✓/ }).getAttribute("aria-pressed")).toBe("true");
  });

  it("says when nothing is open and shows pending XP", async () => {
    serve();
    render(<PredictionsTab data={data({ open: [], stats: { ...data().stats!, pending_xp: 46 } })} reload={async () => {}} />);
    await settle();
    expect(screen.getByText(/daily call opens at 13:30 UTC/)).toBeTruthy();
    expect(screen.getByText(/46 XP pending/)).toBeTruthy();
  });

  it("a visitor without a Passport is sent to the Telegram group to play, with no vote buttons", async () => {
    serve();
    render(<PredictionsTab data={data({ signed_in: false, stats: undefined, history: undefined })} reload={async () => {}} />);
    await settle();
    const card = screen.getByTestId("call-daily");
    expect(card.querySelector("button")).toBeNull();
    expect(screen.getByRole("link", { name: "Play in Telegram" }).getAttribute("href")).toBe("https://t.me/thepricechat");
    expect(card.textContent).toContain("No sign-up needed");
  });
});

describe("Passport › Predictions beyond crypto", () => {
  const gold = q({ id: 9, asset: "GOLD", title: "Will Gold close higher today?", ref_price: 3660.4, decimals: 2, category: "metals", asset_name: "Gold",
    ref_label: "Friday's 1:30 pm New York settle", source: "Hyperliquid XYZ Gold perpetual, at the 1:30 pm New York settle" });
  const nvda = q({ id: 10, asset: "NVDA", title: "Will Nvidia close higher today?", ref_price: 148.58, decimals: 2, category: "stocks", asset_name: "Nvidia",
    ref_label: "Friday's 4 pm New York close", source: "Hyperliquid XYZ Nvidia perpetual, at the 4 pm New York close" });
  const multi = () => data({
    open: [q({ category: "crypto", asset_name: "Bitcoin" }), gold, nvda],
    categories: [{ key: "crypto", label: "Crypto", assets: ["BTC"] }, { key: "metals", label: "Metals", assets: ["GOLD"] },
      { key: "stocks", label: "Stocks & indices", assets: ["NVDA"] }, { key: "energy", label: "Energy", assets: ["WTI"] }],
    markets: [{ key: "WTI", name: "WTI crude", category: "energy", source: "x", today: "futures roll: no call while the contract changes" }],
  });

  it("shows every market's call with its own decimals, filters by category and explains a market without a call", async () => {
    serve();
    render(<PredictionsTab data={multi()} reload={async () => {}} />);
    await settle();
    expect(screen.getByTestId("market-GOLD").textContent).toContain("$3,660.40");
    expect(screen.getByTestId("market-GOLD").textContent).toContain("1:30 pm New York settle");
    expect(screen.getByText(/futures roll: no call/)).toBeTruthy();
    const tabs = screen.getAllByRole("tablist", { name: "Market category" })[0];
    fireEvent.click(Array.from(tabs.querySelectorAll("button")).find((b) => b.textContent === "Metals")!);
    expect(screen.queryByTestId("market-NVDA")).toBeNull();
    expect(screen.queryByTestId("call-daily")).toBeNull();  // Bitcoin's card belongs to Crypto
    expect(screen.getByTestId("market-GOLD")).toBeTruthy();
  });

  it("a market's buttons vote on that market; boards switch between overall and a category", async () => {
    serve();
    render(<PredictionsTab data={multi()} reload={async () => {}} />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Gold: Lower" }));
    await settle();
    expect(calls.some((c) => c.startsWith("POST /api/members/predictions/9/vote") && c.includes('"option":"down"'))).toBe(true);
    expect(screen.getByText("Overall leaderboard")).toBeTruthy();
    expect(calls.some((c) => c.includes("leaderboard?period=week&category=all"))).toBe(true);
    const boardTabs = screen.getAllByRole("tablist", { name: "Market category" })[1];
    fireEvent.click(Array.from(boardTabs.querySelectorAll("button")).find((b) => b.textContent === "Energy")!);
    await settle();
    expect(calls.some((c) => c.includes("category=energy"))).toBe(true);
    expect(screen.getByText("Energy leaderboard")).toBeTruthy();
  });

  it("without categories the page is exactly the Bitcoin page (no filters, no grid)", async () => {
    serve();
    render(<PredictionsTab data={data()} reload={async () => {}} />);
    await settle();
    expect(screen.queryByRole("tablist", { name: "Market category" })).toBeNull();
    expect(calls.some((c) => c.includes("category="))).toBe(false);
  });
});

describe("Passport › Market Battles", () => {
  const opts = [["crypto", "Crypto", "₿"], ["metals", "Precious Metals", "🥇"], ["energy", "Energy", "🛢️"], ["stocks", "S&P 500", "📈"],
    ["ai", "AI & Tech", "🤖"], ["usd", "US Dollar", "💵"]].map(([key, label, emoji]) => ({ key, label, emoji, note: "" }));
  const battle = (over: Partial<Battle> = {}): Battle => ({
    id: 77, kind: "battle", title: "Which market performs best over the next session?", status: "open", day: "2026-12-15", end_day: "2026-12-16",
    weekend: false, opens_at: "2026-12-15T13:30:00+00:00", locks_at: new Date(Date.now() + 3_600_000).toISOString(), start: "2026-12-15T21:00:00+00:00",
    end: "2026-12-16T21:00:00+00:00", options: opts, players: 40, split: null, my_pick: null, void_reason: "",
    usd_note: "Not the DXY index: 50% US dollar vs euro + 50% US dollar vs yen.", result: null, xp: { play: 2, right: 20, contrarian: 4 }, ...over,
  });
  const withBattle = (b: Battle, me: BattlePlayer | null = null) => data({ battles: { items: [b], rules: { dollar: "NOT the DXY index" }, me, mode: "preview" } });

  it("six big buttons while voting is open, no split, the DXY disclosure, and a pick goes through the shared vote API", async () => {
    serve();
    vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? "GET"} ${input}${init?.body ? " " + String(init.body) : ""}`);
      const body = String(input).includes("/vote") ? { battle: battle({ my_pick: "metals", players: 41 }) } : { period: "week", min_calls: 3, players: 0, rows: [], me: null };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<PredictionsTab data={withBattle(battle())} reload={async () => {}} />);
    await settle();
    const card = screen.getByTestId("battle-battle");
    expect(card.querySelectorAll("button.pd-bt").length).toBe(6);
    expect(card.querySelector(".pd-bt-split")).toBeNull();  // no split before voting closes
    expect(card.textContent).toContain("Not the DXY index");
    fireEvent.click(screen.getByRole("button", { name: /Precious Metals/ }));
    await settle();
    expect(calls.some((c) => c.startsWith("POST /api/members/predictions/77/vote") && c.includes('"option":"metals"'))).toBe(true);
    expect(screen.getByRole("button", { name: /Precious Metals/ }).getAttribute("aria-pressed")).toBe("true");
  });

  it("after voting closes: the split, then the results with the winner, a void market and my streak / accuracy", async () => {
    serve();
    const closed = battle({ status: "locked", locks_at: "2026-12-15T20:30:00+00:00", my_pick: "ai",
      split: { crypto: 0.4, metals: 0.2, energy: 0.05, stocks: 0.15, ai: 0.15, usd: 0.05 } });
    const { unmount } = render(<PredictionsTab data={withBattle(closed)} reload={async () => {}} />);
    await settle();
    expect(screen.getByTestId("battle-battle").querySelectorAll("button.pd-bt").length).toBe(0);
    expect(screen.getByLabelText("The community's picks").textContent).toContain("40%");
    unmount();
    const done = battle({ status: "settled", locks_at: "2026-12-15T20:30:00+00:00", my_pick: "metals",
      result: { returns: { crypto: -1.12, metals: 2.41, stocks: 0.37, ai: 1.08, usd: -0.21 }, void: { energy: "no verified price for xyz:NATGAS" },
        winners: ["metals"], ranking: ["metals", "ai", "stocks", "usd", "crypto"] } });
    render(<PredictionsTab data={withBattle(done, { played: 12, settled: 11, right: 7, accuracy: 0.6364, ranked: true, min_for_ranking: 10, streak: 3, best_streak: 5 })} reload={async () => {}} />);
    await settle();
    const res = screen.getByLabelText("Every market's return").textContent ?? "";
    expect(res).toContain("+2.41%");
    expect(res).toContain("🏆");
    expect(res).toContain("void");
    expect(screen.getByTestId("battle-record").textContent).toContain("64%");
    expect(screen.getByTestId("battle-record").textContent).toContain("Win streak · best 5");
  });
});
