import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ViralTab, type ViralPost } from "./RadarViral";

/** TEST FIXTURES: made-up X posts and handles. */
const H = 3_600_000;
const iso = (h: number) => new Date(Date.now() + h * H).toISOString();
const p = (over: Partial<ViralPost>): ViralPost => ({ id: 1, post_id: "1", handle: "tinygold", followers: 900, url: "https://x.com/tinygold/status/1",
  text: "Gold just broke its record high, $GLD ripping", posted_at: iso(-2), source: "discovery", tier: "", sector: "commodities", entities: ["Gold"], cashtags: ["GLD"],
  score: 72, kind: "news", story: null, claims: [], read_by: null,
  scores: { velocity_per_h: 520, engagement: 750, relevance: 0.8, small_account: true, accelerating: true, discussion: 0.2 },
  verification: { status: "unverified", why: "no major outlet or official source reports it (its reach is not evidence)" }, narrative_id: null, thread_id: null,
  draft: { text: "Unverified: @tinygold on X says Gold just broke its record high. No major outlet or official source has confirmed it.", label: "unverified",
    attribution: { handle: "tinygold", url: "https://x.com/tinygold/status/1", posted_at: iso(-2) }, status: "draft" },
  growth: [[iso(-2), 60], [iso(-1), 750]], ...over });
const view = {
  posts: [p({}), p({ id: 2, handle: "federalreserve", followers: null, tier: "A", kind: "news", text: "The Fed cuts rates by 25bp", scores: { velocity_per_h: 3000, relevance: 0.9 },
    verification: { status: "verified", sources: [{ name: "@federalreserve" }] }, growth: [[iso(-1), 100]] })],
  small_accounts: [p({ id: 3 })], drafts: [p({})], counts: { news: 2 }, verification: { verified: 1, unverified: 1 },
  topics: [{ subject: "Gold", key: "asset:GOLD", posts: 4, accounts: 3, velocity_per_h: 900, last_6h: 3, prev_6h: 1, growing: true, small_accounts: 2, verified: 0 }],
  costs: { x_budget: { daily_usd: 5, monthly_usd: 30, spent_today: 0.62, spent_month: 9.1, posting_reserve_day: 1.5, headroom_today: 2.88, refusal_now: null },
    reads: "off", cap_usd_day: 0.5, spent_today: 0, coverage: { watchlist_posts_24h: 140, sectors: ["crypto"], small_accounts: "only with discovery on: the watchlist is fixed accounts" },
    plans: [{ name: "Shadow (now)", posts_per_day: 140, users_per_day: 0, usd_day: 0, usd_month: 0, fits_today: true, note: "posts Terminal already reads" },
      { name: "Light discovery", posts_per_day: 120, users_per_day: 96, usd_day: 1.56, usd_month: 46.8, fits_today: true, note: "one sector search every 2 hours" },
      { name: "Wide discovery", posts_per_day: 2600, users_per_day: 1680, usd_day: 29.8, usd_month: 894, fits_today: false, note: "beyond the owner's caps" }] },
};
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Intelligence Radar › Viral Radar", () => {
  it("shows costs before reads, topics, ranked posts with growth, small accounts and attributed drafts", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(view), { status: 200, headers: { "Content-Type": "application/json" } })));
    render(<ViralTab />);
    await settle();
    expect(screen.getByText("Off")).toBeTruthy();
    expect(screen.getByText("shadow: free posts only")).toBeTruthy();
    expect(screen.getByText("$2.88")).toBeTruthy();
    expect(screen.getByText("$46.80")).toBeTruthy();
    expect(screen.getAllByText("no").length).toBe(1);
    expect(screen.getByText("Gold ▲")).toBeTruthy();
    expect(screen.getAllByText("Unverified").length).toBeGreaterThan(0);
    expect(screen.getByText("Verified on the record")).toBeTruthy();
    expect(screen.getAllByText(/Its reach is not evidence\./).length).toBeGreaterThan(0);
    expect(screen.getAllByLabelText("engagement 60 to 750").length).toBeGreaterThan(0);
    expect(screen.getByText("From small accounts")).toBeTruthy();
    expect(screen.getByText(/^Unverified: @tinygold on X says/)).toBeTruthy();
    expect(screen.getByText(/internal: nothing posts · 0 verified and ready for your review/)).toBeTruthy();
  });
});
