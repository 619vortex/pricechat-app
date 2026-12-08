import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GrowthCenterView, type Lesson, type Overview, type SourceRow } from "./GrowthCenter";
import { sendView } from "../website/track";

/** TEST FIXTURES: made-up numbers. */
const row = (over: Partial<SourceRow>): SourceRow => ({
  source: "x", label: "X", where: "Paste it into the X profile bio.", placed: "owner", link: null,
  joins: 0, still_members: 0, posted: 0, passport: 0, active3: 0, active3_n: 0, day30: 0, day30_n: 0, ...over,
});
const lesson = (over: Partial<Lesson>): Lesson => ({
  id: 1, created_at: "2026-12-01T10:00:00+00:00", updated_at: "2026-12-07T10:00:00+00:00",
  statement: "People who join through Telegram Ads rarely stay: 5% (1 of 20) were active on 3+ days in their first 14, against 80% (16 of 20) through X.",
  action: "Change what people from Telegram Ads see first.", metric: "join_to_active3", metric_label: "share of joiners active on 3+ days in their first 14",
  segment: "tg_ads", segment_label: "Telegram Ads",
  evidence: { period: { from: "2026-10-12", to: "2026-12-07" }, groups: [{ segment: "x", label: "X", yes: 16, n: 20, rate: 80 }, { segment: "tg_ads", label: "Telegram Ads", yes: 1, n: 20, rate: 5 }], min_sample: 20 },
  status: "proposed", applied_at: null, baseline: { value: null, n: null }, after: { value: null, n: null }, verdict_due: null, verdict_at: null, ...over,
});
const data = (over: Partial<Overview> = {}): Overview => ({
  mode: "on", measurement_only: true, period: 30, measured_from: "2026-12-08T09:00:00+00:00",
  definitions: { acquired: "joins", active7: "active", tg_to_passport: "share", return7: "return", joins: "First join through this link.", still_members: "Still in.",
    posted: "Posted after joining.", active3: "3+ days of the first 14.", passport: "Linked.", day30: "Day 23-30." },
  headline: { acquired: 52, acquired_named: 12, acquired_unattributed: 40, active7: 143,
    tg_to_passport: { days: 30, posters: 346, linked: 14, rate: 4.0 }, return7: { rate: 43.5, returned: 92, people: 212, from: "2026-11-02", to: "2026-11-29" } },
  sources: [
    row({ source: "x", link: { id: 3, name: "pc-x", url: "https://t.me/+abc" }, joins: 10, still_members: 9, posted: 6, passport: 2, active3: 3, active3_n: 4, day30: 0, day30_n: 0 }),
    row({ source: "battles", label: "Market Battles", placed: "hook", where: "Ready for the Market Battles posts." }),
    row({ source: "unattributed", label: "No named link", placed: "", where: "", joins: 40, still_members: 35, posted: 20 }),
  ],
  website: { days: 30, visitors: 310, passports: 5, rate: 1.6, measured_from: "2026-12-08" },
  lessons: [lesson({}), lesson({ id: 2, status: "improved", applied_at: "2026-11-01T00:00:00+00:00", baseline: { value: 5, n: 20 }, after: { value: 40, n: 25 },
    verdict_at: "2026-12-13T00:00:00+00:00", statement: "Applied lesson." })],
  lesson_rules: { min_sample: 20, window_days: 28, z: 1.96, metrics: {} },
  ...over,
});

