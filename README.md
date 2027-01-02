<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->
# QwenPool | Final prototype prerelease

## Quick start: host or use the swarm (no coordinator required)

1. Download the matching **QwenPool Applet** from a corresponding, reviewed [prototype release](https://github.com/Ace6Rings/QwenPool/releases), verify its SHA256, then run it as your normal user. Install and sign into Tailscale, in your group's authorized tailnet, before connecting. The applet uses Tailscale peer discovery. Use an isolated, trusted tailnet without outside shared devices; shared-peer membership and cross-PC authorization are not yet fully qualified. Do not expose any listener publicly.
2. **Host a model** on the PC doing inference: choose **Host Model**, review the available engine and settings, then **Start hosting**. A managed engine starts automatically from its saved settings; an existing server must already be running. The status must say ready/online. You can choose Synthetic demo for a connectivity-only check without a model.
3. **Use the swarm** on a calling PC: choose **Caller API**, click **Generate API key** to start the proxy and obtain a new key, then copy the displayed Base URL, key and model ID into your OpenAI-compatible client. The default Base URL is `http://127.0.0.1:18767/v1` and the model is `qwenpool/auto`. If there are zero swarm hosts, ask a host to start hosting. Keep the key secret; revoke it from the app when no longer needed. Keep Caller API running during requests.

Switch between Host Model, Caller API and Coordinator without stopping any active role. The Coordinator, when used, is optional owner administration. This is an unsigned prototype for trusted peers, not a public service; physical cross-PC real inference remains unqualified.

## Legacy coordinator and terminal flow (optional)

The following ZIP/terminal tools are only for older coordinator-based setups. The standalone applet above is the recommended starting point; do not mix its direct swarm with this legacy flow.

1. Extract the entire legacy Windows ZIP. Keep the inner ZIP intact. Use a normal Windows account with Python 3.10+ and Tk. Join the intended Tailscale network.
2. Run User.cmd. Select the coordinator, verify its address with the admin, then Approve & remember and Connect.
3. If you see a permissions error, run Check-Caller.cmd. Caller approvals use a separate private LocalAppData/QwenPoolCaller-v1 folder. You may need to approve the coordinator again.
4. Reconnect after a restart or host change. Never select a friend's caller PC as coordinator.

## Legacy multiple hosts and API keys

Upgrade the coordinator first. Connect as a caller and follow the 3-step bar (`1. Select coordinator` → `2. Connect` → `3. Chat & API keys`).

* **Multiple hosts & one-click hosting:** Hosts inside your tailnet just click **Start hosting** — no device approvals and no per-prompt approvals (incoming prompts are auto-approved by default, with an optional checkbox to switch to manual review). Pick a host from the **Host** dropdown to view its separate conversation history, or tick **All hosts** to send one prompt to every connected host in parallel with per-host elapsed times. Click **Refresh hosts** at any time to discover newly registered hosts or update Ready/Busy status **without disconnecting or revoking your API keys**. Up to 64 remote hosts can register. Friendly host names appear alongside model IDs (`coordinator/local-model`, `host-0123456789ab/demo`) without exposing host IP addresses.
* **Unlimited API keys & optional Swarm Proxy:** Click **API keys & Proxy** to start/stop the OpenAI-compatible proxy (`127.0.0.1:18767/v1` by default, or bind to your Tailscale IPv4 to share across your tailnet, with a configurable port) and generate **unlimited** API keys. Keys default to **full swarm access** (all hosts + **`qwenpool/auto`** round-robin load-balancing, including newly joined hosts). Optional per-host scoping is also available. Use the built-in **Copy cURL**, **Copy OpenCode JSON**, and **Copy Python** snippet buttons.
* **Linux terminal commands:** `/hosts`, `/use N`, `/all PROMPT`, `/refresh`, `/proxy [PORT|stop]`, `/api`, `/key [NAME]`, `/keys`, `/revoke ID`, `/revoke-all`, `/new`, `/exit`. Avoid recording the terminal when printing a new key.
* **Supported API:** `GET /v1/models`, `GET /v1/models/<id>`, and `POST /v1/chat/completions` with Bearer authentication. Text only (accepts plain strings or text-only content arrays). Streaming clients receive one buffered SSE reply (with optional `stream_options.include_usage`) followed by `data: [DONE]`. System and developer messages become labeled user text. `response_format: null` and `{"type": "text"}` are accepted. Host settings control sampling and output limits. Disable tools, images, structured output, and Responses API mode.

Legacy admin setup
Allow TCP 18766 to the coordinator only over Tailscale. **Devices already on the same tailnet can connect automatically without manual approval** (the coordinator console itself stays local and secured). Use **Deny** or **Revoke** anytime to block a specific device, or untick **Allow same-tailnet devices without approval** on the coordinator to switch back to explicit-approval mode. Both the coordinator and serving host can read prompts. Only use trusted machines.

## One-file setup launcher (legacy full-repository checkout only)

The standalone release source ZIP is the explicit applet/build/test allowlist, not a complete archive of the legacy platform bootstrap scripts. Obtain matching full tagged repository source to inspect or use the historical launchers below; do not mix older launchers with a newer standalone binary.

For the pinned older legacy release only, run **`bash QwenPool-Setup.sh`** (Linux, macOS, or Windows Git Bash) or double-click **`QwenPool-Setup.cmd`** (Windows) for a single guided menu covering User, Host, Coordinator, Host-on-Ace, environment/firewall checks, and full local self-verification (`bash QwenPool-Setup.sh verify`).

## Standalone Applet (Windows & Linux)

For the most stable hosting and calling experience, run the **T3 Code-styled QwenPool Applet** (`QwenPool-Applet-windows-x86_64.exe` / `Applet.cmd` on Windows, or `QwenPool-Applet-linux-x86_64` / `./Applet.sh` on Linux):

* **System tray, Tailscale sign-in & auto-reconnect** — Built-in **Sign in to Tailscale** button when offline (opens official browser SSO via `tailscale up` and auto-detects login every 5s), exponential-backoff reconnection, live uptime/retry counters, tray quick-actions (Start/Stop, Restart, API keys & Proxy, Auto-reconnect toggle, Quit), and optional close-to-tray.
* **3 independent concurrent roles** — Switching between `Caller API`, `Host Model`, and `Coordinator` tabs **never stops** any running role. A single PC with permissions (like the tailnet owner) can run **all 3 roles simultaneously**.
* **Interface design** - Original native workspace navigation, scoped browser conversation and composer layout inspired by the [VS Code Chat view](https://code.visualstudio.com/docs/agents/run/chat-view) and [model picker](https://code.visualstudio.com/docs/agent-customization/language-models). No third-party interface code or assets are included. The direct Caller API remains a proxy/key dashboard; the separate authenticated workspace chat uses its scoped caller gateway, not the direct peer-to-peer API proxy.
* **Caller API (no coordinator required)** — Discovers tailnet hosts directly on TCP `18768` (including self) without exposing specific desktop names or IPs. Gives callers a clean **analytics strip** (`SWARM HOSTS`, `CALLING NOW`, `REQUESTS`, `AVG LATENCY`, `EST. TOKENS`, `ERRORS`), **Swarm Proxy** controls (`127.0.0.1:18767/v1`, `qwenpool/auto`), and an **unlimited API key generator** with cURL / OpenCode JSON / Python snippets.
* **Host Model** - Run `Start-QwenPool-Host.cmd` on Windows or `python applet.py --role host`. Open **Select models**, choose a mode, click **Use selected model**, then **Start hosting**. Direct hosting uses TCP 18768 and auto-approves requests by default. Use trusted peers. Stop hosting to change settings.
  * Synthetic demo runs without a model.
  * Launch llama.cpp uses a local llama-server executable and the selected GGUF. Choose the first shard for split models. The server needs --api-key-file and --slots support.
  * Launch Swift appears with the installed Windows Qwen-Strata-Windows-Test w8 setup. It copies the profile into private session storage with 9 threads, 64K context and 512 MiB conversation cache. Allow at least 12 GiB free RAM. Stop other Strata instances before starting.
  * Existing local server connects to 127.0.0.1 using its port and server API key. Use a dedicated server advertising one model and idle /slots. Match context to the server. The worker stores its key privately. Stopping hosting leaves this server running.
  * Direct real-model hosting defaults to 4096 output tokens and 600 seconds. The worker accepts up to 32768 output tokens and 1800 seconds. Output is reduced to leave room for estimated prompt tokens. The scheduler can reject requests that exceed the time estimate. The applet remembers the engine, paths, limits and existing server key in private local settings. Start hosting launches the saved managed engine and loads the model automatically. Without saved settings, a detected Swift installation is selected. Otherwise choose your engine once. Existing server mode connects to an already running server. Missing configurations require explicit selection.
* **Updates** - Click **Check updates** to look for a verified release, or enable **Check updates automatically** for this app session (every six hours). Prototype releases are excluded unless you select **Include prototype releases**. A complete release must have both platform applets, SHA256 asset digests, and a `SHA256SUMS.txt` whose first source marker is `# source-commit: <exact 40-character commit>` matching its GitHub tag and target commit. Older or incomplete releases are not advertised as verified. CI-build links are fallback evidence, not complete prereleases; both executable packaging and the exact commit's full source regression must pass before the app presents a tested CI build; sign into GitHub to download an artifact. Check the SHA256, quit QwenPool and replace the executable manually. No remote code or automatic installer runs. Both toggles reset when the app exits.
* **For a first session** - Sign into Tailscale first. On the serving PC, choose **Host Model** and **Start hosting**; select an engine only if not already saved. A failed local setup stops rather than retrying endlessly; the Host status explains what to fix. On the calling PC, choose **Caller API**, click **Generate API key** (it starts the proxy if needed), then copy the URL, key and model ID into your coding client. Use `qwenpool/auto`; zero swarm hosts means there is currently nothing to call. Treat keys as passwords; revoke a key to disable it. Keys are cleared when the caller session ends, not merely when the proxy is stopped. Coordinator is optional.
* **Coordinator (owner administration only)** — Strictly for the **Tailscale network owner** (verified live via `https://tailscale.com/cap/is-owner` on an untagged node in `tailscale status --json`). Optional for API calls; manages peer policy, `Deny` / `Revoke`, and live swarm overview.
* **Build from source** — `python build_applet.py --out dist --name QwenPool-Applet` (uses PyInstaller; see `.github/workflows/build-applet.yml`).

Choose ONE coordinator mode
* Coordinator.cmd runs the relay. On a separate computer run Host.cmd, select the coordinator, approve it and Register model. Start with simulation. Real inference requires a dedicated keyed loopback llama.cpp server with /slots. The remote host reviews prompts.
* Host-on-Ace.cmd runs the Windows coordinator and local model together. Local prompts from approved callers run automatically by default at each startup. Untick Auto-approve for manual review. Updated callers choose hosts directly. Legacy default buttons affect older clients only.

Ace requires these existing files under your Windows home folder in Documents/Codex/LocalQwen
  apps/llama/llama-server.exe and its runtime libraries
  models/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf
  models/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf
Use a compatible llama.cpp build with CUDA and the specified model. Keep local ports 8096 and 18765 free. No model files, credentials or prior approvals are included.

One request per host at a time. This is a desktop chat prototype. Check.cmd runs the application checks. Linux instructions are included with the Linux download.

See [Linux setup](linux/START-HERE.txt) in the matching full tagged repository checkout for legacy Linux desktop and terminal launchers; these are not part of the standalone applet source ZIP.

## Prepare a new prototype release (maintainers only)

Use conventional SemVer tags: release candidates `v0.1.6-rc.4`, `v0.1.6-rc.5` and stable releases `v0.1.6`, `v0.1.7` when independently qualified. Do not use “final” suffixes or recycle historical tags. The draft workflow is prerelease-only; stable promotion is a separate review. Older prototype labels stay unchanged and remain manually discoverable when their source and asset checks pass. Numeric release-candidate order is used for manual update suggestions. When a unique published release matches the installed source commit and its manifest for both binaries and the source ZIP, only a strictly newer version on descendant source may be suggested; unknown or conflicting installed version metadata links only to the general releases page. Source/manifest matching is not executable attestation. All update downloads remain manual; future automatic activation would require independently verified immutable artifact provenance, a versioned installed-build identity, consent and rollback.

After the exact `quick-sessions` commit completes both **Build QwenPool Applet Executables** and every **Synthetic regression** matrix job, manually dispatch **Prepare QwenPool Prototype Draft** with that commit, both successful Actions run IDs and an unused tag such as `v0.1.6-rc.4`. The workflow file must first be reviewed and merged into the repository's default branch (`main` at the time of writing) to enable manual dispatch in GitHub Actions; a `quick-sessions`-only commit is not enough. Choose `quick-sessions` as the workflow ref. Use a fresh successful build run (not a rerun, because artifact metadata does not bind a rerun attempt). It verifies same-repository/head/job identity and both ZIP artifact SHA256 digests, extracts exactly the expected applet binaries, archives only the checksum-verified public source allowlist, and writes a new source-marked release manifest. The preparation job has only read permissions; it stages the exact five files and anchors the transferred manifest SHA. A separate final job has release-write permission, rechecks both CI runs and all prepared file hashes, and creates an unpublished prerelease draft only. Review the four asset digests and corresponding source, independently qualify native GUI/peer behavior, then publish manually if appropriate. A failure may leave a partial **unpublished** draft for manual review; the workflow never deletes, edits, overwrites or publishes existing releases. Do not attach outdated binaries or source bundles to an old tag.

## Legacy relay session behavior

Both PCs initiate outbound connections to the coordinator. The host keeps its connection open. The caller contacts the coordinator for discovery and each chat request. The coordinator relays messages over the registered connection and never gives either side a direct connection to the other. Both coordinator and host can read prompts. No gateway credential is sent to either client over the tailnet. Each device approval covers the entire computer.

Remote hosts register independently. If the host changes or the coordinator restarts, reconnect before sending further messages. No automatic replay. Revocation cannot retract data already delivered or guarantee cancellation of running inference. Network sign-in and key expiry still apply. Device decisions are stored under %LOCALAPPDATA%/QwenPoolDevices. Real backend settings stay under %LOCALAPPDATA%/QwenPoolQuick/worker.

Check.cmd runs a local synthetic diagnostic. This is a desktop chat preview. Physical three-PC networking and real inference still require field verification. The underlying pilot displays 0.1.6-rc2. The legacy numbered modes below are separate tools and are not needed for this flow.

---
# Previous releases (historical)

Share a local AI model with approved friends. Each host controls which requests run on their PC.

## Try QwenPool on one Windows PC

[**Download QwenPool-0.1.6-rc2.zip**](https://github.com/Ace6Rings/QwenPool/releases/download/v0.1.6-rc2/QwenPool-0.1.6-rc2.zip) · [Python for Windows](https://www.python.org/downloads/windows/) · [Full setup guide](https://github.com/Ace6Rings/QwenPool/blob/v0.1.6-rc2/START-HERE.md)

You need **Windows and Python 3.10 or newer**. The demo simulates a model on your PC. You can try both sides without a GPU, a model download, a second computer or a VPN.

1. Right-click the downloaded ZIP and choose **Extract All**. Open the extracted folder.
2. Double-click **START-HERE.cmd**. Choose **1** to check your setup. Look for **Local synthetic checks complete**.
3. Open **START-HERE.cmd** again and choose **2**. Leave that window open.
4. Open the two addresses from the window in separate browser tabs. Copy the **owner key** into the **Host** tab and the **caller token** into the **Caller** tab.
5. Send “Hello” in **Caller**. Switch to **Host** and click **Approve this job**. Return to **Caller**.

You should see **“Synthetic quickstart passed. No real model ran.”** Press Enter in the terminal to end the demo. The temporary keys expire when it closes.

**Keep both keys private.** If anything fails, share the step number and error message only. Leave out keys, screenshots of the terminal, prompts and personal files.

### Testing with friends

Have each friend pass the local demo first. The [multi-PC guide](https://github.com/Ace6Rings/QwenPool/blob/v0.1.6-rc2/START-HERE.md#persistent-test-with-a-coordinator-and-a-worker) covers the private coordinator, host consent and individual caller tokens. Joining the network alone does not grant access. Keep dashboard and model ports private.

This prerelease is for synthetic testing. Real Swift/Basalt inference, physical GPU release and cross-machine pairing still need verification. Use the named ZIP above for the tested build.

<details>
<summary>Archived 0.1.5 technical reference and SSH relay format</summary>

# QwenPool 0.1.6-rc2 | Historical reference below

**Use [START-HERE.md](START-HERE.md) for this pilot.** The following archived notes describe an earlier build. Its setup, checks, release guarantees and packaging instructions do not apply to RC2.

---

# Qwen Pool 0.1.5 candidate
<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->

**Private, opt-in inference swarm for local AI models.** A coordinator routes independent requests across available consenting PCs. Each contributor runs their own resident model and can see, approve, pause, or revoke its use. Callers select model/effort/lane, not machines. No split-model inference, remote shell, telemetry, new account service, or public AI endpoint.

## Quickstart — synthetic, one PC, no real model

1. **Launch the synthetic server:** run the release executable with the arguments demo-model --port 8097. Source fallback: python entry.py demo-model --port 8097. This server returns a fixed dummy response and never runs real inference.
2. **Launch worker desktop:** qwenpool worker-desktop (Windows: qwenpool.exe worker-desktop), or use the source START-WORKER.cmd. In the visible worker window choose Show owner dashboard key, open Permissions, and authenticate locally. Set endpoint http://127.0.0.1:8097/v1, exact model synthetic-demo, alias demo, project synthetic-test, and permitted task lanes. Save. Go online, initially with per-job approval.
3. **Launch coordinator:** qwenpool coordinator (source: python entry.py coordinator, or START-COORDINATOR.cmd). Open http://127.0.0.1:8764/ with its temporary owner key from the console. Create approved project synthetic-test, register This PC (local worker, no SSH), then grant yourself an individual caller token for that project and interactive lane. The token is shown once; keep it private. Do not share tokens.
4. **Use chat:** http://127.0.0.1:8765/. Sign in with your individual token, send a test question, approve it in the host worker. Expected text: “Synthetic quickstart passed. No real model ran.” Worker owner sees job/caller information and local metadata audit. Ordinary caller does not see that audit.
5. After the synthetic test, select your already-running trusted local inference runtime and model, update capabilities and consent explicitly. To add friends: each owner installs/runs a worker, reviews project/caller grants, and pairs through a verified dedicated SSH key on an approved private network. Never expose public ports. T3/OpenCode uses the caller gateway as a scoped custom provider; see below.

**Release gate:** source and controlled synthetic tests only are not equivalent to independent production security certification. Verify native Windows, Linux platform compatibility, live T3/OpenCode and actual model behavior before real projects. A native Linux release only runs on a compatible system with required OS libraries. Windows must be compiled and tested natively. Custom executables are unsigned.

## Install and run

- **Native archives:** extract the entire one-directory bundle, keeping its internal read-only assets with the executable. No administrator privileges or installation required. Use qwenpool.exe on Windows or ./qwenpool on Linux; launch without arguments for the desktop worker; coordinator, worker --no-browser, demo-model, pairing-info, relay, and --version are command modes. Do not relocate only the executable or use its transient packaging directory as the SSH target. State, config, keys and audit remain in the owner's separate user data directory.
- **Portable source:** Python 3.10+ with Tkinter for desktop GUI. Windows INSTALL.cmd explicitly asks before copying its source application/license files to the current account's LocalAppData\QwenPool\app. Alternatively run python entry.py worker-desktop or python entry.py coordinator in the extracted folder. Linux users can use python3 entry.py worker --no-browser and open the local dashboard. If Python is absent, install from an official trusted source separately: https://www.python.org/downloads/.
- The application does not install models or third-party runtime packages, start automatically, request elevation, create accounts, change SSH/firewall/system settings, or use the internet. The owner separately runs their selected trusted local model server, e.g. a configured OpenAI-compatible loopback endpoint such as http://127.0.0.1:8096/v1 or http://127.0.0.1:8080/v1. The exact backend model identifier is configurable, not tied to a hardware brand or one model.
- Coordinator owner admin http://127.0.0.1:8764/, caller chat/API http://127.0.0.1:8765/, worker owner dashboard http://127.0.0.1:8766/. Bind loopback only. Admin/worker owner dashboard keys are randomly generated per process, entered out-of-band from owner console/native window, never in public page HTML or URL/storage. Lock/reload discards browser memory. Never tunnel owner ports.

## Individual caller permission and host transparency

Coordinator owner creates a project (explicit approval for its text scope), then issues a separate **individual caller credential** for one named authorized person, one project and selected task lanes. One-way SHA-256 hashes of high-entropy tokens are saved; plaintext caller token is shown only on grant creation or explicit rotation. No raw token appears in lists or logs. Older shared project tokens are invalidated on upgrade; create new named grants. Each caller gets their own active/queued job cap (default four, owner configurable 1–16), caller-specific job list and cancellation. Same-project membership does not allow other people's job metadata/cancel. To share broader access deliberately, issue the relevant scoped grants rather than reusing tokens.

Disable a caller/project to block new requests and cancel existing work; re-enabling is reversible and reactivates the same caller bearer. For permanent invalidation rotate that individual's token (old bearer unusable forever), or keep the old grant permanently disabled. Token rotation does not automatically grant new project or lane scope. Owner-only token issuance/rotation returns a new bearer once; keep it private. Permissions must be explicit and are rechecked at dispatch, including already-authenticated requests waiting to submit. Critical lane admission headroom protects against a queue filled by ordinary requests.

Every host can review their own pending and active input context in the authenticated worker UI, including the **paired coordinator's authorized caller label/ID**, project, model alias, lane and purpose. Labels are coordinator assertions within a trusted pairing, not independent legal identity verification. Pending/active text stays in RAM; the bounded host-only metadata audit records name/ID, project, model, lane, fixed safe purpose label, receive/start/end/estimated duration/status. No automatic prompt-content or raw token persistence in audit. Owner config controls audit retention (default 200 entries/7 days, configurable 10–2000 and 1–30 days), clear deletes past records; active jobs may record end status later. Idle maintenance persists pruning. Worker models may have their own logs; configure those separately. Purpose is a predefined category, not arbitrary secret text.

Startup is paused. A worker settings change is committed to memory only after the complete prospective record is saved; failed writes preserve the prior settings, pause the worker and require a successful reviewed save before resuming. If a revocation cannot be saved, it is still applied in the running process, current work is suppressed/cancelled, and the app reports that saved settings/credentials may be older. Resolve storage and save the reviewed restrictive settings before restart. Host can approve each pending job or explicitly remember a reviewed caller for later time-limited automatic approval; timed consent applies only to individually remembered callers of approved projects, not new callers. The host can locally deny/revoke a caller, revoke a project, or pause/revoke the whole worker. Restore a deny entry only reopens per-job review; local project re-grant requires explicit permission changes. A stale settings form cannot silently undo a revoke. Pending/active work is cancelled and further retained result/events suppressed where possible. Data already transmitted to a host or caller cannot be recalled. Stale coordinator health may permit one SSH-encrypted submission to reach a newly revoked host before rejection; such a submission does not authorize new inference. Model runtime GPU cancellation behavior varies; timeout interrupts the app's own connection, then pauses worker until owner confirms its engine is ready.

## Heterogeneous fleet and swarm skill

Up to **32 PCs**, one active inference slot per participating PC, up to 64 active/queued coordinator jobs. All endpoints must run the same protocol version 0.1.5; prior versions are incompatible. Submit includes the exact version and worker's opaque capability revision observed during heartbeat, so changed in-app model/permissions/settings reject stale dispatch before inference. This is not automatic detection of a model engine silently changed outside Qwen Pool; owner must pause and reverify after changing their runtime. No pooled model tensors or unmanaged concurrent GPU requests.

- **Interactive / qwenpool/auto:** choose fastest estimated eligible available finish. Default max output 512.
- **Bulk / qwenpool/bulk:** necessary bounded repetitive or low-difficulty work; prefer an adequate slower or bulk-only node so stronger PCs can handle harder/critical tasks. Send independent long tasks early. Default max output 1024.
- **Critical / qwenpool/critical:** only workers whose owner explicitly confirms independent relevant model quality tests. Faster hardware does not imply smarter code. Estimate shortest compatible finish. Default max output 2048.
- **Explicit model:** qwenpool/ALIAS, qwenpool/bulk.ALIAS or qwenpool/critical.ALIAS. Model aliases are arbitrary, not machine identifiers. Real alias up to 55 chars; auto, bulk, critical and lane prefixes reserved. Explicit alias, owner-granted lane, output/context/time limits, supported tools/reasoning and project scope always override speed preference.
- Critical jobs get queue priority, then Interactive, then Bulk; no running job is preempted. Owner reserve (default one ready fastest qualified critical slot per enabled project's overlapping capacity) protects top-ranked nodes from Bulk. Mixed idle capacity can take Bulk if spare beyond reserve and every compatible higher-priority queued job retains one virtual ready-worker claim. Virtual matching cannot reserve an actual worker, preempt an execution, drop an earlier claim, or move it to a materially slower estimate (the existing soft-affinity tolerance). An already reserved request is not counted twice. Set reserve 0 explicitly to permit unrestricted mixed-node spillover. Interactive work can still use a mixed slot; designated critical-only nodes are the hard guarantee against noncritical tasks. This is scheduling, not real-time reservation across hostile/untrusted peers. Default four global admission headroom slots kept for Critical and an additional four slots for Interactive, both owner-configurable 0–16. Bulk cannot occupy these reserved admission slots. Global 64 and per-caller limits are enforced before a streaming HTTP 200; over-capacity requests return HTTP 429 without eviction.
- ETA uses declared generation rate/TTFT or observed end-to-end usage and when available streamed first-content/decode statistics. Prompt-length scaling is an estimate. No assumption that all hardware is identical; owner-declared memory budget is informational, actual runtime owns memory. Verify model quality and actual context limits on representative fixtures. Requested owner output/context/time caps are explicit. Conflicting max_tokens/max_completion_tokens are refused; one normalized max_tokens field goes to the backend. Auto reasoning uses the owner-approved backend default; Off maps to none, Low/Medium/High only if supported. Alternate reasoning/chat_template_kwargs overrides and conflicting extra_body values are rejected.
- Queue wait up to 30 seconds; job total deadline up to 1,950 seconds including queue/approval, local inference hard wall deadline separately owner-set 10–1,800 seconds. Approval expires after 120 seconds. Terminal coordinator job metadata retains up to 256 recent completed items for up to 600 seconds, independent of dashboard polls.

### Portable fleet tuning and scheduler observability

- Keep each worker's existing one-active-job consent/release invariant. The coordinator matches independent authorized PCs, not arbitrary accelerator slots; a backend's own batching capacity is a separate concern. Do not increase worker concurrency by duplicating registrations or bypassing dedicated-backend drain verification.
- Use small scoped requests, narrow output budgets, and stable exact system/tool prefixes for related tasks when appropriate. The caller-scoped session hint is soft affinity, not a promise of an actual KV cache hit. Inspect backend-specific cache and batch options before changing them: [llama.cpp server documentation](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md), [vLLM scheduler configuration](https://docs.vllm.ai/en/stable/api/vllm/config/scheduler/). Enable a backend optimization only after benchmarking on the actual engine, accelerator, driver, model, quantization, and context profile.
- The coordinator wakes queued handlers when capacity or reservations change, with a bounded polling fallback. Priority remains Critical > Interactive > Bulk, and same-lane arrival order is preserved for compatible claims. Lower-priority workloads can wait behind sustained higher-priority demand; use separate owner-approved lane capacity where isolation is needed. No preemption, silent truncation, or automatic retry after uncertain submission.
- Coordinator job metadata now records `dispatch_attempts`, `queue_wait_seconds` (arrival to the most recent submit attempt), `dispatch_ack_seconds` (accepted attempt to RPC acknowledgment), and `turnaround_seconds` (arrival to terminal gateway state). These are coordinator monotonic timings, not inference kernel throughput or client receipt. Missing values mean that phase was not reached. Metadata stays within existing admin/caller grant scope and bounded in-memory job retention; no prompt, result, API key, or session key is added.
- Reproduce the scheduler-specific synthetic stress case with `python -B benchmark_scheduler.py --repetitions 3` on this source and the same script copied into the previous source revision. Eight synthetic ready workers, one earlier admission callback delayed one second, seven later loopback HTTP requests, no real model or peer. Three Linux/Python 3.14 baseline-to-patch trials completed **0/7 → 7/7** later requests during the intentional delay, with median of run-median later response times **1.709s → 0.219s**. Every response was correct. This intentionally exposes a compatibility-queue bottleneck; it is not model tokens/sec or a general performance guarantee.
- Compare configurations on frozen representative prompts and held-out quality checks: accepted/valid tasks per second and wall time, aggregate and per-request decoding rates, separate prefill/TTFT, queue time, p95 latency, peak host RAM/VRAM and cancellation/physical-release behavior. Report unsupported outputs and failed requests, not just tokens/sec. CPU-only, integrated-GPU, CUDA, ROCm and other accelerators need their own measured capacity profiles; no universal slot count follows from one laptop benchmark.
- Request, RPC and backend JSON must have unambiguous keys and finite numbers; rejection is preferable to silently accepting conflicting fields or exponent overflow.

Portable orchestration skill: skills/qwen-pool-swarm/SKILL.md with dispatch contract reference. It is not auto-installed. Integrate into your chosen T3/OpenCode/Codex skill workflow after review. The parent can be a separate approved local model or another existing orchestrator, with its own endpoint. A good parent decomposes reliably, gives precise contracts, dispatches deterministic work early in parallel, keeps logical sessions and resident engines when useful, independently verifies output, and minimizes correction/rework tokens. It does not assume physical worker KV affinity across requests or send unapproved data to a fallback provider.

## More PCs — private SSH, explicitly consenting owners only

No automated administrative setup, remote command execution, or external signup. Each owner uses a dedicated **non-admin** account, enables their existing OS vendor's OpenSSH server only if they choose, and restricts inbound SSH to the approved private coordinator IP. Keep inference/admin/worker ports loopback. Use a separate dedicated identity and one trusted coordinator domain per worker; do not reuse a personal/admin/repo key.

1. Worker owner starts the installed worker application under the dedicated account, grants approved project and model, initially paused. Confirm local model endpoint is owned/authorized. The forced relay runs under the same account and uses its worker state.
2. Coordinator generates a new dedicated OpenSSH ed25519 key, e.g. ssh-keygen -t ed25519 -f path/to/qwenpool-worker-key, protects it locally, and shares only its public key privately with the owner. Unattended noninteractive SSH needs a newly generated purposely scoped key with appropriate account permissions. Never remove or weaken the passphrase on an existing personal or administrative key to use this app. This app does not send private key contents.
3. Worker owner verifies host public key physically and generates the **proposed restricted authorized_keys entry**, using the stable installed executable:
   
       qwenpool pairing-info --host-public-key PATH_TO_HOST_ED25519_PUBLIC_KEY --coordinator-public-key PATH_TO_COORDINATOR_PUBLIC_KEY --coordinator-ip APPROVED_PRIVATE_IP
   
   Source equivalent: python entry.py pairing-info with same flags. This helper reads only the two explicitly named public keys and prints public fingerprint and proposed restriction. It does not grant SSH access. The owner reviews and applies only to the dedicated account with appropriate owner ACLs, source IP restriction, no forwarding/PTY, key-only and forced command. On frozen build, forced command targets stable installed qwenpool[.exe] relay, not a temporary extraction path or Python.
4. Independently compare the public host SHA256 fingerprint out of band before pairing. Coordinator admin registers private IP, SSH port, dedicated username, local private-key path, verified public host key/fingerprint and explicit project scope. Transport uses pinned host key, fixed OS OpenSSH executable path, disables automatic host-key updates and DNS trust, ignores external SSH config, disallows forwarding/proxy/agent/password/TTY and uses constant relay command + bounded structured JSON. The SSH client restricts negotiated transport ciphers to OpenSSH ChaCha20-Poly1305, AES-128-GCM and AES-256-GCM, with no fallback to non-AEAD ciphers. It fails closed when no mutually supported cipher exists. These are OpenSSH transport protections; Qwen Pool does not implement an independent application AEAD envelope, cryptographic replay-prevention protocol, or automatic key rotation. Caller bearer rotation and worker key replacement remain explicit owner actions. Existing Windows OpenSSH cipher compatibility and restrictive key behavior require a native synthetic test before real use.
5. Verify on the actual installed host with a synthetic project. Request a benign alternative command (e.g. echo NOT_ALLOWED), while supplying a status JSON RPC, using the pinned dedicated key: only fixed relay status JSON may be returned, never requested shell output. Independently verify forwarding and password access denied. If restrictions fail remove key immediately; do not proceed with real data. Windows OpenSSH restriction behavior must be tested on each actual Windows installation. Linux loopback restricted SSH has passed isolated tests.
6. Owner locally approves first request and optionally remembers the caller for timed consent. Host can revoke an individual, project or entire worker; coordinator can remove worker and revoke access. For durable transport removal the worker owner removes only the coordinator's restricted public key.

Official documentation: https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse ; https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_server_configuration ; https://man.openbsd.org/sshd .

### Phone or remote caller

Keep coordinator online. Forward **only caller port 8765** via an independently owner-approved private SSH/VPN tunnel. Example on a device with its own verified tunnel client:

    ssh -N -o StrictHostKeyChecking=yes -o UserKnownHostsFile=PATH_TO_VERIFIED_DEDICATED_KNOWN_HOSTS -o ExitOnForwardFailure=yes -L 127.0.0.1:8765:127.0.0.1:8765 OWNER_APPROVED_TUNNEL_ACCOUNT@PRIVATE_COORDINATOR_IP

Populate the dedicated known_hosts file with the verified coordinator host public key using an independently checked SHA-256 fingerprint; never accept an unverified key at first connection. The tunnel account must be separate, least-privilege and limited to the caller port. Not the restricted worker relay account. Never publish port 8764, 8766, inference ports or plaintext internet/LAN proxies. The caller opens http://127.0.0.1:8765 through the protected tunnel and signs in using their own token. iPhone tunnel setup depends on approved platform/client; not tested or configured here. Signout aborts/reloads the page; the chat and token are not stored persistently by the browser UI (export explicitly downloads chat).

## Compact task packets (optional)

For bounded mechanical work, use an independent, short task packet and
explicitly choose no reasoning. The optional top-level `pool_input_budget`
field caps the pool's **estimated input** tokens (128–262,144). Requests above
the cap are rejected with HTTP 413 before inference; the pool never silently
truncates messages, tools or schemas. The field is checked at both coordinator
and worker admission, then removed before the backend model request. Both
components need this version to accept the new field. Existing clients that
omit it are unchanged.

Example body (send to your already authorized gateway with its existing caller
token, not to a remote model directly):

```json
{
  "model": "qwenpool/bulk",
  "messages": [{"role":"user","content":"Return the count of items in [2,4,6] as a JSON object."}],
  "pool_input_budget": 1024,
  "max_tokens": 128,
  "reasoning_effort": "off",
  "temperature": 0.2
}
```

The estimate includes tool and response-format schemas and may differ from
the backend tokenizer. It is not a measured KV-cache allocation, exact token
counter, or GPU resource guarantee. Host-approved context, output, tool,
model, lane, caller and release restrictions remain in force. On rejection,
the orchestrator should produce a smaller complete task packet instead of
dropping requirements or retrying the same request automatically.

### Request memory and dedicated backend checks

Authenticated HTTP listeners reserve the declared body size **before**
reading/decoding JSON and release it when that connection finishes, including
coordinator queue time. Each listener has a 32 MiB aggregate reservation;
small control bodies (up to 64 KiB) may use an additional 1 MiB so an ordinary
gateway inference request cannot consume the entire byte budget. The existing
96-connection, individual caller/job limits, 6 MiB inference payload cap and
timeouts remain independently enforced. Capacity exhaustion returns HTTP 429
without eviction or automatic retry. This is wire-byte admission, not an
exact process RSS/GPU cap or a guarantee of control-connection priority.

The inference JSON payload is limited to 64 container nesting levels and
65,536 allocation-related structural marks before normal decoding; braces,
commas and escaped quotes inside text strings do not count. A small bounded RPC
envelope allowance preserves the same payload limit at gateway and worker.
Exceeding these limits returns HTTP 413; malformed JSON is still rejected by the
normal parser. Trusted in-process submissions validate the same payload limits.

For a dedicated, keyed, local llama.cpp-compatible worker, optionally select
`python -B pilot.py worker --strict-metadata` (or set the host process's
`QWENPOOL_RELEASE_MODE=llama-slots-strict` for the ordinary worker entrypoint).
This verifies a single exact host-configured model ID from `/v1/models` and
requires the full `/slots` inventory to be idle, with reported integer
`n_ctx` at least the host's approved context **per slot**. It requires the
same slot IDs and context sizes before dispatch and after a clean terminal
response. Missing/changed metadata fails closed: no POST if preflight fails,
and the existing execution marker/recovery quarantine remains if release
cannot be verified. Both probes share the existing bounded idle-check
deadline. Older dedicated backends may still use the existing `llama-slots`
mode deliberately; it only verifies idle IDs, not model/context identity.
These are trusted-server metadata observations, not GPU attestation or proof
against a separately running client. Never share a dedicated backend with other
inference clients; the worker still leases **one** job at a time.

## T3 Code / OpenCode

The gateway provides local OpenAI-compatible GET /v1/models and POST /v1/chat/completions, streaming SSE/non-stream and validated tool schemas/tool-call fragments. Tokens are individual, project and lane scoped. The worker predicts tool calls; actual agent tools/edits run on the caller machine under its approval settings. Sender is responsible for ensuring tool schemas, prompts and tool results contain only authorized project context. This app never synchronizes a repository, reads arbitrary local files, or runs caller-provided shell commands.

Merge the included opencode.example.json only into the approved project's OpenCode configuration, preserve existing providers, use the corresponding individual secret environment variable QWEN_POOL_CALLER_KEY. Do not commit raw tokens. Keep the parent orchestrator on its own approved endpoint (e.g. independently qualified larger local model); the worker pool is a separate provider. T3 v0.1.18 supports project-specific OpenCode models; refresh provider status after adding only the intended worker provider and test a synthetic task. Select Auto, Bulk text proposals, or Critical according to verified contract. Bulk template disables tools until owner and parent verify capability; enable only the required verified model alias. Runtime version differences may require changes.

- T3 exact version docs: https://github.com/pingdotgg/t3code/blob/v0.1.18/docs/user/providers-opencode.md
- OpenCode custom models/providers: https://opencode.ai/docs/providers and https://opencode.ai/docs/models/

Live installed T3/OpenCode integration not demonstrated by simulated API fixture. Browser chat is text only; no file/image parsing or chat synchronization across devices. Reuse the caller's logical coding session for related tasks; optional best-effort session affinity (not a KV cache or machine pinning promise).

### Connect any compatible coding harness

In the authenticated caller dashboard, expand **Connect a coding harness** to copy its exact base URL. Use your own caller token as the OpenAI-compatible API key and choose an authorized model ID. A typical local tunnel uses base URL http://127.0.0.1:8765/v1. Never forward the coordinator owner or worker owner ports. The caller gateway supports standard chat completions, not the Responses API. No real project content should be submitted until both host and coordinator grant the project and caller permission.

Use the following in a terminal, after setting QWEN_POOL_CALLER_KEY securely in its environment. These example commands use synthetic data only:

    # Linux or Bash
    printf 'header = "Authorization: Bearer %s"\n' "$QWEN_POOL_CALLER_KEY" | curl --config - --fail-with-body http://127.0.0.1:8765/v1/models
    # Windows PowerShell (secret already present in environment)
    Invoke-RestMethod -Uri http://127.0.0.1:8765/v1/models -Headers @{Authorization="Bearer $env:QWEN_POOL_CALLER_KEY"}

Choose an ID returned by /v1/models (the list is filtered to the token's own permissions). Do not paste the bearer into source or commit it. Clients may optionally supply pool_session_id as an opaque 16–64 character ASCII letter/digit/underscore/hyphen identifier (never put prompt text or credentials in it). Each successful request can remember a suitable worker for up to 180 seconds within the same authenticated caller/project/grant epoch/model scope. It is bounded to 1,024 in-memory salted-hash entries, not persisted or forwarded to the backend, and does not override capacity, authorization, quality, queue or ETA. Fallback is normal when the prior worker is busy/offline or materially slower; it does not guarantee model cache reuse. The browser uses a new random session ID per new chat. Use synthetic smoke first and confirm host approval, correct response and audit entry; then use your harness's existing per-project tool approvals. The included OpenCode configuration is a mergeable example, not a claim that every OpenAI SDK or coding harness is supported.

## Easier onboarding

**Caller / coding harness:** after signing in with your individual caller token, expand **Connect a coding harness**. Copy or download the token-free OpenCode V2 provider fragment generated from your own authorized available model aliases. The fragment never includes the bearer. Review and merge it manually into the explicitly selected project's existing `opencode.json`; do not replace unrelated settings. No installer or global config changes are made. If no approved models are online, go online with the worker owner and export again. The existing enforcement still checks owner consent and request limits. A model's advertised limits are not a guarantee that a specific worker meets every capability.

For a one-shot local OpenCode process with your own token, use an interactive terminal in the intended project:

    qwenpool launch-harness --program /absolute/path/to/trusted/opencode -- run --model qwenpool/auto
    qwenpool.exe launch-harness --program "C:\path\to\trusted\opencode.exe" -- run --model qwenpool/auto

Source equivalent: python entry.py launch-harness with the same arguments. Add --dry-run **before** -- to preview without reading a token or running the child. Check the exact model ID and command from your approved harness. Type LAUNCH to approve the process, then enter your bearer using hidden terminal input. The token is assigned only to that child process's environment as QWEN_POOL_CALLER_KEY; it is not placed in argv, exported JSON, URL, or persisted by Qwen Pool. A trusted child and its descendants can read their environment and may have their own logging; this is not an OS key vault. Windows requires a real native .exe, not .cmd/.bat. For T3, launching from the Start menu may not inherit this child environment and an already-running T3 process does not inherit variables from another process. Use its approved native credential mechanism or deliberately launch a trusted compatible executable; actual T3 integration still needs a synthetic test. Do not put a bearer into config, shell history, shared files or source.

**Worker pairing wizard:** the optional public-only enrollment exchange reduces retyping, not approval. Generate a new dedicated SSH ed25519 key (never reuse a personal/admin identity). On Linux, after creating an owner-only 0700 Qwen Pool application directory, the approved local helper can create a fresh dedicated subdirectory and key using the verified root-owned system OpenSSH generator. First add --dry-run to validate without writing; then explicitly approve GENERATE. Example: qwenpool generate-key --directory /absolute/private/QwenPool/new-peer-key . It creates a 0700 directory and verifies the unencrypted private key is 0600; only public key and fingerprint are displayed, along with the private key's **local path**. An unencrypted dedicated key is for unattended restricted access only; protect it and never share it. On Windows automatic generation fails closed until native ACL checks are verified; use the official Windows OpenSSH ssh-keygen for a newly selected private dedicated folder, verify its ACL independently, and never weaken an existing key. The enrollment helper reads only the explicitly named .pub file. Example commands (source: python entry.py enroll; frozen: qwenpool enroll):

    qwenpool enroll request --coordinator-ip 192.168.1.10 --coordinator-public-key PATH_TO_DEDICATED_PUBLIC_KEY --projects fixture --output request.json

Send request.json to the worker owner privately. The request expires after 15 minutes, lists the approved source IP/projects, and contains only a public key/nonce/timestamps. The worker owner independently compares the coordinator public-key SHA256 out of band, then:

    qwenpool enroll respond --request request.json --host 192.168.1.20 --username qwenworker --host-public-key PATH_TO_HOST_PUBLIC_KEY --verified-coordinator-fingerprint SHA256:INDEPENDENT_VALUE --output response.json

Use the actual private IP, dedicated account, port and state path. Review printed projects, IP, and approved public key, type APPROVE only after verification and permission review. The helper prints the proposed restricted authorized_keys entry but **does not install it** or modify any system service. Apply it only under the dedicated non-admin account and verify restricted relay behavior separately. Share only the public response and separately communicate the verified host fingerprint.

    qwenpool enroll prefill --request request.json --response response.json --verified-fingerprint SHA256:INDEPENDENT_HOST_VALUE --output prefill.json

The response must match the same unexpired request and independent host pin. Prefill carries its expiration and request nonce, checked again by the coordinator when registering. A local per-coordinator-process request-ID reuse guard only blocks reuse within that process until expiry; it is not signed, durable, or a revocable/one-time invitation. A public unsigned document is replayable/tamperable before expiry, and manual pairing separately requires owner consent and verified host pin. The response is an unsigned public document, not an authenticated trust assertion; approval and out-of-band checks are required. Paste prefill.json into the coordinator owner dashboard's pairing form. This fills public nonsecret fields only; it deliberately clears the identity path, fingerprint confirmation and owner consent. Review all fields, independently match the host fingerprint again, choose the existing dedicated local private key path and explicitly confirm before pressing Add Worker. No file contains private keys, caller tokens, or any proof that a host is trustworthy. Never share an administrative or personal SSH key. This workflow does not create accounts, start daemons, open firewall ports, grant SSH access, contact a peer, or auto-register a worker.

## Reproducible native build

See THIRD_PARTY_NOTICES.md and build_wheels.lock.json. With trusted native CPython 3.11/3.12 x86-64, explicitly fetch official locked build wheels for the corresponding OS (Linux or Windows) using python fetch_wheels.py --platform linux-x86_64 or --platform windows-x86_64. HTTPS redirects are refused; downloads must stay at the exact locked files.pythonhosted.org URL, and exact size/SHA256 is checked against pinned version metadata; this checks integrity, not independently signed publisher provenance. Then run python build_native.py --build-root PATH_TO_FRESH_BUILD_DIRECTORY . Builds offline in isolated virtual environment, one-dir, no UPX or elevation, no OS cross compile. It collects exact corresponding source and license notices. Build on intended native OS; archive includes executable, internal assets and source. Recheck dependency licenses/build notices before distribution. For source quickstart no build tools or third-party Python packages required.

## Security boundaries and validation

No formal security certification. This is a small private trusted-coordinator MVP; one worker should authorize one trusted coordinator key/domain, not mutually distrustful coordinators. Peer's legal identity is not independently authenticated by worker; the local owner reviews the paired coordinator's named grant metadata. No public app/service is running. No cross-device real hardware, actual user's local files, friends, credentials or T3 installation were accessed during development. Synthetic tests cover scope/auth, caller rotation, host metadata privacy, revocation, heterogeneous scheduling/queue/heartbeat/failure, total deadline and actual restricted loopback SSH. See TEST_REPORT.md and CHECKLIST_DISPOSITION.md. The optional browser smoke requires installed Chromium; visual validation remains separate. The native Linux candidate passed independent executable console quickstart including demo-model, coordinator, worker, SSE, consent and restricted relay entrypoint. Native Windows and real cross-device tests remain pending.

Model engine is trusted local software chosen by owner; engine logs, model weights/license and exact token enforcement are its own. App normalizes output caps and checks context estimates but does not claim OS GPU/memory resource enforcement. A trusted peer sees submitted text, including tool context. Avoid secrets, unauthorized private school/work data, and any unapproved project sharing. A folder label is not a sandbox. Output is untrusted data; do not accept model text as authorization. Private model API settings/local RPC secret are account-local config, not telemetry; protect your OS account. No credential in app audit or public source package.

## License and corresponding source

Copyright/maintainer: Ace6Rings (AI-assisted development). Original application, source and authored docs are **AGPL-3.0-only**; complete canonical text in LICENSE. Under AGPL-3.0, if you modify the program and let users interact with it remotely, provide the corresponding modified program source to those network users as required by the license. Complete app source and reproducible build recipe accompany native releases. The license applies to the program, not private caller keys, prompts, host identity/config, logs or model weights; third-party components retain their own licenses. Strict JSON templates and checksum files omit comments deliberately; authored files carry SPDX and author headers in appropriate syntax. No invented public repository address is assumed.

The candidate includes a read-only synthetic GitHub Actions matrix for Linux/Windows Python 3.11/3.12, pinned official checkout/setup-python actions, no live model or peer credentials, no automatic release/publish. It has not yet run on GitHub or a native Windows target. Verification commands:

    python -m unittest -v test_pool test_fleet test_security_013 test_onboarding_014 test_swarm_014
    python ssh_fixture.py

Real OpenSSH isolated fixture uses throwaway local keys; it does not enable or edit the host SSH service.


### OS and loopback hardening (candidate; native test gate)

The app deliberately rejects unverified state directories and files rather than
altering their permissions. Linux requires current-account-only state/pin/key
paths, owner-private leaf directories, and non-shared writable ancestors
(sticky system temporary directories are permitted). Windows requires local
NTFS persistent ACLs with an owner matching the current account; the candidate
native checker permits basic allow entries only for that account, SYSTEM and
Administrators, checks the parent as well as the leaf, rejects ambiguous ACLs
and reparse points, and does not modify ACLs. Do not place state in shared,
sync, network, or elevated account folders. **Native Windows checks and
exclusive socket binding still require disposable Windows validation** before
a native release; automatic Windows key generation remains disabled. Arbitrary
local same-account processes, administrators and the operating system remain
trusted. A PIN or bearer is not an OS user boundary.

System SSH and ssh-keygen on Linux require a root-owned, non-writable
executable and chain to the resolved path; safe distro symlinks can resolve
to an ordinary executable, but UID-remapped containers intentionally fail
closed. Windows uses the system OpenSSH path; its publisher signature and
remote restrictions must be verified natively. Secret state writes use
bounded retry only for Windows sharing/lock violations; a failed audit pauses
the worker, preserves pending metadata in memory, and suppresses unreleased
result/events. A corrupt existing audit is preserved until explicit Clear.
The app retains metadata under the local retention policy; prompts, tool
context and results are transient application memory, not guaranteed secure
erasure, and the configured model/runtime or operating system may independently
log, cache or page data. Caller identity/label is asserted by the paired,
trusted coordinator, not cryptographically established as an individual's
legal identity.

The three role listeners remain 127.0.0.1-only. Public CLI ports are 1–65535;
coordinator admin and caller ports must differ. Windows sets
SO_EXCLUSIVEADDRUSE before bind. Each request has a five-second absolute header
deadline and, after authentication, a 15-second body deadline; no keepalive,
chunked request body or Expect/100-continue negotiation. Content-Length must
be bounded decimal digits. Repeated wrong credentials receive a bounded
failure-response throttle, without locking out valid credentials from the
same loopback address. Connection caps and short deadlines mitigate slow
local clients, not a malicious local transport flood; never expose these
listeners directly to the public Internet.

Official Windows API references: https://learn.microsoft.com/windows/win32/api/aclapi/nf-aclapi-getnamedsecurityinfow and https://learn.microsoft.com/windows/win32/winsock/using-so-reuseaddr-and-so-exclusiveaddruse .

</details>
