import { SitePage } from "./community";
import { pageHead } from "./seo";
import { useStored } from "./siteChrome";
import "./services.css";

/**
 * Kiwi Services (/services): what each service does, its free limit and an example. Everything comes from the server
 * (GET /api/kiwi/services), so a service reads "Available" here exactly when it works for everyone in Telegram.
 */
export interface PublicService { key: string; emoji: string; name: string; line: string; example: string; limit: string; open: boolean }
export interface PublicServices { services: PublicService[]; open_url: string | null }

function ServiceCard({ s }: { s: PublicService }) {
  return (
    <li className={`svc-card${s.open ? " is-open" : ""}`}>
      <p className="svc-state">{s.open ? "Available" : "Upcoming"}</p>
      <h2><span aria-hidden>{s.emoji}</span> {s.name}</h2>
      <p>{s.line}</p>
      {s.example && <p className="svc-example"><b>Try:</b> {s.example}</p>}
      {s.open && s.limit && <p className="svc-limit">Free: {s.limit}</p>}
    </li>
  );
}

export function ServicesPage() {
  const d = useStored<PublicServices>("/api/kiwi/services");
  const list = d ? [...d.services.filter((s) => s.open), ...d.services.filter((s) => !s.open)] : [];
  return (
    <SitePage {...pageHead("services")}>
      <h1 className="site-page-h">Kiwi Services</h1>
      <p className="site-body">Useful tools for Price Chat members, right inside Telegram. Your Telegram is your account. A request that fails uses none of your limit.</p>
      {d?.open_url && <p><a className="site-button is-go" href={d.open_url}>Open in Telegram</a></p>}
      {!d && <p className="site-body" role="status">Loading the services…</p>}
      <ul className="svc-grid">{list.map((s) => <ServiceCard key={s.key} s={s} />)}</ul>
      {list.length > 0 && <p className="site-body">Answers, pictures, clips and voices are made by AI and can be wrong: check anything important. Nothing here is financial advice.</p>}
    </SitePage>
  );
}
