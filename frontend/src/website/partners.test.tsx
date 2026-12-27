import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PartnerOffers, PassportPartners, type PartnerOffer } from "./partners";

const OFFERS: PartnerOffer[] = [
  { slug: "surfshark-vpn", name: "Surfshark VPN", partner: "Surfshark", partner_slug: "surfshark", blurb: "A VPN.", link: "/api/go/surfshark-vpn?p=site_vpn&s=web" },
  { slug: "surfshark-antiscam", name: "Surfshark Anti-Scam", partner: "Surfshark", partner_slug: "surfshark", blurb: "Flags scam sites.", link: "/api/go/surfshark-antiscam?p=site_vpn&s=web" },
  { slug: "hyperliquid", name: "Hyperliquid", partner: "Hyperliquid", partner_slug: "hyperliquid", blurb: "Perps.", link: "/api/go/hyperliquid?p=site_vpn&s=web" },
];
const DISCLOSURE = "Affiliate links: Price Chat earns a commission at no extra cost to you.";

describe("official partners on the website", () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it("on /vpn: only Surfshark, headed as a partner offer that is not part of Vortex VPN, with tracked links and the disclosure", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ offers: OFFERS, disclosure: DISCLOSURE }), { status: 200 })));
    render(<PartnerOffers placement="site_vpn" variant="vpn" />);
    expect(await screen.findByText("Partner offer · not part of Vortex VPN")).toBeTruthy();
    const links = screen.getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual([OFFERS[0].link, OFFERS[1].link]);
    expect(links.every((a) => a.getAttribute("rel")?.includes("sponsored"))).toBe(true);
    expect(screen.getByText(DISCLOSURE)).toBeTruthy();
    expect(screen.queryByText("Hyperliquid")).toBeNull();
  });

  it("shows nothing when the partner list can't be loaded", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 503 })));
    const { container } = render(<PartnerOffers placement="site_home" />);
    await waitFor(() => expect(container.innerHTML).toBe(""));
  });
});

describe("Passport partners", () => {
  let thanks = false;
  beforeEach(() => {
    thanks = false;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/members/partners/thanks")) thanks = JSON.parse(String(init?.body)).on;
      const t = thanks ? "&t=tok_abcdefgh" : "";
      return new Response(JSON.stringify({ thanks_by_name: thanks, offers: OFFERS.map((o) => ({ ...o, link: o.link + t })) }), { status: 200 });
    }));
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it("is off by default; turning on 'thank me by name' is the member's own choice", async () => {
    render(<PassportPartners />);
    const box = (await screen.findByRole("checkbox")) as HTMLInputElement;
    expect(box.checked).toBe(false);
    expect(screen.getAllByRole("link").every((a) => !a.getAttribute("href")!.includes("&t="))).toBe(true);
    fireEvent.click(box);
    await waitFor(() => expect((screen.getByRole("checkbox") as HTMLInputElement).checked).toBe(true));
    expect(screen.getAllByRole("link").every((a) => a.getAttribute("href")!.includes("&t=tok_abcdefgh"))).toBe(true);
  });
});
