<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->
# QwenPool: start here

This is a **private preview**, not a production deployment. Use the same verified build on each PC. Do not install an older binary and assume it matches these instructions. No public listener or anonymous enrollment is recommended.

## 1. Choose what you want to do

- **Caller**: use a friend's available model, from a coding harness or other compatible client.
- **Host**: let approved participants use a dedicated local model while you control approvals.
- **Coordinator**: the private tailnet owner manages roles. Open the coordinated owner, caller or host windows for centralized session keys and routing. The legacy direct preview remains separate.

Each participant must have an approved device and permission for their actual role. Visibility within Tailscale is not permission to use QwenPool.

## 2. Run the setup guide

Open **Start here / setup help** from the applet. Select your role. It displays local verification and next steps without making OS or network changes. In a source terminal, use:

```
python applet.py --doctor --role user
python applet.py --doctor --role host
python applet.py --doctor --role coordinator
```

The equivalent core CLI is `python entry.py doctor --role user`. Add `--json` there for a minimal machine-readable status report. Exit code 2 means something needs attention, not that the program is broken.

## 3. First safe use

## Coordinated mode (preferred; private cross-PC qualification pending)

1. **Owner:** open **Coordinator → Open coordinated owner**. On Windows this verifies the installed Tailscale publisher; if verification is unavailable it stops rather than bypassing it. Choose whether to start a harmless local synthetic demo (manual review). On Linux, the coordinator window accepts the independently verified installed `tailscale` binary and its SHA-256, then checks its root-owned installation boundary and live owner identity. The same exact pinned executable supplies status and WHOIS for owner authorization; no PATH fallback. The equivalent source CLI is `python entry.py coordinated owner --tailscale-exe ABSOLUTE_PATH --sha256 VERIFIED_SHA256 --demo`.
2. **Host:** open **Host a model → Open coordinated host**, approve the exact coordinator locally, choose synthetic demo for the first test, and wait for its owner to approve your Host role. Do not turn automatic review on until appropriate. Manual managed review shows the complete escaped request, the coordinator-asserted caller device alias (not a verified person or bearer origin), model and output cap. Oversize or timed-out reviews decline before inference; the visible review is never truncated.
3. **Caller:** open **Use a model → Open coordinated caller**, select and approve the exact coordinator device ID. The coordinator owner must approve your Caller role. Start the loopback API and generate a short-lived coordinator session key, or use an authorized existing bearer. Choose **Use key in chat** to prompt in the app, or **Open chat** to paste an existing key. Alternatively, copy the URL and key into your local client. The native chat has an in-memory bounded conversation and does not silently switch models. Auto remains the default and chooses an eligible real worker ahead of demo; a busy real fleet does not substitute a simulated response. A new key can explicitly include named models (host-confirmed aliases such as Swift IQ3 or IQ4), and the gateway advertises only currently approved, receipt-qualified aliases inside its scope. Auto allows flexible routing across the approved fleet; if a key must be restricted to named aliases, omit Auto when issuing it. The pre-dispatch eligibility window is five seconds, 32 queued requests globally and four per key; fresh caller/host proof may finish later, but an expired ticket cannot begin a submission. This is not a hard wall-clock response limit. A busy fleet can reject excess work without replaying an ambiguous request. An explicit model request never silently switches to another model. Host-selected aliases are declarations, not independent model-weight attestations; unqualified Swift/GPU engines are not automatically supported. There is no direct-mode fallback.
4. **Owner telemetry:** the coordinated owner window shows origin alias, age, active/completed calls, actual worker-reported input/output counts and errors. Revoking a key invalidates it for every holder. Closing a caller adapter does not revoke a coordinator key. Default keys are session-only. The owner can explicitly opt into retaining key hashes and bounded usage metadata across verified coordinator restarts. Retained keys keep their original expiration and revocations, and any unresolved execution blocks further jobs on that key. If a checkpoint is uncertain, the persistent service stops rather than falling back. The issuer can refresh their own key list after reconnecting and revoke an old key without storing plaintext. Choosing session-only mode does not erase the separate retained store; keys from that store are inactive until the retained mode is reopened, unless already expired or revoked.
5. The local API is loopback only. Approved remote callers run their own local adapter over the restricted private wire. Do not publish the endpoint or forward public ports. Native source and local CPU lifecycle checks passed on the test Windows PC; real friend-device transport and installation remain release gates.

### Developer-only legacy direct preview (explicit mutual permissions only)

The normal app opens the coordinated roles. The old direct control panel is available only when explicitly launched with `--legacy-preview` and is not the recommended way to join a swarm. Automatic legacy reconnect and broad same-tailnet access are disabled.

