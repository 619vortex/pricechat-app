import { useEffect, useState } from "react";
import { NETWORK_LABEL, site, type Network } from "./websiteData";
import { sectionStates, type HomeData } from "./websiteLogic";
import { useSession } from "./members";
import { RankKiwi } from "./RankKiwi";
import { LoginHost, openLogin } from "./emailLogin";
import { ChatBubble } from "./chatBubble";
import { useReveal } from "./motion";
import "@fontsource-variable/archivo/wdth.css";
import "./website.css";
import "./motion.css";

/**
 * The site's shared chrome: the header (one ecosystem nav: Passport, Predictions, Earn, VPN), the footer, the brand marks
 * and the stored-data hook. Its own module so every page that only needs the frame (Passport, Earn, VPN, legal...) doesn't
 * also download the home page's sections (Website.tsx re-exports all of this for older imports).
 */

// --- data --------------------------------------------------------------------------------------------

/** Stored content from the backend. The last good answer is kept in the browser, so a hiccup never empties the page. */
export function useStored<T>(path: string): T | null {
  const key = `pc-site:${path}`;
  const [data, setData] = useState<T | null>(() => {
    try {
      const cached = localStorage.getItem(key);
      return cached ? (JSON.parse(cached) as T) : null;
    } catch {
      return null;
    }
  });
  useEffect(() => {
    let alive = true;
    fetch(path, { headers: { Accept: "application/json" } })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((body: T) => {
        if (!alive) return;
        setData(body);
        try {
          localStorage.setItem(key, JSON.stringify(body));
        } catch {
          /* storage unavailable: fine */
        }
      })
      .catch(() => undefined); // keep the cached copy (or the loading state)
    return () => {
      alive = false;
    };
  }, [path, key]);
  return data;
}

/** Sections fade up once as they enter the viewport. Skipped entirely for reduced motion or old browsers. */
export { useReveal };

// --- brand -------------------------------------------------------------------------------------------

/** The one Kiwi: always the canonical asset (websiteData `site.kiwi`), only ever placed, scaled, lit or mirrored. */
export function Kiwi({ className, alt = "", eager = false }: { className?: string; alt?: string; eager?: boolean }) {
  const { src, width, height } = site.kiwi;
  return (
    <img className={className} src={src} width={width} height={height} alt={alt} decoding="async"
         loading={eager ? "eager" : "lazy"} {...(eager ? { fetchPriority: "high" as const } : {})} />
  );
}

function LogoMark({ size = 36 }: { size?: number }) {
  return (
    <span className="site-logo-mark" style={{ width: size, height: size }} aria-hidden>
      <Kiwi eager />
    </span>
  );
}

function Wordmark() {
  return (
    <span className="site-wordmark">
      PRICE <span className="site-green">CHAT</span>
    </span>
  );
}

const ICON: Record<Network, string> = {
  telegram: "M21.4 3.6 2.9 10.7c-1.3.5-1.2 1.2-.2 1.5l4.7 1.5 1.8 5.6c.2.6.4.8.9.8.4 0 .6-.2.9-.5l2.3-2.2 4.7 3.5c.9.5 1.5.2 1.7-.8l3.1-14.6c.3-1.3-.5-1.9-1.4-1.5ZM9.6 14.3l-.4 4-1.5-4.9 10.2-6.5-8.3 7.4Z",
  youtube: "M22.5 7.2a2.8 2.8 0 0 0-2-2C18.8 4.7 12 4.7 12 4.7s-6.8 0-8.5.5a2.8 2.8 0 0 0-2 2C1 8.9 1 12 1 12s0 3.1.5 4.8a2.8 2.8 0 0 0 2 2c1.7.5 8.5.5 8.5.5s6.8 0 8.5-.5a2.8 2.8 0 0 0 2-2c.5-1.7.5-4.8.5-4.8s0-3.1-.5-4.8ZM9.8 15.1V8.9l5.7 3.1-5.7 3.1Z",
  x: "M17.8 3h3.1l-6.8 7.7L22 21h-6.2l-4.9-6.4L5.3 21H2.2l7.3-8.3L1.8 3h6.4l4.4 5.8L17.8 3Zm-1.1 16.2h1.7L7.4 4.7H5.6l11.1 14.5Z",
};
export const NETWORK_ORDER: Network[] = ["youtube", "x", "telegram"];

