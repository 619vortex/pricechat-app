import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ReconnectAdminPage, type Overview } from "./ReconnectAdmin";

/** TEST FIXTURES only: a fake Kiwi Reconnect admin API with made-up members. */
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const flush = async () => { for (let i = 0; i < 4; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };

const block = { tags: 4, settled: 3, replied: 2, replied_to_tag: 1, returned: 1, opted_out: 0, reply_rate: 66.7, return_rate: 33.3, messages_7d: 9, last_30d: 4 };
const overview = (over: Partial<Overview> = {}): Overview => ({
  mode: "shadow",
  settings: { paused: false, timezone: "Asia/Dubai", windows: "11:00-14:00,18:00-22:00", min_messages: 3, inactive_days: 14, max_inactive_days: 180,
    cooldown_days: 60, return_messages: 3 },
  today: { day: "2026-12-01", slots: ["2026-12-01T08:12:00+00:00", "2026-12-01T15:40:00+00:00"], done: { "2026-12-01#1": "drafted" } },
  stats: { live: block, shadow: { ...block, tags: 6, reply_rate: 16.7, return_rate: 0 }, optouts: 2 },
  history: [{ id: 1, user_id: 7, user_name: "Alice Smith", slot: "2026-12-01#1", mode: "shadow", status: "drafted", picked_at: "2026-12-01T08:12:00+00:00",
    message_id: null, text: '<a href="tg://user?id=7">Alice</a>, you\'ve talked about SOL here before. What\'s your read on it right now?\n\n<i>Prefer not to be tagged?</i>',
    topic: "SOL", template: "coin_read", last_message_at: "2026-11-10T10:00:00+00:00", replied_at: "2026-12-01T09:00:00+00:00", replied_to_tag: false,
    messages_7d: 3, returned: true, opted_out: false, settled: false, detail: {} }],
  optouts: [{ user_id: 9, user_name: "Bob", via: "button", at: "2026-11-30T10:00:00+00:00" }],
  ...over,
});

let calls: { key: string; body?: string }[] = [];
function serve(o: Overview) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${input}`;
    calls.push({ key, body: init?.body as string | undefined });
    if (key.includes("/reconnect/preview")) return new Response(JSON.stringify({ eligible: 12, sample: [{ user_id: 3, user_name: "Cara", messages: 8,
      last_at: "2026-11-01T00:00:00+00:00", text: '<a href="tg://user?id=3">Cara</a>, what\'s one coin you\'re watching?', topic: "markets" }] }), { status: 200 });
    if (key.startsWith("GET")) return new Response(JSON.stringify(o), { status: 200 });
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  }));
}

describe("Admin › Community › Member Reconnect", () => {
  it("shows the mode, today's slots, live against the shadow baseline, history as members see it, and opt-outs", async () => {
    serve(overview());
    render(<ReconnectAdminPage />);
    await flush();
    expect(screen.getByText("KIWI_RECONNECT_MODE shadow")).toBeTruthy();
    expect(screen.getByText(/Shadow: picks and drafts/)).toBeTruthy();
    expect(screen.getByText(/\(drafted\)/)).toBeTruthy();
    expect(screen.getByText("Tagged (live)")).toBeTruthy();
    expect(screen.getByText("Not tagged (shadow baseline)")).toBeTruthy();
    expect(screen.getByText("@Alice, you've talked about SOL here before. What's your read on it right now?")).toBeTruthy();
    expect(screen.getByText("returned")).toBeTruthy();
    expect(screen.getByText("Bob")).toBeTruthy();
  });

  it("saves settings, pauses, previews and opts a member out; never changes the mode", async () => {
    serve(overview());
    render(<ReconnectAdminPage />);
    await flush();
    fireEvent.change(screen.getByLabelText("Quiet for at least (days)"), { target: { value: "21" } });
    fireEvent.click(screen.getByText("Save"));
    await flush();
    const put = calls.find((c) => c.key === "PUT /api/reconnect/settings");
    expect(put && JSON.parse(put.body!)).toMatchObject({ inactive_days: 21, cooldown_days: 60 });
    expect(JSON.parse(put!.body!)).not.toHaveProperty("paused");
    fireEvent.click(screen.getByText("Pause"));
    await flush();
    expect(calls.some((c) => c.key === "PUT /api/reconnect/settings" && c.body === JSON.stringify({ paused: true }))).toBe(true);
    fireEvent.click(screen.getByText("Show 3 examples"));
    await flush();
    expect(screen.getByText("@Cara, what's one coin you're watching?")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Telegram user id"), { target: { value: "55a" } });
    fireEvent.click(screen.getByText("Opt out"));
    await flush();
    expect(calls.find((c) => c.key === "POST /api/reconnect/optout")?.body).toBe(JSON.stringify({ user_id: 55, opted_out: true }));
    expect(calls.every((c) => !c.key.includes("mode"))).toBe(true);
  });
});
