import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GrowthCenterView, type Overview } from "./GrowthCenter";
import { sendView } from "../website/track";

/** TEST FIXTURES: made-up numbers and names. */
const days = Array.from({ length: 7 }, (_, i) => `2026-12-0${i + 1}`);
const data = (over: Partial<Overview> = {}): Overview => ({
  mode: "on", nudge_mode: "dry", welcome_mode: "off", digest_mode: "draft", period: 7, days,
  definitions: { active: "A person who posted, voted or used their Passport.", x_funnel: "X only.", youtube: "YouTube only.", website: "Website only." },
  tiles: { active_avg: 47.6, active_prev_avg: 44, passports_new: 9, passports_new_prev: 11, tg_linked: 2, joins: 52, joins_prev: null, leaves: 6, tg_new_posters: 46,
    referrals_joined: 0, referrals_qualified: 0, pred_voters_avg: 3.1, pred_votes: 22, site_visitors: 310 },
  series: { active: [40, 46, 53, 56, 50, 47, 41], tg_new_posters: [6, 7, 10, 5, 6, 9, 3] },
  tg_to_passport: { active: 143, linked: 9, rate: 6.3, eligible: 38, eligible_sample: [{ name: "Ana", active_days: 6, pending_predictor_xp: 20 }, { name: "Bo", active_days: 4, pending_predictor_xp: 0 }],
    nudged: 4, dry: 3, clicked: 2, converted: 1, click_rate: 50, convert_rate: 25, linked_new: 2 },
  retention: { cohorts: [{ week: "2026-11-16", people: 51, d1: 29.4, d7: 45.1, d30: null }, { week: "2026-11-30", people: 27, d1: 14.8, d7: null, d30: null }], d7: 43.4, d7_people: 212, d7_from: "2026-10-26", d7_to: "2026-11-22" },
  lifetime: { posters: 579, one_day: 292, one_day_share: 50.4 },
  community_funnel: { measured_from: "2026-12-04T15:00:00+00:00", joined: 52, first_post: 46, linked: 2 },
  channels: {
    x: { impressions: 8555, profile_visits: 13, link_clicks: 6, posts: 41, visit_rate: 0.2, click_rate: 0.1, followers: 57, followers_start: 56, joins: 1 },
    youtube: { views: 1730, subscribers: 44, subscribers_start: 44, joins: 7 },
    website: { visitors: 310, views: 820, signups: 5, signup_rate: 1.6, measured_from: "2026-12-04", joins: 3 },
    telegram: { members: 680, members_start: 628 },
  },
  acquisition: { joins_by_source: { youtube: 7, unattributed: 40, website: 3 }, visitors_by_source: { telegram: 140, direct: 90 }, signups_by_source: { "tg-nudge": 1 },
    links: [{ id: 1, source: "youtube", label: "YouTube", name: "pc-youtube", url: "https://t.me/+abc", where: "video descriptions", revoked: false, joins: 7, posted: 4, passport: 1 }],
    sources: { youtube: { label: "YouTube", where: "video descriptions" }, website: { label: "Website", where: "site buttons" }, other: { label: "Other", where: "" } } },
  nudges: [{ kind: "passport", name: "Ana", status: "sent", sent_at: "2026-12-05T10:00:00+00:00", deleted: true, clicked: true, converted: true, details: {}, error: "" }],
  updated_at: "2026-12-07", ...over,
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
  { key: "can_invite_users", name: "Invite users via link", why: "named links", required: true, granted: false, error: "" },
  { key: "can_pin_messages", name: "Pin messages", why: "optional", required: false, granted: false, error: "" }] };
const digest = { digest: { week: "2026-12-07", status: "draft", text: "📊 <b>Price Chat this week</b>\n\n💬 1,204 messages from 98 people &lt;script&gt;", sent_at: null, error: "" } };

describe("Admin › Growth Center", () => {
  it("leads with Telegram → Passport and keeps lifetime activity apart from retention", async () => {
    serve((p) => (p.includes("permissions") ? perms : p.includes("digest") ? digest : {}));
    render(<GrowthCenterView data={data()} reload={() => {}} period={7} setPeriod={() => {}} />);
    await settle();
    const hero = screen.getByText("Telegram members → active Passport users").closest("section")!;
    expect(within(hero).getByText("6.3%")).toBeTruthy();
    expect(within(hero).getByText(/Ana · 6 days · 20 Predictor XP waiting/)).toBeTruthy();
    expect(within(hero).getByText(/no Telegram XP is promised for the past/)).toBeTruthy();
    expect(screen.getByText("43.4%")).toBeTruthy();
    expect(screen.getByText(/lifetime: of all 579 people who ever posted, posted on one day only. Not retention./)).toBeTruthy();
    expect(screen.getAllByText("not yet").length).toBeGreaterThan(0);  // incomplete cohorts are never shown as a rate
  });

  it("converts every channel inside itself", () => {
    serve(() => ({}));
    render(<GrowthCenterView data={data()} reload={() => {}} period={7} setPeriod={() => {}} />);
    const x = screen.getByText("X @pricechat").closest("section")!;
    expect(within(x).getByText("0.2% of impressions")).toBeTruthy();
    const yt = screen.getByText("YouTube", { selector: "h2" }).closest("section")!;
    expect(within(yt).queryByText(/% of/)).toBeNull();  // YouTube reports no clicks: no rate is shown
  });

  it("shows missing permissions, creates a named link and renders the digest as text", async () => {
    serve((p) => (p.includes("permissions") ? perms : p.includes("digest") ? digest : { link: { id: 2 } }));
    const reload = vi.fn();
    render(<GrowthCenterView data={data()} reload={reload} period={7} setPeriod={() => {}} />);
    await settle();
    const card = screen.getByText("Bot permissions in @thepricechat").closest("section")!;
    expect(within(card).getByText("missing")).toBeTruthy();
    expect(within(card).getAllByText("not granted").length).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "Website" }));
    await settle();
    expect(calls).toContain("POST /api/growth-center/links");
    expect(reload).toHaveBeenCalled();
    const pre = document.querySelector(".gc-digest")!;
    expect(pre.querySelector("b")?.textContent).toBe("Price Chat this week");
    expect(pre.querySelector("script")).toBeNull();
    expect(pre.textContent).toContain("<script>");  // shown as text, never run
    fireEvent.click(screen.getByRole("button", { name: "Post this week's digest…" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, post to @thepricechat" }));
    await settle();
    expect(calls).toContain("POST /api/growth-center/digest/send");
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
