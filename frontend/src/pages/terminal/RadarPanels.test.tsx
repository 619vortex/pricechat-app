import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { IntelRadar, type RadarData } from "./IntelRadar";
import { competitorText, type Contact, type Contradiction, type Narrative } from "./RadarPanels";

/** TEST FIXTURES: made-up radar memory (headlines are invented). */
const H = 3_600_000;
const iso = (hoursAgo: number) => new Date(Date.now() - hoursAgo * H).toISOString();
const radar: RadarData = {
  now: iso(0), window_h: 168, rings_h: [1, 6, 24, 168], sectors: [{ key: "crypto", label: "Crypto" }, { key: "other", label: "Other" }],
  kinds: { story: "News", signal: "Primary signal" }, mode: "memory", total: 2, last_hour: 1, counts: { story: 1, signal: 1 },
  blips: [
    { id: "story:abc", kind: "story", title: "Bitcoin ETF redemptions weigh on price", at: iso(4), age_h: 4, sector: "crypto", subjects: ["Bitcoin"], weight: 0.6, r: 0.5, angle: 20, thread: true },
    { id: "signal:7", kind: "signal", title: "BTC down 3.1% in 1h", at: iso(0.5), age_h: 0.5, sector: "crypto", subjects: ["Bitcoin"], weight: 0.6, r: 0.2, angle: 40 },
  ],
  threads: [{ id: 1, subject: "Bitcoin", count: 4, kinds: ["story"], first_h: 70, last_h: 4, span_h: 66, pace: "steady", state: "developing", score: 5, sector: "crypto",
    latest: "Bitcoin ETF redemptions weigh on price", ids: ["story:abc"] }],
  narratives: [{ id: 3, title: "Bitcoin and ETF flows", level: "medium", confidence: 0.55, state: "emerging", competitor: "ahead" }],
  contradictions: { confirmed: 1, speculative: 1, pending: 0 },
};
const item = (key: string, title: string, hoursAgo: number, extra: object = {}) => ({ key, kind: "news", lane: "crypto", title, source: "Reuters", tier: 1,
  url: `https://news.test/${key}`, at: iso(hoursAgo), sector: "crypto", entities: [{ key: "asset:BTC", name: "Bitcoin", type: "asset" }], on_record: true, hedged: false,
  denial: false, thread_id: 1, ...extra });
const narrative: Narrative = { id: 3, title: "Bitcoin and ETF flows", thesis: "Spot ETF holders keep redeeming.", named_by: "pc", state: "emerging", confidence: 0.55,
  level: "medium", entities: [{ key: "asset:BTC", name: "Bitcoin" }], first_at: iso(70), discovered_at: iso(20), latest_at: iso(4),
  latest: { key: "story:abc", title: "Bitcoin ETF redemptions weigh on price", source: "FT", at: iso(4), what: "first primary signal: filing (sec)" },
  competitor: { outcome: "ahead", source: "WatcherGuru", discovery_lead_min: 300, first_seen_lead_min: 3000 }, thread_ids: [1],
  evidence: [{ item: 1, key: "story:first", title: "Bitcoin ETF outflows hit $1bn", source: "Reuters", tier: 1, kind: "news", at: iso(70), url: "https://news.test/1" }],
  stats: { items: 5, threads: 1, sources: 4, days: 3, momentum: "rising", contradictions: { confirmed: 1, speculative: 0 } } };
const cx = (id: number, status: string, extra: Partial<Contradiction> = {}): Contradiction => ({ id, kind: "denial", status, decided_by: status === "confirmed" ? "pc" : "rules",
  why: status === "speculative" ? "not on the record (Reuters: hedged)" : "one denies the other", owner_note: "", at: iso(1), thread_id: 1,
  a: item("story:a", "Binance to delist Monero in Europe", 6), b: item("story:b", "Binance denies report it will delist Monero", 2, { hedged: status === "speculative" }), ...extra });
const contact: Contact = {
  mode: "memory", item: item("story:abc", "Bitcoin ETF redemptions weigh on price", 4, { source: "FT" }),
  sources: [{ name: "FT", url: "https://news.test/story:abc", at: iso(4), tier: 1, original: true }, { name: "Bloomberg", url: "https://news.test/b", at: iso(46), tier: 1, original: false }],
  thread: { id: 1, title: "Bitcoin ETF outflows hit $1bn", state: "developing", first_at: iso(70), last_at: iso(4), items: 4, sources: 4, lead: { news: iso(70), signal: iso(3) },
    changes: [], entities: ["Bitcoin", "ETF flows"] },
  timeline: [{ ...item("story:first", "Bitcoin ETF outflows hit $1bn", 70), this: false }, { ...item("story:abc", "Bitcoin ETF redemptions weigh on price", 4), this: true }],
  developments: [{ at: iso(3), item: 9, what: "first primary signal: filing (sec)" }],
  related: [{ id: 2, title: "Bitcoin miners keep selling", state: "emerging", last_at: iso(8), items: 2, shared: ["Bitcoin"], same_narrative: false }],
  contradictions: [cx(5, "confirmed")], narrative,
};

