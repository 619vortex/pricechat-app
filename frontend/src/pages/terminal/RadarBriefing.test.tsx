import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BriefingView, type Briefing } from "./RadarBriefing";

/** TEST FIXTURES: a made-up briefing. */
const iso = (h: number) => new Date(Date.now() + h * 3_600_000).toISOString();
const b: Briefing = { at: iso(0), summary: ["2 real developments in 24 hours; first: Coinbase SEC probe: first primary signal", "1 findings ready to publish on your approval"],
  changed: [{ kind: "development", at: iso(-2), text: "Coinbase SEC probe: first primary signal: filing (sec)", thread: 1 }],
  accelerating: [{ narrative: 4, title: "Crypto regulation tightening", level: "medium", confidence: 0.55, momentum: "rising", state: "emerging", latest: "Coinbase SEC probe widens",
    latest_key: "story:x", first_at: iso(-48) }],
  missing: [{ thread: 2, title: "Nvidia supplier warns on chip demand", sources: ["FT", "Reuters"], first_at: iso(-6), key: "story:n", url: null, state: "developing" }],
  viral: [{ post: 7, handle: "chainsleuth", url: "https://x.com/chainsleuth/status/7", text: "Exchange BTC reserves fell 4.2% this week", kind: "news", score: 70,
    verification: "unverified", small_account: true }],
  watch: [{ kind: "catalyst", at: iso(20), text: "FOMC decision (December 8-9, 2026) with projections", official: true, source: "Federal Reserve", url: "https://www.federalreserve.gov/x" }],
  ready: [{ kind: "finding", id: 1, text: "Gold at a record", finding_kind: "record", publishable: true, waiting_for: [] },
    { kind: "finding", id: 2, text: "Bitcoin record high", finding_kind: "record", publishable: false, waiting_for: ["Hyperliquid"] }] };
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Intelligence Radar › Daily briefing", () => {
  it("answers the six questions and every line opens its evidence", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(b), { status: 200, headers: { "Content-Type": "application/json" } })));
    const onOpen = vi.fn();
    render(<BriefingView onOpen={onOpen} />);
    await settle();
    for (const q of ["What changed in the last 24 hours", "Narratives accelerating", "Stories competitors are missing", "Going viral", "Watch tomorrow", "Ready to publish (on your approval)"]) {
      expect(screen.getByText(q)).toBeTruthy();
    }
    expect(screen.getAllByText(/Coinbase SEC probe: first primary signal/).length).toBe(2);  // the summary and question 1
    fireEvent.click(screen.getByRole("button", { name: "Nvidia supplier warns on chip demand" }));
    expect(onOpen).toHaveBeenCalledWith("story:n");
    expect(screen.getByText("Sources cleared: approve it in Findings")).toBeTruthy();
    expect(screen.getByText("Waiting for: Hyperliquid")).toBeTruthy();
    expect(screen.getByText("FOMC decision (December 8-9, 2026) with projections").getAttribute("href")).toContain("federalreserve");
  });
});
