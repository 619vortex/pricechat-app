import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EditorLive, type EditorLiveData } from "./EditorLive";

/** TEST FIXTURES: made-up live editor data (headlines are real ones from Nov 2026). */
const live = (over: Partial<EditorLiveData> = {}): EditorLiveData => ({
  mode: "shadow", publish_switch: "off", shadow_days: 1.4, shadow_needed: 7, model: "pc", waiting: 2,
  today: { decided: 41, would_publish: 9, signals: 6 },
  progress: { judged: 80, judged_target: 200, coverage_pct: 62.5, coverage_target: 70, precision_pct: 66.7, precision_target: 60, speed_min: 1.2, speed_target: 5,
    originals: 3, lessons_active: 2, lessons_helping: 1 },
  activity: [
    { at: new Date(Date.now() - 2 * 60_000).toISOString(), kind: "release", title: "Coinbase files 8-K with the SEC: material agreement", lane: "filing", why: "🏢 Coinbase files 8-K" },
    { at: new Date(Date.now() - 5 * 60_000).toISOString(), kind: "publish", title: "Bitcoin -4.10% in an hour", lane: "market", why: "Key level broke", confidence: 0.82, urgency: "breaking" },
    { at: new Date(Date.now() - 9 * 60_000).toISOString(), kind: "signal", title: "Upbit adds INIT trading (KRW markets)", lane: "exchange", why: "Upbit" },
  ], ...over,
});
function serve(data: unknown) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } })));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Terminal front page › AI editor band", () => {
  it("shows live activity, the shadow week and progress against each target", async () => {
    serve(live());
    const open = vi.fn();
    render(<EditorLive onOpen={open} />);
    await settle();
    expect(screen.getByText("SHADOW · day 2 of 7")).toBeTruthy();
    expect(screen.getByText("Deciding on your PC · 2 waiting")).toBeTruthy();
    expect(screen.getByText(/Never posts: publishing switch off, X untouched/)).toBeTruthy();
    expect(screen.getByText("Would post")).toBeTruthy();
    expect(screen.getByText("Coinbase files 8-K with the SEC: material agreement")).toBeTruthy();
    expect(screen.getByText(/Market move · breaking · 82% sure · Key level broke/)).toBeTruthy();
    expect(screen.getByText("62.5%")).toBeTruthy();
    expect(screen.getByText("1.2 min").className).toContain("met");
    expect(screen.getByText("3")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Full record" }));
    expect(open).toHaveBeenCalled();
  });

  it("says so when no model can decide, and hides itself when the editor is off or the payload is wrong", async () => {
    serve(live({ model: "none" }));
    render(<EditorLive />);
    await settle();
    expect(screen.getByText(/No model: waiting for your PC/)).toBeTruthy();
    cleanup();
    serve(live({ mode: "off" }));
    render(<EditorLive />);
    await settle();
    expect(screen.queryByTestId("editor-live")).toBeNull();
    cleanup();
    serve({ stories: [] });
    render(<EditorLive />);
    await settle();
    expect(screen.queryByTestId("editor-live")).toBeNull();
  });
});
