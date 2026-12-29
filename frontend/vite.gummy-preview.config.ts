import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

/**
 * Standalone preview of /earn/gummy (npm run build:gummy-preview) for the owner: one self-contained
 * dist-gummy-preview/index.html (script and styles inlined, relative paths) that opens straight from the folder.
 *
 * It shows a REAL DEX Screener snapshot, never invented figures: set GUMMY_SNAPSHOT_DIR to a folder with
 *   latest.json    the raw DEX Screener response for the mint (an array of pairs)
 *   samples.jsonl  one line per reading: [unix, price, {buys, sells} last hour, volume last hour]
 * The pairs are turned into the page's figures exactly as backend/app/earn/gummy_market.py summarise() does.
 */

const MINT = "H7bTHGb5Cvo5fGe5jBDNDPUv8KykQnzyZA3qZ8sH7yxw";
const LINKS = { website: "https://gummyonsol.com/", x: "https://x.com/gummyonsolana", telegram: "https://t.me/thegummyonsolana",
  dexscreener: `https://dexscreener.com/solana/${MINT}` };

type Pair = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

const num = (v: unknown): number | null => {
  if (v === null || v === undefined || v === "") return null;
  const f = Number(v);
  return Number.isNaN(f) ? null : f;
};

/** A port of gummy_market.summarise(). */
function summarise(all: Pair[]) {
  const pairs = (all || []).filter((p) => String(p?.baseToken?.address) === MINT);
  if (!pairs.length) return null;
  const main = pairs.reduce((a, b) => ((num(b?.liquidity?.usd) || 0) > (num(a?.liquidity?.usd) || 0) ? b : a));
  const total = (get: (p: Pair) => number | null) => {
    const vals = pairs.map(get).filter((v): v is number => v !== null);
    return vals.length ? vals.reduce((a, b) => a + b, 0) : null;
  };
  const tx = (w: string, side: string) => {
    const vals = pairs.map((p) => p?.txns?.[w]?.[side]).filter((v) => typeof v === "number").map((v: number) => Math.trunc(v));
    return vals.length ? vals.reduce((a: number, b: number) => a + b, 0) : null;
  };
  const buys1h = tx("h1", "buys"), sells1h = tx("h1", "sells");
  return {
    price_usd: num(main.priceUsd),
    market_cap_usd: num(main.marketCap) || num(main.fdv),
    liquidity_usd: total((p) => num(p?.liquidity?.usd)),
    volume_24h_usd: total((p) => num(p?.volume?.h24)),
    volume_1h_usd: total((p) => num(p?.volume?.h1)),
    change_24h_pct: num(main?.priceChange?.h24),
    buys_24h: tx("h24", "buys"), sells_24h: tx("h24", "sells"),
    buys_1h: buys1h, sells_1h: sells1h,
    trades_1h: buys1h !== null || sells1h !== null ? (buys1h || 0) + (sells1h || 0) : null,
    pairs: pairs.length, main_pair: String(main.pairAddress || ""), dex: String(main.dexId || ""),
    holders: null,
  };
}

const moodOf = (n: number | null) => ((n ?? 0) >= 40 ? "partying" : (n ?? 0) >= 12 ? "awake" : (n ?? 0) >= 3 ? "stirring" : "asleep");

function snapshot() {
  const dir = process.env.GUMMY_SNAPSHOT_DIR;
  if (!dir) throw new Error("Set GUMMY_SNAPSHOT_DIR to the folder with latest.json and samples.jsonl (a real DEX Screener snapshot).");
  const file = join(dir, "latest.json");
  const captured = statSync(file).mtime;
  const market = summarise(JSON.parse(readFileSync(file, "utf8")));
  // our own samples, kept like the backend's record(): one point at most every 55 s
  const chart: [number, number][] = [];
  for (const line of readFileSync(join(dir, "samples.jsonl"), "utf8").split(/\r?\n/)) {
    if (!line.trim()) continue;
    const [t, price] = JSON.parse(line) as [number, number];
    if (typeof t !== "number" || typeof price !== "number") continue;
    if (!chart.length || t - chart[chart.length - 1][0] >= 55) chart.push([Math.trunc(t), price]);
  }
  return {
    captured_at: captured.toISOString(),
    state: {
      token: { symbol: "GUMMY", name: "GUMMY", chain: "Solana", mint: MINT, links: LINKS },
      market: market ? { ...market, updated_at: captured.toISOString(), stale: false } : null,
      mood: market ? moodOf(market.trades_1h) : null,
      chart,
      source: { name: "DEX Screener", url: LINKS.dexscreener },
    },
  };
}

const esc = (s: string) => s.replace(/[.*+?^$()|[\]\{}]/g, "\$&");

/** Inline the entry script and the CSS into index.html, so the folder holds one file that works from file://. */
function inlineIntoHtml(): Plugin {
  return {
    name: "gummy-preview-inline",
    enforce: "post",
    generateBundle(_options, bundle) {
      const html = bundle["gummy-preview.html"];
      if (!html || html.type !== "asset") return;
      let page = String(html.source);
      const scripts: string[] = [];
      for (const [name, file] of Object.entries(bundle)) {
        if (file.type === "chunk" && file.isEntry) {
          page = page.replace(new RegExp(`<script[^>]*src="[^"]*${esc(name)}"[^>]*></script>`), "");
          scripts.push(`<script type="module">${file.code.replace(/<\/script/gi, "<\/script")}</script>`);
          delete bundle[name];
        } else if (file.type === "asset" && name.endsWith(".css")) {
          page = page.replace(new RegExp(`<link[^>]*href="[^"]*${esc(name)}"[^>]*>`), () => `<style>${String(file.source)}</style>`);
          delete bundle[name];
        }
      }
      html.source = page.replace("</body>", () => `${scripts.join("\n")}\n</body>`); // after #root exists
      html.fileName = "index.html";
    },
  };
}

export default defineConfig(({ command }) => ({
  plugins: [react(), inlineIntoHtml()],
  base: "./",
  publicDir: false, // the site's public/ files don't belong in the preview folder
  define: command === "build" ? { __GUMMY_SNAPSHOT__: JSON.stringify(snapshot()) } : {},
  build: {
    outDir: "dist-gummy-preview",
    emptyOutDir: true,
    assetsInlineLimit: 100_000_000,
    cssCodeSplit: false,
    modulePreload: false,
    rollupOptions: { input: "gummy-preview.html", output: { inlineDynamicImports: true } },
  },
}));
