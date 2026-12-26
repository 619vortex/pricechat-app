import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EarnGummyPage, EarnGummyView } from "./EarnGummyPage";
import { GummyWallet, WALLET_POLL_MS, WalletWin, fmtShare, fmtSignedMoney, isWallet, shortAddr } from "./GummyWallet";
import type { EarnGummyState, GummyWalletState } from "./types";

/** TEST FIXTURE: shaped like GET /api/earn/gummy/wallet (paper mode). */
const ADDR = "GuMMyWa11et7xQ9vZ3nLpK2rT5sY8uB4cD6eF1gH2jK";
const now = Math.floor(Date.now() / 1000);
const wallet = (over: Partial<GummyWalletState> = {}, paper: Partial<NonNullable<GummyWalletState["paper"]>> = {}): GummyWalletState => ({
  mode: "paper",
  address: ADDR,
  explorer: `https://solscan.io/account/${ADDR}`,
  balances: { sol: 0.4213, gummy: 1250000, checked_at: new Date(Date.now() - 5 * 60_000).toISOString(), error: null },
  pool: { dex: "raydium", pair: "GUMMY/SOL", url: "https://dexscreener.com/solana/FMie", price_usd: 0.0001878, liquidity_usd: 104980, volume_24h_usd: 2124 },
  paper: {
    opened_at: "2026-12-01T18:00:00Z", notional_usd: 100, entry_price: 0.00018, price: 0.0001878, value_usd: 101.37, hodl_usd: 102.1,
    il_pct: -0.72, fees_usd: 0.42, pnl_usd: 1.37, pnl_pct: 1.37, pool_share_pct: 0.0953, fee_rate: 0.0025,
    history: [[now - 7200, 100, 100, 0], [now - 3600, 100.8, 101.2, 0.2], [now, 101.37, 102.1, 0.42]],
    ...paper,
  },
  report: "Day one as a market maker. I earned 42 cents and a mild headache.",
  note: "Paper mode: no transactions are sent. Fees are an estimate.",
  ...over,
});

const gummyState: EarnGummyState = {
  token: { symbol: "GUMMY", name: "GUMMY", chain: "Solana", mint: "m", links: {} }, market: null, mood: null, chart: [],
  source: { name: "DEX Screener", url: "" },
};

let calls: string[] = [];
function serve(walletRes: () => Response) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const u = String(input);
    calls.push(u);
    if (u === "/api/earn/gummy/wallet") return walletRes();
    return new Response(JSON.stringify(gummyState), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const json = (v: unknown) => () => new Response(JSON.stringify(v), { status: 200, headers: { "Content-Type": "application/json" } });

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
});

