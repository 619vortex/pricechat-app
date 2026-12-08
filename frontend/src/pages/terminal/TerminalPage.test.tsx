import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { featuredOf, feedOf, settingsTab, TerminalPage, type T2Overview, type T2Story } from "./TerminalPage";

/** TEST FIXTURES: made-up stories. */
const now = new Date().toISOString();
const STORY: T2Story = { id: 5, title: "Russia launches missile strikes on Kyiv, killing 25", category: "geopolitics", topic_status: "active", lane: "breaking", trend_score: 58, peak_score: 58,
  viral: { score: 81, parts: { shock: 10 }, drivers: ["shock"], measured: [] },
  evidence: { score: 88, level: "confirmed", rumor: false, reasons: ["3 independent reliable outlets"], outlets: 3, official: false, mainstream: true },
  rumor: false, ahead_of_mainstream: false, fast: true, fast_why: "hard geopolitical event; evidence confirmed (88)", breaking_ok: true,
  first_report: now, detected: now, last_update: now, age_hours: 0.2, stale: null, why: "58: fresh", incident: null,
  sources: [{ outlet: "Reuters", title: "Russia launches missile strikes on Kyiv, killing 25", url: "https://reuters.test/1", source: "news", reliable: true, official: false, at: null },
    { outlet: "CENTCOM on X", title: "Strikes on Kyiv", url: "https://x.com/centcom/status/1", source: "x_accounts", reliable: true, official: false, at: null }],
  decision: { status: "queued", reason: "" }, post: null };
const RUMOR: T2Story = { ...STORY, id: 6, title: "Bybaz exchange reportedly halts withdrawals", category: "crypto", lane: "rumor", fast: false, fast_why: null, rumor: true,
  evidence: { score: 14, level: "unverified", rumor: true, reasons: ["no reliable outlet yet"], outlets: 0, official: false, mainstream: false },
  viral: { score: 95, parts: {}, drivers: [], measured: [] }, decision: { status: "held", reason: "No reliable source" }, sources: [STORY.sources[0]] };
const OLD: T2Story = { ...STORY, id: 7, title: "Fed minutes show officials split", category: "markets", lane: "watch", fast: false, first_report: "2026-11-18T01:00:00Z",
  viral: { score: 30, parts: {}, drivers: [], measured: [] }, evidence: { ...STORY.evidence!, level: "single source", score: 40 } };
const OVERVIEW: T2Overview = { now, counts: { breaking: 1, rumor: 1, watch: 1, emerging: 2 }, stories: [STORY, RUMOR, OLD], total: 3, last_scan: now,
  desk_only: [{ id: 41, title: "Oil jumps 4% after the strike", headline: "Oil jumps 4%", status: "released", why: "major market move", first_seen: now, released_at: now, lane: "published",
    sources: [{ name: "Bloomberg", url: "https://bloomberg.test/1" }], desk: { id: 41, status: "released", headline: "Oil jumps 4%", why: "major market move", x_status: "published", tg_status: "delivered", released_at: now } }],
  automation: { status: "running", on: true, stopped: false, paused_at: null, attention: [], trending_auto: true },
  today: { x: 3, live: 3, telegram: 2 }, controls: { newsdesk_stop: false, trending_stop: false, x_live: true, newsdesk_mode: "live", trending_mode: "automatic" } };
const DETAIL = { ...STORY, timeline: [{ at: now, source: "news", outlet: "Reuters", title: STORY.title, url: "https://reuters.test/1", reliable: true, official: false }],
  posts: [], ledger: null, hooks: [{ kind: "breaking", text: "BREAKING: Russia launches missile strikes on Kyiv, killing 25\n\nVia Reuters", writer: "rules", ok: true, reason: "" },
    { kind: "viral", text: "Huge: ...", writer: "rules", ok: false, reason: "Sensitive topic" },
    { kind: "curiosity", text: "All eyes on Kyiv: Russia launches missile strikes, killing 25\n\nVia Reuters", writer: "rules", ok: true, reason: "" }] };

let calls: string[] = [];
let overview: T2Overview = OVERVIEW;
function serve(fail?: (url: string) => string | null) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const url = String(input);
    calls.push(`${init?.method ?? "GET"} ${url} ${init?.body ?? ""}`.trim());
    const problem = fail?.(url);
    if (problem) return new Response(JSON.stringify({ detail: problem }), { status: 409, headers: { "Content-Type": "application/json" } });
    const body = url.includes("/terminal/stories/") ? DETAIL : url.includes("/terminal/automation") ? { ...OVERVIEW.automation, on: false, status: "paused" } : overview;
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); overview = OVERVIEW; });

