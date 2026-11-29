import { act, cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { InviteManagerPage } from "./InviteManager";

function serve(status: unknown) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(status), { status: 200, headers: { "Content-Type": "application/json" } })));
}
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Community › Invite Manager", () => {
  it("frames the desktop app's own interface and says when the PC is offline", async () => {
    serve({ online: false, last_seen: null, agent: {}, waiting: 0 });
    render(<MemoryRouter><InviteManagerPage /></MemoryRouter>);
    await settle();
    expect(screen.getByText("PC offline")).toBeTruthy();
    expect(screen.getByText(/isn't connected/)).toBeTruthy();
    expect(screen.getByTitle("Price Chat Invite Manager").getAttribute("src")).toBe("/invite-manager-app/index.html");
  });

  it("shows the connection when the PC is online", async () => {
    serve({ online: true, last_seen: 1_795_900_000, agent: { accounts: "6" }, waiting: 0 });
    render(<MemoryRouter><InviteManagerPage /></MemoryRouter>);
    await settle();
    expect(screen.getByText("PC connected")).toBeTruthy();
    expect(screen.getByText(/6 accounts/)).toBeTruthy();
  });
});