describe("GUMMY_WALLET.EXE", () => {
  it("shows the address, real balances, the PAPER position and GUMMY's report", () => {
    render(<WalletWin w={wallet()} />);
    expect(screen.getByRole("heading", { name: "GUMMY_WALLET.EXE" })).toBeTruthy();
    const addr = screen.getByTestId("gw-address");
    expect(addr.textContent).toBe(shortAddr(ADDR));
    expect(addr.getAttribute("title")).toBe(ADDR);
    expect(screen.getByRole("link", { name: "View on Solscan" }).getAttribute("href")).toBe(`https://solscan.io/account/${ADDR}`);
    expect(screen.getByRole("button", { name: /Copy GUMMY's wallet address/ })).toBeTruthy();
    expect(screen.getByTestId("gw-sol").textContent).toContain("0.4213");
    expect(screen.getByTestId("gw-gummy").textContent).toContain("1,250,000");
    expect(screen.getByTestId("gw-checked").textContent).toContain("checked 5 min ago");
    expect(screen.getByTestId("gw-paper-badge").textContent).toBe("PAPER");
    expect(screen.getByRole("link", { name: "GUMMY/SOL on raydium" }).getAttribute("href")).toBe("https://dexscreener.com/solana/FMie");
    expect(screen.getByTestId("gw-value").textContent).toContain("$101.37");
    expect(screen.getByTestId("gw-hodl").textContent).toContain("$102.10");
    expect(screen.getByTestId("gw-il").textContent).toContain("−0.72%");
    expect(screen.getByTestId("gw-fees").textContent).toContain("$0.42");
    expect(screen.getByTestId("gw-share").textContent).toContain("0.0953%");
    expect(screen.getByTestId("gw-chart").querySelectorAll("polyline")).toHaveLength(2);
    expect(screen.getByRole("img").getAttribute("aria-label")).toMatch(/If he'd just held/);
    expect(screen.getByTestId("gw-report").textContent).toContain("💬 “Day one as a market maker.");
    expect(screen.getByTestId("gw-note").textContent).toBe("Paper mode: no transactions are sent. Fees are an estimate.");
  });

  it("P&L: green with + when up, red with − when down", () => {
    const { unmount } = render(<WalletWin w={wallet()} />);
    const up = screen.getByTestId("gw-pnl");
    expect(up.className).toContain("is-up");
    expect(up.textContent).toContain("+$1.37");
    expect(up.textContent).toContain("+1.37%");
    unmount();
    render(<WalletWin w={wallet({}, { pnl_usd: -3.5, pnl_pct: -3.5 })} />);
    const down = screen.getByTestId("gw-pnl");
    expect(down.className).toContain("is-down");
    expect(down.textContent).toContain("−$3.50");
    expect(down.textContent).toContain("−3.50%");
    expect(fmtSignedMoney(0)).toBe("$0.00");
  });

  it("never asks anyone to buy, send or deposit", () => {
    render(<WalletWin w={wallet()} />);
    const text = screen.getByTestId("gw-wallet").textContent ?? "";
    expect(text).not.toMatch(/\b(buy\w*|send|deposit\w*|invest\w*|contribute|donate)\b/i);
    for (const a of screen.getByTestId("gw-wallet").querySelectorAll("a, button")) {
      expect(a.textContent ?? "").not.toMatch(/\b(buy|send|deposit|swap|trade)\b/i);
    }
  });

  it("shows a balance error, hides null balances, and drops the paper section and report when absent", () => {
    render(<WalletWin w={wallet({ balances: { sol: null, gummy: 12, checked_at: null, error: "RPC timeout" }, paper: null, pool: null, report: null })} />);
    expect(screen.queryByTestId("gw-sol")).toBeNull();
    expect(screen.getByTestId("gw-gummy").textContent).toContain("12");
    expect(screen.getByTestId("gw-error").textContent).toContain("RPC timeout");
    expect(screen.queryByTestId("gw-paper-badge")).toBeNull();
    expect(screen.queryByTestId("gw-report")).toBeNull();
  });

  it("chart warms up with fewer than 2 hourly points", () => {
    render(<WalletWin w={wallet({}, { history: [[now, 100, 100, 0]] })} />);
    expect(screen.queryByTestId("gw-chart")).toBeNull();
    expect(screen.getByTestId("gw-chart-warmup")).toBeTruthy();
  });

  it("copies the full address", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    render(<WalletWin w={wallet()} />);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /Copy/ })); });
    expect(writeText).toHaveBeenCalledWith(ADDR);
    expect(screen.getByRole("status").textContent).toBe("Address copied");
  });

  it("renders nothing on 404, on failure, or on a non-wallet answer", async () => {
    for (const res of [() => new Response("nope", { status: 404 }), () => { throw new Error("down"); }, json({ hello: 1 })]) {
      serve(res);
      const { container, unmount } = render(<GummyWallet />);
      await act(async () => { await new Promise((r) => setTimeout(r, 10)); });
      expect(calls).toContain("/api/earn/gummy/wallet");
      expect(container.innerHTML).toBe("");
      unmount();
    }
    expect(isWallet(wallet())).toBe(true);
    expect(isWallet(null)).toBe(false);
  });

  it("on the page: appears below Life Support, polls every 60 s while visible, and pauses while hidden", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "setTimeout", "clearTimeout", "Date"] });
    serve(json(wallet()));
    render(<EarnGummyPage />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(screen.getByTestId("gw-wallet")).toBeTruthy();
    const w = () => calls.filter((c) => c === "/api/earn/gummy/wallet").length;
    expect(w()).toBe(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(WALLET_POLL_MS); });
    expect(w()).toBe(2);
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    await act(async () => { await vi.advanceTimersByTimeAsync(WALLET_POLL_MS * 3); });
    expect(w()).toBe(2);
  });

  it("sits after the Telegram GUMMY window in the page view", () => {
    const life = { stats: { health: 70, food: 20, happy: 50, iq: 69 }, dead: false, cause: null, deaths: 0, revives: 0, stage: 1,
      stage_name: "Toddler GUMMY", condition: "ok", look: "1:ok", age_days: 1, evo_xp: 0, boss: null, mission: null, feed: [], asleep: false, play_url: "https://t.me/x" };
    render(<EarnGummyView live={{ data: { ...gummyState, life }, failed: false, syncedAt: 0, paused: false }} wallet={wallet()} />);
    const lifeWin = screen.getByTestId("gm-lifewin");
    const walletWin = screen.getByTestId("gw-wallet");
    expect(lifeWin.compareDocumentPosition(walletWin) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("formats small shares", () => {
    expect(fmtShare(0.0953)).toBe("0.0953%");
    expect(fmtShare(0.25)).toBe("0.25%");
    expect(fmtShare(12.5)).toBe("12.5%");
  });
});