describe("Terminal 2.0", () => {
  it("picks the verified breaking story, never a more viral rumour, as the featured story", () => {
    expect(featuredOf([RUMOR, OLD, STORY])?.id).toBe(5);
    expect(featuredOf([{ ...STORY, lane: "published" }])).toBeNull();
  });

  it("merges News Desk events into one feed, important fresh stories first", () => {
    const items = feedOf(OVERVIEW);
    expect(items.map((i) => i.key)).toContain("d41");
    expect(items[0].key).toBe("t5");
    expect(items.find((i) => i.key === "t6")?.verdict).toBe("unverified");
    expect(items.find((i) => i.key === "t5")?.x).toBe(true);
  });

  it("shows one simple page: status, three counters, the featured story and the feed", async () => {
    serve();
    const { container } = render(<TerminalPage />);
    await settle();
    expect(screen.getByText("Running")).toBeTruthy();
    expect(screen.getByRole("switch", { name: "Automation" }).getAttribute("aria-checked")).toBe("true");
    const counters = [...container.querySelectorAll(".t2-counter")].map((b) => b.textContent);
    expect(counters).toEqual(["1Breaking", "3Emerging", "5Published today"]);
    const featured = container.querySelector(".t2-featured")!;
    expect(featured.textContent).toContain(STORY.title);
    expect(featured.textContent).toContain("Verified");
    expect(container.querySelector(".t2-alert")).toBeNull();  // nothing needs attention: no banner
    expect(screen.getByText("Oil jumps 4%")).toBeTruthy();
    const rumour = screen.getByText(RUMOR.title).closest(".t2-card")!;
    expect(rumour.textContent).toContain("Unverified");
    expect(container.textContent).not.toMatch(/trend score|fast lane|dry_run/i);  // no developer words on the main screen
  });

  it("never offers to publish an unverified featured story", async () => {
    overview = { ...OVERVIEW, stories: [RUMOR] };
    serve();
    render(<TerminalPage />);
    await settle();
    expect(screen.getByText(/Unconfirmed claim/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Publish" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("opens a story panel with hooks, scores, timeline and X and Telegram publishing through the checked endpoints", async () => {
    serve();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<TerminalPage />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    await settle();
    const panel = screen.getByRole("dialog", { name: "Story" });
    expect(within(panel).getByText("Headlines")).toBeTruthy();
    expect(within(panel).getByText("Blocked: Sensitive topic")).toBeTruthy();
    expect(within(panel).getByTitle(/Evidence 88\/100/)).toBeTruthy();
    expect(within(panel).getByTitle(/Viral 81\/100/)).toBeTruthy();
    fireEvent.click(within(panel).getByText(/All eyes on Kyiv/));
    expect((within(panel).getByLabelText("Post text") as HTMLTextAreaElement).value).toMatch(/^All eyes on Kyiv/);
    fireEvent.click(within(panel).getByRole("button", { name: "Publish to X" }));
    await settle();
    expect(calls.some((c) => c.startsWith("POST /api/terminal/stories/5/publish") && c.includes("All eyes on Kyiv"))).toBe(true);
    fireEvent.click(within(panel).getByRole("button", { name: "Publish to Telegram" }));
    await settle();
    expect(calls.some((c) => c.startsWith("POST /api/terminal/stories/5/telegram"))).toBe(true);
  });

  it("shows the server's refusal instead of pretending it published", async () => {
    serve((url) => (url.includes("/telegram") ? "Not sent: this story is already on the Telegram channel." : null));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<TerminalPage />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Publish to Telegram" }));
    await settle();
    expect(screen.getByText(/already on the Telegram channel/)).toBeTruthy();
  });

  it("quick publish shows the exact words and sends to the chosen platforms", async () => {
    serve();
    render(<TerminalPage />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    await settle();
    const modal = screen.getByRole("dialog", { name: "Publish" });
    expect(modal.textContent).toContain("BREAKING: Russia launches missile strikes on Kyiv");
    fireEvent.click(within(modal).getByLabelText(/Telegram/));
    fireEvent.click(within(modal).getByRole("button", { name: "Publish now" }));
    await settle();
    expect(calls.filter((c) => c.startsWith("POST")).map((c) => c.split(" ")[1])).toEqual(["/api/terminal/stories/5/publish", "/api/terminal/stories/5/telegram"]);
  });

  it("the automation switch and the emergency stop ask first", async () => {
    serve();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<TerminalPage />);
    await settle();
    fireEvent.click(screen.getByRole("switch", { name: "Automation" }));
    fireEvent.click(screen.getByRole("button", { name: "Emergency stop" }));
    await settle();
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(calls.some((c) => c.startsWith("POST"))).toBe(false);
    confirm.mockReturnValue(true);
    fireEvent.click(screen.getByRole("switch", { name: "Automation" }));
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Emergency stop" }));
    await settle();
    const posts = calls.filter((c) => c.startsWith("POST"));
    expect(posts[0]).toContain('/api/terminal/automation {"on":false}');
    expect(posts[1]).toContain('/api/terminal/stop {"which":"newsdesk","on":true}');
  });

  it("shows attention only when something needs it, and a stop can be lifted", async () => {
    overview = { ...OVERVIEW, controls: { ...OVERVIEW.controls, newsdesk_stop: true },
      automation: { ...OVERVIEW.automation, status: "paused", stopped: true, attention: ["News Desk emergency stop is on"] } };
    serve();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<TerminalPage />);
    await settle();
    expect(screen.getByText("Emergency stop is on")).toBeTruthy();
    expect(screen.getByText("Paused")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Lift stop" }));
    await settle();
    expect(calls.some((c) => c.includes('/api/terminal/stop {"which":"newsdesk","on":false}'))).toBe(true);
  });

  // the settings components have their own tests (each `part`); here they answer with an error, so only the drawer's own layout is checked
  const onlyOverview = (url: string) => (/\/api\/terminal\?hours|\/api\/terminal\/ops/.test(url) ? null : "not in this test");

  it("keeps every older control in five Settings tabs, in groups that open on demand", async () => {
    serve(onlyOverview);
    render(<TerminalPage />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await settle();
    const drawer = screen.getByRole("dialog", { name: "Settings" });
    expect(within(drawer).getAllByRole("tab").map((t) => t.textContent)).toEqual(["General", "Limits", "Sources", "Pictures", "Diagnostics"]);
    const groups = () => within(drawer).queryAllByRole("button", { expanded: true }).concat(within(drawer).queryAllByRole("button", { expanded: false })).map((b) => b.textContent);
    // General: what runs, the experiments, then the on/off switches of every lane (an older backend that doesn't say which experiments run: all of them)
    expect(within(drawer).getByText("What is running")).toBeTruthy();
    expect(within(drawer).getByText("Experiments")).toBeTruthy();
    expect(groups()).toEqual(expect.arrayContaining(["News Desk, Telegram and post style▴", "Trending▾", "Market lane▾", "X Intelligence▾", "Viral Engine switches▾", "AI editor mode▾"]));
    await waitFor(() => expect(calls.some((c) => c.includes("/api/x/newsdesk"))).toBe(true));  // the first group is open
    expect(calls.some((c) => c.includes("/api/x/trending"))).toBe(false);  // the others mount (and poll) only once opened
    fireEvent.click(within(drawer).getByRole("button", { name: /^Trending/ }));
    await waitFor(() => expect(calls.some((c) => c.includes("/api/x/trending"))).toBe(true));
    // owner, 2026-12-05 and 2026-12-08: one place for pause and the emergency stop (the top bar), not repeated in the drawer
    expect(within(drawer).queryByRole("button", { name: /Emergency stop|Emergency pause|Turn automation|Stop trend posts/ })).toBeNull();
    for (const [tab, titles] of [
      ["Limits", ["News Desk: daily ceilings and X links▴", "Trending: thresholds, pacing and the shared X cap▾", "Market lane budget▾", "X Intelligence spending▾"]],
      ["Sources", ["News Desk: categories, feeds and tickers▴", "Trending: sources and categories▾", "X Intelligence: watchlist and access▾", "Benchmark: competitors▾"]],
      ["Pictures", ["GPU pictures▴", "Picture audit and library gaps▾"]],
      ["Diagnostics", ["Validation▾", "News Desk: queue, delivery, decisions and corrections▾", "Trending: topics, suggestions, latency and incidents▾",
        "Market lane: statistics, alerts and markets▾", "X Intelligence: narratives and pilot▾", "World Monitor and Viral Engine▾", "AI editor record▾", "Findings▾"]],
    ] as const) {
      fireEvent.click(within(drawer).getByRole("tab", { name: tab }));
      await settle();
      expect(groups()).toEqual(expect.arrayContaining([...titles]));
    }
  });

  it("maps the old tab keys to the new tabs, opening the right group", () => {
    expect(settingsTab("general")).toEqual(["general", ""]);
    expect(settingsTab("diagnostics")).toEqual(["diagnostics", ""]);
    expect(settingsTab("status")).toEqual(["general", ""]);
    expect(settingsTab("newsdesk")).toEqual(["general", "newsdesk"]);
    expect(settingsTab("trending")).toEqual(["general", "trending"]);
    expect(settingsTab("markets")).toEqual(["general", "markets"]);
    expect(settingsTab("x")).toEqual(["general", "x"]);
    expect(settingsTab("monitor")).toEqual(["diagnostics", "monitor"]);
    expect(settingsTab("validation")).toEqual(["diagnostics", "validation"]);
    expect(settingsTab("editor")).toEqual(["diagnostics", "editor"]);
    expect(settingsTab("findings")).toEqual(["diagnostics", "findings"]);
    expect(settingsTab("benchmark")).toEqual(["sources", "benchmark"]);
    expect(settingsTab("nonsense")).toEqual(["general", ""]);
  });

  it("shows the old Diagnostics page's three cards from the same overview", async () => {
    overview = { ...OVERVIEW, desk_events: [{ id: 9, title: "t", headline: "Oil jumps", status: "skipped", why: "weak story: routine update" }],
      sources: [{ key: "usgs", name: "USGS", status: "error", problem: "HTTP 503", note: "USGS real-time earthquake feed (official), every 5 minutes." }],
      alerts: [{ topic_id: 3, kind: "fast", title: "Exchange halts withdrawals", at: now, sent: false }] };
    serve(onlyOverview);
    render(<TerminalPage />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    const drawer = screen.getByRole("dialog", { name: "Settings" });
    fireEvent.click(within(drawer).getByRole("tab", { name: "Diagnostics" }));
    expect(within(drawer).getByText("News Desk decisions (24 h)")).toBeTruthy();
    expect(within(drawer).getByText("weak story: routine update")).toBeTruthy();
    expect(within(drawer).getByText(/HTTP 503 · USGS real-time earthquake feed/)).toBeTruthy();
    expect(within(drawer).getByText(/not delivered/)).toBeTruthy();
  });

  it("hides experiments whose jobs are off, and shows why a story was held in plain words", async () => {
    overview = { ...OVERVIEW, controls: { ...OVERVIEW.controls, running: { editor: false, findings: false, benchmark: true, radar: false } },
      desk_only: [{ ...OVERVIEW.desk_only[0], desk: { ...OVERVIEW.desk_only[0].desk, tg_status: "skipped", tg_note: "failed the checks: no picture could be made (NumbersRefused)" } }] };
    serve();
    render(<TerminalPage />);
    await settle();
    expect(screen.getByText(/Telegram: Failed the checks: no picture could be made$/)).toBeTruthy();
    expect(screen.getByText(/Intelligence radar/)).toBeTruthy();
    expect(calls.some((c) => c.includes("/terminal/radar"))).toBe(false); // a paused radar isn't polled
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    const drawer = within(screen.getByRole("dialog", { name: "Settings" }));
    expect(drawer.getByText(/^Benchmark/).closest("li")?.textContent).toBe("Benchmark · running: shown in Sources");
    expect(drawer.getByText(/^AI editor$/).closest("li")?.textContent).toBe("AI editor · its jobs are off: hidden");
    expect(drawer.queryByRole("button", { name: /AI editor mode/ })).toBeNull();
    fireEvent.click(drawer.getByRole("tab", { name: "Sources" }));
    expect(drawer.getByRole("button", { name: /Benchmark: competitors/ })).toBeTruthy();
    fireEvent.click(drawer.getByRole("tab", { name: "Diagnostics" }));
    expect(drawer.queryByRole("button", { name: /AI editor record/ })).toBeNull();
    expect(drawer.queryByRole("button", { name: /^Findings/ })).toBeNull();
  });

  it("filters the feed with one tap", async () => {
    serve();
    const { container } = render(<TerminalPage />);
    await settle();
    fireEvent.click(screen.getByRole("tab", { name: "Rumors" }));
    expect([...container.querySelectorAll(".t2-card-title")].map((x) => x.textContent)).toEqual([RUMOR.title]);
    fireEvent.change(screen.getByLabelText("Search stories"), { target: { value: "nothing matches" } });
    expect(screen.getByText("Nothing here right now.")).toBeTruthy();
  });
});
