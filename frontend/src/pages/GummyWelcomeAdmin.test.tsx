import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GummyWelcomeTab, type GummyAdmin } from "./GummyWelcomeAdmin";

/** TEST FIXTURES only: a fake GUMMY welcome admin API with made-up members, wallets and figures. */
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

const TX = "5VERv8NMvzbJMEkV8xnrLkEaWRtSz9CosKDYjCJjBRnbJLgp8uirBgmQpjKhoR4tjF3ZpRzrFmBV6UjKdiSZkQUW";
const admin = (over: Partial<GummyAdmin> = {}): GummyAdmin => ({
  mode: "preview",
  config: { amount: 100, budget: 50000, treasury: "Tre4suryWa11et1111111111111111111111111111111", min_messages: 5, min_days: 2, min_age_days: 0,
    existing_min_rank: 2, group_gap_hours: 6, group_daily_cap: 3, user_cooldown_days: 14, user_lifetime_prompts: 2, dm_cooldown_days: 30, autodelete_minutes: 30,
    auto_pay: 0, auto_pay_daily_cap: 50, hold_flags: "telegram_new,strikes" },
  activation: { activated: false, activated_at: null, activated_by: null,
    checks: [{ name: "Treasury funded", ok: false, detail: "Balance unknown" }, { name: "Mode is live", ok: true, detail: "" }] },
  treasury: { address: "Tre4suryWa11et1111111111111111111111111111111", balance: 1200, needed: 300, checked_at: "2026-12-01T10:00:00Z", error: null },
  funnel: { prompted_users: 240, prompts_group: 30, prompts_dm: 12, prompts_shadow: 5, cards: 180, clicks: 64, registered: 21, conversion_pct: 8.75,
    wallets: 9, claims: 7, approved: 2, sent: 1, rejected: 1, reserved_tokens: 300, retained_7d: 61.9, retained_30d: null,
    existing_claims: 3, new_claims: 4, optouts: 2 },
  claims: [
    { id: "11", status: "APPROVED", created_at: "2026-12-01T09:00:00Z", member: { id: "m1", username: "kiwi_ann", rank_level: 3 },
      wallet: "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin", existing_member: false, flags: ["new_account"], tx: null, explorer: null },
    { id: "12", status: "FULFILLED", created_at: "2026-11-30T09:00:00Z", member: { id: "m2", username: "bob", rank_level: 5 },
      wallet: "7xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin", existing_member: true, flags: [], tx: TX, explorer: `https://solscan.io/tx/${TX}` },
  ],
  ...over,
});

let calls: { key: string; body?: string }[] = [];
function serve(o: GummyAdmin) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${input}`;
    calls.push({ key, body: init?.body as string | undefined });
    if (key === "POST /api/gummy-welcome-admin/activate") return new Response(JSON.stringify(admin({ activation: { ...o.activation, activated: true } })), { status: 200 });
    if (key.startsWith("GET") || key.includes("/gummy-welcome-admin")) return new Response(JSON.stringify(o), { status: 200 });
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  }));
}

describe("Admin › Rank rewards › GUMMY welcome", () => {
  it("shows the read-only mode, the no-auto-send warning, treasury, checks, funnel and claims", async () => {
    serve(admin());
    const { container } = render(<GummyWelcomeTab />);
    await flush();
    expect(screen.getByText("GUMMY_WELCOME_MODE preview")).toBeTruthy();
    expect(screen.getByText(/can't be changed here/)).toBeTruthy();
    expect(screen.getByText(/never leaves it/)).toBeTruthy();
    expect(screen.getByText("Treasury funded")).toBeTruthy();
    expect(screen.getByText("1,200")).toBeTruthy();
    expect(screen.getByText("240")).toBeTruthy();
    expect(screen.getByText("conversion 8.75%")).toBeTruthy();
    expect(screen.getByText("61.9%")).toBeTruthy();
    expect(screen.getByText("30 days: –")).toBeTruthy();
    expect(screen.getByText("@kiwi_ann")).toBeTruthy();
    expect(screen.getByText("new_account")).toBeTruthy();
    expect(screen.getByText("9xQe…VFin")).toBeTruthy();
    expect(container.querySelector(`a[href="https://solscan.io/tx/${TX}"]`)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Activate" }).hasAttribute("disabled")).toBe(true);
  });

  it("Mark sent asks for the transaction signature and sends it as the reference", async () => {
    serve(admin());
    vi.stubGlobal("prompt", vi.fn(() => TX));
    render(<GummyWelcomeTab />);
    await flush();
    await act(async () => { fireEvent.click(screen.getByText("Mark sent")); });
    await flush();
    const call = calls.find((c) => c.key === "POST /api/rewards-admin/claims/11/fulfill")!;
    expect(call).toBeTruthy();
    expect(JSON.parse(call.body!)).toEqual({ note: "", reference: TX });
  });

  it("refuses something that isn't a Solana signature", async () => {
    serve(admin());
    vi.stubGlobal("prompt", vi.fn(() => "paid on tuesday"));
    render(<GummyWelcomeTab />);
    await flush();
    await act(async () => { fireEvent.click(screen.getByText("Mark sent")); });
    await flush();
    expect(calls.some((c) => c.key.includes("/fulfill"))).toBe(false);
    expect(screen.getByText(/doesn't look like a Solana transaction signature/)).toBeTruthy();
  });

  it("Activate needs ACTIVATE typed, then posts the confirmation", async () => {
    serve(admin());
    render(<GummyWelcomeTab />);
    await flush();
    fireEvent.change(screen.getByLabelText("Type ACTIVATE to confirm"), { target: { value: "ACTIVATE" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Activate" })); });
    await flush();
    const call = calls.find((c) => c.key === "POST /api/gummy-welcome-admin/activate")!;
    expect(JSON.parse(call.body!)).toEqual({ confirm: "ACTIVATE" });
    expect(screen.getByText("claims open")).toBeTruthy();
  });

  it("saves only changed settings", async () => {
    serve(admin());
    render(<GummyWelcomeTab />);
    await flush();
    fireEvent.change(screen.getByLabelText("Messages needed in the Price Chat Telegram"), { target: { value: "8" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Save" })); });
    await flush();
    const call = calls.find((c) => c.key === "PUT /api/gummy-welcome-admin/config")!;
    expect(JSON.parse(call.body!)).toEqual({ min_messages: 8 });
  });
});
