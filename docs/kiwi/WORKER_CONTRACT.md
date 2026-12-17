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

## POST /claim  (long poll, server holds up to 25 s)
Request JSON: { "worker_id": "...", "kinds": ["ai.chat", ...] }
Response 204: nothing to do.
Response 200: { "job": { "id": "uuid", "kind": "ai.chat", "lease_s": 180,
                         "input": { ...kind-specific... },
                         "limits": { "timeout_s": 120, "max_tokens": 700 } } }
Lease: if no result before lease_s, the job is re-queued once, then failed.
A doc.analyze job may also carry "file": { "url": "/api/kiwi/worker/jobs/{id}/input", "bytes": 48213, "mime": "application/pdf" }.

## GET /jobs/{id}/input?worker_id=...  (doc.analyze only)
The uploaded document's bytes (Content-Type = the "mime" above, Cache-Control: no-store), for the worker that holds the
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
sec.research   { "ticker": "AAPL", "question": "optional, <= 300 chars" }
               // worker: SEC EDGAR only (public domain): company facts (fundamentals: revenue, net income, EPS,
               // cash, debt, shares; last 4 quarters + last 2 years), latest 10-K/10-Q/8-K (dates + links +
               // plain-words summary), insider Form 4 summary (last 90 days). Polite rate (<= 5 req/s) with a
               // SEC User-Agent from the worker's config. "not_found" if the ticker is unknown.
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
  doc.analyze 180 s / 900 tokens / max_pages 40 / max_chars 60000;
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
