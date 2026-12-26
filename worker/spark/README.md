# Price Chat workers on the DGX Spark: owner steps

**Goal for tonight:** the PC can be switched off while the Spark answers Price Chat's AI jobs.

**What moves tonight:**
- **The intel worker.** This is the AI editor shadow, Intelligence Radar names, Growth and comedy writing, the Terminal analysis
  labels and the embeddings. Every LLM job kind Railway sends to the PC moves.

**What moves as step 2, when you want it:**
- **The News Desk picture worker.** Since `AI_PICTURES_PUBLISHED = False`, its only output that reaches members is the local caption
  for slot stories (`copy_request`). With no picture worker online, Railway queues no picture jobs and the desk writes the caption
  itself. Switching the PC off therefore stops nothing that members see.

**Rules every step follows:**
- Do **one step at a time**. Each step says what you should see and what to send back.
- Nothing here touches your personal Vortex, Ollama's settings or its restarts, or the Kiwi worker.
- Nothing opens an inbound port. The workers only call out to `api.pricechat.live` (HTTPS) and to Price Chat's own Ollama proxy on
  `127.0.0.1:11436`, never to Ollama's `127.0.0.1:11434` itself (see Step B2).
- Tokens are typed at a hidden prompt. They are never in a command line, never in shell history and never printed.

---

## Step A: security preflight (read-only, on the Spark)

```bash
uname -m; . /etc/os-release; echo "$PRETTY_NAME"; python3 -V
nvidia-smi --query-gpu=name,driver_version --format=csv,noheader
for s in ollama vortex kiwi-worker pricechat-intel pricechat-images; do printf '%-18s %s\n' "$s" "$(systemctl is-active $s 2>/dev/null)"; done
curl -s -m 5 http://127.0.0.1:11434/api/version; echo
ollama list
ollama ps
systemctl show ollama -p Environment --value | tr ' ' '\n' | grep -E 'OLLAMA_(MAX_LOADED_MODELS|NUM_PARALLEL|KEEP_ALIVE|CONTEXT_LENGTH|HOST)=' || echo "ollama: default settings"
ss -Htln | awk '{print $4}' | sort -u
df -h /var/lib | tail -1; free -g | head -2
id pricechat-worker 2>&1; ls -ld /run/kiwi-owner /run/vortex-gpu 2>&1; ls -l /run/vortex-gpu/broker.sock 2>&1
```

**What you should see:**
- `aarch64` and a DGX OS / Ubuntu line, with Python 3.10 or newer.
- `NVIDIA GB10`.
- `ollama active`.
- A version line from Ollama, and your model list.
- `pricechat-worker: no such user`. It does not exist yet.

If the Kiwi worker is installed, also run its read-only owner check:
`sudo bash ~/kiwi-worker-src/tools/spark_security_check.sh`

**Send back:** the whole output.
- Two lines tell me something:
  - any port in the `ss` list that is **not** `127.0.0.1:...` or `[::1]:...` is reachable from your LAN;
  - `OLLAMA_HOST=0.0.0.0` means anyone on your LAN can use Ollama.
- The workers' isolation does not depend on either line.

---

## Step B: fetch the code (your Vortex checkout is never switched)

This makes a separate, sparse clone in `~/pricechat-worker-src` with only `worker/`. The repo is private, so it needs a
**read-only** GitHub token.

**1. Make the token (on the PC, in the browser).**
- Go to GitHub › Settings › Developer settings › Fine-grained tokens › Generate new token.
- Repository access: **Only select repositories** › `619vortex/pricechat-app`.
- Permissions › Repository › **Contents: Read-only**. Nothing else.
- Expiry: 7 days.

**2. Clone (on the Spark).** The token is typed at a hidden prompt and kept only in this shell's memory. `credential.helper=` first
switches off any helper that would save it.

```bash
read -rs -p "GitHub read-only token (hidden): " GH_PAT; echo; export GH_PAT
git -c credential.helper= -c credential.helper='!f(){ echo username=x-access-token; echo "password=$GH_PAT"; }; f' \
  clone --filter=blob:none --sparse --branch owner/feat/spark-workers https://github.com/619vortex/pricechat-app.git ~/pricechat-worker-src
git -C ~/pricechat-worker-src sparse-checkout set worker
unset GH_PAT
git -C ~/pricechat-worker-src log --oneline -1; ls ~/pricechat-worker-src/worker/spark
```

**What you should see:**
- One commit line.
- `install_spark_workers.sh  isolation_check.py  pricechat-firewall.sh  README.md  requirements-*.txt`.

