import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { IntelRadar, type RadarData } from "./IntelRadar";

/** TEST FIXTURES: made-up radar data. */
const data = (over: Partial<RadarData> = {}): RadarData => ({
  now: new Date().toISOString(), window_h: 168, rings_h: [1, 6, 24, 168],
  sectors: [{ key: "crypto", label: "Crypto" }, { key: "stocks", label: "Stocks" }, { key: "macro", label: "Macro & rates" }, { key: "commodities", label: "Commodities" },
    { key: "geo", label: "Geopolitics" }, { key: "other", label: "Other" }],
  kinds: { story: "News", update: "Follow-up", signal: "Primary signal", finding: "Finding", community: "Community" },
  blips: [
    { id: "signal:1", kind: "signal", title: "BTC down 3.1% in 1h", at: "", age_h: 0.5, sector: "crypto", subjects: ["BTC"], weight: 0.7, r: 0.2, angle: 30, thread: true },
    { id: "event:2", kind: "story", title: "Bitcoin ETF outflows hit $1bn", at: "", age_h: 30, sector: "crypto", subjects: ["BTC"], weight: 0.6, r: 0.8, angle: 20, thread: true },
    { id: "finding:3", kind: "finding", title: "Gold at a record", at: "", age_h: 10, sector: "commodities", subjects: ["GOLD"], weight: 0.7, r: 0.6, angle: 200 },
  ],
  total: 3, counts: { signal: 1, story: 1, finding: 1 }, last_hour: 1, mode: "v0",
  threads: [{ subject: "BTC", count: 2, kinds: ["signal", "story"], first_h: 30, last_h: 0.5, span_h: 29.5, pace: "accelerating", state: "developing", score: 6,
    sector: "crypto", latest: "BTC down 3.1% in 1h", ids: ["signal:1", "event:2"] }],
  ...over,
});
function serve(d: unknown) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(d), { status: 200, headers: { "Content-Type": "application/json" } })));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Terminal › Intelligence Radar", () => {
  it("plots contacts, shows the sweep, legend and threads, and reads only", async () => {
    serve(data());
    const { container } = render(<IntelRadar />);
    await settle();
    fireEvent.click(screen.getByRole("tab", { name: "Radar" }));
    expect(screen.getByText("Intelligence")).toBeTruthy();
    expect(screen.getByText("PREVIEW · read only")).toBeTruthy();
    expect(screen.getByText(/^SCANNING/)).toBeTruthy();
    expect(container.querySelector(".rd-sweep")).toBeTruthy();
    expect(container.querySelectorAll(".rd-blip")).toHaveLength(3);
    expect(screen.getByRole("img", { name: "3 contacts in the last 7 days, 1 in the last hour" })).toBeTruthy();
    expect(screen.getByText("3 contacts this week · 1 in the last hour")).toBeTruthy();
    expect(screen.getByText("Developing")).toBeTruthy();
    expect(screen.getByText("▲ accelerating")).toBeTruthy();
    expect(screen.getByText("2 items over 30h · latest 30m ago")).toBeTruthy();
  });

  it("focusing a thread dims the other contacts; hovering a blip names it", async () => {
    serve(data());
    const { container } = render(<IntelRadar />);
    await settle();
    fireEvent.click(screen.getByRole("tab", { name: "Radar" }));
    fireEvent.click(screen.getByRole("button", { pressed: false, name: /BTC/ }));
    expect(container.querySelectorAll(".rd-blip.dim")).toHaveLength(1);
    fireEvent.mouseEnter(screen.getByRole("button", { name: /Finding: Gold at a record, 10h ago/ }));
    expect(screen.getByText(/· 10h ago · Gold at a record/)).toBeTruthy();
  });

  it("an empty week still scans", async () => {
    serve(data({ blips: [], total: 0, counts: {}, threads: [], last_hour: 0 }));
    render(<IntelRadar />);
    await settle();
    fireEvent.click(screen.getByRole("tab", { name: "Radar" }));
    expect(screen.getByText("No contacts in the last week. The radar keeps scanning.")).toBeTruthy();
    expect(screen.getByText("No subject has come back across hours yet.")).toBeTruthy();
  });

  it("keeps a blip's flash time when the data reloads", async () => {
    serve(data());
    const { container } = render(<IntelRadar />);
    await settle();
    fireEvent.click(screen.getByRole("tab", { name: "Radar" }));
    const first = (container.querySelector(".rd-dot") as SVGElement).style.animationDelay;
    await act(async () => { await new Promise((r) => setTimeout(r, 300)); });
    expect((container.querySelector(".rd-dot") as SVGElement).style.animationDelay).toBe(first);
  });
  it("is one product: the briefing first, then research, eight views, and entities from the header", async () => {
    serve(data());
    render(<IntelRadar />);
    await settle();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Briefing", "Research", "Radar", "Stories", "Signals", "Viral Radar", "Calendar & claims", "Learning"]);
    expect(screen.getByRole("tab", { name: "Briefing" }).getAttribute("aria-selected")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Explore entities" }));
    await settle();
    expect(screen.getByRole("dialog", { name: "Entities" })).toBeTruthy();
  });
});
