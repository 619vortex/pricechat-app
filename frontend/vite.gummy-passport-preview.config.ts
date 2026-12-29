import { readFileSync } from "node:fs";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

/**
 * Standalone preview of GUMMY on the Kiwi Passport (npm run build:gummy-passport-preview): one self-contained
 * dist-gummy-passport-preview/index.html. SAMPLE data (src/website/gummyPassport.sample.ts); GUMMY's picture is a GIF made by the
 * backend's sprite.py, read from the file in GUMMY_GIF (optional: without it the picture is left empty).
 */

function gif(): string {
  const f = process.env.GUMMY_GIF;
  return f ? `data:image/gif;base64,${readFileSync(f).toString("base64")}` : "";
}

const esc = (s: string) => s.replace(/[.*+?^$()|[\]\{}]/g, "\$&");

/** Inline the entry script and the CSS into index.html, so the folder holds one file that works from file://. */
function inlineIntoHtml(): Plugin {
  return {
    name: "gummy-passport-preview-inline",
    enforce: "post",
    generateBundle(_options, bundle) {
      const html = bundle["gummy-passport-preview.html"];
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
  define: { __GUMMY_GIF__: JSON.stringify(command === "build" ? gif() : "") },
  build: {
    outDir: "dist-gummy-passport-preview",
    emptyOutDir: true,
    assetsInlineLimit: 100_000_000,
    cssCodeSplit: false,
    modulePreload: false,
    rollupOptions: { input: "gummy-passport-preview.html", output: { inlineDynamicImports: true } },
  },
}));
