/**
 * The brand names a person sees (owner, 2026-12-20): one place to change them. The backend's copy is backend/app/brand.py.
 * Vortex AI is every AI service, Vortex VPN the VPN, Price Chat the community. Public text never says bare "Vortex": that is the
 * owner's private system. Internal ids (routes, storage keys, KIWI-XXXX keys, X-Kiwi-Key) keep their names.
 */
export const BRAND = {
  community: "Price Chat",
  passport: "Price Chat Passport",
  realm: "Price Chat Realm",
  ai: "Vortex AI",
  services: "Vortex AI Services",
  vpn: "Vortex VPN",
  privateVortex: "Private Vortex (owner only)",
} as const;
