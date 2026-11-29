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
});
