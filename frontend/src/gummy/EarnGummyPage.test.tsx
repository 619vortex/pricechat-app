import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EarnGummyPage, EarnGummyView, KIWI_RANKS, POLL_MS, type EarnGummyLive } from "./EarnGummyPage";
import { NO_SIGNAL_QUIP, QUIPS, fmtPct, fmtPrice, fmtUsd, quipFor } from "./format";
import { bpmFor } from "./Mascot";
import { MOODS, moodOf, type EarnGummyState, type GummyMarket } from "./types";

/** TEST FIXTURES: shaped like GET /api/earn/gummy (figures from a real DEX Screener reading of 2026-12-01). */
const market = (over: Partial<GummyMarket> = {}): GummyMarket => ({
  price_usd: 0.0001878, market_cap_usd: 148862, liquidity_usd: 104980.44, volume_24h_usd: 2123.99, volume_1h_usd: 2115.31,
  change_24h_pct: 13.4, buys_24h: 9, sells_24h: 12, buys_1h: 6, sells_1h: 10, trades_1h: 16, pairs: 1, main_pair: "FMie", dex: "raydium",
  holders: null, updated_at: "2026-12-01T20:41:00Z", stale: false, ...over,
});
const state = (over: Partial<EarnGummyState> = {}): EarnGummyState => ({
  token: { symbol: "GUMMY", name: "GUMMY", chain: "Solana", mint: "H7bT", links: { website: "https://gummyonsol.com/", x: "https://x.com/gummyonsolana",
    telegram: "https://t.me/thegummyonsolana", dexscreener: "https://dexscreener.com/solana/H7bT" } },
  market: market(), mood: "awake", chart: [[1796143191, 0.0001878], [1796143251, 0.0001881], [1796143311, 0.0001879]],
  source: { name: "DEX Screener", url: "https://dexscreener.com/solana/H7bT" }, ...over,
});
const live = (data: EarnGummyState | null, over: Partial<EarnGummyLive> = {}): EarnGummyLive => ({ data, failed: false, syncedAt: Date.now(), paused: false, ...over });

let calls: string[] = [];
function serve(s: EarnGummyState = state()) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    if (String(input) !== "/api/earn/gummy") return new Response("not found", { status: 404 });
    calls.push(String(input));
    return new Response(JSON.stringify(s), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
function setVisibility(v: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => v });
  document.dispatchEvent(new Event("visibilitychange"));
}
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
});

