// Vortex AI brand (owner, 2026-12-20): no old name in anything a person can read on the site, the dashboard or the browser extension.
import { readFileSync, readdirSync } from "node:fs";
import ts from "typescript";
import { describe, expect, it } from "vitest";

const OLD = /kiwi|🥝/i;
const IDENTIFIER = /^[a-zA-Z0-9_.:/#?=&@$-]*$/; // one key, route, class or file name on its own...
const WORD = /^(Kiwi|KIWI)$/; // ...but the word by itself is text
// What may stay, taken out of a string before it is checked. Each would break something if it were renamed.
const ALLOWED: [RegExp, string][] = [
  [/KIWI-XXXX-…/g, "the paid anonymous key format"],
  [/KIWI_[A-Z_]+/g, "environment variables, named in the owner's dashboard"],
  [/--kiwi[\w-]*/g, "CSS variables"],
  [/kiwi-vpn-extension/g, "the folder inside the extension's download"],
  [/\bkiwi_fan\b/g, "a made-up member's username in the page-head examples: members keep the names they chose"],
  [/[\w./-]*\/[\w.-]*kiwi[\w./-]*/gi, "addresses and file paths (routes, images, shared downloads)"],
];
const NOT_TEXT = new Set(["className", "class", "id", "href", "src", "key", "d", "htmlFor"]); // attributes nobody reads

function scrub(s: string): string {
  return ALLOWED.reduce((left, [pattern]) => left.replace(pattern, ""), s);
}

/** Every text in the code a person could be shown: comments, imports, class names and ids are left out. */
function oldNames(source: string, file: string): string[] {
  const root = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, file.endsWith(".ts") ? ts.ScriptKind.TS : ts.ScriptKind.TSX);
  const out: string[] = [];
  const visit = (n: ts.Node): void => {
    if (ts.isImportDeclaration(n) || ts.isTypeNode(n)) return;
    if (ts.isJsxAttribute(n) && NOT_TEXT.has(n.name.getText())) return;
    if (ts.isPropertyAssignment(n) && NOT_TEXT.has(n.name.getText())) return;
    if (ts.isStringLiteralLike(n) || ts.isJsxText(n) || ts.isTemplateHead(n) || ts.isTemplateMiddle(n) || ts.isTemplateTail(n)) {
      const s = n.text.trim();
      const isId = !ts.isJsxText(n) && IDENTIFIER.test(s) && !WORD.test(s);
      if (!isId && OLD.test(scrub(s))) out.push(`${file}:${root.getLineAndCharacterOfPosition(n.getStart()).line + 1} ${s.slice(0, 120)}`);
    }
    ts.forEachChild(n, visit);
  };
  visit(root);
  return out;
}

const sources = (dir: string): string[] => readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
  const path = `${dir}/${e.name}`;
  if (e.isDirectory()) return sources(path);
  return /\.tsx?$/.test(e.name) && !/\.test\.tsx?$/.test(e.name) ? [path] : [];
});

describe("the old name is gone from what people read", () => {
  it("in every page of the website and the dashboard", () => {
    const files = sources("src");
    expect(files.length).toBeGreaterThan(100);
    expect(files.flatMap((f) => oldNames(readFileSync(f, "utf8"), f))).toEqual([]);
  });

  it("in the page heads and the static pages", () => {
    const heads = JSON.parse(readFileSync("src/website/seoHeads.golden.json", "utf8")) as Record<string, unknown>;
    const texts = (v: unknown): string[] => (typeof v === "string" ? [v] : v && typeof v === "object" ? Object.values(v).flatMap(texts) : []);
    expect(texts(heads).filter((s) => OLD.test(scrub(s)))).toEqual([]);
    for (const file of ["index.html", "public/404.html", "public/robots.txt"]) {
      const text = readFileSync(file, "utf8").replace(/<!--[\s\S]*?-->/g, "");
      expect(text.split("\n").filter((l) => OLD.test(scrub(l))), file).toEqual([]);
    }
  });

  it("in the browser extension", () => {
    const dir = "../vpn-extension";
    expect(["lib.js", "popup.js", "background.js"].flatMap((f) => oldNames(readFileSync(`${dir}/${f}`, "utf8"), f))).toEqual([]);
    const manifest = JSON.parse(readFileSync(`${dir}/manifest.json`, "utf8")) as { name: string; description: string; action: { default_title: string } };
    expect([manifest.name, manifest.action.default_title]).toEqual(["Vortex VPN", "Vortex VPN"]);
    expect(manifest.description).not.toMatch(OLD);
  });

  it("and this check can fail", () => {
    const hits = (s: string) => oldNames(s, "x.tsx").length;
    expect(hits("export const a = <p>Your Kiwi Passport</p>;")).toBe(1);
    expect(hits('export const a = <img alt="Kiwi" src="/brand/kiwi.webp" />;')).toBe(1);
    expect(hits("export const a = `🥝 ${n} XP`;")).toBe(1);
    expect(hits('/* Kiwi */ export const a = <i className="is-kiwi big">KIWI_LAUNCH</i>; // Kiwi')).toBe(0);
  });
});
