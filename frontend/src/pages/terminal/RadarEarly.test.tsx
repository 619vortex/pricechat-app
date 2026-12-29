import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ClaimsTab } from "./RadarClaims";
import { EarlyTab, type EarlySignal } from "./RadarEarly";

/** TEST FIXTURES: made-up early signals and claims (headlines are invented). */
const H = 3_600_000;
const iso = (hoursFromNow: number) => new Date(Date.now() + hoursFromNow * H).toISOString();
const sig = (over: Partial<EarlySignal>): EarlySignal => ({ id: 1, kind: "theme", label: "Emerging theme", subject: [{ key: "asset:SOL", name: "Solana" }, { key: "theme:ETF", name: "ETF flows" }],
  title: "Solana + ETF flows", why: "4 items in 24 hours from 3 sources about Solana + ETF flows, against 0.1 a day over the previous 14 days; major outlets: 0",
  detected_at: iso(-30), first_at: iso(-50), strength: 0.5, metrics: {}, coverage: { majors_24h: 0, outlets: [] }, status: "watching", settled_at: null, narrative_id: null,
  evidence: [{ key: "t:1", title: "Solana ETF filing spotted by analysts", source: "The Block", tier: 2, at: iso(-50) }],
  outcome: { majors_after: 1, developments: [{ key: "t:9", title: "Solana ETF: SEC weighs filings", source: "Reuters", tier: 1, at: iso(-25) }] }, ...over });
const useful = sig({ id: 2, status: "useful", settled_at: iso(-20),
  outcome: { lead_min: 300, reasons: ["3 major outlets followed (Bloomberg, FT, Reuters)"], outlets_after: ["Bloomberg", "FT", "Reuters"], developments: [] } });
const noise = sig({ id: 3, kind: "cluster", label: "Cluster of announcements", title: "INIT", status: "noise", outcome: { reasons: ["nothing followed within 7 days"] } });
const board = { days: 30, kinds: {
  theme: { label: "Emerging theme", signals: 3, useful: 2, noise: 1, watching: 0, precision_pct: 66.7, median_lead_min: 300 },
  cluster: { label: "Cluster of announcements", signals: 1, useful: 0, noise: 1, watching: 0, precision_pct: 0, median_lead_min: null },
  community: { label: "Accelerating community discussion", signals: 0, useful: 0, noise: 0, watching: 0, precision_pct: null, median_lead_min: null },
  momentum: { label: "Change in narrative momentum", signals: 0, useful: 0, noise: 0, watching: 0, precision_pct: null, median_lead_min: null },
  all: { label: "All signals", signals: 4, useful: 2, noise: 2, watching: 1, precision_pct: 50, median_lead_min: 300 } } };

const calls: { url: string; init?: RequestInit }[] = [];
function serve(body: unknown) {
  calls.length = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(url.includes("/radar/early/") ? { ...sig({}), status: "noise" } : body), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Intelligence Radar › Early signals", () => {
  it("shows each detector's precision, the signals being watched and the settled ones with their lead", async () => {
    serve({ watching: [sig({})], settled: [useful, noise], scoreboard: board, kinds: {} });
    const open = vi.fn();
    render(<EarlyTab onOpen={open} />);
    await settle();
    expect(screen.getByText("66.7%")).toBeTruthy();
    expect(screen.getByText(/2 useful · 1 noise · 0 watching · lead 5 h/)).toBeTruthy();
    expect(screen.getByText("50%")).toBeTruthy();
    expect(screen.getByText(/Since then: 1 major-outlet report$/)).toBeTruthy();
    expect(screen.getByText("3 major outlets followed (Bloomberg, FT, Reuters) · 5 h ahead")).toBeTruthy();
    expect(screen.getByText("nothing followed within 7 days")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Solana ETF: SEC weighs filings" })[0]);
    expect(open).toHaveBeenCalledWith("t:9");
    expect(screen.getByText("Internal: early signals are never published.")).toBeTruthy();
  });

  it("the owner's verdict is sent", async () => {
    serve({ watching: [sig({})], settled: [], scoreboard: board, kinds: {} });
    render(<EarlyTab onOpen={() => {}} />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Noise" }));
    await settle();
    const post = calls.find((c) => c.init?.method === "POST");
    expect(post?.url).toContain("/terminal/radar/early/1");
    expect(JSON.parse(String(post?.init?.body))).toEqual({ status: "noise", note: "" });
  });

  it("an empty start explains what it waits for", async () => {
    serve({ watching: [], settled: [], scoreboard: board, kinds: {} });
    render(<EarlyTab onOpen={() => {}} />);
    await settle();
    expect(screen.getByText(/No early signals yet/)).toBeTruthy();
  });
});

describe("Intelligence Radar › Claims › delays", () => {
  it("a delayed claim is shown apart, with its original date and the delay, never as a failure", async () => {
    const delayed = { id: 7, kind: "promise", speaker: "Tesla", speaker_key: "company:Tesla", claim: "Tesla plans to launch robotaxis in Q2 2027", status: "delayed",
      label: "Delayed: new date being tracked", asset: null, comparator: "happens", value: null, unit: "", deadline: iso(24 * 700), deadline_text: "to 2028", made_at: iso(-40),
      source: { key: "s:1", name: "Reuters", url: "https://news.test/1" }, hedged: false, extracted_by: "rules", resolved_at: iso(-1), baseline: null,
      resolution: { why: "Bloomberg reported a delay: Tesla delays robotaxi launch to 2028", by: "rules", original_deadline: "2027-06-30T23:59:00+00:00",
        delays: [{ at: iso(-1), source: "Bloomberg", title: "Tesla delays robotaxi launch to 2028", new_deadline: "2028-12-31T23:59:00+00:00" }] },
      evidence: [], significant: true, finding_id: null, subject: [] };
    serve({ open: [], delayed: [delayed], overdue: [], settled: [], counts: { delayed: 1 }, records: [], labels: {}, min_record: 5 });
    render(<ClaimsTab onOpen={() => {}} />);
    await settle();
    expect(screen.getByText("Delayed: followed against the new date")).toBeTruthy();
    expect(screen.getByText("not a failure: still followed")).toBeTruthy();
    expect(screen.getByText(/Originally due .* · delayed 1× \(Bloomberg\)\./)).toBeTruthy();
    expect(screen.getByText(/Bloomberg reported a delay/)).toBeTruthy();
  });
});
