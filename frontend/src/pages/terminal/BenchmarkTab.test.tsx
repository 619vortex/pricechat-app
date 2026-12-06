import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BenchmarkTab, HeadToHead, type Benchmark } from "./BenchmarkTab";

/** TEST FIXTURES: made-up benchmark state (headlines are real Watcher.Guru / Price Chat ones from Nov 2026). */
const score = { posts: 119, settled: 119, in_scope: 101, out_of_scope: 18, pending: 0, outcomes: { we_later: 3, seen_not_posted: 48, not_seen: 50 },
  coverage_pct: 3.0, first_pct: 0.0, missed: 98, delay_median_min: 178.4, delay_p75_min: 242.9, lead_median_min: null, removed: 1, edited: 2 };
const bench = (over: Partial<Benchmark> = {}): Benchmark => ({
  mode: "on", days: 7, rule: "A competitor's post is never a source.", primary: "WatcherGuru",
  desks: [{ channel: "WatcherGuru", name: "Watcher.Guru", primary: true, health: { read_at: "2026-11-29T18:00:00+00:00" }, score,
    style: { per_day: 19.2, median_words: 14, prefix_pct: 92, cashtag_pct: 31, subjects: { crypto: 40, stocks: 30 } } },
  { channel: "cointelegraph", name: "Cointelegraph", primary: false, health: { problem: "HTTP 302" }, score: { ...score, coverage_pct: 0 }, style: {} }],
  ours: { published: 52, stories: 28, telegram: 26, x: 26, style: { per_day: 4.2, median_words: 11, prefix_pct: 4, cashtag_pct: 0, subjects: { geopolitics: 50 } } },
  missed: [{ desk: "Watcher.Guru", at: "2026-11-20T16:06:00+00:00", headline: "Bitcoin crashes under $59,000", url: "https://t.me/WatcherGuru/16200",
    outcome: "seen_not_posted", why: "scores 31, under the bar of 56", seen_min: -3 }],
  first: [], later: [{ desk: "Watcher.Guru", at: "2026-11-23T21:24:00+00:00", headline: "United States blacklists Megaspeed", url: "https://t.me/WatcherGuru/16300",
    outcome: "we_later", delay_min: 66.7, seen_min: 41.3 }],
  only_us: [{ at: "2026-11-25T12:06:00+00:00", where: "telegram+x", title: "Houthis claim attacks on Saudi refinery, financial district" }],
  daily: [{ day: "2026-11-20", we_later: 1, seen_not_posted: 8, not_seen: 9 }],
  leads: [{ desk: "Watcher.Guru", at: "2026-11-29T17:13:00+00:00", age_min: 50, headline: "Iran's currency collapses to another new all-time low.",
    url: "https://t.me/WatcherGuru/16391", state: "unverified", note: "Only Watcher.Guru so far: find the primary source; until then a post would need \"via Watcher.Guru\"." }],
  proposals: [{ id: "abc123", kind: "source_gap", key: "crypto", title: "Source gap: crypto", finding: "20 crypto stories Watcher.Guru posted never reached any of our feeds.",
    action: "Find a free, licensed primary source for crypto.", metric: "share of in-scope crypto stories never seen", unit: "%", baseline: 48, now: 48, target: 24,
    cases: 20, status: "open", examples: [] }],
  last_pass: { at: "2026-11-29T18:00:00+00:00" },
  ...over,
});
let calls: string[] = [];
function serve(data: Benchmark) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${input}${init?.body ? " " + String(init.body) : ""}`);
    return new Response(JSON.stringify(String(input).includes("/terminal/benchmark?") ? data : { ok: true }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Terminal › Settings › Benchmark", () => {
  it("shows the scorecard, competitors, leads, misses and our exclusives", async () => {
    serve(bench());
    render(<BenchmarkTab />);
    await settle();
    expect(screen.getByText("On: reading every 5 min")).toBeTruthy();
    expect(screen.getByText("Against Watcher.Guru")).toBeTruthy();
    expect(screen.getAllByText("3%").length).toBeGreaterThan(0);
    expect(screen.getByText(/48 seen and held, 50 never seen/)).toBeTruthy();
    expect(screen.getAllByText("3.0 h").length).toBeGreaterThan(0);
    expect(screen.getByText("Failing")).toBeTruthy();
    expect(screen.getByText("Only them so far")).toBeTruthy();
    expect(screen.getByText(/we had it 3 min before them/)).toBeTruthy();
    expect(screen.getByText(/Houthis claim attacks/)).toBeTruthy();
    expect(screen.getByText("1/18")).toBeTruthy();
  });

  it("accepts a proposal, switches the period and reads now", async () => {
    serve(bench());
    render(<BenchmarkTab />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle();
    expect(calls).toContain('POST /api/terminal/benchmark/proposals/abc123 {"decision":"accepted"}');
    fireEvent.click(screen.getByRole("button", { name: "30 days" }));
    await settle();
    expect(calls.some((c) => c.startsWith("GET /api/terminal/benchmark?days=30"))).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Read now" }));
    await settle();
    expect(calls).toContain("POST /api/terminal/benchmark/read {}");
  });

  it("can't read while the switch is off", async () => {
    serve(bench({ mode: "off" }));
    render(<BenchmarkTab />);
    await settle();
    expect(screen.getByText("Off: nothing is read")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Read now" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("Terminal › Benchmark while Telegram reads are paused (2026-12-03)", () => {
  it("names independent outlets as the reference, says the desks are paused and hides the desk style", async () => {
    serve(bench({ paused: "paused: Telegram terms (TELEGRAM_PREVIEW_READS=off)", paused_desks: ["Watcher.Guru", "Whale Alert"], primary: "outlets", leads: [],
      desks: [{ channel: "outlets", name: "Independent outlets", primary: true, health: { read_at: "2026-12-03T12:00:00+00:00" }, score, style: {} }],
      reference: { name: "Independent outlets", rule: "A story counts when outlets of at least 2 different owners carried it.", stories: 40,
        source_gap: "not measurable against outlets we read ourselves" },
      accuracy: { outlet_corrections: 1, ours: { edit: 2 }, ours_total: 2 } }));
    render(<BenchmarkTab />);
    await settle();
    expect(screen.getByTestId("benchmark-paused").textContent).toMatch(/Watcher.Guru, Whale Alert\) are paused: Telegram terms.*Measured against Independent outlets instead \(40 stories\)/);
    expect(screen.getByText("Against Independent outlets")).toBeTruthy();
    expect(screen.getByText("outlets 1 · ours 2")).toBeTruthy();
    expect(screen.getByText(/not carried by two independent outlets/)).toBeTruthy();
    expect(screen.queryByText(/Style: ours vs/)).toBeNull();
    expect(screen.queryByText(/Reads the public Telegram pages/)).toBeNull();
  });
});

describe("Terminal › Benchmark › Head to head", () => {
  it("compares relevance, radar speed and corrections, and splits our exclusives from stories desks ignored", async () => {
    /** TEST FIXTURE: made-up head-to-head numbers. */
    const h2h = { days: 7, ours: { posts: 40, relevant_pct: 72.5, value_median: 48 },
      desks: [{ channel: "WatcherGuru", name: "Watcher.Guru", posts: 120, relevant_pct: 51.7, value_median: 41, radar_had_it_pct: 38.3, radar_lead_median_min: 95,
        radar_ahead_pct: 71.7, deleted: 3, edited: 5, corrections_pct: 6.7 }],
      originality: { exclusives: [{ title: "US adds Megaspeed to trade blacklist", at: "2026-11-25T10:00:00+00:00", url: null, value: 66, why: ["a sanction", "moves Nvidia"] }],
        ignored_by_desks: [], exclusive_n: 1, ignored_n: 4 }, notes: ["One value score for every desk."] };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(h2h), { status: 200, headers: { "Content-Type": "application/json" } })));
    render(<HeadToHead days={7} />);
    await settle();
    expect(screen.getByText("72.5%")).toBeTruthy();
    expect(screen.getByText("71.7%")).toBeTruthy();
    expect(screen.getByText("95 min")).toBeTruthy();
    expect(screen.getByText(/3 deleted, 5 edited/)).toBeTruthy();
    expect(screen.getByText("Only us: 1 genuine exclusive, 4 the desks ignored")).toBeTruthy();
    expect(screen.getByText("US adds Megaspeed to trade blacklist")).toBeTruthy();
  });
});
