import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ReadersSection, type ReadersView } from "./ReadersSection";

/** TEST FIXTURES (made up): what /terminal/readers and /terminal/readers/import return. */
const view: ReadersView = { mode: "shadow", readings: 41,
  last: { posts: 40, kept: 1, top: [{ message_id: 268, headline: "TRUMP SAYS A TARIFF DEAL IS CLOSE", perf: 3.1, views: 3400, age_h: 50 }] },
  lessons: [{ id: 1, text: "Readers favour stories naming Trump: 3.0x the other posts' readership at equal age.", status: "shadow", applies: "ranking",
    verdict: "holds", accuracy: 0.9, retire_reason: null }],
  imports: [{ id: 5, at: "2026-12-03T12:00:00+00:00", stored: 3, problems: 0, shot: true }] };
let calls: string[] = [];
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });

describe("Terminal › AI Editor › Readers", () => {
  it("shows the lessons and checks pasted numbers before saving them", async () => {
    calls = [];
    vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? "GET"} ${input}${init?.body ? " " + String(init.body) : ""}`);
      const body = String(input).includes("/import")
        ? { preview: true, entries: [{ message_id: 268, headline: "TRUMP SAYS A TARIFF DEAL IS CLOSE", views: 3400, forwards: 12, reactions: 45, read_at: "x" }],
            problems: [{ line: "999 1 2", why: "post 999 isn't one of our News Desk channel posts" }] }
        : view;
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<ReadersSection />);
    await settle();
    expect(screen.getByText(/Readers favour stories naming Trump/)).toBeTruthy();
    expect(screen.getByText("kept (shadow)")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Post numbers"), { target: { value: "268 3.4K 12 45\n999 1 2" } });
    fireEvent.click(screen.getByText("Check"));
    await settle();
    expect(calls.some((c) => c.startsWith("POST") && c.includes("/terminal/readers/import") && c.includes('"preview":true'))).toBe(true);
    expect(screen.getByText(/Matched 1 post \(not saved yet\)/)).toBeTruthy();
    expect(screen.getByText(/post 999 isn't one of our/)).toBeTruthy();
  });

  it("survives a response without lessons", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "Content-Type": "application/json" } })));
    render(<ReadersSection />);
    await settle();
    expect(screen.getByTestId("readers-section")).toBeTruthy();
  });
});
