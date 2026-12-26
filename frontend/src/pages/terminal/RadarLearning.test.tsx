import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LearningTab, type LearningView } from "./RadarLearning";

/** TEST FIXTURES: a made-up scorecard. */
const v: LearningView = {
  measures: { days: 30, early_signals: { theme: { signals: 10, useful: 2, noise: 8, watching: 0, precision_pct: 20, median_lead_min: 120 } },
    narratives: { identified: 6, judged: 4, held_up: 3, accuracy_pct: 75, ahead_of_desks: 1, only_terminal: 1, behind: 1, ahead_pct: 50, median_lead_min: 90, originality_pct: 66.7 },
    claims: { extracted: 20, by_pc: 8, owner_dismissed: 2, dismissed_pct: 10 }, contradictions: { found: 5, confirmed: 3, owner_overturned: 1, precision_pct: 66.7 },
    briefings: { flagged: 4, desks_followed: 2 },
    missed: [{ desk: "WatcherGuru", headline: "Kraken files for an IPO", desk_at: "", ours_first: "", ours: "Kraken files confidentially for an IPO", source: "Reuters", lead_min: 180, key: "r1" }] },
  mistakes: [{ pattern: "theme signals about themes are mostly noise", count: 6, of: 7, kind: "noise" }],
  proposals: [{ id: "theme-stricter", rule: "early.theme_ratio", label: "Emerging theme: how far above its baseline a subject must rise", from: 3, to: 4,
    why: "Only 20% of emerging-theme signals proved useful (2 of 10)", status: "proposed", decided_at: null }],
  overrides: { "early.cluster_min": { value: 4, was: 3, since: new Date().toISOString(), by: "owner", active: true } },
  rules: { "early.cluster_min": { value: 4, default: 3, label: "Cluster of announcements: primary signals needed in 48 hours" } } };
const calls: { url: string; init?: RequestInit }[] = [];
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Intelligence Radar › Learning", () => {
  it("shows measured results, mistakes, missed stories, proposals and the changes in force, and sends the owner's decisions", async () => {
    calls.length = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      return new Response(JSON.stringify(init?.method === "POST" ? { status: "accepted" } : v), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    const onOpen = vi.fn();
    render(<LearningTab onOpen={onOpen} />);
    await settle();
    expect(screen.getByText("75%")).toBeTruthy();
    expect(screen.getByText("Emerging themes")).toBeTruthy();
    expect(screen.getByText("theme signals about themes are mostly noise")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Kraken files confidentially for an IPO" }));
    expect(onOpen).toHaveBeenCalledWith("r1");
    expect(screen.getByText("nothing changes until you accept")).toBeTruthy();
    expect(screen.getAllByText("3 → 4").length).toBe(2);  // the proposal, and the cluster change in force
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle();
    const post = calls.find((c) => c.init?.method === "POST");
    expect(post?.url).toContain("/terminal/radar/learning/proposals/theme-stricter");
    expect(JSON.parse(String(post?.init?.body))).toEqual({ accept: true });
    expect(screen.getByText(/Cluster of announcements: primary signals needed in 48 hours/)).toBeTruthy();
  });
});
