import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { VortexPage, type VortexOverview } from "./VortexPage";

/** TEST FIXTURES only: a fake Vortex admin API. No real token. */
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const now = new Date().toISOString();

const overview = (online: boolean): VortexOverview => ({
  assist: { on: null, enabled: true, token_set: true, daily_public: 3, daily_ranked: 10, min_rank: 3, last_seen: now, online, pending: 0 },
  llm_pending: 1, last_24h: { checks: { answered: 2, fallback: 1 }, llm: { answered: 4, expired: 1 } },
  checks: [{ id: "j_1", kind: "assess", status: "fallback", question: "long BTC 5x", answer: "risky", created_at: now, seconds: 2 }],
  calls: [{ id: "l_1", role: "owner", tier: "fast", status: "answered", model: "qwen3:32b", tokens_in: 40, tokens_out: 6, created_at: now, seconds: 4,
    question: "What about BTC?", answer: "Range-bound." },
  { id: "l_2", role: "trader", tier: "deep", status: "expired", model: null, tokens_in: null, tokens_out: null, created_at: now, seconds: null,
    question: null, answer: null }],
});

let calls: string[] = [];
function serve(online: boolean) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${input}`;
    calls.push(key);
    if (key.endsWith("/vortex/ask")) return new Response(JSON.stringify({ id: "l_9", text: "Stay flat.", model: "qwen3:32b", tokens_in: 9, tokens_out: 3, seconds: 5 }));
    return new Response(JSON.stringify(overview(online)));
  }));
}

describe("Admin › Vortex", () => {
  it("shows status, its work and asks a question", async () => {
    serve(true);
    render(<VortexPage />);
    await flush();
    expect(screen.getByText("Online")).toBeTruthy();
    expect(screen.getByText("What about BTC?")).toBeTruthy();
    expect(screen.getByText("Committee: trader")).toBeTruthy();
    expect(screen.getByText("bot answered")).toBeTruthy();
    expect(screen.getByText(/Vortex AI trade checks/)).toBeTruthy();  // the settings and token card
    fireEvent.change(screen.getByPlaceholderText("Ask Vortex anything…"), { target: { value: "Should I long ETH?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    await flush();
    expect(screen.getByText("Stay flat.")).toBeTruthy();
    expect(calls.some((c) => c.startsWith("POST") && c.endsWith("/tradingos/admin/vortex/ask"))).toBe(true);
  });

  it("won't ask while Vortex is away", async () => {
    serve(false);
    render(<VortexPage />);
    await flush();
    expect(screen.getAllByText(/Vortex is away/).length).toBeGreaterThan(0);
    fireEvent.change(screen.getByPlaceholderText("Ask Vortex anything…"), { target: { value: "hi" } });
    expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
