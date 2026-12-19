# Kiwi customer worker contract v1 (Price Chat <-> Vortex on the DGX Spark)

Direction: PULL only. The Spark calls Price Chat over HTTPS; Price Chat never calls the Spark.
Auth: `Authorization: Bearer <VORTEX_CUSTOMER_TOKEN>` on every call. The OWNER token
(vortex_assist_token) is REFUSED on all /api/kiwi/worker/* routes (401), and the customer token is
refused on every owner route. Tokens compared in constant time.
Base: `https://<api host>/api/kiwi/worker`

## POST /heartbeat  (every 30 s, and on start)
Request JSON:
{ "worker_id": "spark-kiwi-1", "version": "1.0.0",
  "kinds": ["ai.chat","sec.research","image.generate","audio.tts","doc.analyze"],   // only kinds whose self-test passed
  "models": {"ai.chat":"gemma3:12b", "image.generate":"<model id>", "audio.tts":"<model id>"},
  "gpu": {"name":"...", "util_pct": 12, "mem_used_mb": 1234, "mem_total_mb": 0},
  "security": { "passed": true, "checked_at": "ISO", "checks": {"<name>": "pass|fail|warn", ...},
                "summary": "short text" } }
Response 200: { "ok": true, "accept_kinds": [...] }   // kinds Price Chat currently wants
Price Chat stores the last heartbeat. A kind counts as ONLINE only if a heartbeat < 90 s old lists it
AND security.passed is true. No jobs are handed out to a worker whose last security report failed.

Added 2026-12-19, kind "stock.analyze" (Stock Analysis): input {"ticker":"AAPL","company":"optional name, <= 60 chars"}, resolved like
sec.research. Text: "📊 <b>Name</b> · TICKER", then points from the filings, each with its figure; no share price, no valuation, no buy or
sell call. Optional file: the PNG revenue chart. Limits 180 s / 400 tokens. A worker offers it only together with sec.research.

Added 2026-12-19, three more kinds:
- "audio.stt" (Transcribe): input {"filename": "voice message"} and the recording as the job's file (like doc.analyze, <= 19 MB; audio/ogg,
  audio/mpeg, audio/wav, audio/mp4 or audio/flac). Result: the text. Limits 240 s, "max_seconds": 600. Errors: no_speech, too_long,
  unsupported_format.
- "research.deep" (Deep Research): input {"question": "4 to 300 characters"}. Result: the answer with numbered sources (Telegram HTML).
  Limits 300 s. Error source_error when the pages found don't answer it.
- "video.generate" (Video): input {"prompt": "..."}. Result file: video/mp4, <= 8 MB, silent. Limits 600 s; it may wait 20 minutes in the
  queue (others 5, images 10). Error unsafe as for images.
A heartbeat's "kinds" and "models" and a claim's "kinds" may hold up to 30 entries.

## POST /claim  (long poll, server holds up to 25 s)
Request JSON: { "worker_id": "...", "kinds": ["ai.chat", ...] }
Response 204: nothing to do.
Response 200: { "job": { "id": "uuid", "kind": "ai.chat", "lease_s": 180,
                         "input": { ...kind-specific... },
                         "limits": { "timeout_s": 120, "max_tokens": 700 } } }
Lease: if no result before lease_s, the job is re-queued once, then failed.
A doc.analyze job may also carry "file": { "url": "/api/kiwi/worker/jobs/{id}/input", "bytes": 48213, "mime": "application/pdf" }.

## GET /jobs/{id}/input?worker_id=...  (doc.analyze and audio.stt)
The uploaded file's bytes (Content-Type = the "mime" above, Cache-Control: no-store), for the worker that holds the
job's lease and only while it holds it. 404 for any other worker, an expired lease, a resolved job, or a job without a file.
The worker keeps the bytes in memory only and never writes them to disk.

## POST /jobs/{id}/result  (multipart/form-data)
Part "meta" (application/json):
{ "ok": true, "error": null,            // error: short machine code, e.g. "timeout", "unsafe", "model_error", "not_found"
  "text": "...",                         // ai.chat answer / sec.research report (Telegram-HTML subset: <b>,<i>,<a href>) / caption
  "timings": { "run_ms": 8421, "gpu_ms": 7900 },
  "gpu_seconds": 7.9,                    // seconds the GPU stage ran for this job
  "usage": { "tokens_in": 812, "tokens_out": 301 },
  "model": "gemma3:12b",
  "context": "...",                      // doc.analyze summary only, optional: the document's extracted text (<= 20000 chars)
                                         // for follow-up questions; Price Chat keeps it in process memory only (30 min idle)
  "pages": 12 }                          // doc.analyze, optional
Optional part "file": image/png (image.generate, <= 8 MB) or audio/ogg (Opus, audio.tts, <= 8 MB).
Response 200 { "ok": true }; 404 for unknown/expired id or a job not leased to this worker; 409 if already resolved.

## Kinds and inputs
ai.chat        { "messages": [{"role":"user|assistant","content":"..."}] (last <= 8 turns, <= 6000 chars total),
                 "lang": "en" }   // the worker adds its own fixed customer system prompt; no tools, no memory,
                                  // no browsing, no file access, no personal Vortex data.
sec.research   { "ticker": "AAPL", "question": "optional, <= 300 chars",
                 "section": "overview|insiders|holders|filings",   // optional (v1.1), default "overview"
                 "company": "optional name, <= 60 chars" }          // optional (v1.1): "bank of america", "Coca-Cola"
               // worker: SEC EDGAR only (public domain). Resolves the company name first when one is given (then the
               // question is ignored: the whole message was the name), else the ticker, else the ticker as a name
               // ("apple" -> AAPL). "ticker" may be "" when "company" is set. Sections:
               //   overview  revenue (latest quarter, 12 months, YoY, 3-year growth), gross/operating/net margins,
               //             net income, EPS, cash, debt (with a year earlier), equity, free cash flow, buybacks,
               //             dividends, shares (diluted count change); banks: net interest income, provisions,
               //             deposits, loans, ROE; a one-line Form 4 summary; latest 10-K/10-Q/8-K with links;
               //             optional answer to "question" (gemma, from these facts only). Optional "file":
               //             image/png chart (quarterly revenue and net income) when the worker has Pillow.
               //   insiders  Form 4, last 90 days: open-market buys (P) and sales (S) with values, people, 10b5-1
               //             plans; other codes counted; latest trades.
               //   holders   5%+ owners from structured Schedule 13G/13D (XML since Dec 2024), newest per holder,
               //             only those whose subject is this company. Not 13F (filed per manager; no free
               //             per-company index without the bulk data sets).
               //   filings   material filings of the last 12 months with links (no Form 4, no 13D/13G).
               // Every figure carries its period and form; quarters derived from cumulative periods and 12-month
               // sums are labelled; values that look like XBRL scale errors are skipped with a note. The FIRST LINE
               // of every text is "<emoji> <b>Name</b> · TICKER[ · section]": Price Chat reads the ticker there
               // for its follow-up buttons. Errors: "not_found" (unknown company), "bad_input", "source_error"
               // (EDGAR down). Polite rate (<= 5 req/s) with a SEC User-Agent (contact e-mail) from the worker's
               // config; public SEC data cached 6-24 h in the worker's state dir; the question is never stored.
image.generate { "prompt": "...<= 400 chars", "size": "1024x1024" }   // Apache-2.0 / commercially licensed model only
audio.tts      { "text": "...<= 600 chars", "voice": "default" }       // Apache-2.0 / commercially licensed model only
doc.analyze    summary: { "mode": "summary", "filename": "report.pdf", "format": "pdf|docx|txt",
                          "question": "optional, <= 500 chars" }      + "file" (above): fetch it from /input
               ask:     { "mode": "ask", "filename": "...", "question": "<= 500 chars",
                          "context": "<the summary's context, <= 20000 chars>",
                          "history": [{"role":"user|assistant","content":"..."}] (<= 4 turns) }   // no file
               // worker: text from PDF (pypdf, BSD), DOCX (stdlib zip/XML) or TXT; refuses with "too_long" over
               // limits.max_pages pages or limits.max_chars characters, "unsupported_format" if it can't be parsed,
               // "empty_doc" if there is no text (scanned pages). Summary = short overview + key points (+ the answer to
               // "question" if given), via the same local chat model as ai.chat. "ask" answers ONLY from "context".

## Safety (both sides)
Price Chat screens inputs first (length, blocked topics for images: sexual content, minors, real named people,
gore; for all kinds: obvious prompt-injection against the system is harmless because the worker has no tools).
The worker refuses again with error "unsafe" if its own check trips. Nothing customer-supplied is ever executed.
Neither side keeps prompts or outputs after delivery: Price Chat wipes job input/output within 10 minutes of
delivery (the ledger keeps only numbers); the worker keeps nothing on disk except temp files deleted after upload.

## Price Chat implementation notes (owner/feat/kiwi-ai, 2026-12-17)
Code: backend/app/api/routes/kiwi_worker.py (routes), app/kiwi/jobs.py (queue, heartbeat, leases), app/kiwi/flows.py (Telegram side).
Compatible additions only; a worker that follows the contract above needs none of them:
- POST /claim accepts an optional "wait" (0-25, default 25) for quick checks; 204 is returned when the wait ends empty. A worker
  whose last heartbeat is older than 90 s, or whose security block failed, or that didn't list the kind, gets 204.
- The result's "meta" may carry "worker_id"; when it does and differs from the lease holder, the answer is 404.
- If VORTEX_CUSTOMER_TOKEN and the owner's token hold the same value, every worker route answers 401 (isolation can't be proven).
- accept_kinds = the kinds of services switched to preview or available in Admin › Kiwi Services.
- Limits handed out: ai.chat 120 s / 700 tokens, sec.research 180 s / 1200 tokens, image.generate 150 s, audio.tts 120 s,
  doc.analyze 420 s / 900 tokens / max_pages 40 / max_chars 60000 (420 s: the worker summarises long documents in parts that
  fit the shared model's default context, so a 60,000-character document takes ~12 model calls; to be measured on the Spark);
  lease_s = timeout_s + 60. A queued job nobody claims within 5 min expires (the person is told; nothing is used).
- The file's real type is checked from its first bytes: PNG/JPEG for images; OGG (voice message), MP3 or WAV (audio file).
- Cost = $ per GPU-hour (Admin) x gpu_seconds; tokens are recorded but not priced for work on the Spark. No price set = no cost.
- Documents (doc.analyze): Price Chat accepts PDF / DOCX / TXT up to 10 MB (checked from the first bytes: %PDF-, a zip with
  word/document.xml, readable text), downloads it from Telegram and keeps it in kiwi_jobs.file until the result (then wiped,
  like every job). The summary uses one "documents" unit; up to 5 follow-up questions ("ask") per document are free.
- Status: a queued job can be cancelled by its owner (status "canceled": never claimable; a result for it is 409). A queued
  job older than 60 s whose kind has no online, secure worker expires early ("no_worker"); nothing is used.
- Results are sent as a new Telegram message (the "Queued / Working on it" status message is removed).
- Testing without the Spark: backend/scripts/kiwi_fake_worker.py (canned answers; never against production).
- Company Research (owner/feat/kiwi2-sec): a message becomes {"ticker","question"} ("$tsla …", "TSLA …", one word) or, for
  several words starting in lower case, {"ticker","question","company"} (flows.sec_input). Under a report: Insiders / Holders /
  Filings / Overview (svc:sec:<i|h|f|o>:<TICKER>, a new job with "section") and Another company (svc:sec:n). The ticker for the
  buttons is read from the report's first line. Insiders, Holders and Filings use no allowance (units 0 in the ledger); an
  overview is one company report. A PNG "file" on a sec.research result is sent as a chart photo under the report, with the
  buttons under it; a result without a file is the report alone, as before.

## v1.1 (2026-12-17): owner priority and measured resources

- `POST /api/kiwi/worker/jobs/{id}/release` with body `{"worker_id": "...", "reason": "..."}` (reason ≤120 characters). Only the lease holder may call it, and only for a claimed job it has NOT started.
  - Returns `200 {"ok": true, "requeued": true}`: the job goes back to the queue and keeps its place. The claim does not count as an attempt and nothing is billed.
  - After 3 releases the job fails with "unavailable" and the customer is told "busy right now, nothing used": `200 {"ok": true, "requeued": false}`.
  - `404`: unknown job, or not leased to this worker. `409`: already resolved.
- Heartbeat: a new optional field `resources`, holding flat measured readings (`state`: ok | paused | heavy_held, `paused_reason`, `mem_available_mb`, PSI, ...). Nested objects are dropped.
- In `gpu` and `resources`, `null` means "could not measure". It is stored as null and never as the text "None", and Admin shows "not reported".

## v1.2 (2026-12-18): owner-paused jobs

The worker sends the same `release` call; only what Price Chat does with it changes. Nothing changes for the worker.
- A released job is **paused**: it keeps its place in the queue and is claimed again (by the normal `claim`) when the worker is free.
  The response is `200 {"ok": true, "requeued": true, "paused": true}`.
- An intentional pause uses nothing:
  - the claim does not count as an attempt;
  - no allowance is used (that happens only when a result is delivered, once);
  - the 5-minute queue clock does not run;
  - repeated owner activity is not counted against a retry limit (v1.1's limit of 3 releases is gone).
- The wait is bounded. A paused job waits at most 20 minutes from its first pause (the owner's busy window is 15). After that it
  expires with "unavailable", and the customer is told "busy right now, nothing used". A worker that goes offline still expires
  its jobs within about a minute ("no_worker").
- A worker handing the same job back in a loop (more than 50 times) fails it "unavailable" at once:
  `200 {"ok": true, "requeued": false, "paused": false}`.
- The customer's status message shows "Paused: our machine is busy for a moment … continues by itself", with Cancel.
  Admin's queue counts paused jobs separately.
