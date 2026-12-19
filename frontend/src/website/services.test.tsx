import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ServicesPage, type PublicServices } from "./services";

const DATA: PublicServices = { open_url: "https://t.me/some_bot?start=services_web", services: [
  { key: "video", emoji: "🎬", name: "Video", line: "Short silent clips.", example: "A red fox", limit: "1 a week", open: false },
  { key: "ai", emoji: "🧠", name: "AI Assistant", line: "Ask anything.", example: "Explain the halving", limit: "10 a day", open: true },
] };

describe("Kiwi Services page", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.stubGlobal("fetch", vi.fn(async (url: string) => String(url).includes("/api/kiwi/services")
      ? new Response(JSON.stringify(DATA), { status: 200 }) : new Response("{}", { status: 404 })));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("puts what works first, with its limit, and never gives a limit for what isn't open", async () => {
    render(<MemoryRouter><ServicesPage /></MemoryRouter>);
    await screen.findByText(/AI Assistant/);
    const cards = screen.getAllByRole("listitem").filter((e) => e.className.includes("svc-card"));
    expect(cards.map((c) => c.querySelector(".svc-state")!.textContent)).toEqual(["Available", "Upcoming"]);
    expect(cards[0].textContent).toContain("Free: 10 a day");
    expect(cards[1].textContent).not.toContain("1 a week");
    expect(screen.getByRole("link", { name: "Open in Telegram" }).getAttribute("href")).toBe(DATA.open_url);
  });
});