export function Icon({ network }: { network: Network }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden className="site-icon">
      <path d={ICON[network]} />
    </svg>
  );
}

export function socials(home: HomeData | null): { network: Network; href: string }[] {
  if (!home) return [];
  return NETWORK_ORDER.flatMap((n) => (home.links[n] ? [{ network: n, href: home.links[n]! }] : []));
}

export function navLabel(key: string): string {
  return site.nav.find((n) => n.key === key)?.label ?? key;
}

// --- header ------------------------------------------------------------------------------------------

export interface EcoLink { label: string; href: string; current: boolean; menuOnly?: boolean }

/**
 * The one list of places on Price Chat, shared by the header, the phone menu and the footer, so every page links the same
 * ecosystem in the same order: Videos, Passport, Predictions, Earn (the trading terminal and the other Earn products),
 * Kiwi VPN. A link only appears once its destination is open (Predictions / Earn are switched on by the owner; Kiwi VPN is a
 * member perk, so signed-in members only) or when you are already on it.
 */
export function ecosystemLinks(home: HomeData | null, member: { username: string } | null | undefined, base = "/"): EcoLink[] {
  const path = typeof location !== "undefined" ? location.pathname : "/";
  const on = (...prefixes: string[]) => prefixes.some((p) => path === p || path.startsWith(`${p}/`));
  const states = home ? sectionStates(home) : null;
  const out: EcoLink[] = [];
  if (!states || states.latest.visible) out.push({ label: "Videos", href: `${base}#latest`, current: on("/content", "/website/content") });
  for (const n of site.nav) {
    if (n.key !== "latest" && n.key !== "about" && home?.categories.includes(n.key))
      out.push({ label: n.label, href: `/content?category=${n.key}`, current: false });
  }
  out.push({ label: "Passport", href: "/passport", current: on("/passport", "/website/profile", "/u", "/join", "/website/join") });
  if (home?.predictions || on("/predictions")) out.push({ label: "Predictions", href: "/predictions", current: on("/predictions") });
  if (home?.trading_bot || on("/earn", "/trading-bot")) out.push({ label: "Earn", href: "/earn", current: on("/earn", "/trading-bot") });
  if (member || on("/vpn")) out.push({ label: "VPN", href: "/vpn", current: on("/vpn") });
  out.push({ label: "Services", href: "/services", current: on("/services"), menuOnly: true });
  out.push({ label: "Leaderboard", href: "/leaderboard", current: on("/leaderboard", "/website/leaderboard"), menuOnly: true });
  return out;
}