**Later updates:** run the same `read` / `export` lines, then
`git -c credential.helper= -c credential.helper='!f(){ echo username=x-access-token; echo "password=$GH_PAT"; }; f' -C ~/pricechat-worker-src pull`,
then `unset GH_PAT`.

If you already use `gh` on the Spark, `gh repo clone 619vortex/pricechat-app ~/pricechat-worker-src -- --filter=blob:none --sparse --branch owner/feat/spark-workers`
works too.

**Send back:** the two output lines.

---

## Step B2: Price Chat's own Ollama proxy (once, before Step C)

Owner decision 2026-12-18: the workers reach Ollama only through a restricted proxy of their own, on the GPU broker. It is the Kiwi
proxy's code run a second time, as its own user `pricechat-ollama` on `127.0.0.1:11436`. It forwards chat, generate, show and embed
only with a live `pricechat` GPU lease and only for Price Chat's models; pull, delete, create, copy and push are refused. It ships with
the Vortex (BRAIN) repo, not this one, and leaves the Kiwi worker alone:

```bash
sudo bash <BRAIN checkout>/tools/install_pricechat_proxy.sh
```

**What you should see:** `RESULT: PASS`. The `lease:pricechat` row says `INFO ... not created yet` until Step C has run; afterwards
`sudo bash <BRAIN checkout>/tools/install_pricechat_proxy.sh --check-only` shows it `PASS`. Step C stops if the proxy is missing.
If you change `INTEL_MODEL`, `INTEL_EMBED_MODEL` or `PCW_COPY_MODEL` later, re-run the proxy installer (its allow-list follows them).

---

## Step C: install the intel worker (asks for ONE token)

**1. The token.**
- Use the PC's intel token: `INTEL_WORKER_TOKEN=pci_...`.
- Railway accepts exactly one intel token, because it stores only that token's SHA-256. So the Spark **must** use the same one. Don't
  make a new one: that would need a Railway setting change.
- To copy it on the PC without showing it, run this in PowerShell:

```powershell
(Select-String -Path D:\pc-wt\growth-int\worker\worker.env -Pattern '^INTEL_WORKER_TOKEN=(pci_\S+)').Matches[0].Groups[1].Value | Set-Clipboard
```

- Paste it at the Spark's hidden prompt over SSH from the PC. **Or** open the file in Notepad and copy the value after `=`.
- Afterwards, clear the clipboard: `Set-Clipboard -Value ' '`.

**2. Install (on the Spark).**

```bash
sudo bash ~/pricechat-worker-src/worker/spark/install_spark_workers.sh
```

**What it does:**
- **Isolation:**
  - creates the system user `pricechat-worker`: no shell, no sudo, no docker/video groups;
  - gives it its own venv in `/opt/pricechat-worker` (root-owned, read-only to the worker);
  - adds the egress firewall chain `PRICECHAT_WORKER_OUT`: only the Ollama proxy on 127.0.0.1:11436, DNS, and 443 to public
    addresses (Ollama's own 11434 is refused);
  - adds systemd units in `pricechat.slice`;
  - joins the GPU broker's client group `vortex-gpu-clients` (the broker must be installed first: the installer stops otherwise).
- **Models:**
  - records which Ollama models were already there; those are **yours**, so it never sends them `keep_alive` or `num_ctx`;
  - runs `ollama pull qwen3.8:27b` (~17 GB) and `ollama pull nomic-embed-text` (~0.3 GB) **only if they are missing**. That only
    downloads; Ollama is not reconfigured or restarted.
- **The token:** asks for the token at a hidden prompt and stores it in `/etc/pricechat-worker/intel.token.env` (0600).
- **Checks and start:**
  - runs the isolation self-check as `pricechat-worker`, inside its sandbox **and** with the firewall alone. **If anything fails,
    nothing is started** (fail closed).
  - starts `pricechat-intel`.

**What you should see:** a table ending in `RESULT: PASS`, including:
- `PASS iso:*` rows;
- `PASS iso:owner_ports_blocked`: your Vortex ports are open for root but blocked for the worker;
- `PASS pricechat-intel.service active, heartbeating`.

**Send back:** the whole table. With a FAIL, also send `journalctl -u pricechat-intel -n 50 --no-pager`.

---

## Step D: model downloads (only for the picture worker; skip tonight if you like)

```bash
sudo bash ~/pricechat-worker-src/worker/spark/install_spark_workers.sh --images
sudo bash ~/pricechat-worker-src/worker/spark/install_spark_workers.sh --download-models all
sudo bash ~/pricechat-worker-src/worker/spark/install_spark_workers.sh --images
```

**1. `--images` installs the picture dependencies, about 6 GB.**
- **PyTorch:** aarch64 CUDA wheels from `download.pytorch.org/whl/cu130`. On the GB10 (sm_121), PyTorch warns that sm_121 is not in
  its list; that warning is expected, because sm_120 kernels run on it. If cu130 fails, the installer tries cu129, then cu128.
- **The rest:** diffusers 0.41.0 (the same pin as the PC), transformers, accelerate and EasyOCR.
- **Checks:** a bf16 matmul on the GPU, and that `Flux2KleinPipeline` and `QwenImagePipeline` import.
- **The token:** it asks for a **Brand Manager worker token** (`pcw_...`). Make a new one in Admin › Brand Manager › Settings › AI ›
  Workers, named "Spark". It shows once.
  - A separate token lets Admin show the PC and the Spark separately.
  - It also means a late upload from one machine can never be credited to the other.
  - The PC's `PRICECHAT_WORKER_TOKEN` in `C:\AI\price-chat\worker\worker.env` also works.

**2. `--download-models all` downloads as `pricechat-worker`, through its firewall, into `/var/lib/pricechat-worker/hf`.**

| Model | Download |
|---|---|
| `black-forest-labs/FLUX.2-klein-4B` (Apache-2.0) | **~16 GB** |
| `Qwen/Qwen-Image-2512` (Apache-2.0) | **~58 GB** |
| EasyOCR English | ~0.1 GB |

- You need about 80 GB free. A stopped download resumes when you run it again.
- If Hugging Face answers 401/403, accept the model's terms on its page, then paste a **read-only** HF token at the hidden prompt.
  It is used for that one download and not saved.

**3. The second `--images` starts the picture worker once the models are on disk.** You should see
`PASS pricechat-images.service active, claiming`.

**If torch with CUDA will not install, step 2 stops here.** The table says `WARN deps:images`. The intel worker is not affected.
Fallback for later: run the picture worker inside NVIDIA's NGC PyTorch container (`nvcr.io/nvidia/pytorch`, a release newer than 25.09,
which lacked GB10 support), with the same user, firewall and gate. That is not built tonight.

