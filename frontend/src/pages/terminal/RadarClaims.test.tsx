import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ClaimsTab, type Claim, type TrackRecord } from "./RadarClaims";

/** TEST FIXTURES: made-up claims (speakers and headlines are invented). */
const D = 86_400_000;
const iso = (daysFromNow: number) => new Date(Date.now() + daysFromNow * D).toISOString();
const base = (over: Partial<Claim>): Claim => ({ id: 1, kind: "prediction", speaker: "Tom Lee", speaker_key: "person:Tom Lee", claim: "Bitcoin will hit $250,000 by end of 2026",
  status: "open", label: "Open", asset: "BTC", comparator: "at_least", value: 250000, unit: "USD", deadline: iso(30), deadline_text: "by end of 2026", made_at: iso(-2),
  source: { key: "story:a", title: "Tom Lee predicts Bitcoin will hit $250,000 by end of 2026", name: "CNBC", url: "https://news.test/a", tier: 1, at: iso(-2) },
  hedged: false, extracted_by: "rules", resolved_at: null, baseline: 90000, resolution: { progress: { share_of_move: 0.4, best: 94000 } }, evidence: [], significant: true,
  finding_id: null, subject: ["Bitcoin"], ...over });
const settled = base({ id: 2, kind: "promise", speaker: "Tesla", speaker_key: "company:Tesla", claim: "Tesla plans to launch robotaxis in Q2 2027", status: "contradicted",
  label: "Did not happen as stated", asset: null, value: null, resolution: { why: "Bloomberg reported: Tesla delays robotaxi launch to 2028", by: "rules" },
  evidence: [{ item: 9, key: "story:d", title: "Tesla delays robotaxi launch to 2028", source: "Bloomberg", url: "https://news.test/d", tier: 1, at: iso(-1), role: "contradicts" }] });
const record: TrackRecord = { speaker_key: "person:Tom Lee", speaker: "Tom Lee", claims: 7, counts: { fulfilled: 3, partially_fulfilled: 1, contradicted: 1, overdue: 1, open: 1 },
  settled: 5, came_true_pct: 70, enough: true, note: null, by_kind: {}, first_at: iso(-200) };
const few: TrackRecord = { ...record, speaker_key: "company:Tesla", speaker: "Tesla", claims: 1, counts: { contradicted: 1 }, settled: 1, came_true_pct: null, enough: false,
  note: "Too few settled claims to judge (1 of 5 needed)." };

const calls: { url: string; init?: RequestInit }[] = [];
function serve() {
  calls.length = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const body = url.includes("/radar/speakers") ? { ...record, history: [base({})] } : url.includes("/radar/claims/") ? { ...base({}), status: "dismissed" }
      : { open: [base({})], overdue: [], settled: [settled], counts: { open: 1, contradicted: 1 }, records: [record, few], labels: {}, min_record: 5 };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Intelligence Radar › Claims", () => {
  it("shows open and settled claims with their source, deadline, outcome and evidence", async () => {
    serve();
    const open = vi.fn();
    render(<ClaimsTab onOpen={open} />);
    await settle();
    expect(screen.getByText("Open: waiting for the deadline")).toBeTruthy();
    expect(screen.getByText(/30 days left/)).toBeTruthy();
    expect(screen.getByText("So far: 40% of the way (best close $94,000).")).toBeTruthy();
    expect(screen.getAllByText("original")[0].getAttribute("href")).toBe("https://news.test/a");
    expect(screen.getByText("Did not happen as stated")).toBeTruthy();
    expect(screen.getByText(/Tesla delays robotaxi launch to 2028 · by the rules/)).toBeTruthy();
    expect(screen.getByText("Evidence and developments (1)")).toBeTruthy();
    expect(screen.getByText("contradicts")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "CNBC" })[0]);
    expect(open).toHaveBeenCalledWith("story:a");
    expect(screen.getByText(/An incorrect prediction is not dishonesty/)).toBeTruthy();
  });

  it("track records show a rate only with enough settled claims, and open a speaker's history", async () => {
    serve();
    render(<ClaimsTab onOpen={() => {}} />);
    await settle();
    expect(screen.getByText("70% came true")).toBeTruthy();
    expect(screen.getByText("too few to judge")).toBeTruthy();
    fireEvent.click(screen.getByText("70% came true"));
    await settle();
    const panel = screen.getByRole("dialog", { name: "Track record" });
    expect(within(panel).getByText("70%")).toBeTruthy();
    expect(within(panel).getByText(/counts outcomes, not intent/)).toBeTruthy();
    expect(calls.some((c) => c.url.includes("/terminal/radar/speakers?key=person%3ATom%20Lee"))).toBe(true);
  });

  it("the owner's call on an outcome is sent", async () => {
    serve();
    render(<ClaimsTab onOpen={() => {}} />);
    await settle();
    fireEvent.click(screen.getAllByRole("button", { name: "Not a claim" })[0]);
    await settle();
    const post = calls.find((c) => c.init?.method === "POST");
    expect(post?.url).toContain("/terminal/radar/claims/1");
    expect(JSON.parse(String(post?.init?.body))).toEqual({ status: "dismissed", note: "" });
  });
});
