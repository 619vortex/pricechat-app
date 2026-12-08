import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { GummyPassportPanel, GummyProfile } from "./gummyPassport";
import { SAMPLE_GUMMY, SAMPLE_PANEL } from "./gummyPassport.sample";

afterEach(cleanup);

describe("GUMMY's official profile", () => {
  it("is labelled as an official autonomous character with his own frame", () => {
    const { container } = render(<GummyProfile p={SAMPLE_GUMMY} />);
    expect(screen.getByText(/Official character · autonomous/)).toBeTruthy();
    expect(screen.getByText(/first official autonomous character/)).toBeTruthy();
    expect(container.querySelector(".gp")?.getAttribute("data-frame")).toBe("gummy");
    expect(screen.getByText(/never on leaderboards/)).toBeTruthy();
  });

  it("shows mood, job, diary, friends, wallet and caretakers", () => {
    render(<GummyProfile p={SAMPLE_GUMMY} />);
    expect(screen.getAllByText("🍬 Hungry").length).toBeGreaterThan(0);
    expect(screen.getByText(/works as a DJ/)).toBeTruthy();
    expect(screen.getByText(/dreamt I was a stablecoin/)).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "AnnCare" })[0].getAttribute("href")).toBe("/u/AnnCare");
    expect(screen.getByText("Bo").tagName).toBe("SPAN");  // a friend without a public Passport: first name only, no link
    expect(screen.getByText("−$6.50 (−0.65%)")).toBeTruthy();
    expect(screen.getAllByText("57").length).toBeGreaterThan(0);
  });

  it("shows the welcome card only when the server sends it", () => {
    const { rerender } = render(<GummyProfile p={SAMPLE_GUMMY} />);
    expect(screen.queryByText(/Claim your Kiwi/)).toBeNull();
    rerender(<GummyProfile p={{ ...SAMPLE_GUMMY, character: { ...SAMPLE_GUMMY.character, welcome: { amount: 100, url: "/x" } } }} />);
    expect(screen.getByText(/Claim your Kiwi \+100 GUMMY/)).toBeTruthy();
  });
});

describe("the member's GUMMY panel", () => {
  it("renders the caretaker record and badges, and nothing when hidden", () => {
    const { rerender, container } = render(<GummyPassportPanel data={SAMPLE_PANEL} />);
    expect(screen.getByText(/Caretaker level 3/)).toBeTruthy();
    expect(screen.getByText(/today 4\/6/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Visit GUMMY's Passport" }).getAttribute("href")).toBe("/u/GUMMY");
    rerender(<GummyPassportPanel data={{ visible: false }} />);
    expect(container.innerHTML).toBe("");
  });
});