describe("GUMMY on /earn/gummy", () => {
  it("shows the real figures and hides the ones that are null (holders)", () => {
    render(<EarnGummyView live={live(state())} />);
    expect(screen.getByTestId("gm-price").textContent).toContain("$0.0001878");
    expect(screen.getByTestId("gm-change").textContent).toContain("+13.4%");
    expect(screen.getByTestId("gm-change").className).toContain("is-up");
    expect(screen.getByTestId("gm-mcap").textContent).toContain("$148.9K");
    expect(screen.getByTestId("gm-liq").textContent).toContain("$105K");
    expect(screen.getByTestId("gm-vol").textContent).toContain("$2.1K");
    expect(screen.getByTestId("gm-sides").textContent).toContain("9");
    expect(screen.queryByTestId("gm-holders")).toBeNull();
    expect(document.body.textContent).not.toMatch(/Holders/);
    expect(document.body.textContent).not.toContain("—");
    expect(screen.getAllByRole("link", { name: "DEX Screener" })[0].getAttribute("href")).toBe("https://dexscreener.com/solana/H7bT");
    expect(screen.queryByTestId("gm-preview-ribbon")).toBeNull();
  });

  it("hides each tile whose figure is null, and the buy/sell bar without both counts", () => {
    render(<EarnGummyView live={live(state({ market: market({ market_cap_usd: null, change_24h_pct: null, sells_24h: null, holders: 5321 }) }))} />);
    expect(screen.queryByTestId("gm-mcap")).toBeNull();
    expect(screen.queryByTestId("gm-change")).toBeNull();
    expect(screen.queryByTestId("gm-sides")).toBeNull();
    expect(screen.getByTestId("gm-holders").textContent).toContain("5,321");
  });

  it("market null: the mascot and the lost-signal line, and no numbers at all", () => {
    render(<EarnGummyView live={live(state({ market: null, mood: null }))} />);
    expect(screen.getByTestId("gm-mascot")).toBeTruthy();
    expect(screen.getByText(`“${NO_SIGNAL_QUIP}”`)).toBeTruthy();
    expect(screen.queryByTestId("gm-price")).toBeNull();
    expect(screen.queryByTestId("gm-chart")).toBeNull();
    expect(screen.queryByText(/bpm/)).toBeNull();
    expect(document.querySelector("main")!.textContent).not.toMatch(/\$\d|\d+%/);
  });

  it("says when the reading is stale", () => {
    render(<EarnGummyView live={live(state({ market: market({ stale: true }) }))} />);
    expect(screen.getByTestId("gm-stale").textContent).toMatch(/last good reading \d\d:\d\d/);
  });

  it("chart: warming up with fewer than 2 samples, a line with 2 or more", () => {
    const { unmount } = render(<EarnGummyView live={live(state({ chart: [[1796143191, 0.0001878]] }))} />);
    expect(screen.getByTestId("gm-warmup").textContent).toBe("Chart warming up: one heartbeat a minute.");
    expect(screen.queryByTestId("gm-chart")).toBeNull();
    unmount();
    render(<EarnGummyView live={live(state({ chart: [] }))} />);
    expect(screen.getByTestId("gm-warmup")).toBeTruthy();
    cleanup();
    render(<EarnGummyView live={live(state())} />);
    expect(screen.getByTestId("gm-chart").querySelector("polyline.gm-chart__line")).toBeTruthy();
  });

  it("puts the mood on the page and the mascot", () => {
    for (const m of MOODS) {
      const { unmount } = render(<EarnGummyView live={live(state({ mood: m }))} />);
      expect(screen.getByTestId("gm-root").className).toContain(`gm-mood-${m}`);
      expect(screen.getByTestId("gm-mascot").className).toContain(`gm-mascot--${m}`);
      expect(screen.getByTestId("gm-mood").textContent).toBe(m.toUpperCase());
      unmount();
    }
    render(<EarnGummyView live={live(state({ market: null, mood: null }))} />);
    expect(screen.getByTestId("gm-root").className).toContain("gm-mood-nosignal");
    expect(moodOf(0)).toBe("asleep");
    expect(moodOf(3)).toBe("stirring");
    expect(moodOf(12)).toBe("awake");
    expect(moodOf(40)).toBe("partying");
    expect(bpmFor(0)! < bpmFor(16)! && bpmFor(16)! < bpmFor(60)!).toBe(true);
    expect(bpmFor(null)).toBeNull();
  });

  it("GUMMY's lines never talk money", () => {
    const all = [...Object.values(QUIPS).flat(), NO_SIGNAL_QUIP];
    for (const q of all) expect(q).not.toMatch(/\b(buy\w*|moon|pump\w*|profit\w*|returns?|invest\w*|hold\w*|price|gains?)\b/i);
    expect(quipFor("asleep", 1, 0)).toBe("1 trade in an hour. I've seen livelier jelly.");
    expect(quipFor("asleep", null, 0)).not.toContain("{n}");
  });

  it("links the Price Chat Passport and shows the real rank ladder without promising amounts", () => {
    render(<EarnGummyView live={live(state())} />);
    expect(screen.getByRole("link", { name: /Claim your Price Chat Passport/ }).getAttribute("href")).toBe("/join");
    expect(screen.getByRole("link", { name: /See how to earn XP/ }).getAttribute("href")).toBe("/passport");
    expect(KIWI_RANKS[0]).toEqual(["The Egg", 0]);
    expect(KIWI_RANKS[9]).toEqual(["Mythic", 16000]);
    expect(screen.getByText("Mythic")).toBeTruthy();
    expect(screen.getByText("How much GUMMY each rank earns will be announced by the team.")).toBeTruthy();
    expect(screen.getByText("Market data, not advice.")).toBeTruthy();
  });

  it("the preview shows its ribbon and a preview-only mood switcher", () => {
    render(<EarnGummyView live={live(state())} preview={{ label: "PREVIEW · real DEX Screener snapshot from 2026-12-01 20:41 UTC", snapshotAt: "20:41" }} />);
    expect(screen.getByTestId("gm-preview-ribbon").textContent).toContain("real DEX Screener snapshot");
    fireEvent.click(screen.getByRole("radio", { name: "partying" }));
    expect(screen.getByTestId("gm-root").className).toContain("gm-mood-partying");
  });

  it("polls every 30 s while visible, pauses while hidden, and never shows fixture data on failure", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "setTimeout", "clearTimeout", "Date"] });
    serve();
    render(<EarnGummyPage />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(calls).toEqual(["/api/earn/gummy"]);
    await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
    expect(calls).toHaveLength(2);
    act(() => setVisibility("hidden"));
    await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS * 4); });
    expect(calls).toHaveLength(2);
    expect(screen.getByTestId("gm-live").textContent).toContain("PAUSED");
    act(() => setVisibility("visible"));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(calls).toHaveLength(3);
  });

  it("a failed first load shows no figures (no fallback)", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("down", { status: 503 })));
    render(<EarnGummyPage />);
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(screen.queryByTestId("gm-price")).toBeNull();
    expect(screen.getByRole("status").textContent).toContain("No market reading");
  });

  it("formats tiny prices and compact dollars", () => {
    expect(fmtPrice(0.0001878)).toBe("$0.0001878");
    expect(fmtPrice(0.00000012345)).toBe("$0.0000001235");
    expect(fmtPrice(1.5)).toBe("$1.50");
    expect(fmtUsd(148862)).toBe("$148.9K");
    expect(fmtUsd(512.4)).toBe("$512");
    expect(fmtPct(-3.456)).toBe("−3.46%");
  });
});