- Install Tailscale only from its official publisher and follow the private network owner's invitation. Open it and sign in under your normal account. Confirm device approval.
- Host: open **Manage direct peers** and approve the caller’s independently verified device ID in the **Allow this device to use my host** direction. Choose the synthetic demo first. Start the Host tab. Review and approve a harmless test request manually. Keep auto-approval off until you actually intend to accept known authorized callers.
- Caller: open **Manage direct peers** and approve the host’s verified device ID in the **Allow me to use this device as a host** direction. Start Caller API with loopback binding. Refresh the swarm; when a verified host is ready, create a disposable key and use the displayed base URL and model ID in your local client. Never send the key in a screenshot or public channel.
- Coordinator owner: approve each device's specific role and revoke obsolete grants; never grant someone network-admin rights just to use an inference model.
- Do not expose public ports, enable Tailscale Funnel, or bind a preview credential endpoint beyond loopback to workaround an onboarding problem.

Mobile web access has an independent source-only preview and synthetic local authorization tests. It is not enabled in the app by default. It binds only the exact private coordinator address, uses actual accepted-socket WHOIS and explicit user approval, and has no proxy-header trust, external resources or persistent browser credentials. A real approved-device network test and TLS decision are still required before sharing it. The native coordinated caller is the current preview path. Do not expose it through Funnel or a public listener.

## 4. If something doesn't work

| What you see | What to do |
| --- | --- |
| Tailscale unavailable | Open the official client and check it is connected. On Windows, check the Tailscale service is running; use the normal account instead of sudo. |
| Device not visible | Confirm both parties joined the intended private network, received device approval, and are online. |
| Device visible but no model | Check the coordinator owner's exact Caller and Host grants, the participants' local coordinator approvals, Host status, and that the exact compatible build and private network rules are in use. Do not open arbitrary ports. |
| State owner or DACL error | Close the app. Use the same normal Windows account and its verified per-user launcher. Do not change permissions broadly, copy another account's state, or delete recovery markers. |
| Backend quarantined or model unavailable | Stop hosting, check the dedicated engine's activity and verify its slot state before restarting. Do not force a retry after an ambiguous execution. |
| HTTP 503 during a burst | The worker may be busy or the result uncertain. Wait/refresh; do not blindly repeat a request whose execution is unknown. |
| HTTP 400 output limit | This preview's quick wire supports explicit output budgets of 1–512 tokens. Older peers may reject a bounded request; use a matching qualified build. |
| HTTP 401 | The key is missing, expired, unrecognized or revoked. Generate a fresh test key only through an authorized session. |

For a support report, include the role, exact build, sanitized diagnostic category, and the step that failed. Do not include prompts, keys, IPs, raw logs, or private model paths.

## 5. Real inference

The synthetic model validates the app without GPU load. A real host needs a dedicated, trusted local engine bound to loopback, a separate engine credential, one verified reported model, a truthful context/output limit, and supported slot-state verification. This does not certify the engine or your physical GPU. If unfamiliar, do not download or run random binaries, change network rules, or disable endpoint protections. Follow the reviewed model setup for your hardware.

### Opt-in managed local model (qualified profiles only)

The qualified Linux lab uses an independently verified llama.cpp distribution and model manifest. The owner may supply that exact local JSON profile using the coordinated owner CLI's `--managed-profile ABSOLUTE_PROFILE --idle-seconds 300` options (instead of `--demo`). The manifest pins runtime files, executable, GGUF and bounded context/threads/output; do not generate a trust manifest from unverified downloads. Requests require manual owner review before cold loading; authenticated warm work reuses one owned process, and a verified idle engine unloads after the configured delay. A lost or ambiguous engine claim blocks relaunch. The Windows managed path is deliberately limited to the exact native-tested CPU pilot: official attestation-verified llama.cpp b13880 Windows CPU x64 distribution (52 original files), and checksum-verified ggml-org SmolLM2-135M Q4_K_M model (101,016,128 bytes), one CPU thread, 4096 context, output cap 32. This proves loading, warm reuse, idle unload, and relaunch through actual local API calls; it is not a recommendation for daily coding. Other models, GPU engines and Swift/PolyStrata are not automatically managed by this Windows preview.

For an approved disposable CPU pilot, first obtain the exact verified files:

