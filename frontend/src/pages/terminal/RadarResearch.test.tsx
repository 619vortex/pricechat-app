import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ResearchTab, type ResearchCard, type ResearchView } from "./RadarResearch";

/** TEST FIXTURES: made-up research. */
const card = (over: Partial<ResearchCard> = {}): ResearchCard => ({
  id: 1, kind: "confirm", question: "Is it confirmed? “Norse Atlantic files for bankruptcy” (Reuters, one source so far)", claim: "Norse Atlantic files for bankruptcy",
  subject: ["Norse Atlantic"], value: 64, status: "answered", verdict: "supported", confidence: "medium", opened_at: "2026-11-27T08:00:00+00:00",
  answered_at: "2026-11-27T10:00:00+00:00",
  evidence: [{ item: 9, key: "story:b", title: "Norse Atlantic halts flights after bankruptcy filing", source: "Bloomberg", tier: 1, at: "2026-11-27T09:40:00+00:00", url: null,
    role: "supports", why: "Bloomberg reports the same on the record" }],
  history: [{ title: "Norse Atlantic warns on cash", at: "2026-10-02T09:00:00+00:00", source: "FT", url: null, why: "earlier on the same subjects" }],
  log: [{ at: "2026-11-27T10:00:00+00:00", what: "answered: supported (medium confidence)" }],
  report: { answer: "Yes, on the record. Evidence: Bloomberg.", unknowns: "No primary source yet.", written_by: "rules" }, gap: { covered: false }, finding_id: null, ...over });
const view = (over: Partial<ResearchView> = {}): ResearchView => ({
  discovered_today: [{ at: "2026-11-27T10:00:00+00:00", kind: "answer", research: 1, text: "Is it confirmed? Norse Atlantic files for bankruptcy. Yes, on the record (medium confidence). No benchmark desk has covered it." }],
  investigating: [card({ id: 2, status: "investigating", verdict: "", confidence: "", question: "Is “BlackRock + Stablecoins” a real development or noise?", report: {}, evidence: [] })],
  new_discoveries: [], unanswered: [], completed: [card()], ready: [{ finding: 5, headline: "Norse Atlantic files for bankruptcy: yes, on the record", body: "", cleared: false, score: 64 }],
  rules: { min_value: 50, new_per_day: 4, open_max: 8, answer_window_days: 7, watch_days: 30 }, ...over });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });

describe("Intelligence › Research Desk", () => {
  it("shows today's discoveries, the five sections, evidence and history, and opens evidence", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(view()), { status: 200, headers: { "Content-Type": "application/json" } })));
    const opened: string[] = [];
    render(<ResearchTab onOpen={(k) => opened.push(k)} />);
    await settle();
    expect(screen.getByText("What Terminal discovered today")).toBeTruthy();
    expect(screen.getByText(/No benchmark desk has covered it\./)).toBeTruthy();
    for (const h of ["Currently investigating", "New discoveries", "Unanswered questions", "Completed research", "Findings ready for publication"]) {
      expect(screen.getByText(h)).toBeTruthy();
    }
    expect(screen.getByText("Yes · medium")).toBeTruthy();
    expect(screen.getByText("Investigating")).toBeTruthy();
    expect(screen.getByText(/Internal: a source isn't cleared/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Evidence (1) · history (1)" }));
    expect(screen.getByText(/Norse Atlantic warns on cash/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Norse Atlantic halts flights after bankruptcy filing" }));
    expect(opened).toEqual(["story:b"]);
  });

  it("says so when there is nothing yet, and survives an older server", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(view({ discovered_today: [], investigating: [], completed: [], ready: [] })), { status: 200, headers: { "Content-Type": "application/json" } })));
    render(<ResearchTab onOpen={() => {}} />);
    await settle();
    expect(screen.getByText("Nothing worth your time yet today.")).toBeTruthy();
    cleanup();
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "Not Found" }), { status: 200, headers: { "Content-Type": "application/json" } })));
    render(<ResearchTab onOpen={() => {}} />);
    await settle();
    expect(screen.getByText("The Research Desk isn't available on this server yet.")).toBeTruthy();
  });
});
