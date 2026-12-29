import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PredictionsAnalytics } from "./PredictionsAnalytics";

/** TEST FIXTURES: made-up players and votes. */
const day = (d: string, players: number, nw: number, telegram: number, web: number) =>
  ({ day: d, players, new: nw, returning: players - nw, votes: telegram + web, changes: 0, telegram, web });

const DATA = {
  window: { start: "2026-11-27", end: "2026-11-29", days: 14 },
  totals: { players: 6, votes: 9, new: 6, returning_players: 2, today: day("2026-11-29", 3, 1, 3, 0) },
  daily: [day("2026-11-27", 0, 0, 0, 0), day("2026-11-28", 4, 4, 4, 1), day("2026-11-29", 3, 1, 3, 0)],
  by_asset: [{ asset: "BTC", votes: 7, players: 5, telegram: 6, web: 1 }, { asset: "BTC (weekly)", votes: 2, players: 2, telegram: 2, web: 0 }],
  by_platform: [{ platform: "telegram", votes: 8, players: 5 }, { platform: "web", votes: 1, players: 1 }],
  conversions: { telegram_players: 5, linked: 1, rate: 0.2, daily: [{ day: "2026-11-29", linked: 1 }] },
  retention: [{ cohort: "2026-11-28", size: 4, d1: 0.5, week: null, week_partial: 0.5, active_last_7: 0.5 },
              { cohort: "2026-11-29", size: 1, d1: null, week: null, week_partial: 0, active_last_7: 0 }],
  definitions: "a player is a person",
};

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Predictions analytics", () => {
  it("shows players, returning, platforms, assets, conversions and retention", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: string) => {
      expect(String(input)).toContain("/predictions/analytics?days=30");
      return new Response(JSON.stringify(DATA), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<PredictionsAnalytics />);
    expect(await screen.findByText("Telegram → Passport")).toBeTruthy();
    expect(screen.getByText("20%")).toBeTruthy();
    expect(screen.getByText("1 of 5 Telegram players linked")).toBeTruthy();
    expect(screen.getByText("1 new · 2 returning")).toBeTruthy();
    expect(screen.getByText("BTC (weekly)")).toBeTruthy();
    expect(screen.getByText("50% so far")).toBeTruthy();
    expect(screen.getByRole("img", { name: "Daily unique players, returning and new" })).toBeTruthy();
    expect(screen.getByText("2026-11-28 · New: 4")).toBeTruthy(); // the hover tooltip on a bar segment
  });
});