**Send back:** each table.

---

## Step E: start and verify

```bash
systemctl status pricechat-intel --no-pager | head -12
journalctl -u pricechat-intel -n 30 --no-pager
sudo bash ~/pricechat-worker-src/worker/spark/install_spark_workers.sh --check-only
```

**What you should see:**
- `active (running)`.
- `intel worker 1.5.0 ready: Config(server='https://api.pricechat.live', model='qwen3.8:27b', ..., token=set)`.
- No `refused` lines.

**On Railway (Admin):**
- The Terminal ops strip and the Intelligence page show the intel worker online.
- Its GPU reads `NVIDIA GB10 (DGX Spark)` and its boot time is the Spark's.
- While the PC is still on, the two share one worker row, so the GPU name alternates between the 5090 and the GB10 every heartbeat.
  That is expected and harmless.

**A real job:**
- In Step F you switch off the PC's intel task. After that, every intel job goes to the Spark.
- Watch: `journalctl -u pricechat-intel -f | grep -E "accepted|failed"`.
- A line `job 12345 (editor.decide, ...): accepted in 8.3s` is a real job, done on the Spark and accepted by Railway.
- How soon one comes depends on the queue. Growth, comedy, radar and editor jobs usually arrive within minutes.

**Send back:** the status and journal lines, plus the first `accepted` line.

---

## Step F: switch the PC off (only after Step E shows `ready`)

**1. In PowerShell on the PC, as Administrator.**
- The intel task runs at startup with no window (S4U), so stopping it needs elevation.
- **Disable comes first**, so the 15-minute watchdog trigger can't start the workers again.

```powershell
$tasks = "Price Chat Intel Worker", "Price Chat News Desk GPU"
foreach ($t in $tasks) { Disable-ScheduledTask -TaskName $t | Out-Null; Stop-ScheduledTask -TaskName $t }
Get-ScheduledTask -TaskName $tasks | Select-Object TaskName, State
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object CommandLine -match "start_intel|start_newsdesk_images" | Select-Object ProcessId, CommandLine
```

**What you should see:**
- Both tasks are `Disabled`.
- The last command prints nothing, so no PC worker process is left.

**The picture task:**
- Disabling it on the PC is right even if you skipped Step D.
- With no picture worker online, Railway simply makes no picture jobs.

**2. On the Spark, watch the first jobs arrive** (Step E). After one `accepted` line, shut the PC down.

Running both machines at once is safe, so there is no rush. Every job is claimed with a lease (see "Lease safety" below).

**Send back:** the PowerShell output and the first Spark `accepted` line.

