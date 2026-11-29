/** Browser wallets (EVM) for Earn › Funding: OKX Wallet, Binance Web3 Wallet, MetaMask, Trust… discovered with EIP-6963 (each
 * installed wallet announces itself), with the legacy `window.ethereum` as a fallback. Only public addresses and signatures
 * leave the browser: the page never asks for, sees or stores a seed phrase or private key. (Moved here from the retired
 * card marketplace; the sign-in wallet picker is ./wallet.tsx.) */

export interface Eip1193 { request: (a: { method: string; params?: unknown[] }) => Promise<unknown> }
export interface WalletInfo { uuid: string; name: string; icon: string; rdns: string }
export interface Discovered { info: WalletInfo; provider: Eip1193 }

/** The wallets the page suggests when none is installed, in this order. */
export const SUGGESTED = [
  { name: "OKX Wallet", rdns: "com.okex.wallet", url: "https://www.okx.com/web3", deeplink: (u: string) => `okx://wallet/dapp/url?dappUrl=${encodeURIComponent(u)}` },
  { name: "Binance Wallet", rdns: "com.binance.wallet", url: "https://www.binance.com/en/web3wallet", deeplink: null },
  { name: "MetaMask", rdns: "io.metamask", url: "https://metamask.io/download/", deeplink: (u: string) => `https://metamask.app.link/dapp/${u.replace(/^https?:\/\//, "")}` },
];

/** Every wallet that announces itself within `ms` (EIP-6963), plus window.ethereum if nothing announced. */
export function discover(ms = 400): Promise<Discovered[]> {
  return new Promise((resolve) => {
    const found = new Map<string, Discovered>();
    const on = (e: Event) => {
      const d = (e as CustomEvent<Discovered>).detail;
      if (d?.info?.uuid && d.provider) found.set(d.info.uuid, d);
    };
    window.addEventListener("eip6963:announceProvider", on);
    window.dispatchEvent(new Event("eip6963:requestProvider"));
    window.setTimeout(() => {
      window.removeEventListener("eip6963:announceProvider", on);
      const list = [...found.values()];
      const legacy = (window as unknown as { ethereum?: Eip1193 & { isOkxWallet?: boolean; isBinance?: boolean; isMetaMask?: boolean } }).ethereum;
      if (!list.length && legacy) {
        const name = legacy.isOkxWallet ? "OKX Wallet" : legacy.isBinance ? "Binance Wallet" : legacy.isMetaMask ? "MetaMask" : "Browser wallet";
        list.push({ info: { uuid: "legacy", name, icon: "", rdns: "legacy" }, provider: legacy });
      }
      const rank = (d: Discovered) => { const i = SUGGESTED.findIndex((s) => s.rdns === d.info.rdns); return i < 0 ? 99 : i; };
      resolve(list.sort((a, b) => rank(a) - rank(b)));
    }, ms);
  });
}

/** A wallet's own "user rejected" error, in plain words. */
export function walletError(e: unknown): string {
  const code = (e as { code?: number })?.code;
  if (code === 4001) return "You cancelled in the wallet. Nothing was linked.";
  if (code === -32002) return "Your wallet already has a request open: check the wallet window.";
  return e instanceof Error ? e.message : "The wallet couldn't complete that. Try again.";
}
