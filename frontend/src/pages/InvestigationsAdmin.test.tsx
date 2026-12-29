import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Newsroom } from "./NewsroomCard";
import { InvestigationsAdminPage, catalystText, chartUrl, type CaseDetail, type CaseRow, type Dashboard } from "./InvestigationsAdmin";

/** TEST FIXTURES only: a fake investigations API with made-up cases. */
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

const row = (over: Partial<CaseRow> = {}): CaseRow => ({
  id: 1, key: "release:fed:2026-12-09T19:00", origin: "calendar", question: "What did the Fed statement move?", subject: "Fed statement", asset_class: "macro",
  status: "verified", stage: "publish", planner: "deterministic", sources_queried: ["fred.series", "calc.move_history"], tool_calls: 3, evidence_count: 5,
  verified_pct: 100, catalyst: { status: "verified", title: "Federal Reserve issues FOMC statement", url: "https://www.federalreserve.gov/x.htm" },
  verdict: "", confidence: "high", score: 61, opened_at: "2026-12-17T10:00:00+00:00", concluded_at: "2026-12-17T10:01:00+00:00",
  draft: { id: 7, headline: "Two-year yield fell after the Fed", verified: true, licence: "publishable", blocked_by: [], review: "pending", has_chart: true },
  error: null, trigger: {}, ...over,
});
const lane = row({ id: 2, key: "move:BTC:2026-12-16:down", question: "Why did BTC fall?", subject: "BTC", catalyst: { status: "none confirmed", searched: ["Fed"] },
  draft: { id: 8, headline: "BTC fell", verified: true, licence: "blocked", blocked_by: ["hyperliquid"], review: "pending", has_chart: true } });
const dash = (over: Partial<Dashboard> = {}): Dashboard => ({
  now: "2026-12-17T10:05:00+00:00", mode: "shadow", counts: { verified: 2, investigating: 1 },
  sources: [{ tool: "fred.series", source_key: "fred", licence_class: "public_domain", calls: 4, ok: 4, last_at: null, last_error: null, median_ms: 120, health: "ok" },
    { tool: "ecb.fx", source_key: "ecb", licence_class: "attribution", calls: 1, ok: 0, last_at: null, last_error: "HTTP 503", median_ms: 900, health: "down" }],
  events: [row(), lane], active: [row({ id: 3, status: "investigating", question: "Why did gold jump?", draft: null })],
  tool_calls: [{ case_id: 1, case: "Fed statement", n: 2, at: "2026-12-17T10:00:30+00:00", kind: "tool", actor: "llm:qwen3.8:27b", tool: "fred.series", ok: true,
    summary: "121 observations", ms: 120 }],
  evidence: { total: 12, verified: 7 }, conclusions: [row(), lane], posts: [row(), lane],
  stages: ["observe", "detect", "investigate", "connect", "verify", "rank", "create", "publish", "learn"], publishing: "private preview: nothing is published", ...over,
});
const detail: CaseDetail = { ...row(), stages: { observe: { at: "x", note: "Fed calendar" }, publish: { at: "x", note: "preview only: would be publishable" } },
  hypotheses: [{ n: 1, text: "the release moved its markets that day", status: "supported" }], budget: { steps_max: 10 },
  steps: [{ n: 1, at: "x", kind: "tool", actor: "deterministic", tool: "fred.series", args: { series_id: "DGS2" }, ok: true, summary: "121 observations", ms: 5, tokens: 0, error: null }],
  evidence: [{ id: 11, kind: "number", role: "supports", claim: "DGS2 change", source_key: "fred", url: "https://fred.stlouisfed.org/series/DGS2", at: null,
    value: -0.05, verified: true, recomputed: -0.05, why: "", licence_class: "public_domain" }],
  drafts: [{ id: 7, headline: "Two-year yield fell after the Fed", body: "After the Fed...", x_text: "After the Federal Reserve's FOMC statement, the two-year yield fell.",
    writer: "template", verified: true, problems: [], originality: 61, band: "strong", licence: "publishable", blocked_by: [], has_chart: true, review: "pending",
    review_reason: "", numbers: [] }] };

let calls: { key: string; body?: string }[] = [];
const NEWS: Newsroom = { drafts_today: 2, left: [], waiting: [], sources: [{ key: "sec_edgar", name: "SEC EDGAR", stories: 2, cleared: true }], lanes: [{ lane: "companies", ok_at: null, fails: 1, error: "HTTP 503" }],
  posts: [{ id: 21, text: "Acme buys Bolt.\n\nSource: Acme 8-K, SEC", picture: false, url: "", publishable: true, blocked_by: [], review: "pending", reason: "", event_at: null, desk: { decision: "lead", score: 81, why: ["importance 9 of 10 in the document"] } },
    { id: 22, text: "Acme names a director.", picture: false, url: "", publishable: false, blocked_by: ["gmx"], review: "pending", reason: "", event_at: null, desk: { decision: "hold", score: 44, why: [] } }],
  memory: { verdicts: { good: 3, rejected: 1 }, agreement: 75, lessons: [{ about: "insider", type: "kind", good: 3, bad: 1, weight: 0.29 }], week: { lead: 1, run: 0, hold: 1, reject: 0 }, readers: false } };
