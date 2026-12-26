import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FirstSteps } from "./firstSteps";
import { ecosystemLinks } from "./siteChrome";
import type { Passport, XPRuleInfo } from "./members";

vi.mock("./socialButtons", () => ({ TelegramButton: ({ label }: { label: string }) => <button type="button">{label}</button> }));

const rule = (event_type: string, xp: number, daily_cap: number | null = null) =>
  ({ event_type, xp, daily_cap, enabled: true, availability: "available", label: event_type, verification_source: "x" }) as unknown as XPRuleInfo;
const RULES = [rule("website.profile_completed", 15), rule("identity.telegram_linked", 20), rule("telegram.message", 1, 50)];
const tg = (messages_total: number) => ({ username: "kiwi", messages_today: 0, eligible_today: 0, xp_today: 0, daily_cap: 50, active_days_7d: 0,
  last_verified_at: null, next: "", note: "", messages_total });
const pp = (chosen: boolean, telegram: unknown) => ({ member: { username: "Kiwi123", username_chosen: chosen }, telegram }) as unknown as Passport;

afterEach(cleanup);

describe("Start here (first steps)", () => {
  it("a Google sign-up who never connected Telegram is asked for exactly that, with the real XP", () => {
    render(<FirstSteps p={pp(true, null)} rules={RULES} />);
    expect(screen.getByText("1 / 3 done")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Connect Telegram" })).toBeTruthy();
    expect(screen.getByText("+20 XP")).toBeTruthy();
    expect(screen.queryByText(/Open the Price Chat Telegram/)).toBeNull();
  });

  it("once Telegram is connected, the next step opens the community chat (never the old @cryptopricechat)", () => {
    render(<FirstSteps p={pp(true, tg(0))} rules={RULES} />);
    const a = screen.getByRole("link", { name: "Open the Price Chat Telegram" });
    expect(a.getAttribute("href")).toBe("https://t.me/thepricechat");
    expect(screen.getByText(/\+1 XP a message, up to 50 a day/)).toBeTruthy();
    expect(screen.getByRole("button", { name: /Bring a friend/ })).toBeTruthy();
  });

  it("is gone once name, Telegram and a first message are done", () => {
    const { container } = render(<FirstSteps p={pp(true, tg(4))} rules={RULES} />);
    expect(container.textContent).toBe("");
  });
});

describe("one ecosystem nav", () => {
  it("lists Passport, Predictions, Earn and (for members) VPN in one order, Leaderboard in the menu", () => {
    const home = { predictions: true, trading_bot: true, categories: [], sections: { latest: true }, latest: [], trending: [], whats_it_worth: [],
                   originals: [], price_board: [], links: {} } as never;  // no videos yet: no Videos link
    const out = ecosystemLinks(home, { username: "kiwi" });
    expect(out.map((l) => l.label)).toEqual(["Passport", "Predictions", "Earn", "VPN", "Services", "Leaderboard"]);
    expect(out.find((l) => l.label === "Leaderboard")!.menuOnly).toBe(true);
    expect(ecosystemLinks(home, null).map((l) => l.label)).not.toContain("VPN");  // a member perk
  });
});
