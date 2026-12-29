import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FindingsTab, type FindingsView } from "./FindingsTab";

/** TEST FIXTURES only: a fake findings API. */
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

const view = (publish: string): FindingsView => ({
  mode: { collect: "on", publish, uncleared_market_data: "paused" },
  items: [{ id: 7, kind: "unexplained", subject: "BTC", headline: "Bitcoin fell 3.1% in an hour: no confirmed catalyst identified",
    body: "Bitcoin fell 3.1% in an hour on Hyperliquid. No confirmed catalyst identified in the news we track as of 14:00 UTC.", facts: { catalyst: null },
    sources: ["hyperliquid"], origin: "ed_signal:1", cleared: true, score: 92, status: "pending", found_at: "2026-12-01T14:00:00+00:00", decided_at: null,
    decided_by: "", note: "", message_id: null, exclusive: null, preview: "" }],
  radar: [{ id: 9, kind: "radar", subject: "airdrop", headline: "Rising in the community: airdrop rumours (40 messages in 24 h, 6 the day before)", body: "",
    facts: {}, sources: ["community"], origin: "community", cleared: false, score: 0, status: "internal", found_at: "2026-12-01T13:00:00+00:00",
    decided_at: null, decided_by: "", note: "", message_id: null, exclusive: null, preview: "" }],
  counts: { pending: 1, internal: 1 }, licence: "Terms re-read 2026-11-30",
  originality: { days: 7, published: 2, settled: 2, exclusive: 1, score: 0.5, note: "Separate from the AI editor's labels.", by_kind: {},
    daily: [{ day: "2026-12-01", found: 3, published: 1, exclusive: 1, unexplained: 1 }] },
});

let calls: string[] = [];
function serve(publish: string) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${input} ${init?.body ?? ""}`);
    if (String(input).includes("/approve")) return new Response(JSON.stringify({ ok: true, message: 321 }));
    return new Response(JSON.stringify(view(publish)));
  }));
}

describe("Terminal › Findings", () => {
  it("shows the queue, the radar and the score, and approves with the edited text", async () => {
    serve("telegram");
    render(<FindingsTab />);
    await flush();
    expect(screen.getByText(/no confirmed catalyst identified$/)).toBeTruthy();
    expect(screen.getByText(/Rising in the community: airdrop rumours/)).toBeTruthy();
    expect(screen.getByText(/1 of 2 settled · 50%/)).toBeTruthy();
    expect(screen.getByText(/Paused \(Yahoo prices/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Text of finding 7"), { target: { value: "Edited text." } });
    fireEvent.click(screen.getByRole("button", { name: "Approve and post" }));
    await flush();
    expect(calls.some((c) => c.startsWith("POST") && c.includes("/terminal/findings/7/approve") && c.includes("Edited text."))).toBe(true);
  });

  it("can't approve while publishing is off", async () => {
    serve("off");
    render(<FindingsTab />);
    await flush();
    expect((screen.getByRole("button", { name: "Approve and post" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
