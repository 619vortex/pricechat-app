# Brand

## Names (owner, 2026-12-20)

- **Price Chat**: the community, with Price Chat Passport, XP, ranks and Price Chat Realm.
- **Vortex AI**: every AI service. The menu is Vortex AI Services.
- **Vortex VPN**: the VPN.

Public text never says "Vortex" alone: that is the owner's private system. The words live in `backend/app/brand.py` and
`frontend/src/brand.ts`. `backend/tests/test_brand_20261220.py` and `frontend/src/brand.test.ts` fail if the old name comes
back, and list what keeps it on purpose (ids, keys, routes, file names and shared addresses that would break if renamed).

## The mascot

The logo and bird images stay as they are for now. In code and file names the bird is still called `Kiwi`; its alt text says
Price Chat.

**There is one mascot image:** `frontend/public/brand/kiwi.webp` (1000 × 844, transparent).
Every Kiwi on the website renders that file through the `Kiwi` component in
`frontend/src/website/Website.tsx` (`site.kiwi` in `websiteData.ts`): the hero, the logo mark in the
header and footer, and the horizon scene in Our Story. It is only placed, scaled, lit (CSS glow) or
mirrored, never redrawn, recoloured or reshaped.

## Where it comes from

`kiwi-source-youtube-avatar.jpg` (480 × 480) is the original Price Chat YouTube channel avatar,
the Kiwi as Price Chat publishes it. `kiwi.webp` is that same artwork (from YouTube's 2048 px
rendition) with only the green background removed by `scripts/brand/kiwi-cutout.mjs`.

**If a higher-resolution master file exists** (for example the designer's original PNG/SVG),
replace `frontend/public/brand/kiwi.webp` with it. Update `width`/`height` in `site.kiwi` if the
proportions differ, then run `node scripts/brand/make-favicon.mjs`. Nothing else needs to change.

## Derived files

- `frontend/public/favicon.png`: generated from `kiwi.webp` by `scripts/brand/make-favicon.mjs`
  (the Kiwi on a Price Chat green circle). Re-run it after replacing the Kiwi.
