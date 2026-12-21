# awesome-free-ai, read for the crypto newsroom (2026-12-19)

List: https://github.com/KhairallahA/awesome-free-ai (its rows were checked by its author on 2026-12-15). Limits and terms below were read again on the providers' own pages on 2026-12-19, except where it says "list".
A news desk needs three things from a provider: commercial use, permission to keep what it stores, and automation. Free does not mean any of them.

## Search and reading
| Provider | Free | Terms that decide | Verdict |
|---|---|---|---|
| SearXNG, Crawl4AI | own machine | ours | In use. With the engines whose terms allow it, SearXNG finds rules and papers, hardly any fresh news |
| Tavily | 1,000 credits a month, no card | "solely for Customer's internal business purposes"; the free tier is not named in the terms | Best first key: finding leads is internal use |
| Brave Search API | page says both "$5" and "up to $20" a month; a card is asked for | no ban on commercial use; results may not be stored or cached beyond running the application; no model training | Good second key; leads from it must not be saved |
| Exa | $10 a month, no card | information obtained through the service may not be copied or published without permission; they keep a permanent licence to our questions and results | Only after written permission |
| Firecrawl | 1,000 credits a month, no card | no commercial purposes "except as expressly authorized by Firecrawl" | No. Crawl4AI does this already |
| Serper | 2,500 once | business-to-business, no ban found; it resells Google results | No: one-time, and the origin of the results is not ours to clear |
| Jina Reader | free key, 10M tokens | no restriction on output; terms predate its new owner | Not needed: Crawl4AI |
| Browserbase | 1 browser hour, 1,000 calls a month (list) | not read | Not needed yet |

## Models
No key is needed: the Spark's own models write and check the lines, customers first. As a spare only:
- Groq does not train on inputs or outputs. Commercial use of the free tier is not stated, and its limits did not show on the page.
- Cloudflare Workers AI: 10,000 neurons a day; commercial use not stated on that page.
- Not for this desk: Gemini's unpaid tier (content is used to improve products), OpenRouter's free models (50 requests a day, the model's host may train on inputs), Cohere trial keys (production keys are the paid ones), Mistral's free mode (no API use), NVIDIA's free endpoints (trial terms not found).

## OpenTape
https://github.com/nekt0/free-trading-apis, MIT, first published 2026-12-18: 42 public addresses at 12 providers. The licence covers its code, not the data.
- Already read for detection, within their terms: Coinbase, Bitstamp, Deribit, ECB, alternative.me.
- New from it: mempool.space, for Bitcoin's difficulty.
- Not read, their terms refuse commercial use: OKX, Binance, Kraken, DefiLlama (`registry.INTERNAL_BLOCKED`). CoinPaprika and Blockstream: terms not read.

## What runs now (shadow, `app/intel/crypto.py`)
Primary sources are polled directly, which is faster than any search index. Search only finds leads: a news site's page is noted, never opened, quoted or drafted.
Gaps: hacks are told when the protocol, a security firm or the police publish; nothing here watches the chain for one. Grayscale, Solana's site and Coinbase's blog refuse automated reading and are left alone.
