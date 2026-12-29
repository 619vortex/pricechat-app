import { useEffect, useRef, useState, type ReactNode } from "react";
import { NETWORK_LABEL, site } from "./websiteData";
import {
  displayTitle, fallbackThumb, filterArchive, formatDate, formatViews, growthChange, handleFromUrl, sectionStates, sparkPoints,
  type ArchiveFilter, type Growth, type HomeData, type Quote, type SectionKey, type WebsiteCard,
} from "./websiteLogic";
import { PAGE_HEADS } from "./seo";
import { useHead } from "./useHead";
import { memberApi, noteContentOpened, useSession } from "./members";
import { PLAN } from "./vpnConfig";
import { RankKiwi } from "./RankKiwi";
import { openLogin } from "./emailLogin";
import { Icon, NETWORK_ORDER, navLabel, SiteFooter, SiteHeader, useStored } from "./siteChrome";
import { KiwiFlight } from "./KiwiFlight";
import { PartnerOffers } from "./partners";
import { KiwiRig, useKiwiIdle } from "./KiwiRig";
import { reducedMotion, useInViewOnce, usePointerParallax, useReveal } from "./motion";

// The shared header, footer and brand pieces live in siteChrome.tsx; re-exported for older imports.
export { Icon, Kiwi, NETWORK_ORDER, SiteFooter, SiteHeader, socials, useReveal, useStored } from "./siteChrome";

/**
 * The public Price Chat website. Copy comes from websiteData.ts; everything else (videos, franchises,
 * trending topics, links, section switches) from the Price Chat backend, which syncs YouTube on its own.
 * The newest public upload is always the featured item. Sections without real data are not rendered.
 */
export function Website() {
  const home = useStored<HomeData>("/api/website/home");
  const states = home ? sectionStates(home) : null;
  const show = (k: SectionKey) => !!states?.[k].visible;
  useHead({
    ...PAGE_HEADS[""], // seo.ts (the link previews match it)
    path: site.publicPaths.home,
    siteUrl: home?.site_url ?? null,
    image: site.shareImage ?? home?.latest[0]?.thumbnail ?? null,
  });
  const root = useReveal();
  return (
    <div className="site" ref={root}>
      <SiteHeader home={home} base="" />
      <main>
        <Hero />
        {show("trending") && <TrendingStrip topics={home!.trending} />}
        {home === null || show("latest") ? <LatestSection items={home?.latest ?? null} /> : null}
        {show("whats_it_worth") && <WhatsItWorth items={home!.whats_it_worth} />}
        {show("price_board") && <PriceBoard quotes={home!.price_board} />}
        {show("originals") && <Originals items={home!.originals} />}
        {(home === null || show("story")) && <Story />}
        {show("community") && <Community links={home!.links} growth={home!.growth} />}
        <PartnerOffers placement="site_home" />
      </main>
      <SiteFooter home={home} />
    </div>
  );
}

