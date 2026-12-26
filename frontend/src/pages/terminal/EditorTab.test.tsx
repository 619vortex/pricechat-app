import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EditorTab, type EditorRecord } from "./EditorTab";

/** TEST FIXTURES: made-up editor record (headlines are real ones from Nov 2026). */
const rec = (over: Partial<EditorRecord> = {}): EditorRecord => ({
  mode: "shadow", days: 7, prompt_version: "ed1", last_pass: { at: "2026-11-30T14:00:00+00:00" },
  counts: { stories: 120, decided: 110, publish: 30, watch: 20, skip: 60, would_publish: 22, no_ai: 3, labelled: 80 },
  coverage: { wg_in_scope: 40, ai: 26, rules: 2, ai_pct: 65, rules_pct: 5 },
  accuracy: { precision_pct: 71.4, recall_pct: 60, agreement_pct: 80, owner_overrides: 2, floor_held: { "waiting for independent confirmation": 5 } },
  speed: { ai_median_min: 1.2, ai_p90_min: 3, actual_median_min: 190, target_min: 5 },
  daily: [{ day: "2026-11-30", n: 40, correct: 32, pub: 14, pub_ok: 10, rel: 16, rel_hit: 10 }],
  lessons: [{ kind: "missed", beat: "crypto", n: 3, text: "You held back 3 crypto stories that mattered. Publish confirmed crypto stories like these." }],
  lesson_history: [],
  authority: { days_in_shadow: 1, coverage_ok: false, precision_ok: true, speed_ok: true, labelled_ok: false, ready: false, criteria: "7 days in shadow" },
  recent: [{ id: 7, title: "Bitcoin crashes under $59,000", lane: "news", first_seen: "2026-11-30T13:00:00+00:00", decision: "publish", urgency: "breaking",
    priority: 90, beat: "crypto", why: "A key level broke", angle: "", confidence: 0.8, confirmed_at: "2026-11-30T13:04:00+00:00", floor: "release",
    floor_reason: "confirmed and safe", would_publish_at: "2026-11-30T13:05:00+00:00", status: "decided", model: "qwen3.8:27b", label: true, correct: true,
    outcome: "Watcher.Guru posted it (+3 min)", sources: 2 }],
  misses: [], noise: [], ...over,
});
let calls: string[] = [];
function serve(data: EditorRecord) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${input}${init?.body ? " " + String(init.body) : ""}`);
    return new Response(JSON.stringify(String(input).includes("/terminal/editor?") ? data : { ok: true }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Terminal › Settings › AI Editor", () => {
  it("shows coverage against the rules, speed, lessons and the authority criteria", async () => {
    serve(rec());
    render(<EditorTab />);
    await settle();
    expect(screen.getByText("Shadow: decides and records, never posts")).toBeTruthy();
    expect(screen.getByText("65%")).toBeTruthy();
    expect(screen.getByText(/rules: 5%; target 70%/)).toBeTruthy();
    expect(screen.getByText("1.2 min")).toBeTruthy();
    expect(screen.getByText(/You held back 3 crypto stories/)).toBeTruthy();
    expect(screen.getByText("7 days in shadow (1 so far)")).toBeTruthy();
    expect(screen.getByText(/Would have gone out 11-30 13:05/)).toBeTruthy();
  });

  it("records the owner's verdict", async () => {
    serve(rec());
    render(<EditorTab />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Wrong call" }));
    await settle();
    expect(calls).toContain('POST /api/terminal/editor/decisions/7/label {"verdict":"wrong"}');
  });

  it("shows the scorecard, availability, lessons with their effect, primary signals and the pipeline drafts", async () => {
    serve(rec({
      false_positives: { n: 4, of: 14, pct: 28.6 },
      missed: { held_back: 6, seen_before_desks: 2, never_seen: 5, never_seen_examples: [{ headline: "Ukraine passes bill to legalize Bitcoin", at: "2026-11-30T12:00:00+00:00" }] },
      factual: { released: 22, judged: 18, contradicted: 1, claim_held: 2, accuracy_pct: 94.4, cases: [] },
      originals: { first: 3, exclusive: 2, of_relevant_publishes: 10, share_pct: 50, median_lead_min: 14, examples: [] },
      speed_more: { seen_to_release_median_min: 6, vs_first_desk_median_min: -4 },
      lanes: { filing: { decided: 4, publish: 1, judged: 3, right: 3, right_pct: 100 } },
      availability: { decided_pct: 61, no_model_pct: 38, now: { pc: false, cloud: false }, waiting: 12, cloud_key: false },
      lessons_v2: [{ id: 1, kind: "missed", scope: { beat: "regulation" }, text: "You held back 8 of 10 regulation stories that mattered.", status: "active",
        confidence: 0.52, evidence: 10, errors: 8, shown: 14, before: { n: 10, k: 8, rate: 0.8 }, after: { n: 12, k: 3, rate: 0.25 }, effect: 0.55, verdict: "helping" }],
      signals: { health: [{ source: "SEC EDGAR", ok: true, error: null, last_ok: "2026-11-30T14:00:00+00:00", found: 3 }, { source: "Binance", ok: false, error: "HTTP 451 (blocked here)", last_ok: null, found: 0 }],
        counts: { filing: 3 }, signals: [{ id: 9, kind: "filing", source: "SEC EDGAR", title: "Coinbase files 8-K with the SEC: material agreement", url: "https://sec.gov/x", at: "2026-11-30T14:40:00+00:00" }] },
      pipeline: { switch: "off", armed: false, why_not: "publishing switch is off (TERMINAL_EDITOR_PUBLISH)", shadow_days: 1.4, shadow_needed: 7, x: "never", counts: { dry_run: 1 },
        drafts: [{ id: 7, title: "x", at: "2026-11-30T13:05:00+00:00", status: "dry_run", text: "🚨 BREAKING: Bitcoin crashes under $59,000\n\nvia SEC", source: "SEC", link: null, holds: [] }] },
    }));
    render(<EditorTab />);
    await settle();
    expect(screen.getByText("No model: stories wait for your PC")).toBeTruthy();
    expect(screen.getByText(/Add a "Terminal AI editor" key/)).toBeTruthy();
    expect(screen.getByText(/false positives \(4 of 14 publish calls\)/)).toBeTruthy();
    expect(screen.getByText(/6 held back \(2 seen before the desks\), 5 never seen/)).toBeTruthy();
    expect(screen.getByText("94.4%")).toBeTruthy();
    expect(screen.getByText(/3 before any desk \(median 14 min ahead\), 2 no desk had/)).toBeTruthy();
    expect(screen.getByText("+55 pts")).toBeTruthy();
    expect(screen.getByText("80% (10) → 25% (12)")).toBeTruthy();
    expect(screen.getByText("Binance · down")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Coinbase files 8-K with the SEC: material agreement" })).toBeTruthy();
    expect(screen.getByText("Never: the AI editor has no X path")).toBeTruthy();
    expect(screen.getByText(/via SEC/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Inaccurate" }));
    await settle();
    expect(calls).toContain('POST /api/terminal/editor/decisions/7/label {"verdict":"inaccurate"}');
  });

  it("shows the daily intelligence report and whether decisions improve day by day", async () => {
    const day = (d: string, f1: number) => ({ day: d, final: true, stories: 90, judged: 40, released: 12,
      quality: { agreement_pct: 70, precision_pct: 62.5, recall_pct: 55, f1 }, coverage: { wg_in_scope: 20, editor: 13, editor_pct: 65, rules_pct: 5 },
      missed: { held_back: 4, never_seen: 3, examples: ["Ukraine passes bill to legalize Bitcoin"] }, false_positives: { n: 3, of: 8, examples: ["Jim Cramer says buy"] },
      originals: { first: 2, exclusive: 1, examples: ["Coinbase files 8-K"], median_lead_min: 14 }, competitors: { shared: 9, we_first: 2, they_first: 7, median_min: 21 },
      lessons: { activated: ["Publish confirmed regulation stories"], retired: [], helping: [] }, breaking_refused: 2, stale_blocked: 1 });
    serve(rec({ reports: { latest: day("2026-11-30", 58.5), days: [day("2026-11-29", 52), day("2026-11-30", 58.5)],
      trend: { verdict: "no clear change", why: "F1 +6.5 points a day over 2 days", days: [] } } }));
    render(<EditorTab />);
    await settle();
    expect(screen.getByText("Daily intelligence report · 2026-11-30")).toBeTruthy();
    expect(screen.getByText("no clear change")).toBeTruthy();
    expect(screen.getByText(/13\/20 Watcher.Guru stories/)).toBeTruthy();
    expect(screen.getByText(/2 first \(median 14 min ahead\), 1 no desk had/)).toBeTruthy();
    expect(screen.getByText(/9 shared · we first 2× · they first 7× · median \+21 min/)).toBeTruthy();
    expect(screen.getByText(/2 kept from being breaking · 1 stale ones held/)).toBeTruthy();
    expect(screen.getByRole("table", { name: "Day by day" })).toBeTruthy();
  });
  it("splits into its mode (Settings › General) and its record (Settings › Diagnostics)", async () => {
    serve(rec());
    const general = render(<EditorTab part="general" />);
    await settle();
    expect(screen.getByText("Shadow: decides and records, never posts")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Wrong call" })).toBeNull();
    general.unmount();
    render(<EditorTab part="diagnostics" />);
    await settle();
    expect(screen.queryByText("Shadow: decides and records, never posts")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Right call" }));
    await settle();
    expect(calls).toContain('POST /api/terminal/editor/decisions/7/label {"verdict":"right"}');
  });
});
