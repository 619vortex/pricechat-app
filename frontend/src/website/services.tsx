import { useEffect, useState } from "react";
import { SitePage } from "./community";
import { pageHead } from "./seo";
import "./services.css";
import { BRAND } from "../brand";

/**
 * Kiwi Services (/services): what each service does, its free limit and an example. Everything comes from the server
 * (GET /api/kiwi/services), so a service reads "Available" here exactly when it works for everyone in Telegram.
 */
export interface PublicService { key: string; emoji: string; name: string; line: string; example: string; limit: string; open: boolean; /** "" = a request starts at once */ queue?: string }
export interface PublicServices { services: PublicService[]; open_url: string | null }

function ServiceCard({ s }: { s: PublicService }) {
  return (
    <li className={`svc-card${s.open ? " is-open" : ""}`}>
      <p className="svc-state">{s.open ? "Available" : "Upcoming"}</p>
      <h2><span aria-hidden>{s.emoji}</span> {s.name}</h2>
      <p>{s.line}</p>
      {s.example && <p className="svc-example"><b>Try:</b> {s.example}</p>}
      {s.open && s.limit && <p className="svc-limit">Free: {s.limit}</p>}
      {s.open && s.key !== "vpn" && <p className="svc-queue">Queue: {s.queue || "free now"}</p>}
    </li>
  );
}

/** The list, refreshed while the page is on screen. Never cached: an old queue or an old "Available" would be wrong. */
function useServices(): { data: PublicServices | null; failed: boolean } {
  const [state, setState] = useState<{ data: PublicServices | null; failed: boolean }>({ data: null, failed: false });
  useEffect(() => {
    let alive = true;
    const load = () => {
      if (document.hidden) return;
      fetch("/api/kiwi/services", { headers: { Accept: "application/json" } })
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then((data: PublicServices) => { if (alive) setState({ data, failed: false }); })
        .catch(() => { if (alive) setState({ data: null, failed: true }); });
    };
    load();
    const t = setInterval(load, 30_000);
    document.addEventListener("visibilitychange", load);
    return () => { alive = false; clearInterval(t); document.removeEventListener("visibilitychange", load); };
  }, []);
  return state;
}

export function ServicesPage() {
  const { data: d, failed } = useServices();
  const list = d ? [...d.services.filter((s) => s.open), ...d.services.filter((s) => !s.open)] : [];
  return (
    <SitePage {...pageHead("services")}>
      <h1 className="site-page-h">{BRAND.services}</h1>
      <p className="site-body">Useful tools for Price Chat members, right inside Telegram. Your Telegram is your account. A request that fails uses none of your limit.</p>
      {d?.open_url && <p><a className="site-button is-go" href={d.open_url}>Open in Telegram</a></p>}
      {!d && <p className="site-body" role="status">{failed ? "The list can't be loaded right now. It will try again by itself." : "Loading the services…"}</p>}
      <ul className="svc-grid">{list.map((s) => <ServiceCard key={s.key} s={s} />)}</ul>
      {list.length > 0 && <p className="site-body">Answers, pictures, clips and voices are made by AI and can be wrong: check anything important. Nothing here is financial advice.</p>}
    </SitePage>
  );
}
