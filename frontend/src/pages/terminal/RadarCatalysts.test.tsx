import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CatalystsTab, type Catalyst } from "./RadarCatalysts";

/** TEST FIXTURES: a calendar with one official event ahead and one past event (made-up outcome). */
const iso = (h: number) => new Date(Date.now() + h * 3_600_000).toISOString();
const fomc: Catalyst = { id: 1, key: "fomc:2026-12-09", kind: "central_bank", title: "FOMC decision (December 8-9, 2026) with projections", at: iso(20),
  source: "Federal Reserve", source_url: "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", official: true,
  entities: [{ key: "inst:Fed", name: "Federal Reserve" }], narrative_ids: [3], status: "upcoming", claim_id: null,
  expectation: { narratives: ["The next Fed move"], claims: [{ id: 9, speaker: "Goldman Sachs", claim: "The Fed will cut by 25bp", status: "open" }] }, outcome: {} };
const past: Catalyst = { ...fomc, id: 2, key: "bea:gdp", kind: "economic", title: "BEA: Gross Domestic Product", at: iso(-40), source: "BEA", status: "done",
  expectation: {}, outcome: { moves_pct: { SPX: 1.2, BTC: -0.8 }, reports: [{ key: "r1", title: "GDP beats", source: "Reuters", at: iso(-39) }], expectations: [] } };
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Intelligence Radar › Catalyst Radar", () => {
  it("lists official events with their source, narratives and expectations, and what followed past ones", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ upcoming: [fomc], recent: [past], next_48h: [fomc] }),
      { status: 200, headers: { "Content-Type": "application/json" } })));
    render(<CatalystsTab />);
    await settle();
    expect(screen.getByText("FOMC decision (December 8-9, 2026) with projections")).toBeTruthy();
    expect(screen.getByText("Federal Reserve", { selector: "a" }).getAttribute("href")).toContain("federalreserve.gov");
    expect(screen.getByText("Narratives: The next Fed move")).toBeTruthy();
    expect(screen.getByText(/Expected: Goldman Sachs: “The Fed will cut by 25bp”/)).toBeTruthy();
    expect(screen.getByText(/What followed: SPX \+1.2% · BTC -0.8%/)).toBeTruthy();
  });
});