- [Official llama.cpp b13880 release](https://github.com/ggml-org/llama.cpp/releases/tag/b13880), Windows CPU x64 ZIP SHA-256 `7e68d505477f6389defca1a1108e3e2c513cdbce4ac6589070062e284c3c24f0`.
- [Pinned 135M model](https://huggingface.co/ggml-org/SmolLM2-135M-GGUF/blob/44686446221a479a9227d7a895cf92930f86de8a/SmolLM2-135M-Q4_K_M.gguf), SHA-256 `e3131339bf4e8065265593d4fd8f7bb7ff2d3abff1edb5618aa1197b89cad9f5`.

Extract the engine into its own private normal-account folder. Keep all original files together. Verify the ZIP and model's source and digest independently; the manifest tool refuses substitutions. In a source terminal:

```
python entry.py managed-profile --runtime "ABSOLUTE_PRIVATE_RUNTIME" --model "ABSOLUTE_PRIVATE_GGUF" --output "ABSOLUTE_NEW_PRIVATE_PROFILE.json"
```

That command only inspects the selected files and writes a new private manifest; it never starts the engine, downloads files, overrides an existing profile or changes system settings. Once the same exact build has been independently approved for the private network, the owner can use the explicit coordinated owner `--managed-profile` option described above. The host still must review each request. The engine is never preloaded at login. Stop if a qualification or state ownership check fails; do not change permissions or bypass the gate.


### Remote managed host preview

On Windows, **Set up verified CPU connection-test model** offers the exact publisher-pinned b13880 CPU runtime and SmolLM2 135M Q4_K_M model (roughly 129 MB download), or accepts the exact previously downloaded files. Choose an existing private destination; the app creates a new subfolder without overwriting anything, verifies both artifacts and the full extracted runtime manifest, then creates a qualified profile. Nothing runs until you explicitly start sharing and approve a request. This is not a daily Qwen4/GPU recommendation. **Recommended models for this hardware** provides deterministic local capacity screening, including CPU-only, AMD Vulkan or NVIDIA CUDA candidates, Qwen4 Swift/Basalt, specialized KiCad, and exploratory Glimmer on suitable hardware. It never uploads hardware data or claims untested models are compatible; only the exact Windows CPU pilot offers automatic setup. A cancelled or failed setup is left incomplete and cannot auto-start.

The applet Host tab includes **Managed host**, for an independently qualified local engine/model manifest. Select and explicitly approve the exact coordinator device. Browse to the verified profile, configure idle timeout and optional per-host limits, then choose Start sharing. The host registers while cold. Every request must be reviewed before a model is loaded; declining before dispatch does not remove the host or permanently consume a key's slot. A successful warm request can reuse the exact owned process; verified idle unloads. Disconnect or uncertain release never triggers automatic replay. The optional single safe reconnect setting will only try once after a verified idle close, with the exact same approved coordinator and no uncertain resource hold. It does not preload or automatically approve jobs. The source flow has been tested with actual CPU inference over independent synthetic loopback host/caller connections, not yet a friend's physical device.

### Optional managed-host resource guard

Set simple limits in the Managed host window, or browse to a private policy JSON. A private JSON policy can also be supplied with the managed owner CLI using `--resource-policy ABSOLUTE_PRIVATE_POLICY.json`. It is an admission policy, not a hard operating-system utilization cap. It does not scan applications, stop unrelated jobs, or kill an active engine. The host may choose only fields they need:

```json
{
  "cpu_limit": 80,
  "ram_limit": 85,
  "min_free_ram_mib": 4096,
  "input_per_minute": 10000,
  "output_per_minute": 2000,
  "schedule": [[0, 480, 1320], [1, 480, 1320]],
  "unload_on_pressure": true
}
```

Schedule entries use the host's local weekday (Monday = 0), inclusive start and exclusive end minute. An absent or empty schedule permits all hours. Split overnight windows at midnight. CPU/RAM thresholds are based on read-only aggregate native samples; unavailable readings fail closed. GPU/VRAM thresholds (`gpu_limit`, `vram_limit`) require a separately verified sensor adapter and therefore deny work if configured on the current generic sensor. Token limits include active reservations and verified actual usage in the preceding 60 seconds of this hosting session; uncertain work blocks new admission rather than being refunded. On pressure, the optional idle-release setting unloads only a verified owned idle model, never an active request. Host policies and metrics are local; they are not uploaded.

### Optional start at login

From the normal **Host a model** view choose **Start at login settings**. By default nothing is registered. Explicitly enable only using a separately verified released package checksum (Windows: checksum of the installed `SHA256SUMS.txt`; Linux: external AppImage checksum). The Windows adapter verifies the whole private installed bundle and uses a current-user native shortcut to a separate verified private guard, not a shell or all-user startup. The guard rechecks the installed files before the app opens at every login. Linux uses a guarded desktop entry that rechecks the AppImage on every login. In either case only the applet opens; no model, permission, key or service is automatically activated. Disable removes only the exact registration owned by QwenPool, even if the target has moved. Refuse to overwrite changed or unknown entries.

### Text API and output limits

The coordinated text API preserves an explicitly reported `stop` or `length`
finish reason through the host receipt, coordinator, and local caller proxy,
including buffered SSE. `length` means the answer may be incomplete; it is not
a successful completion of a coding task. For older internal receipts without
a reason, hitting the exact output cap is treated as `length`. Unexpected tool
metadata is rejected rather than silently converted to a successful text reply.
Tool calling through the coordinated API is not enabled in this candidate.