describe("GUMMY Life Support on /earn/gummy", () => {
  it("shows the Telegram game's GUMMY when the API sends him", async () => {
    const { render, screen } = await import("@testing-library/react");
    const { EarnGummyView } = await import("./EarnGummyPage");
    const life = { stats: { health: 70, food: 20, happy: 50, iq: 69 }, dead: false, cause: null, deaths: 2, revives: 2, stage: 1,
      stage_name: "Toddler GUMMY", condition: "hungry", look: "1:hungry", age_days: 4, evo_xp: 320, boss: null,
      mission: { text: "Feed GUMMY 40 times", progress: 12, goal: 40, done: false }, feed: [], asleep: false,
      play_url: "https://t.me/thegummyonsolana/77" };
    const data = { token: { symbol: "GUMMY", name: "GUMMY", chain: "Solana", mint: "m", links: {} }, market: null, mood: null, chart: [],
      source: { name: "DEX Screener", url: "" }, life };
    render(<EarnGummyView live={{ data, failed: false, syncedAt: 0, paused: false }} />);
    expect(screen.getByTestId("gm-lifewin").textContent).toContain("Toddler GUMMY");
    expect(screen.getByText("Keep him alive in Telegram").getAttribute("href")).toBe("https://t.me/thegummyonsolana/77");
    expect(screen.getByAltText(/GUMMY, Toddler GUMMY, hungry/).getAttribute("src")).toBe("/api/earn/gummy/life.gif?1%3Ahungry");
  });
});

describe("BAKED on /earn/baked", () => {
  const baked = state({
    token: { symbol: "BAKED", name: "BAKED", chain: "Solana", mint: "CQbX", links: {} },
    life: { stats: { health: 70, food: 60, happy: 50, iq: 69 }, dead: false, cause: null, deaths: 0, revives: 0, stage: 0, stage_name: "Baby BAKED", condition: "ok",
      look: "x", age_days: 2, evo_xp: 5, boss: null, mission: null, feed: ["Ann fed BAKED."], asleep: false, play_url: "https://t.me/bakedonsol/5" },
    caretakers: { players: 12, returning: 4, passport_players: 2, actions: 80, points: 90, top: [{ username: "ann", points: 40, title: null }] },
    duo: { friendship: 34, label: "tolerating each other", today: null, week: { scores: { gummy: {}, baked: {} }, rounds: { gummy: 1, baked: 2 } }, wins: { gummy: 0, baked: 1 }, draws: 0 },
  });

  it("is BAKED's own page: his words, picture, ticker, caretakers and the two bears", () => {
    render(<EarnGummyView live={live(baked)} baked />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("BAKED");
    expect(screen.getByRole("img", { name: /BAKED, Baby BAKED/ }).getAttribute("src")).toContain("/api/earn/baked/life.gif");
    expect(screen.getByTestId("gm-feed").textContent).toContain("Ann fed BAKED.");
    expect(screen.getByTestId("gm-care").textContent).toContain("12 caretakers");
    expect(screen.getByTestId("gm-duo").textContent).toContain("GUMMY 1 – 2 BAKED");
    expect(document.body.textContent).not.toContain("EARN_GUMMY.EXE");
  });

  it("leaves GUMMY's page without BAKED's windows", () => {
    render(<EarnGummyView live={live(state())} />);
    expect(screen.queryByTestId("gm-duo")).toBeNull();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("GUMMY");
  });
});
