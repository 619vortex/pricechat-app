import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PicturePanel, type Picture } from "./PicturePanel";

/** TEST FIXTURES (made up): a library photo, an article preview and a held post, as /terminal/.../picture returns them. */
const BASE: Picture = { kind: "photo", held: false, image: "data:image/png;base64,iVBORw0KGgo=", preview_image: "", source: "Editor's photo library (fed), from Wikimedia Commons",
  page: "https://commons.wikimedia.org/wiki/File:Eccles.jpg", title: "File:Eccles.jpg", author: "Federalreserve", licence: "public domain", licence_url: "",
  credit: "Photo: Federalreserve / Wikimedia Commons (public domain)", site: "", size: [3000, 2041], why: "the editor's approved photo", depiction: "strong", previews: [] };

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

function stub(picture: Picture, post?: (url: string, body: unknown) => unknown) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.method === "POST" ? post?.(url, JSON.parse(String(init.body))) : picture;
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

describe("story panel › picture", () => {
  it("shows a library photo with its source, page, author, licence and credit", async () => {
    stub(BASE);
    render(<PicturePanel target={{ kind: "topic", id: 3 }} />);
    expect(await screen.findByAltText("File:Eccles.jpg")).toBeTruthy();
    expect(screen.getByText("Editor's photo library (fed), from Wikimedia Commons")).toBeTruthy();
    expect(screen.getByText("Federalreserve")).toBeTruthy();
    expect(screen.getByText("public domain")).toBeTruthy();
    expect(screen.getByText(/Photo: Federalreserve/)).toBeTruthy();
    expect(screen.getByText("3000 × 2041 px")).toBeTruthy();
    expect((screen.getByRole("link", { name: "File:Eccles.jpg" }) as HTMLAnchorElement).href).toContain("commons.wikimedia.org");
  });

  it("shows an article preview as the publisher's own, loaded without a referrer", async () => {
    stub({ ...BASE, kind: "link_preview", image: "", preview_image: "https://i.guim.co.uk/a.jpg", site: "the Guardian", title: "Nasdaq erases all 2026 gains",
      source: "Article preview from the Guardian (shown by Telegram, not re-uploaded)", author: "", licence: "Publisher's own link preview" });
    render(<PicturePanel target={{ kind: "topic", id: 4 }} />);
    const img = (await screen.findByAltText("Nasdaq erases all 2026 gains")) as HTMLImageElement;
    expect(img.src).toBe("https://i.guim.co.uk/a.jpg");
    expect(img.getAttribute("referrerpolicy")).toBe("no-referrer");
    expect(screen.getByText("Article preview")).toBeTruthy();
    expect(screen.getByText(/not re-uploaded/)).toBeTruthy();
  });

  it("shows a held post with its reasons and sends the owner's decision", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const fetch = stub({ ...BASE, kind: "held", held: true, image: "", source: "No picture passed the checks: the post is held, not published (owner, 2026-12-04: no image, no publication)", page: "", title: "", author: "", licence: "", credit: "",
      size: [0, 0], why: "no photograph shows this news story's subject", previews: [{ site: "Financial Times", ok: false, why: "the article offers no preview picture" }] },
      (url, body) => ({ ok: true, url, body }));
    render(<PicturePanel target={{ kind: "event", id: 9, held: true }} />);
    expect(await screen.findByText("No picture passed the checks", { selector: "strong" })).toBeTruthy();
    expect(screen.getByText(/This post is held: no image, no publication/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Send without picture" })).toBeNull();  // owner, 2026-12-04: no words-alone release
    expect(screen.queryByText(/never posts text-only/)).toBeNull();
    expect(screen.getByText(/Financial Times: the article offers no preview picture/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Look again and post" }));
    await waitFor(() => expect(screen.getByText(/looks for a picture again/)).toBeTruthy());
    const call = fetch.mock.calls.find(([, init]) => init?.method === "POST");
    expect(String(call?.[0])).toContain("/terminal/events/9/held");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ action: "retry" });
  });

  it("asks before releasing and does nothing when the owner cancels", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const fetch = stub({ ...BASE, kind: "held", held: true, image: "" });
    render(<PicturePanel target={{ kind: "event", id: 9, held: true }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Skip" }));
    expect(fetch.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("regenerates a post's picture: a different photo, pinned by the server, shown at once", async () => {
    const next = { ...BASE, image: "data:image/png;base64,AAAA", title: "File:Gold bar.jpg", pinned: true, rejected: 1, why: "the editor's Gold photograph" };
    const fetch = stub(BASE, () => next);
    render(<PicturePanel target={{ kind: "event", id: 12 }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate" }));
    expect(await screen.findByAltText("File:Gold bar.jpg")).toBeTruthy();
    expect(screen.getByText(/This is the one that will publish/)).toBeTruthy();
    expect(screen.getByText(/Your regenerated choice \(1 turned down\)/)).toBeTruthy();
    const call = fetch.mock.calls.find(([, init]) => init?.method === "POST");
    expect(String(call?.[0])).toContain("/terminal/events/12/picture/regenerate");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({});
  });

  it("says the post is held when no other picture passes, and can undo the owner's choices", async () => {
    const none = { ...BASE, kind: "text", held: true, image: "", title: "", source: "No picture passed the checks: the post is held, not published (owner, 2026-12-04: no image, no publication)", pinned: true, rejected: 2 };
    const fetch = stub(BASE, (_url, body) => ((body as { reset?: boolean }).reset ? { ...BASE, rejected: 0 } : none));
    render(<PicturePanel target={{ kind: "topic", id: 3 }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate" }));
    expect(await screen.findByText(/No other eligible picture passed the checks: the article's own preview is the picture, else this post is held/)).toBeTruthy();
    expect(screen.getByText("No picture passed the checks", { selector: "strong" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo my choices" }));
    await waitFor(() => expect(screen.getByText(/Your earlier choices are forgotten/)).toBeTruthy());
    const posts = fetch.mock.calls.filter(([, init]) => init?.method === "POST");
    expect(String(posts[0][0])).toContain("/terminal/stories/3/picture/regenerate");
    expect(JSON.parse(String(posts[1][1]?.body))).toEqual({ reset: true });
  });

  it("never offers Regenerate on a sent post", async () => {
    stub({ ...BASE, sent: true });
    render(<PicturePanel target={{ kind: "event", id: 41 }} />);
    expect(await screen.findByText(/Already sent: Regenerate is off/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Regenerate" })).toBeNull();
  });
});