/** "View all": every published item, newest first, filterable by format (and by category from the nav). */
export function ContentArchive() {
  const home = useStored<HomeData>("/api/website/home");
  const items = useStored<{ items: WebsiteCard[] }>("/api/website/content?limit=200")?.items ?? null;
  const params = new URLSearchParams(typeof location !== "undefined" ? location.search : "");
  const category = home?.categories.includes(params.get("category") ?? "") ? params.get("category") : null;
  const [filter, setFilter] = useState<ArchiveFilter>("all");
  const shown = items ? filterArchive(items, filter, category) : null;
  const heading = category ? navLabel(category) : "All content";
  useHead({
    title: category ? `${heading} · Price Chat` : PAGE_HEADS.content.title,
    description: PAGE_HEADS.content.description,
    path: site.publicPaths.content,
    siteUrl: home?.site_url ?? null,
    image: site.shareImage ?? items?.[0]?.thumbnail ?? null,
  });
  const root = useReveal();
  // Later formats (articles, X posts) get a tab automatically once such content exists.
  const extra = items ? [...new Set(items.map((i) => i.type))].filter((t) => t !== "short" && t !== "long_form") : [];
  const tabs: { key: ArchiveFilter; label: string }[] = [
    { key: "all", label: "All" },
    { key: "short", label: "Shorts" },
    { key: "long_form", label: "Videos" },
    ...extra.map((t) => ({ key: t as ArchiveFilter, label: items!.find((i) => i.type === t)!.type_label })),
  ];
  return (
    <div className="site" ref={root}>
      <SiteHeader home={home} base="/" solid />
      <main className="site-archive-page site-page-anim">
        <div className="site-wrap">
          <div className="site-archive-head">
            <h1 className="site-display site-h1">{heading}</h1>
            <div className="site-filters" role="tablist" aria-label="Format">
              {tabs.map((t) => (
                <button key={t.key} role="tab" aria-selected={filter === t.key} className="site-filter" onClick={() => setFilter(t.key)}>
                  {t.label}
                </button>
              ))}
            </div>
          </div>
          {shown === null ? (
            <div className="site-grid">{[0, 1, 2, 3, 4, 5].map((n) => <CardSkeleton key={n} />)}</div>
          ) : shown.length === 0 ? (
            <p className="site-empty">{filter === "long_form" ? "No long-form videos yet." : filter === "short" ? "No Shorts yet." : site.latest.empty}</p>
          ) : (
            <div className="site-grid">
              {shown.map((c) => <Card key={c.url} c={c} />)}
            </div>
          )}
        </div>
      </main>
      <SiteFooter home={home} />
    </div>
  );
}

// --- hero --------------------------------------------------------------------------------------------

function Hero() {
  const { line1, line2, accent, support } = site.hero;
  const ref = useRef<HTMLElement>(null);
  const kiwi = useRef<HTMLDivElement>(null);
  usePointerParallax(ref);
  useKiwiIdle(kiwi);
  return (
    <section className="site-hero" id="top" ref={ref} data-pause-offscreen>
      <div className="site-hero-kiwi price-glow" ref={kiwi}>
        <span className="pc-parallax">
          <span className="pc-idle-kiwi" style={{ display: "block", position: "relative" }}>
            <span className="site-hero-kiwi-shadow" aria-hidden />
            <KiwiRig variant="hero" alt="The Price Chat mascot" eager />
          </span>
        </span>
      </div>
      <h1 className="site-display site-hero-title">
        <span className="site-hero-line">
          <span className="site-hero-word site-hero-w1">{line1}</span>
        </span>
        <span className="site-hero-line">
          <span className="site-hero-word site-hero-w2">{line2}</span>{" "}
          <span className="site-hero-word site-hero-w3 site-green">{accent}</span>
        </span>
      </h1>
      <p className="site-hero-support">
        {support.map((s) => (
          <span key={s}>{s}</span>
        ))}
      </p>
      <HeroActions />
    </section>
  );
}

/** The first viewport's way in (audit UX-3): the free Passport (or your own, once signed in). */
function HeroActions() {
  const member = useSession();
  return (
    <div className="site-hero-actions">
      <a className="site-button" href={member ? "/passport" : "/join"}
         onClick={member ? undefined : (e) => { e.preventDefault(); openLogin(); }}>
        {member ? "Your Price Chat Passport" : "Get your free Price Chat Passport"}
      </a>
    </div>
  );
}

// --- trending ----------------------------------------------------------------------------------------

/** Human-approved community topics. Names only, no prices: nothing here is market data. */
function TrendingStrip({ topics }: { topics: string[] }) {
  const row = (hidden: boolean) => (
    <ul className="site-ticker-row" aria-hidden={hidden || undefined}>
      {topics.map((t) => (
        <li key={t}>{t}</li>
      ))}
    </ul>
  );
  return (
    <section className="site-ticker" aria-label="Trending in the Price Chat community">
      <span className="site-ticker-label">Trending</span>
      <div className={`site-ticker-track${topics.length > 3 ? " is-moving" : ""}`}>
        {row(false)}
        {topics.length > 3 && row(true)}
      </div>
    </section>
  );
}

