/** The website's heads and the backend's link previews (backend/app/seo/heads.py) must say the same thing: both test
 * suites check their builders against seoHeads.golden.json. */
import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import golden from "./seoHeads.golden.json";
import { isNoindexPath, PAGE_HEADS, profileHead } from "./seo";
import { absolutize, useHead } from "./useHead";

describe("page heads match the link previews", () => {
  it("fixed pages", () => {
    expect(PAGE_HEADS).toEqual(golden.pages);
    const b = golden.base;
    expect(absolutize({ item: "/u/a", x: ["/earn", "https://x.test/"] }, b)).toEqual({ item: `${b}/u/a`, x: [`${b}/earn`, "https://x.test/"] });
  });

  it("owner-only pages are noindex", () => {
    for (const [path, no] of Object.entries(golden.noindex)) expect([path, isNoindexPath(path)]).toEqual([path, no]);
  });

  it("Price Chat Passports", () => {
    for (const c of golden.profiles) expect(profileHead(c.profile)).toEqual(c.head);
  });
});

describe("useHead", () => {
  it("adds robots noindex and JSON-LD with absolute addresses, and removes them on leave", () => {
    const ld = [{ "@type": "BreadcrumbList", itemListElement: [{ "@type": "ListItem", position: 1, name: "</script>", item: "/u/kiwi" }] }];
    const { unmount } = renderHook(() => useHead({ title: "T", description: "D", path: "/passport", siteUrl: "https://pricechat.live", noindex: true, jsonLd: ld }));
    expect(document.head.querySelector('meta[name="robots"]')?.getAttribute("content")).toBe("noindex");
    const script = document.head.querySelector('script[type="application/ld+json"]');
    expect(script?.textContent).not.toContain("</script>");
    expect(JSON.parse(script!.textContent!).itemListElement[0].item).toBe("https://pricechat.live/u/kiwi");
    unmount();
    expect(document.head.querySelector('meta[name="robots"]')).toBeNull();
    expect(document.head.querySelector('script[type="application/ld+json"]')).toBeNull();
  });

  it("a public page is indexable", () => {
    const { unmount } = renderHook(() => useHead({ title: "T", description: "D", path: "/earn", siteUrl: "https://pricechat.live" }));
    expect(document.head.querySelector('meta[name="robots"]')).toBeNull();
    expect(document.head.querySelector('link[rel="canonical"]')?.getAttribute("href")).toBe("https://pricechat.live/earn");
    unmount();
  });
});
