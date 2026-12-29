import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TelegramAdsPage } from "./TelegramAds";

/** TEST FIXTURES only: a fake API with made-up numbers. */
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const kept = { of: 10, back: 4, pct: 40 };
const n = { starts: 22, new_starts: 20, existing: 2, picked: { gummy: 9, baked: 7 }, first_action: 16, first_care_seconds: 6, under_30s: 14, joined: 11, in_group_before: 1, group_action: 9,
  goal_completions: 3, goal_players: 2, passports: 1, claims: 0, claimers: 0, d1: kept, d7: kept, d30: { of: 0, back: 0, pct: null }, spend_usd: 30, active_today: 5, active_7d: 12,
  cost_per_active: 2.5, cost_per_join: 2.73, cost_per_player: 1.88, cost_per_passport: 30 };
const report = { mode: "preview", campaigns: [{ code: "vs", who: "both", name: "GUMMY VS BAKED", link: "https://t.me/b?start=ad_c_vs", ...n }], total: n, teams: { gummy: n, baked: n }, eligibility: [],
  days: [{ date: "2026-12-02", new: 20, cared: 16, gummy: 9, baked: 7, joined: 11, active: 5, active_gummy: 3, active_baked: 2 }], test: { link: null, max: 5, runs: [] } };
const list = (on: boolean) => ({ ready: false, ask: "Hello Telegram", items: [{ key: "about", label: "The bot has an About text", state: "fix", note: "Empty.", tick: false },
  { key: "budget_ok", label: "Budget decided", state: on ? "ok" : "fix", note: "", tick: true }] });

it("shows the numbers, the checklist and the fresh-user test, and saves a tick and a test link", async () => {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (u: string, o?: RequestInit) => {
    calls.push(`${o?.method ?? "GET"} ${u} ${o?.body ?? ""}`);
    const body = u.includes("checklist") ? list(false) : u.includes("tick") ? list(true) : u.includes("test-link") ? { ...report, test: { link: "https://t.me/b?start=ad_c_test1", max: 5, runs: [] } } : report;
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  render(<TelegramAdsPage />);
  await flush();
  for (const t of ["New players", "Chose a team", "Active today", "Cost per active player", "Day by day", "2026-12-02"]) expect(screen.getAllByText(t).length).toBeGreaterThan(0);
  expect(screen.getAllByText("$2.50").length).toBeGreaterThan(1);
  fireEvent.click(screen.getByLabelText("Budget decided"));
  await flush();
  expect(calls.some((c) => c.startsWith("POST") && c.includes("tick") && c.includes('"on":true'))).toBe(true);
  fireEvent.click(screen.getByText("Make a test link"));
  await flush();
  expect(screen.getByText("https://t.me/b?start=ad_c_test1")).toBeTruthy();
});