// --- content cards -----------------------------------------------------------------------------------

/** YouTube thumbnails: a small 16:9 image for narrow slots, the large one where it is shown big. */
function thumbSources(c: WebsiteCard): { src: string | null; srcSet?: string } {
  const src = c.thumbnail ?? fallbackThumb(c);
  const m = src?.match(/^(https:\/\/i\.ytimg\.com\/vi\/[^/]+\/)maxresdefault\.jpg$/);
  return m ? { src, srcSet: `${m[1]}mqdefault.jpg 320w, ${src} 1280w` } : { src };
}

function Thumb({ c, sizes, eager = false }: { c: WebsiteCard; sizes: string; eager?: boolean }) {
  const initial = thumbSources(c);
  const [img, setImg] = useState(initial);
  const fallback = fallbackThumb(c);
  const fail = () => setImg((cur) => (cur.src && cur.src !== fallback && fallback ? { src: fallback } : { src: null }));
  return (
    <span className="site-thumb">
      {img.src ? (
        <img src={img.src} srcSet={img.srcSet} sizes={img.srcSet ? sizes : undefined} alt="" width={1280} height={720}
             loading={eager ? "eager" : "lazy"} decoding="async" onError={fail} {...(eager ? { fetchPriority: "high" as const } : {})} />
      ) : (
        <span className="site-thumb-empty" />
      )}
      <span className="site-play" aria-hidden>
        <svg viewBox="0 0 24 24">
          <path d="M8 5.5v13l11-6.5z" />
        </svg>
      </span>
    </span>
  );
}

function Meta({ c }: { c: WebsiteCard }) {
  const bits = [c.duration, formatDate(c.published_at)].filter(Boolean) as string[];
  const views = formatViews(c.views);
  return (
    <span className="site-meta">
      <span className="site-meta-type">{c.type_label}</span>
      {bits.map((b) => (
        <span key={b}>{b}</span>
      ))}
      {views && <span className="site-meta-views">{views}</span>}
    </span>
  );
}

/** Opens the real video on YouTube. The headline is tidied for display; the stored title is unchanged. */
function ext(c: WebsiteCard) {
  const opened = () => noteContentOpened(c.external_id);
  return /^https?:/.test(c.url) ? { target: "_blank", rel: "noopener noreferrer", onClick: opened, onAuxClick: opened } : {};
}

function Card({ c, sizes = "(max-width: 680px) 100vw, 400px" }: { c: WebsiteCard; sizes?: string }) {
  const title = displayTitle(c.title);
  return (
    <a className="site-card site-reveal" href={c.url} {...ext(c)} title={title !== c.title ? c.title : undefined}>
      <Thumb c={c} sizes={sizes} />
      <Meta c={c} />
      <span className="site-card-title">{title}</span>
    </a>
  );
}

function CardSkeleton() {
  return (
    <span className="site-card is-loading" aria-hidden>
      <span className="site-thumb">
        <span className="site-thumb-empty" />
      </span>
      <span className="site-meta">&nbsp;</span>
      <span className="site-card-title">&nbsp;</span>
    </span>
  );
}

function SectionHead({ title, children, id }: { title: ReactNode; children?: ReactNode; id?: string }) {
  return (
    <div className="site-section-head site-reveal">
      <h2 className="site-display site-h2" id={id}>
        {title}
      </h2>
      {children}
    </div>
  );
}

// --- latest ------------------------------------------------------------------------------------------

