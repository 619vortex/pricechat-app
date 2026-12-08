import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OpsStrip, span, type OpsData } from "./OpsStrip";

const iso = (min: number) => new Date(Date.now() + min * 60_000).toISOString();
const data = (over: Partial<OpsData> = {}): OpsData => ({
  pc: { set_up: true, online: true, last_seen_at: iso(0), boot_at: iso(-125), uptime_s: 7500, model: true, ollama_restarts: 0, version: "1.4.0" },
  last: { telegram: { at: iso(-30), headline: "A headline", url: null }, x: { at: iso(-90), headline: "Older" } },
  next: { at: null, dubai: null, open: null, stopped: null, flow: true }, ...over });
async function show(d: unknown) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(d), { status: 200, headers: { "Content-Type": "application/json" } })));
  render(<OpsStrip />);
  await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
}
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Terminal operations strip", () => {
  it("says why nothing is publishing, the next story, its score and what blocks it, and a failing lane at once", async () => {
    await show(data({
      lanes: [{ name: "Telegram news", state: "failing", why: "1 post not delivered in the last 24 hours", today: 2, limit: 4 }],
      quiet: { last_post_min: 545, why: "No released story is waiting: the News Desk hasn't released one for Telegram", checked_at: iso(-1),
        next: { id: 9, headline: "Exchange halts withdrawals", status: "candidate", score: 71, evidence: "two outlets", age_min: 20, tg_status: "pending", note: "",
          blocker: "Not released by the News Desk yet: waiting for a second reliable outlet" },
        lost: [{ id: 3, headline: "Old big story", status: "missed", score: 80, evidence: "", age_min: 300, tg_status: "pending", note: "went stale" }] },
    }));
    expect(screen.getByText("Why nothing is publishing on Telegram")).toBeTruthy();
    expect(screen.getByText(/#9 · Exchange halts withdrawals/)).toBeTruthy();
    expect(screen.getByText(/score 71/)).toBeTruthy();
    expect(screen.getByText(/What's stopping it: Not released by the News Desk yet/)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("Telegram news: 1 post not delivered");
    expect(screen.getByText(/1 important story didn't go out/)).toBeTruthy();
  });

  it("shows PC uptime, the model, the last and the next publication", async () => {
    await show(data());
    expect(screen.getByText("Up 2h 5m")).toBeTruthy();
    expect(screen.getByText("Available")).toBeTruthy();
    expect(screen.getByText(/^Telegram, /)).toBeTruthy();
    expect(screen.getByText("When a story is ready")).toBeTruthy();
  });

  it("never shows an uptime or a model for a PC that stopped reporting", async () => {
    await show(data({ pc: { set_up: true, online: false, last_seen_at: iso(-240), boot_at: iso(-900), uptime_s: null, model: false, ollama_restarts: 1, version: "1.4.0" },
      next: { at: null, dubai: null, open: null, stopped: "emergency stop" } }));
    expect(screen.getByText("Offline").className).toBe("bad");
    expect(screen.getByText("Unavailable").className).toBe("bad");
    expect(screen.queryByText(/^Up /)).toBeNull();
    expect(screen.getByText("Stopped: emergency stop")).toBeTruthy();
  });

  it("hides itself on a wrong payload", async () => {
    await show({ stories: [] });
    expect(screen.queryByTestId("ops-strip")).toBeNull();
  });

  it("spans", () => { expect([span(59), span(3700), span(200_000)]).toEqual(["0m", "1h 1m", "2d 7h"]); });
});
