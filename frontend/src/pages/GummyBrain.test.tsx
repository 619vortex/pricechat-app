import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BakedBrainPage, GummyBrainPage, type Brain } from "./GummyBrain";

/** TEST FIXTURES: a made-up GUMMY Brain answer. */
const brain = (over: Partial<Brain> = {}): Brain => ({
  modes: { game: "live", story: "shadow", wallet: "paper" }, paused: false, now_dubai: "10:15",
  game: { stage: "Baby GUMMY", condition: "ok", stats: { health: 70, food: 60, happy: 50, iq: 69 }, deaths: 1, revives: 1, feed: [] },
  today: { job: { key: "dj", title: "a DJ" }, adventure: null, goals: { keys: ["mood60", "alive", "iq"], result: null }, challenge: { text: "🎲 GUMMY challenges you" }, done: ["diary", "work"] },
  upcoming: [{ at: "07:00", step: "diary", what: "Wakes up", done: true, next: false }, { at: "12:00", step: "vote", what: "Vote result", done: false, next: true }],
  ambition: { text: "reach an IQ of a hundred" }, ambitions_done: [], memory: ["went to the gym"], diary: ["Dear diary: test."], shadow_log: ["07:00 📔 Dear diary: test."],
  proposals: [{ i: 0, text: "Feed GUMMY 35 snacks", status: "proposed" }], overrides: {}, overridable: { diary: "his next diary line", job: "his next job (key)" },
  jobs: ["dj", "chef"], adventures: ["gym"], friends: { "1": "Ann" }, ai: [{ id: 1, key: "gg:diary:1", kind: "diary", status: "done", by: "pc", raw: "x", accepted: null, refused: true, at: null }],
  wallet: null, tips: { mode: "off", config: { amount: 1000, per_day: 3, cooldown_days: 7, min_days: 2, max_share: 0.1 }, history: [], skipped: null }, ...over,
});

const calls: { url: string; body?: string }[] = [];
afterEach(() => { cleanup(); calls.length = 0; vi.unstubAllGlobals(); });
function serve(b: Brain) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url: String(url), body: init?.body as string | undefined });
    return new Response(JSON.stringify(b), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

describe("Admin › GUMMY Brain", () => {
  it("shows modes, today, the schedule, proposals, AI drafts and memories", async () => {
    serve(brain());
    render(<GummyBrainPage />);
    await flush();
    expect(screen.getByText(/story shadow/)).toBeTruthy();
    expect(screen.getByText("a DJ")).toBeTruthy();
    expect(screen.getByText("Feed GUMMY 35 snacks")).toBeTruthy();
    expect(screen.getByText("refused")).toBeTruthy();
    expect(screen.getByText(/went to the gym/)).toBeTruthy();
  });

  it("approves a proposal and pauses the story", async () => {
    serve(brain());
    render(<GummyBrainPage />);
    await flush();
    await act(async () => { fireEvent.click(screen.getByText("Approve for tomorrow")); });
    await flush();
    expect(calls.some((c) => c.url.endsWith("/gummy-brain/proposal/0/approve"))).toBe(true);
    await act(async () => { fireEvent.click(screen.getByText("Pause his story")); });
    await flush();
    expect(calls.some((c) => c.url.endsWith("/gummy-brain/pause") && c.body === JSON.stringify({ paused: true }))).toBe(true);
  });

  it("sets a job override from the list", async () => {
    serve(brain());
    render(<GummyBrainPage />);
    await flush();
    fireEvent.change(screen.getByLabelText("What to override"), { target: { value: "job" } });
    fireEvent.change(screen.getByLabelText("Choice"), { target: { value: "chef" } });
    await act(async () => { fireEvent.click(screen.getByText("Set")); });
    await flush();
    expect(calls.some((c) => c.url.endsWith("/gummy-brain/override") && c.body === JSON.stringify({ kind: "job", value: "chef" }))).toBe(true);
  });

  it("BAKED Brain works on BAKED only: his switches, launch check and comedy results", async () => {
    serve(brain({
      controls: { paused: false, trades: true, duo: true, comedy: true },
      stats: { players: 3, returning_players: 1, passport_players: 1, made_a_passport_after_playing: 1, conversion_pct: 50, days: [] },
      launch_check: { ok: false, contract: { ok: true }, market: { ok: true }, telegram: { ok: false, why: "bot is not in the group" } },
      comedy: { mode: "shadow", slots_dubai: ["13:00", "20:00"], best: "poll", memory: [], waiting: null, posts: [],
        formats: [{ fmt: "poll", title: "Very serious poll", n: 2, score: 9, repliers: 1, voters: 6, players: 0, returning: 0, passports: 0 }] },
    }));
    render(<BakedBrainPage />);
    await flush();
    expect(screen.getByText("BAKED Brain")).toBeTruthy();
    expect(screen.getByText(/bot is not in the group/)).toBeTruthy();
    expect(screen.getByText(/Very serious poll/)).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByText("Comedy: on")); });
    await flush();
    expect(calls.some((c) => c.url.endsWith("/baked-brain/control") && c.body === JSON.stringify({ name: "comedy", on: false }))).toBe(true);
    expect(calls.every((c) => !c.url.includes("gummy-brain"))).toBe(true);
  });
});