---

## Step G: rollback (any time)

**On the Spark.** Stop Price Chat's workers. This doesn't touch Vortex, Ollama or Kiwi.

```bash
sudo systemctl disable --now pricechat-intel pricechat-images
# or remove the units and the firewall chain (keeps the user, models and tokens):
sudo bash ~/pricechat-worker-src/worker/spark/install_spark_workers.sh --uninstall
```

**On the PC (PowerShell as Administrator).** Bring the PC workers back:

```powershell
foreach ($t in "Price Chat Intel Worker", "Price Chat News Desk GPU") { Enable-ScheduledTask -TaskName $t | Out-Null; Start-ScheduledTask -TaskName $t }
Get-ScheduledTask -TaskName "Price Chat Intel Worker", "Price Chat News Desk GPU" | Select-Object TaskName, State
```

**Pause Price Chat for your own heavy work:**
- `touch /run/kiwi-owner/busy` is read by the GPU broker: it grants no new lease to any customer tenant (Kiwi and Price Chat) while it
  is fresh. Price Chat jobs that can't get a lease fail back to Railway's queue; pictures fall back to the post's own visual.
- `rm /run/kiwi-owner/busy` resumes them. The flag also expires 15 minutes after its last touch.
- Or, from your Vortex: `python3 -c "import gpu_lease_client as g; g.pause(True, ttl_s=3600)"` (owner only; `g.pause(False)` resumes).

---

## Reference

### Memory budgets

The Spark has 128 GB of unified memory, shared by the CPU and GPU.

| Unit | MemoryMax / High | Why |
|---|---|---|
| `pricechat.slice` | 52 G | the two workers together |
| `pricechat-intel.service` | 1 G / 768 M | The process is HTTP only (~100 MB). Its model memory lives in **ollama.service**, which is yours and is not changed: `qwen3.8:27b` ~17-20 GB while warm (30 min after its last job, `INTEL_KEEP_ALIVE=30m`), `nomic-embed-text` ~0.3 GB. On a model you already had, Ollama's defaults apply instead. |
| `pricechat-images.service` | 48 G / 44 G | Qwen-Image-2512 peaks at ~42-45 GB: transformer stored in fp8 ~20 GB, Qwen2.5-VL-7B text encoder ~16.6 GB, plus VAE, activations at 1536x864 and the CUDA context. klein peaks at ~17 GB. One model at a time, unloaded after 180 s idle. `PCW_CUDA_MEM_FRACTION=0.33` (~42 GB) caps CUDA allocations too, because the cgroup may not see the driver's memory on the GB10. |

**Other limits:**

| Setting | Intel | Pictures |
|---|---|---|
| Swap | none | none |
| CPUQuota | 100 % | 400 % (of 20 cores) |
| Nice | 5 | 10 |
| OOMScoreAdjust | 300 | 700 |

- Under memory pressure the kernel kills the Kiwi worker first (800), then Price Chat's pictures (700), then intel (300). Your Vortex
  isn't changed.
- The intel worker also refuses a job instead of loading its model when Ollama already holds `OLLAMA_MAX_LOADED_MODELS` models, so it
  never evicts yours.

### GPU admission: the Spark's GPU broker (one resource manager for every tenant)

Owner decision 2026-12-17: `gpu_lease` (619vortex/BRAIN `gpu_broker.py`, `docs/platform/GPU_BROKER.md`) is the single resource
manager on the Spark, for the owner's Vortex, Kiwi and Price Chat. No worker bypasses its admission. The earlier file gate
(`/run/spark-gate`, its `heavy.lock` and `breaking.*` flags, and `kiwi-shared-gate.patch`) is retired; the installer removes it.

- **Identity:** the broker listens on `/run/vortex-gpu/broker.sock` (group `vortex-gpu-clients`) and knows the caller by its uid
  (`SO_PEERCRED`): `pricechat-worker` is tenant `pricechat`. Nothing the worker sends can change that. The isolation check proves it
  (`iso:gpu_broker_tenant` must answer `pricechat`).
- **Every GPU job takes a lease** (`worker/pricechat_worker/spark_gate.py`, over the vendored `gpu_lease_client.py`):
  - pictures: one lease per unit, sized `image:qwen` 46080 MB or `image:klein` 18432 MB;
  - intel: one lease per job, `llm` 1024 MB (its model is resident in Ollama);
  - breaking work (klein pictures, intel jobs with priority `breaking`) asks for class `service`, everything else `batch`. The broker
    serves `service` first, ages waiters so nothing starves, and always puts the owner first.
  - Leases are renewed in the background and released at the end; a crashed process's socket closes and the broker ends its lease.
  - Sizes can be tuned with `PCW_GPU_MEM_MB_<KIND>` (e.g. `PCW_GPU_MEM_MB_IMAGE_QWEN=44000`) in `/etc/pricechat-worker/worker.env`.
