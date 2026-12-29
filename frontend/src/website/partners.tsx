import { useEffect, useState } from "react";
import { memberApi } from "./members";
import "./partners.css";

/** Official partners (owner, 2026-12-27): Surfshark VPN and Anti-Scam, and Hyperliquid. Every link is /api/go/<offer>, which counts the
 *  click (no IP, user agent or member kept) and sends the visitor to the partner. Shown on the home page, /vpn and the Passport.
 *  Clearly separate from Price Chat's own Vortex VPN: a partner product is never presented as ours. */
export interface PartnerOffer { slug: string; name: string; partner: string; partner_slug: string; blurb: string; link: string }
export interface PublicPartners { offers: PartnerOffer[]; disclosure: string }

const ICON: Record<string, string> = { "surfshark-vpn": "🛡", "surfshark-antiscam": "🔒", hyperliquid: "📈" };

export function usePartners(placement: string): PublicPartners | null {
  const [data, setData] = useState<PublicPartners | null>(null);
  useEffect(() => {
    let live = true;
    memberApi<PublicPartners>(`/partners/public?p=${encodeURIComponent(placement)}`).then((d) => live && setData(d)).catch(() => live && setData(null));
    return () => { live = false; };
  }, [placement]);
  return data;
}

export function PartnerCards({ offers, only }: { offers: PartnerOffer[]; only?: string[] }) {
  const list = only ? offers.filter((o) => only.includes(o.partner_slug)) : offers;
  return (
    <ul className="partner-cards">
      {list.map((o) => (
        <li key={o.slug} className="partner-card">
          <span className="partner-icon" aria-hidden="true">{ICON[o.slug] ?? "🤝"}</span>
          <div>
            <b>{o.name}</b>
            {o.blurb && <p>{o.blurb}</p>}
          </div>
          <a className="partner-go" href={o.link} rel="sponsored noopener" target="_blank">Visit {o.partner}</a>
        </li>
      ))}
    </ul>
  );
}

/** The block for public pages. `vpn`: the /vpn page version, headed so nobody mistakes Surfshark for Vortex VPN. */
export function PartnerOffers({ placement, variant = "site" }: { placement: string; variant?: "site" | "vpn" }) {
  const data = usePartners(placement);
  if (!data || !data.offers.length) return null;
  const vpn = variant === "vpn";
  const offers = vpn ? data.offers.filter((o) => o.partner_slug === "surfshark") : data.offers;
  if (!offers.length) return null;
  return (
    <section className={`partner-block${vpn ? " partner-block-vpn" : ""}`} aria-labelledby={`partners-${placement}`}>
      <p className="partner-kicker">{vpn ? "Partner offer · not part of Vortex VPN" : "Official partners"}</p>
      <h2 id={`partners-${placement}`}>{vpn ? "Surfshark, our official partner" : "Support Price Chat"}</h2>
      <p className="partner-lead">
        {vpn
          ? "Surfshark is a separate company and product. If you already pay for a VPN, consider Surfshark when your subscription ends: signing up through our link supports Price Chat."
          : "Price Chat is independently funded: we pay our team and build free tools without charging members. Using our partner links is a simple way to help."}
      </p>
      <PartnerCards offers={offers} />
      <p className="partner-disclosure">{data.disclosure}</p>
    </section>
  );
}

/** Passport: the partner links (carrying the member's own opaque token only while they chose to be thanked by name) and that choice. */
export function PassportPartners() {
  const [d, setD] = useState<{ thanks_by_name: boolean; offers: PartnerOffer[] } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    memberApi<{ thanks_by_name: boolean; offers: PartnerOffer[] }>("/members/partners").then(setD).catch(() => setD(null));
  }, []);
  if (!d || !d.offers.length) return null;
  async function toggle(on: boolean) {
    setBusy(true);
    try {
      setD(await memberApi("/members/partners/thanks", { method: "PUT", body: JSON.stringify({ on }) }));
    } catch {
      /* unchanged: the checkbox keeps its saved state */
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="pp-section partner-block" aria-labelledby="partners-passport">
      <p className="partner-kicker">Official partners</p>
      <h2 id="partners-passport">Support Price Chat</h2>
      <p className="partner-lead">We pay our team and build free tools without charging members. If you need one of these anyway, our links help keep Price Chat going.</p>
      <PartnerCards offers={d.offers} />
      <label className="partner-optin">
        <input type="checkbox" checked={d.thanks_by_name} disabled={busy} onChange={(e) => void toggle(e.target.checked)} />
        <span>Thank me by name in the Price Chat group when my partner sign-up is confirmed. Off: any thank-you stays anonymous.</span>
      </label>
      <p className="partner-disclosure">Affiliate links: Price Chat earns a commission at no extra cost to you.</p>
    </section>
  );
}