function LatestSection({ items }: { items: WebsiteCard[] | null }) {
  const [featured, ...rest] = items ?? [];
  return (
    <section className="site-section" id="latest" aria-labelledby="latest-title">
      <div className="site-wrap">
        <SectionHead title={site.latest.title} id="latest-title">
          <a className="site-more site-link" href="/content">
            {site.latest.viewAll} <span aria-hidden>→</span>
          </a>
        </SectionHead>
        {items === null ? (
          <div className="site-latest">
            <div className="site-feature is-loading" aria-hidden>
              <span className="site-thumb">
                <span className="site-thumb-empty" />
              </span>
            </div>
          </div>
        ) : (
          <div className={`site-latest${rest.length === 0 ? " is-single" : ""}`}>
            <a className="site-feature site-reveal" href={featured.url} {...ext(featured)}>
              <Thumb c={featured} sizes="(max-width: 960px) 100vw, 760px" eager />
              <span className="site-feature-text">
                <span className="site-label">New</span>
                <Meta c={featured} />
                <span className="site-feature-title">{displayTitle(featured.title)}</span>
              </span>
            </a>
            {rest.length > 0 && (
              <div className="site-latest-rest">
                {rest.map((c) => (
                  <a key={c.url} className="site-row site-reveal" href={c.url} {...ext(c)}>
                    <Thumb c={c} sizes="(max-width: 680px) 40vw, 400px" />
                    <span className="site-row-text">
                      <Meta c={c} />
                      <span className="site-card-title">{displayTitle(c.title)}</span>
                    </span>
                  </a>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

// --- what's it worth? --------------------------------------------------------------------------------

/** The franchise: one object, its price, its story. Only real content placed here in the dashboard. */
function WhatsItWorth({ items }: { items: WebsiteCard[] }) {
  const [lead, ...more] = items;
  return (
    <section className="site-section site-worth" id="whats-it-worth" aria-labelledby="worth-title">
      <div className="site-wrap">
        <a className="site-worth-lead site-reveal" href={lead.url} {...ext(lead)}>
          <Thumb c={lead} sizes="(max-width: 960px) 100vw, 700px" />
          <span className="site-worth-text">
            <span className="site-label">A Price Chat series</span>
            <h2 className="site-display site-worth-title" id="worth-title">
              {site.whatsItWorth.title}
            </h2>
            <span className="site-worth-subject">{displayTitle(lead.title)}</span>
            <Meta c={lead} />
            <span className="site-more site-link">
              Watch the story <span aria-hidden>→</span>
            </span>
          </span>
        </a>
        {more.length > 0 && (
          <div className="site-grid site-grid-3">
            {more.map((c) => <Card key={c.url} c={c} />)}
          </div>
        )}
      </div>
    </section>
  );
}

// --- price board -------------------------------------------------------------------------------------

/**
 * The Price Board. Renders only real quotes from /api/website/home (backend: price_board_quotes, the
 * market-data integration boundary). With no source connected the list is empty and this never renders.
 */
function PriceBoard({ quotes }: { quotes: Quote[] }) {
  const asOf = quotes.map((q) => q.as_of).sort().at(-1);
  return (
    <section className="site-section" id="price-board" aria-labelledby="board-title">
      <div className="site-wrap">
        <SectionHead title={site.priceBoard.title} id="board-title">
          {asOf && <span className="site-note">As of {new Date(asOf).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}</span>}
        </SectionHead>
        <ul className="site-board site-reveal">
          {quotes.map((q) => (
            <li key={q.symbol}>
              <span className="site-board-symbol">{q.symbol}</span>
              <span className="site-board-name">{q.name}</span>
              <span className="site-board-price">{q.price.toLocaleString("en-US", { style: "currency", currency: q.currency, maximumFractionDigits: 2 })}</span>
              {q.change_24h_pct != null && (
                <span className={`site-board-change ${q.change_24h_pct >= 0 ? "is-up" : "is-down"}`}>
                  {q.change_24h_pct >= 0 ? "+" : ""}
                  {q.change_24h_pct.toFixed(2)}%
                </span>
              )}
            </li>
          ))}
        </ul>
        <p className="site-note">Source: {[...new Set(quotes.map((q) => q.source))].join(", ")}. Not financial advice.</p>
      </div>
    </section>
  );
}

// --- originals ---------------------------------------------------------------------------------------

function Originals({ items }: { items: WebsiteCard[] }) {
  return (
    <section className="site-section" id="originals" aria-labelledby="originals-title">
      <div className="site-wrap">
        <SectionHead title={site.originals.title} id="originals-title">
          <span className="site-note">{site.originals.intro}</span>
        </SectionHead>
        <ol className="site-originals">
          {items.map((c, i) => (
            <li key={c.url} className="site-reveal">
              <a href={c.url} {...ext(c)}>
                <span className="site-originals-n">{String(i + 1).padStart(2, "0")}</span>
                <span className="site-originals-text">
                  <span className="site-originals-title">{displayTitle(c.title)}</span>
                  <Meta c={c} />
                </span>
                <Thumb c={c} sizes="(max-width: 680px) 100vw, 320px" />
              </a>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

// --- community ---------------------------------------------------------------------------------------

function Community({ links, growth }: { links: HomeData["links"]; growth?: HomeData["growth"] }) {
  const { title, lines } = site.community;
  const available = NETWORK_ORDER.filter((n) => links[n]);
  const member = useSession();
  const list = useRef<HTMLUListElement>(null);
  const seen = useInViewOnce(list, 0.4);
  return (
    <section className="site-section site-community" id="community" aria-labelledby="community-title">
      <div className="site-wrap site-community-inner site-reveal">
        <div>
          <h2 className="site-display site-h1" id="community-title">
            <span>{title[0]}</span>
            <span className="site-green">{title[1]}</span>
          </h2>
          <p className="site-community-lines">
            {lines.map((l) => (
              <span key={l}>{l}</span>
            ))}
          </p>
        </div>
        <ul className={`site-join${seen ? " is-seen" : ""}`} ref={list}>
          {available.map((n) => (
            <li key={n}>
              <a href={links[n]!} target="_blank" rel="noopener noreferrer" className={`site-join-${n}`}>
                <Icon network={n} />
                <span className="site-join-name">
                  <span className="site-join-title">
                    <span>{NETWORK_LABEL[n]}</span>
                    {handleFromUrl(links[n]) && <span className="site-join-handle">{handleFromUrl(links[n])}</span>}
                  </span>
                  {growth?.[n] && <JoinStat g={growth[n]!} seen={seen} />}
                </span>
                {growth?.[n] && <Spark g={growth[n]!} />}
                <span className="site-join-arrow" aria-hidden>
                  ↗
                </span>
              </a>
            </li>
          ))}
        </ul>
      </div>
      <JoinCta signedIn={!!member} />
      <VpnPerk />
    </section>
  );
}

const VPN_POINTS: [string, string][] = [
  ["Your address stays hidden", "Sites see our server's address instead of yours."],
  ["We don't keep a history of the sites you visit", "Our privacy page names who resolves your DNS and lists what we do keep."],
];

/** What GET /members/vpn/public says: billing (the price) is only sent while payments are really open. */
export interface VpnPublic { enabled: boolean; payments?: boolean; trial?: boolean; free?: boolean; billing?: { price_usd: number; period_days: number } | null }

/** The offer point follows the live settings (audit UX-6): a price only while it can actually be paid. null = not loaded (no price either). */
export function vpnOffer(v: VpnPublic | null): [string, string] {
  const trial = `${PLAN.trial_days}-day free trial`;
  if (!v) return [trial, "No payment details needed. Free for Royal and above."];
  if (v.free) return ["Free for members", "Sign in with your Price Chat Passport and add a device. Nothing to pay."];
  if (v.payments && v.billing) return [v.trial ? trial : "Paid plan", `${v.trial ? "Then " : ""}$${v.billing.price_usd} for ${v.billing.period_days} days, renewed by hand. Free for Royal and above.`];
  if (v.enabled && v.trial) return [trial, "No payment details needed. The paid plan isn't open yet. Free for Royal and above."];
  return ["Opening soon", "Vortex VPN isn't open to new members yet. Free for Royal and above."];
}

/** A member perk, sold briefly next to the sign-up: Kiwi VPN's three selling points and a link to /vpn. */
function VpnPerk() {
  const [live, setLive] = useState<VpnPublic | null>(null);
  useEffect(() => {
    let on = true;
    memberApi<VpnPublic>("/members/vpn/public").then((v) => { if (on) setLive(v); }, () => {});
    return () => { on = false; };
  }, []);
  const points = [...VPN_POINTS, vpnOffer(live)];
  return (
    <div className="site-wrap">
      <aside className="site-vpnperk site-reveal" aria-labelledby="vpnperk-title">
        <div className="site-vpnperk-head">
          <p className="site-eyebrow">Member perk</p>
          <h3 className="site-display" id="vpnperk-title"><span aria-hidden>🛡️ </span>Vortex VPN</h3>
        </div>
        <ul className="site-vpnperk-points">
          {points.map(([title, line]) => <li key={title}><b>{title}</b><span>{line}</span></li>)}
        </ul>
        <a className="site-more site-link" href="/vpn">Get Vortex VPN <span aria-hidden>→</span></a>
      </aside>
    </div>
  );
}

/** "1,051 members  +1.1% ↗ since 4 Oct": the real count (counts up once when the rows come into view) and its change. */
function JoinStat({ g, seen }: { g: Growth; seen: boolean }) {
  const shown = useRiseTo(g.count, seen);
  const ch = growthChange(g);
  const up = ch && ch.abs > 0, down = ch && ch.abs < 0;
  const since = new Date(`${g.tracking_since}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  const unit = g.count === 1 ? g.unit.replace(/s$/, "") : g.unit;
  return (
    <span className="site-join-stat">
      <span className="site-join-count" aria-label={`${g.count.toLocaleString("en-GB")} ${unit}`}>
        <strong aria-hidden>{shown.toLocaleString("en-GB")}</strong> <span aria-hidden>{unit}</span>
      </span>
      {ch ? (
        <span className={`site-join-change${up ? " is-up" : down ? " is-down" : ""}`}
              title={ch.label === "7d" ? "Change over the last 7 days" : `Change since Price Chat started tracking (${since})`}>
          {up ? "+" : down ? "−" : "±"}{ch.pct !== null ? `${Math.abs(ch.pct).toLocaleString("en-GB")}%` : Math.abs(ch.abs).toLocaleString("en-GB")}
          {up ? " ↗" : down ? " ↘" : ""} <span className="site-join-period">{ch.label}</span>
        </span>
      ) : (
        <span className="site-join-change site-join-period">tracking since {since}</span>
      )}
    </span>
  );
}

/** The real daily history as a bare line (no axes, labels or box). One snapshot so far: just a dot. */
function Spark({ g }: { g: Growth }) {
  const W = 120, H = 28;
  const pts = sparkPoints(g.history, W, H);
  return (
    <svg className="site-join-spark" viewBox={`0 0 ${W} ${H}`} aria-hidden preserveAspectRatio="none">
      {pts.length ? (
        <>
          <path d={`M${pts.map(([x, y]) => `${x} ${y}`).join(" L")}`} pathLength={100} />
          <circle cx={pts[pts.length - 1][0]} cy={pts[pts.length - 1][1]} r={2.2} />
        </>
      ) : (
        <circle className="is-first" cx={W - 3} cy={H / 2} r={2.2} />
      )}
    </svg>
  );
}

/** Counts up to `value` (from ~85% of it, ~0.7s) the first time `go` turns true. Reduced motion: just the value. */
function useRiseTo(value: number, go: boolean): number {
  const [shown, setShown] = useState(value);
  const done = useRef(false);
  useEffect(() => {
    if (!go || done.current) {
      if (done.current) setShown(value);
      return;
    }
    done.current = true;
    if (reducedMotion() || typeof requestAnimationFrame === "undefined" || value < 5) return setShown(value);
    const from = Math.floor(value * 0.85);
    let raf = 0, t0: number | null = null, finished = false;
    const tick = (t: number) => {
      t0 ??= t;
      const k = Math.min(1, (t - t0) / 700);
      setShown(Math.round(from + (value - from) * (1 - Math.pow(1 - k, 3))));
      if (k < 1) raf = requestAnimationFrame(tick);
      else finished = true;
    };
    raf = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(raf);
      if (!finished) done.current = false; // interrupted (e.g. a dev double-run): run it again next time
    };
  }, [go, value]);
  return shown;
}

const LADDER: { key: string; name: string; size: number; art: import("./members").RankArt }[] = [
  { key: "egg", name: "The Egg", size: 54, art: { treatment: "egg", overlay: null, placeholder: null, slot: null } },
  { key: "warrior", name: "Warrior", size: 62, art: { treatment: "none", overlay: null, placeholder: null, slot: null } },
  { key: "royal", name: "Royal", size: 70, art: { treatment: "none", overlay: null, placeholder: null, slot: null } },
  { key: "mythic", name: "Mythic", size: 80, art: { treatment: "mythic", overlay: null, placeholder: null, slot: null } },
];

/** The community sign-up: one identity, verified participation, a Kiwi that grows with you. */
function JoinCta({ signedIn }: { signedIn: boolean }) {
  const { joinTitle, joinLines, joinCta, joinNote } = site.community;
  return (
    <div className="site-wrap">
      <div className="site-joincta site-reveal">
        <ol className="site-joincta-ladder" aria-label="Price Chat ranks, from The Egg to Mythic">
          {LADDER.map((r) => (
            <li key={r.key}>
              <RankKiwi art={r.art} rankKey={r.key} size={r.size} />
              <span>{r.name}</span>
            </li>
          ))}
        </ol>
        <div className="site-joincta-text">
          <h3 className="site-display">{joinTitle}</h3>
          <p>
            {joinLines.map((l) => (
              <span key={l}>{l}</span>
            ))}
          </p>
          {!signedIn && <p className="site-joincta-note">{joinNote}</p>}
        </div>
        <div className="site-joincta-actions">
          <a className="site-button" href={signedIn ? "/passport" : "/website/join"}
             onClick={signedIn ? undefined : (e) => { e.preventDefault(); openLogin(); }}>
            {signedIn ? "Your Price Chat Passport" : joinCta}
          </a>
          <a className="site-more site-link" href="/leaderboard">
            Leaderboard <span aria-hidden>→</span>
          </a>
        </div>
      </div>
    </div>
  );
}

// --- story -------------------------------------------------------------------------------------------

/** The brand's first chapter: where we came from. */
function Story() {
  const { eyebrow, title, lead, paragraphs } = site.story;
  const head = useRef<HTMLDivElement>(null);
  const playing = useInViewOnce(head, 0.6);
  return (
    <section className={`site-section site-story${playing ? " is-playing" : ""}`} id="story" aria-labelledby="story-title" data-pause-offscreen>
      <div className="site-wrap" ref={head}>
        <p className="site-eyebrow">{eyebrow}</p>
        <h2 className="site-display site-story-title" id="story-title">
          <span className="site-story-line">{title[0]}</span>
          <span className="site-story-line site-green">{title[1]}</span>
        </h2>
      </div>
      {/* Past → future: a dark scene, Kiwi on the horizon; the Price Line extends toward a distant green light.
          Now and then the Kiwi tries to fly toward it (KiwiFlight). */}
      <div className="site-wrap">
        <div className="site-horizon" aria-hidden>
          <span className="site-horizon-light" />
          <span className="site-horizon-line price-line" />
          <KiwiFlight />
        </div>
      </div>
      <div className="site-wrap">
        <div className="site-chapter site-story-copy">
          <div className="site-chapter-lead">
            {lead.map((p) => (
              <p key={p} className="site-lead">{p}</p>
            ))}
          </div>
          <div className="site-chapter-body">
            {paragraphs.map((p) => (
              <p key={p} className="site-body">
                {p}
              </p>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