- **No lease, no work.** If no lease comes in time (breaking pictures wait up to 120 s), or the broker refuses (`mem_cap`,
  `quota_exhausted`, owner pause) or isn't reachable, the job fails back to Railway's queue; a picture then uses the post's own visual.
  The old gate let breaking pictures render without the lock after 120 s; that bypass is gone.
- **The broker's tenant config** (`/etc/vortex-gpu/tenants.json`, root-owned) sets Price Chat's limits. Its `mem_cap_mb` must be at
  least **46080** (Qwen-Image's lease), or every Qwen picture is refused (`mem_cap`). The example file in BRAIN ships 24576.
- **Owner busy:** the broker reads `/run/kiwi-owner/busy` itself; while it is fresh no customer lease is granted. The workers also
  read it only to avoid claiming a job that would just wait.
- **Off the Spark** (the Windows PC, tests, `PCW_GATE=off`) none of this runs and the workers behave as before.

### Lease safety (checked in `backend/app`, commit 734f039)

**Intel (`app/intel/channel.py`).**
- **The claim:** an atomic `UPDATE ... WHERE status='queued'`, where only one claimer gets rowcount 1, plus a single-use nonce.
- **Results** are HMAC-signed. They are accepted only with a live 120 s lease, the same nonce and the same worker. An expired lease is
  re-queued with the nonce cleared (`app/intel/router.py`), so a late answer gets 409.
- **Safe with both machines on.**
- **One caveat:** the PC and the Spark share one worker row, so the heartbeat info flips between them. A machine whose Ollama is down
  can briefly make Railway route to the cloud fallback, until the other's next heartbeat (≤ 30 s).

**Pictures (`app/newsdesk/render_queue.py`).**
- **The claim:** the same atomic update, with a 6-minute lease.
- **Results** are accepted only while the job is `claimed` by the same worker. There is no nonce.
- **Safe with both on.**
- **With a separate Spark token,** a late upload after a lease expiry is refused.
- **With one shared token,** it could be accepted for the job the other machine re-claimed. That still means one picture for the job,
  never a duplicate post.
- **The Spark is slower than the 5090**, so the worker no longer starts another lettering retry that would outrun the lease, and
  `PCW_IMAGE_TRIES=2`.

**Committee LLM calls (`cm_llm_jobs`)** are answered by your Vortex through `/api/vortex/claim`, not by these workers, so they are
unaffected.

### What stops when the PC is off (cannot move tonight)

| PC component | What stops | Could it move to the Spark later? |
|---|---|---|
| **Invite Manager desktop app** (task "Price Chat Invite Manager", `C:\AI\price-chat-invite-manager`, 127.0.0.1:8717/8718) | Admin › Growth (Invite Manager) shows offline. No invite sending, reply polling or drafts. Its 6 Telegram account sessions stay on the PC. | Not as is. The sessions are encrypted with Windows DPAPI for your user. Moving them means logging those accounts in again on Linux and a consent review. It is personal-account automation, so it belongs in an owner tenant, not in `pricechat-worker`. |
| **World Monitor bridge** (task "Price Chat World Monitor", `start_worldmonitor.pyw`, needs the Windows World Monitor app's sidecar) | Admin › World Monitor › Desktop app goes stale. The News Desk loses those signals: earthquakes, risk scores, FAA, cyber and macro. They are signals only; nothing posts from them. | Yes, with work: the app is open source with a Node sidecar. It would need an aarch64 Node sidecar run headless under its own user. |
| **Brand Manager video worker** (Startup shortcut "Price Chat AI worker", `start_worker.pyw`, Wan2.2-TI2V-5B video, Kokoro voice, FFmpeg, Ollama gemma4:31b scripts) | Brand Manager / Short Market video renders wait in their queue, leased, and resume when the PC is back. | Yes. All Apache-2.0, and the GB10 has the memory. It needs its own port and a speed benchmark first. Not tonight. |
| **PC Ollama** (Startup "Ollama") | Only the PC workers above used it. | n/a: the Spark uses its own. |
| **Ops scripts run by hand** (`price-chat-ops/headline_monitor.py`, `ops/r1`) and Claude sessions on the PC | Only when you run them. | Manual tools, not services. |

**Telegram bots, publishing, Predictions, GUMMY/BAKED, Kiwi VPN and payments all run on Railway** and are unaffected.