let calls: string[] = [];
function serve(reply: (path: string) => unknown) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${input}`);
    return new Response(JSON.stringify(reply(String(input)) ?? {}), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 50)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const perms = { chat: "@thepricechat", permissions: [
  { key: "is_admin", name: "Administrator in @thepricechat", why: "join updates", required: true, granted: true, error: "" },
  { key: "can_invite_users", name: "Invite users via link", why: "named links", required: true, granted: false, error: "" }] };

describe("Admin › Growth Center (measurement only)", () => {
  it("shows the four headline numbers with their sample sizes, and no vanity counters", async () => {
    serve(() => perms);
    render(<GrowthCenterView data={data()} reload={() => {}} period={30} setPeriod={() => {}} />);
    await settle();
    expect(screen.getByText("measurement only")).toBeTruthy();
    expect(screen.getByText("52")).toBeTruthy();
    expect(screen.getByText(/12 via named links · 40 without one/)).toBeTruthy();
    expect(screen.getByText("4%")).toBeTruthy();
    expect(screen.getByText(/14 of 346 people who posted/)).toBeTruthy();
    expect(screen.getByText(/92 of 212 first-time posters/)).toBeTruthy();
    expect(screen.queryByText(/\d[\d,]* messages/i)).toBeNull();  // no raw message totals
    expect(screen.queryByText(/people found/i)).toBeNull();
  });

  it("lists every source with its link, funnel and 'not yet' for cohorts too young, and creates links only on the button", async () => {
    serve((p) => (p.includes("permissions") ? perms : { links: [] }));
    const reload = vi.fn();
    render(<GrowthCenterView data={data()} reload={reload} period={30} setPeriod={() => {}} />);
    await settle();
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]);  // nothing is created just by opening the page
    const table = document.querySelector(".gc-sources") as HTMLElement;
    const x = within(table).getByText("X").closest("tr")!;
    expect(within(x).getByText("https://t.me/+abc")).toBeTruthy();
    expect(within(x).getByText("of 4 old enough")).toBeTruthy();
    expect(within(x).getAllByText("not yet").length).toBe(1);  // day 30: nobody old enough yet
    const battles = within(table).getByText("Market Battles").closest("tr")!;
    expect(within(battles).getByText(/ready, not wired in/)).toBeTruthy();
    expect(within(battles).getByText("no link yet")).toBeTruthy();
    expect(within(table).getByText("No named link")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Create links (1)" }));
    await settle();
    expect(calls).toContain("POST /api/growth-center/links");
    expect(reload).toHaveBeenCalled();
    const card = screen.getByText("Bot permissions in @thepricechat").closest("section")!;
    expect(within(card).getByText("missing")).toBeTruthy();
  });

  it("shows lessons with their evidence and sample sizes, and marks one applied", async () => {
    serve((p) => (p.includes("permissions") ? perms : { ok: true }));
    const reload = vi.fn();
    render(<GrowthCenterView data={data()} reload={reload} period={30} setPeriod={() => {}} />);
    await settle();
    const card = screen.getByText("Lessons", { selector: "h2" }).closest("section")!;
    expect(within(card).getByText(/1 of 20/, { selector: "p" })).toBeTruthy();
    expect(within(card).getAllByText("Telegram Ads: 1 of 20 (5%)").length).toBe(2);
    expect(within(card).getAllByText(/at least 20 people per group/).length).toBe(2);
    expect(within(card).getByText("improved")).toBeTruthy();
    expect(within(card).getByText(/Before: 5% of 20 people · after: 40% of 25 people/)).toBeTruthy();
    expect(within(card).getAllByRole("button", { name: "I applied this" }).length).toBe(1);  // only the proposed one
    fireEvent.click(within(card).getByRole("button", { name: "I applied this" }));
    await settle();
    expect(calls).toContain("POST /api/growth-center/lessons/1/applied");
    expect(reload).toHaveBeenCalled();
  });

  it("says plainly when there are no lessons yet", () => {
    serve(() => perms);
    render(<GrowthCenterView data={data({ lessons: [] })} reload={() => {}} period={30} setPeriod={() => {}} />);
    expect(screen.getByText(/at least 20 people/)).toBeTruthy();
  });
});

describe("website page views", () => {
  it("are skipped when the visitor asks not to be tracked", () => {
    const beacon = vi.fn(() => true);
    vi.stubGlobal("navigator", { ...navigator, sendBeacon: beacon, doNotTrack: "1" });
    sendView("/", "?src=yt", "");
    expect(beacon).not.toHaveBeenCalled();
    vi.stubGlobal("navigator", { ...navigator, sendBeacon: beacon, doNotTrack: "0" });
    sendView("/predictions", "?utm_source=youtube&utm_campaign=nov", "https://www.youtube.com/");
    expect(beacon).toHaveBeenCalledTimes(1);
  });
});