const calls: { url: string; init?: RequestInit }[] = [];
function serve() {
  calls.length = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const body = url.includes("/radar/contact") ? contact : url.includes("/radar/narratives")
      ? { narratives: [narrative], scoreboard: { days: 30, narratives: 2, ahead: 1, saw_first: 0, behind: 0, not_covered: 1, pending: 0, ahead_pct: 100, median_lead_min: 300 } }
      : url.includes("/radar/contradictions/") ? cx(6, "dismissed")
      : url.includes("/radar/contradictions") ? { confirmed: [cx(5, "confirmed")], speculative: [cx(6, "speculative")], pending: [], dismissed: [] } : radar;
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Intelligence Radar › contacts, narratives, contradictions", () => {
  it("clicking a contact opens the original story, sources, timeline, what changed and related developments", async () => {
    serve();
    render(<IntelRadar />);
    await settle();
    fireEvent.click(screen.getByRole("tab", { name: "Radar" }));
    expect(screen.getByText("SHADOW · read only")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /News: Bitcoin ETF redemptions weigh on price/ }));
    await settle();
    expect(calls.some((c) => c.url.includes("/terminal/radar/contact?key=story%3Aabc"))).toBe(true);
    const panel = screen.getByRole("dialog", { name: "Radar contact" });
    expect(within(panel).getByText("Open the original story ›").getAttribute("href")).toBe("https://news.test/story:abc");
    expect(within(panel).getByText("Bloomberg")).toBeTruthy();
    expect(within(panel).getByText("first primary signal: filing (sec)")).toBeTruthy();
    expect(within(panel).getByText("First seen through news.")).toBeTruthy();
    expect(within(panel).getByText("Bitcoin miners keep selling")).toBeTruthy();
    expect(within(panel).getByText("Confirmed contradiction")).toBeTruthy();
    expect(within(panel).getByText("medium confidence")).toBeTruthy();
    fireEvent.click(within(panel).getByRole("button", { name: "Bitcoin ETF outflows hit $1bn" }));  // the timeline opens another contact
    await settle();
    expect(calls.some((c) => c.url.includes("key=story%3Afirst"))).toBe(true);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("a contact opens from the keyboard too", async () => {
    serve();
    render(<IntelRadar />);
    await settle();
    fireEvent.click(screen.getByRole("tab", { name: "Radar" }));
    fireEvent.keyDown(screen.getByRole("button", { name: /Primary signal: BTC down/ }), { key: "Enter" });
    await settle();
    expect(calls.some((c) => c.url.includes("key=signal%3A7"))).toBe(true);
  });

  it("narratives show confidence, first discovery, latest development, evidence and the lead over competitors", async () => {
    serve();
    render(<IntelRadar />);
    await settle();
    fireEvent.click(screen.getByRole("tab", { name: "Radar" }));
    fireEvent.click(screen.getByRole("tab", { name: "Stories 1" }));
    await settle();
    expect(screen.getByText("medium · 55")).toBeTruthy();
    expect(screen.getByText("Ahead of WatcherGuru by 5 h")).toBeTruthy();
    expect(screen.getByText("1 of 1")).toBeTruthy();
    expect(screen.getByText("100% before the benchmark desks")).toBeTruthy();
    expect(screen.getByText("First evidence")).toBeTruthy();
    expect(screen.getByText("Identified")).toBeTruthy();
    expect(screen.getByText(/first primary signal: filing/)).toBeTruthy();
    expect(screen.getByText("Supporting evidence (1)")).toBeTruthy();
    expect(screen.getByText(/1 confirmed \/ 0 speculative contradictions/)).toBeTruthy();
  });

  it("contradictions keep confirmed apart from speculation, and the owner's call is sent", async () => {
    serve();
    render(<IntelRadar />);
    await settle();
    fireEvent.click(screen.getByRole("tab", { name: "Radar" }));
    fireEvent.click(screen.getByRole("tab", { name: "Stories 1" }));
    await settle();
    expect(screen.getByRole("heading", { name: /Confirmed contradictions/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Speculation/ })).toBeTruthy();
    expect(screen.getByText("not on the record (Reuters: hedged)")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Dismiss" })[1]);
    await settle();
    const post = calls.find((c) => c.init?.method === "POST");
    expect(post?.url).toContain("/terminal/radar/contradictions/6");
    expect(JSON.parse(String(post?.init?.body))).toEqual({ status: "dismissed", note: "" });
  });

  it("describes each competitor outcome", () => {
    expect(competitorText({ outcome: "behind", source: "WatcherGuru", first_seen_lead_min: -90 }).text).toBe("WatcherGuru had it 2 h before our first evidence");
    expect(competitorText({ outcome: "not_covered" }).text).toBe("No benchmark desk covered it");
    expect(competitorText({ outcome: "pending" }).tone).toBe("mute");
  });
});