export function SiteHeader({ home, base, solid = false }: { home: HomeData | null; base: string; solid?: boolean }) {
  const [open, setOpen] = useState(false);
  const [scrolled, setScrolled] = useState(solid);
  useEffect(() => {
    if (solid) return;
    const onScroll = () => {
      const s = window.scrollY > 24;
      setScrolled(s);
      document.documentElement.classList.toggle("pc-scrolled", s); // idle motion rests while the glass header is on
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [solid]);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    const toDesktop = () => window.innerWidth > 760 && setOpen(false);
    const onNav = () => setOpen(false);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", toDesktop);
    window.addEventListener("hashchange", onNav);
    window.addEventListener("popstate", onNav);
    // lock the page behind the menu: overflow alone doesn't stop iPhone Safari, so the body is pinned where it was
    const y = window.scrollY;
    const body = document.body.style;
    const prev = { position: body.position, top: body.top, left: body.left, right: body.right, width: body.width, overflow: body.overflow };
    document.documentElement.classList.add("site-menu-open");
    Object.assign(body, { position: "fixed", top: `-${y}px`, left: "0", right: "0", width: "100%", overflow: "hidden" });
    return () => {
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", toDesktop);
      window.removeEventListener("hashchange", onNav);
      window.removeEventListener("popstate", onNav);
      document.documentElement.classList.remove("site-menu-open");
      Object.assign(body, prev);
      const wanted = window.location.hash ? null : y;  // a #section link scrolls itself; otherwise back to where they were
      if (wanted !== null) window.scrollTo(0, wanted);
    };
  }, [open]);

  const member = useSession();
  const links = ecosystemLinks(home, member, base);
  const social = socials(home);
  return (
    <header className={`site-header${scrolled || open ? " is-solid" : ""}${open ? " is-open" : ""}`}>
      <div className="site-header-inner">
        <a className="site-brand" href={base || "#top"} aria-label="Price Chat home">
          <LogoMark />
          <Wordmark />
        </a>
        <nav className="site-nav" aria-label="Price Chat">
          {links.filter((l) => !l.menuOnly).map((l) => (
            <a key={l.label} href={l.href} className={`site-link${l.current ? " is-current" : ""}`} aria-current={l.current ? "page" : undefined}
               onClick={() => setOpen(false)}>
              {l.label}
            </a>
          ))}
        </nav>
        <div className="site-header-social">
          {social.map((s) => (
            <a key={s.network} href={s.href} target="_blank" rel="noopener noreferrer" aria-label={NETWORK_LABEL[s.network]} className="site-icon-link">
              <Icon network={s.network} />
            </a>
          ))}
        </div>
        <AccountLink />
        <button className="site-menu-btn" aria-label={open ? "Close menu" : "Open menu"} aria-expanded={open} aria-controls="site-menu" onClick={() => setOpen(!open && window.innerWidth <= 760)}>
          <span />
          <span />
        </button>
      </div>
      <div className="site-menu" id="site-menu" hidden={!open}>
        <nav aria-label="Menu">
          {links.map((l) => (
            <a key={l.label} href={l.href} aria-current={l.current ? "page" : undefined} onClick={() => setOpen(false)}>
              {l.label}
            </a>
          ))}
        </nav>
        {social.length > 0 && (
          <div className="site-menu-social">
            {social.map((s) => (
              <a key={s.network} href={s.href} target="_blank" rel="noopener noreferrer">
                <Icon network={s.network} />
                {NETWORK_LABEL[s.network]}
              </a>
            ))}
          </div>
        )}
      </div>
      <LoginHost />
      <ChatBubble />
    </header>
  );
}

/** LOGIN, or the signed-in member's Kiwi, name and rank (links to their Kiwi Passport). */
function AccountLink() {
  const member = useSession();
  if (member === undefined) return <span className="site-account site-account-loading" aria-hidden />;
  if (member === null)
    return (
      <a className="site-account site-login" href="/website/join" onClick={(e) => { e.preventDefault(); openLogin(); }}>
        Login
      </a>
    );
  return (
    <a className="site-account site-account-member" href="/passport" aria-label={`${member.username}, ${member.rank.name}: your Price Chat Passport`}>
      <RankKiwi art={member.rank.art} rankKey={member.rank.key} size={30} />
      {member.unread ? <span className="site-account-dot" aria-label={`${member.unread} new notifications`} /> : null}
      <span className="site-account-text">
        <span className="site-account-name">{member.username}</span>
        <span className="site-account-rank">{member.rank.name}</span>
      </span>
    </a>
  );
}

// --- footer ------------------------------------------------------------------------------------------

export function SiteFooter({ home }: { home: HomeData | null }) {
  const social = socials(home);
  const member = useSession();
  const places = ecosystemLinks(home, member);
  return (
    <footer className="site-footer">
      <div className="site-wrap site-footer-inner">
        <div className="site-brand">
          <LogoMark size={32} />
          <span>
            <Wordmark />
            <span className="site-footer-tagline">{site.tagline}</span>
          </span>
        </div>
        <nav className="site-footer-links site-footer-places" aria-label="Price Chat places">
          {places.map((l) => (
            <a key={l.label} href={l.href} className="site-link">
              {l.label}
            </a>
          ))}
        </nav>
        <nav className="site-footer-links" aria-label="Price Chat">
          {site.footer.links.map((l) => (
            <a key={l.label} href={l.href} className="site-link">
              {l.label}
            </a>
          ))}
        </nav>
        {social.length > 0 && (
          <nav className="site-footer-links site-footer-social" aria-label="Follow Price Chat">
            {social.map((s) => (
              <a key={s.network} href={s.href} target="_blank" rel="noopener noreferrer" className="site-link">
                {NETWORK_LABEL[s.network]}
              </a>
            ))}
          </nav>
        )}
        <p className="site-footer-small">
          © {new Date().getFullYear()} Price Chat. Nothing on this site is financial advice. <a className="site-link" href="/disclaimer">Disclaimer</a>
        </p>
      </div>
    </footer>
  );
}