function serve(d: Dashboard) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${input}`;
    calls.push({ key, body: init?.body as string | undefined });
    if (key.endsWith("/newsroom")) return new Response(JSON.stringify(NEWS), { status: 200 });
    if (key.includes("/cases/1")) return new Response(JSON.stringify(detail), { status: 200 });
    if (key.startsWith("GET")) return new Response(JSON.stringify(d), { status: 200 });
    return new Response(JSON.stringify({ ok: true, id: 7, review: "good", published: false }), { status: 200 });
  }));
}

describe("Admin › Intelligence › Investigations", () => {
  it("shows the live dashboard: sources and health, posts with charts and licence, active cases, tool calls, the loop stages", async () => {
    serve(dash());
    render(<InvestigationsAdminPage />);
    await flush();
    expect(screen.getByText(/private preview: nothing is published/)).toBeTruthy();
    expect(screen.getAllByText("fred.series").length).toBeGreaterThan(0);
    expect(screen.getByText("down")).toBeTruthy();
    expect(screen.getAllByText("would be publishable").length).toBeGreaterThan(0);
    expect(screen.getAllByText("blocked: hyperliquid").length).toBeGreaterThan(0);
    expect(screen.getAllByText("no confirmed catalyst").length).toBeGreaterThan(0);
    expect(screen.getByText("Why did gold jump?")).toBeTruthy();
    expect(screen.getByText("LEARN")).toBeTruthy();
    expect(screen.getAllByAltText("Chart for case 1")[0].getAttribute("src")).toBe("/api/intel/investigations/drafts/7/chart.png");
  });

  it("opens a case (timeline, evidence recompute, draft) and records review feedback only", async () => {
    serve(dash());
    render(<InvestigationsAdminPage />);
    await flush();
    fireEvent.click(screen.getAllByText("Open case 1")[0]);
    await flush();
    expect(screen.getByText("recomputed -0.05")).toBeTruthy();
    expect(screen.getByText(/preview only: would be publishable/)).toBeTruthy();
    expect(screen.getByText("the release moved its markets that day")).toBeTruthy();
    const reject = screen.getByText("Reject") as HTMLButtonElement;
    expect(reject.disabled).toBe(true);
    fireEvent.click(screen.getByText("Approve as good"));
    await flush();
    const post = calls.find((c) => c.key === "POST /api/intel/investigations/drafts/7/review");
    expect(post && JSON.parse(post.body!)).toMatchObject({ verdict: "good" });
    fireEvent.change(screen.getByLabelText("Reject reason"), { target: { value: "weak story" } });
    fireEvent.click(screen.getByText("Reject"));
    await flush();
    const posts = calls.filter((c) => c.key.startsWith("POST"));
    expect(JSON.parse(posts[posts.length - 1].body!)).toMatchObject({ verdict: "rejected", reason: "weak story" });
    expect(calls.every((c) => !c.key.startsWith("POST") || c.key.endsWith("/review"))).toBe(true);
  });

  it("refreshes every 30 seconds", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve(dash());
    render(<InvestigationsAdminPage />);
    await flush();
    const before = calls.filter((c) => c.key.endsWith("/dashboard")).length;
    await act(async () => { vi.advanceTimersByTime(30_000); });
    await flush();
    expect(calls.filter((c) => c.key.endsWith("/dashboard")).length).toBeGreaterThan(before);
  });

  it("shows the newsroom's decisions, sources and lessons, and sends a verdict as feedback", async () => {
    serve(dash());
    render(<InvestigationsAdminPage />);
    await flush();
    expect(screen.getByText("Lead, 81 of 100")).toBeTruthy();
    expect(screen.queryByText("Acme names a director.")).toBeNull();
    const no = screen.getByText("Not wanted") as HTMLButtonElement;
    expect(no.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Why story 21 is not wanted"), { target: { value: "too small" } });
    fireEvent.click(no);
    await flush();
    const sent = calls.find((c) => c.key === "POST /api/intel/investigations/drafts/21/review");
    expect(JSON.parse(sent!.body!)).toEqual({ verdict: "rejected", reason: "too small" });
    fireEvent.click(screen.getByRole("tab", { name: "Held and rejected" }));
    expect(screen.getByText("not cleared: gmx")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Live discovery" }));
    expect(screen.getByText("1 failed: HTTP 503")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Learning" }));
    expect(screen.getByText("+6 points")).toBeTruthy();
  });

  it("helpers", () => {
    expect(catalystText({ status: "verified", title: "SEC 8-K" })).toBe("verified: SEC 8-K");
    expect(catalystText({ status: "n/a" })).toBe("n/a");
    expect(chartUrl(3)).toBe("/api/intel/investigations/drafts/3/chart.png");
  });
});
