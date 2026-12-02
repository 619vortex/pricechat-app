import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OpsStrip, span, type OpsData } from "./OpsStrip";

const iso = (min: number) => new Date(Date.now() + min * 60_000).toISOString();
const data = (over: Partial<OpsData> = {}): OpsData => ({
  pc: { set_up: true, online: true, last_seen_at: iso(0), boot_at: iso(-125), uptime_s: 7500, model: true, ollama_restarts: 0, version: "1.4.0" },
  last: { telegram: { at: iso(-30), headline: "A headline", url: null }, x: { at: iso(-90), headline: "Older" } },
  next: { at: iso(61), dubai: "16:00", open: null, stopped: null }, ...over });
async function show(d: unknown) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(d), { status: 200, headers: { "Content-Type": "application/json" } })));
  render(<OpsStrip />);
  await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
}
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Terminal operations strip", () => {
  it("shows PC uptime, the model, the last and the next publication", async () => {
    await show(data());
    expect(screen.getByText("Up 2h 5m")).toBeTruthy();
    expect(screen.getByText("Available")).toBeTruthy();
    expect(screen.getByText(/^Telegram, /)).toBeTruthy();
    expect(screen.getByText(/16:00 Dubai, in 1h/)).toBeTruthy();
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
