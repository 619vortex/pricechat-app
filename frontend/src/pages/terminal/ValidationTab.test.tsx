import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ValidationTab, type ValidationData } from "./ValidationTab";

/** TEST FIXTURES: one real refused headline (Telegram 198) and one made-up flagged picture. */
const DATA: ValidationData = {
  candidates: { count: 12, target: 30, published: 2, flagged: 1 }, images: { count: 1, target: 10, flagged: 1 }, extraordinary_live: false, vision: "off",
  rows: [{ id: 812, title: "Saudi-led coalition intercepts Houthi missiles targeting Riyadh and south", decision: "REJECT", interest: 20, evidence: "two outlets", outlets: 2,
    virality: 61, why: "why would our audience care? a routine military update: intercepts, with nothing hit and no casualties stated",
    extraordinary: "not a discovery, a revelation or an unexpected development", extraordinary_would_publish: false, flag: "", seen_at: new Date().toISOString() }],
  image_rows: [{ platform: "telegram", ref: "301", headline: "Gold falls 3%", link: "https://t.me/x/301", library: "microsoft", credit: "Photo: X", problems: ["off-subject: the microsoft photo for a story about gold"],
    verdict: "FLAG", flag: "bad image", at: new Date().toISOString() }],
  report: null,
  feedback: { counts: { great: 1, boring: 0, wrong_image: 0, missed: 1 }, labels: { great: "Great", boring: "Boring", wrong_image: "Wrong image", missed: "Missed story" }, rows: [] },
  memory: { error: "OperationalError" },
  performance: { measured: 0, best: [], by_topic: [], by_hook: [], telegram: "not measurable", note: "No X post with metrics yet." },
  photo_gaps: [{ subject: "EQUINOR", candidates: 2, published: 1 }],
};

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Settings › Validation", () => {
  it("shows progress, every candidate's decision and reason, and flagged pictures", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(DATA), { status: 200, headers: { "Content-Type": "application/json" } })));
    render(<ValidationTab />);
    expect(await screen.findByText("12 / 30")).toBeTruthy();
    expect(screen.getByText("Shadow (judged, never published)")).toBeTruthy();
    expect(screen.getByText("Off (no paid calls)")).toBeTruthy();
    expect(screen.getByText(/routine military update/)).toBeTruthy();
    expect(screen.getByText(/off-subject: the microsoft photo/)).toBeTruthy();
    expect(screen.getByText(/report is made automatically when 30/)).toBeTruthy();
    expect(screen.getByText("1 Great · 0 Boring · 0 Wrong image · 1 Missed story")).toBeTruthy();
    expect(screen.queryByText("Story memory and X leads")).toBeNull();  // a part that failed is left out, the rest still shows
    expect(screen.getByText(/EQUINOR: 2 candidates, 1 published/)).toBeTruthy();
  });
  it("splits into Pictures (audit, library gaps) and Diagnostics (everything else)", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(DATA), { status: 200, headers: { "Content-Type": "application/json" } })));
    const pictures = render(<ValidationTab part="pictures" />);
    expect(await screen.findByText(/off-subject: the microsoft photo/)).toBeTruthy();
    expect(screen.getByText(/EQUINOR: 2 candidates, 1 published/)).toBeTruthy();
    expect(screen.queryByText("12 / 30")).toBeNull();
    expect(screen.queryByText(/routine military update/)).toBeNull();
    pictures.unmount();
    render(<ValidationTab part="diagnostics" />);
    expect(await screen.findByText("12 / 30")).toBeTruthy();
    expect(screen.getByText(/routine military update/)).toBeTruthy();
    expect(screen.queryByText(/off-subject: the microsoft photo/)).toBeNull();
    expect(screen.queryByText(/EQUINOR/)).toBeNull();
  });
});
