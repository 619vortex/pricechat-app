import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MarketsTab, type MarketLane } from "./MarketsTab";

/** TEST FIXTURES: made-up lane state. */
const lane = (over: Partial<MarketLane> = {}): MarketLane => ({
  mode: "preview", class_pause: {}, log: [{ at: "2026-12-01T15:00:00+00:00", what: "repeat", asset: "BTC", pct: -5.9, why: "already posted" }],
  instruments: [{ key: "GOLD", name: "Gold", class: "metals", class_label: "Metals", coin: "xyz:GOLD", open: true, windows: ["1h", "24h"], lines: { "1h": 1.3, "24h": 2.8 },
    typical: 1.017, history_days: 342, paused: "", last: null }],
  alerts: [{ id: 3, at: "2026-12-01T15:00:00+00:00", headline: "S&P 500 falls 2.1% since yesterday's close", major: false, status: "preview", note: "sent to the owner's chat", message: null }],
  stats: [{ id: 9, headline: "Bitcoin: 6 up days in a row", body: "Bitcoin has closed up 6 sessions in a row.", status: "approval", note: "", asset: "BTC", at: null }],
  rules: { confirm_seconds: 40, mark_tolerance: 0.004, cooldown_hours: 6, growth: 1.5, major_multiple: 2, daily_target: 12, lane_gap_minutes: 15, per_asset_day: 3 },
  ...over,
});
let calls: string[] = [];
function serve(data: MarketLane) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${input}${init?.body ? " " + String(init.body) : ""}`);
    return new Response(JSON.stringify(String(input).endsWith("/terminal/market") ? data : { ok: true }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Terminal › Settings › Markets", () => {
  it("shows the switch, each market's lines and the alerts", async () => {
    serve(lane());
    render(<MarketsTab />);
    await settle();
    expect(screen.getByText("Preview: alerts go to your chat only")).toBeTruthy();
    expect(screen.getByText("1 hour 1.30% · 24 hours 2.80%")).toBeTruthy();
    expect(screen.getByText(/S&P 500 falls 2.1%/)).toBeTruthy();
  });

  it("approves a statistic and pauses one class only", async () => {
    serve(lane());
    render(<MarketsTab />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Approve and post" }));
    await settle();
    expect(calls.some((c) => c.startsWith("POST /api/terminal/market/stats/9/approve"))).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Pause metals" }));
    await settle();
    expect(calls.some((c) => c.startsWith("POST /api/terminal/market/pause") && c.includes('"which":"metals"') && c.includes('"on":true'))).toBe(true);
  });
});
