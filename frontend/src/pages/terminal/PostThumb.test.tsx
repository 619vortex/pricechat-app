import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PostThumb, resetThumbs } from "./PostThumb";

/** TEST FIXTURES (made up): what /terminal/.../picture?thumb=true returns for a post with a photo, one going as text only, and a sent one. */
const PHOTO = { kind: "photo", image: "data:image/jpeg;base64,/9j/AAAA", preview_image: "", title: "File:Gold bar.jpg", why: "the editor's Gold photograph", sent: false };
const TEXT = { kind: "text", image: "", preview_image: "", title: "", why: "no photograph shows this story's subject", sent: false };

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); resetThumbs(); });

function serve(get: (url: string) => unknown, post?: (url: string) => unknown) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.method === "POST" ? post?.(String(url)) : get(String(url));
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

describe("feed row › the post's picture", () => {
  it("shows a small thumbnail of the picture the post carries, asked for as a thumbnail", async () => {
    const fetch = serve(() => PHOTO);
    render(<PostThumb target={{ kind: "event", id: 7 }} />);
    const img = (await screen.findByAltText("File:Gold bar.jpg")) as HTMLImageElement;
    expect(img.src).toContain("data:image/jpeg");
    expect(String(fetch.mock.calls[0][0])).toContain("/terminal/events/7/picture?thumb=true");
  });

  it("says Text only when no photograph passed, never shows a drawn card", async () => {
    serve(() => TEXT);
    const { container } = render(<PostThumb target={{ kind: "topic", id: 3 }} />);
    expect(await screen.findByText("Text only")).toBeTruthy();
    expect(container.querySelector("img")).toBeNull();
  });

  it("asks once per post for the page's life (the feed's refresh doesn't ask again)", async () => {
    const fetch = serve(() => PHOTO);
    const first = render(<PostThumb target={{ kind: "event", id: 8 }} />);
    await screen.findByAltText("File:Gold bar.jpg");
    first.unmount();
    render(<PostThumb target={{ kind: "event", id: 8 }} />);
    expect(await screen.findByAltText("File:Gold bar.jpg")).toBeTruthy();
    expect(fetch.mock.calls.filter(([u]) => String(u).includes("/events/8/picture")).length).toBe(1);
  });

  it("regenerates from the row and shows the new choice, or text only", async () => {
    let n = 0;
    const fetch = serve(() => (n > 0 ? TEXT : PHOTO), () => { n += 1; return { ...TEXT, pinned: true }; });
    render(<PostThumb target={{ kind: "event", id: 9 }} />);
    await screen.findByAltText("File:Gold bar.jpg");
    fireEvent.click(screen.getByRole("button", { name: "Regenerate" }));
    expect(await screen.findByText("No other picture: text only")).toBeTruthy();
    await waitFor(() => expect(screen.getByText("Text only")).toBeTruthy());
    expect(fetch.mock.calls.some(([u, init]) => String(u).includes("/terminal/events/9/picture/regenerate") && init?.method === "POST")).toBe(true);
  });

  it("a sent post has no Regenerate", async () => {
    serve(() => ({ ...PHOTO, sent: true }));
    render(<PostThumb target={{ kind: "event", id: 10 }} />);
    expect(await screen.findByText("Sent")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Regenerate" })).toBeNull();
  });
});
