<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->
# QwenPool 0.1.6-rc2 | Historical reference below

**Use [START-HERE.md](START-HERE.md) for this pilot.** The following archived notes describe an earlier build. Its setup, checks, release guarantees and packaging instructions do not apply to RC2.

---

# Qwen Pool 0.1.5 candidate — scoped checklist disposition
<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->

This is a consolidated engineering status from the runtime, UI/packaging, and OS/security audits of the exact v0.1.4 snapshot. It is not a formal certification, a claim that every possible feature is complete, or a promise of compatibility with a real fleet. The candidate is unpublished. All source tests use generated synthetic records and loopback fixtures; no actual friend, GPU, T3/OpenCode installation, personal file or credential was accessed.

## Fixed and regression-tested (source)
- Strict JSON request types/ranges, malformed role/effort inputs, lane aliases, canonical output limit and reasoning normalization, local endpoint syntax and loopback restrictions. Context planner includes prompt-bearing JSON and UTF-8 adjustment; backend tokenizer remains authoritative.
- Local approval expiry checked before inference. Hard inference deadline starts at the actual inference start rather than approval creation. Completed HTTP 4xx/fully drained malformed response affects its job; uncertain transport or missing SSE terminal marker quarantines the worker. SSE media type case and EOF final DONE handled, UTF-8/choice shapes checked, malformed chunks drained within existing byte/time bounds before treating a known terminal error as local.
- Explicit authorized caller job cancellation, exact SSE job ID response header, browser Stop targeted to that admitted ID using the same bearer; no guessed job IDs. Cancellation can suppress output immediately while the worker remains busy until its own request completes, or pauses on uncertainty. No global process kill or claim of GPU stop.
- One slot per worker, exact version/config revision handshake, malformed/ambiguous ACK fails closed (no duplicate submit), validated definitive reject may reroute; bounded same-cursor retry only on transient poll error, permanent pin/auth/cipher errors not retried; sanitized bounded transport messages, no raw stderr disclosure.
- Scoped opt-in affinity, critical/interactive/bulk admission headroom, capacity/quality/authorization checks before dispatch, 429 before stream headers, active jobs visible beyond terminal history limit, conservative aggregate model capabilities intersection. Result retention reserves capacity with backpressure: 48 MiB payload-accounting budget, combined per-job result/stream bytes limited to 12 MiB, terminal freshness grace and TTL; not a hard process RSS guarantee.
- Valid poll freshness, guarded scheduler state transitions, graceful coordinator heartbeat shutdown, full local denylist fails closed by disabling worker consent and suppressing jobs, strict metadata audit field/date validation and persistent local state paths checked. Runtime changes avoid unnecessary large result serialization under the worker lock where practical.
- Loopback-only HTTP, GET/POST Origin and expected Host, strict critical duplicate headers, bounded header/body deadlines and decimal lengths, no Expect negotiation, authentication rate limits, no-store/nosniff/referrer/frame protections, hash-based inline-script CSP, authenticated admin and host interfaces. Individual caller grants, hashed tokens, scope/epoch and own-job controls remain intact.
- Linux private path and root-owned OS executable proof, no symlink/reparse/shared writable path for state/key files, atomic exclusive state writes/replacement safeguards. Windows read-only owner/DACL checker and exclusive socket behavior drafted and synthetic logic tested; native verification remains required.
- Public-only enrollment, expiration and local nonce guard, independent fingerprint confirmation, no automatic SSH system/grant install; token-free harness config, explicitly approved one-shot launcher child environment and argv token refusal; no credential saved in exported JSON. Dedicated key helper uses fixed trusted root-owned OpenSSH and private newly-created POSIX location, fails closed on unsupported paths and Windows until native key ACL creation is verified.
- Dashboard locking, no unsafe DOM HTML insertion, pairing prefill validation, permission form revision, model-specific output limit persistence, backend-reported usage/reasoning visibility, bounded/static asset scripts. Packaging validates explicit public allowlist SHA, rejects path traversal and stale/duplicate manifests, pins official build wheels and refuses redirects. CI matrix staged with SHA-pinned official actions and all regression classes; does not publish releases.

## Mitigated, with remaining limits
- SSH uses pinned restricted keys and a fixed relay command; negotiated ChaCha20-Poly1305 both ways in isolated Linux fixture, with AEAD-only allowlist (ChaCha20-Poly1305/AES-GCM). No custom application AEAD envelope, durable cryptographic replay protocol, or automatic key rotation. Public enrollment request remains unsigned and re-playable before expiry; nonce guard only in current coordinator process, never trust assertion.
- Owner grants and session affinity are scoped, but no persistent KV cache/model pin guarantee. One slot prevents oversubscription; other processes on a peer are not monitored or killed. Project scoping is approved data scope, not a filesystem sandbox. Model-reported limits/quality require actual model qualification.
- Long idle remote polls reduce subprocess/spawn call count; short polls remain fast and local calls remain responsive. In matched synthetic tests with 150 ms simulated call overhead, 2.2 s jobs had equal seven median polls and 2.2765 vs 2.311 s median wall; 6.2 s jobs 18.5 vs 16 median polls, 6.374 vs 6.5895 s wall. This is fewer calls on longer idle jobs, **not** a demonstrated speedup.
- Revocation linearization still uses a narrow worker lock for poll-response emission; a complete redesign separating output gates from state locks needs a new security review. Already transmitted input/output cannot be recalled.
- Actual backend model changes outside Qwen Pool's configuration cannot be detected by its capability revision alone. Stop/pause and requalify the local engine when changing weights/runtime/settings. No automatic probing of arbitrary backend endpoints was added.
- Critical capacity reservation is per approved overlapping project and no preemption; interactive model availability is not a global QoS guarantee. ETA is estimate, not a hardware benchmark.
- Native signature/provenance remains separate from checksum integrity; generated executables are unsigned unless independently signed later. Windows ACL checks never use chmod as a substitute.

## Not verified / release gates
- Native Windows user/DACL and executable signature/hardening, automatic Windows key generation (disabled), OpenSSH restricted forced-command behavior/cipher interoperability, Windows native build/installer execution.
- Actual Linux target portability/ABI, native 0.1.5 builds and bundle GUI; browser visual/runtime acceptance on intended devices; only source/static JS and synthetic loopback HTTP exercised for this candidate.
- GitHub-hosted CI execution, actual T3/OpenCode installed runtime integration, actual mixed AMD/NVIDIA multi-PC fleet throughput and WAN behavior, user/peer consent onboarding on real hosts.
- End-to-end model quality, token ceilings and exact tokenizer overhead, backend-specific cancellation confirmation, backend model identity proof. No performance claims on any real Qwen or GPU.
- The item-by-item crosswalk below is based on the exact 223-line supplied issue document (SHA-256 a225f2e4cd79f90f5cd6322d580ae4471aa58aa885a65a95699713e68158c6c4). Its original source line numbers were stale; references below are line numbers in the issue document, not in this candidate's code.

## Deferred deliberately (requires separate design/review)
- Mixed-version protocol range negotiation, persistent multiplexed SSH/relay connections, multi-slot or GPU partitioning, remote OS resource controls, automatic key creation/ACL mutation and verified signing on Windows, durable cryptographic replay defense, application AEAD protocol, automatic key rotation and distributed identity verification.
- Persistent conversation/cache affinity, cross-model state migration, automatic model/runtime probing and backend-specific cancellation APIs, hard real-time QoS/admission/preemption across overlapping pools, public service generation or account/daemon/firewall automation.
- Public release/push or native installation, until independent security/OS/CI and owner approvals for that specific version. No unsupported claims of full checklist closure.

## Complete issue crosswalk (223-line feedback)

| Feedback line(s) | Disposition | Candidate result / remaining work |
|---|---|---|
| 4 | Fixed source; native test gate | POSIX requires actual root-owned, non-writable symlink chain; root no longer rejected solely because effective UID is 0. Cloud UID remap requires test-only fixture exception. |
| 6 | Mitigated/deferred | Cancellation suppresses output and drains owned stream/holds slot until terminal response, otherwise quarantines. No generic socket-close-as-GPU-stop claim; backend-specific cancellation deferred. |
| 8 | Fixed for known complete response | Bounded completed 4xx/invalid response fails job without pausing; malformed SSE drains until terminal. Transport/timeout remains fail-closed. |
| 10 | Mitigated | Scoped adaptive same-cursor polling on longer remote idle jobs; still subprocess per RPC; measured trade-off documented above. Persistent relay deferred. |
| 12 | Fixed | At most two transient same-cursor poll retries, no repeated submit; permanent/malformed failures cancel. |
| 14 | Fixed | Expire approval before launch; start-based inference wall deadline and tests. |
| 16 | Deferred | Worker poll transmission retains lock for revocation ordering. Separate output-gate design/review required to remove it safely. |
| 18 | Fixed for bounded completed streams | Case-insensitive MIME/data, final EOF DONE; strict UTF-8/choices, malformed-but-terminated job-local fail. Missing terminal quarantines. |
| 20 | Fixed | Role/effort type checks return controlled errors; malformed inputs tested. |
| 22, 24 | Fixed | Reservation capability stamp snapshot and state/error writes under coordinator lock; poll freshness. |
| 26 | Fixed for generic categories | Bounded stderr mapped to sanitized host-pin, auth, transport, compatibility categories; no raw path/secret disclosure. |
| 30 | Source implementation / native unverified | Exclusive Windows socket bind candidate; actual Win32 test gate. |
| 32 | Mitigated / native unverified | Read-only owner/DACL/path checks, local NTFS, fails closed on unverified privacy. No automatic ACL mutation. |
| 34 | Fixed source | Private host-pin directory and atomic owner-private pin write; Linux fixture. |
| 36 | Mitigated | Bounded wall header/body timers, connection capacity, failed authentication throttling; not full local-DoS isolation. |
| 38 | Fixed source / native unverified | Bounded retry of Windows sharing violations during atomic replacement; native AV/ACL situation unverified. |
| 40 | Mitigated / native unverified | Shell-special characters refused, explicit UTF-8/key files and restrictive relay tested locally; actual Windows quoting requires target test. |
| 42 | Deferred | Unattended dedicated unencrypted key under private access controls only; agent/keyring/DPAPI integration not built. |
| 44 | Mitigated | Loopback plus authentication/Host/Origin protections; local other accounts can reach loopback ports, so private credentials and OS ACL still necessary. |
| 46 | Explicit trust boundary | Paired coordinator labels are assertions; compromise can spoof identities. Independent mutual identity/signing protocol deferred. |
| 48 | Not verified | Native Windows OpenSSH/WOW64/path quoting/FIPS/cipher/signature checks required; unsigned binaries. |
| 52 | Partial | Strip harmless surrounding whitespace, exact application/json and optional UTF-8 charset. Other MIME parameters deliberately refused. |
| 54 | Fixed | Hash-only CSP for exact known script tags; attributed/unknown forms fail closed. |
| 56 | Fixed source | Decimal-only Content-Length, no Expect negotiation, explicit production CLI port range/distinctness. |
| 58 | Explicit limitation | RAM not zeroed; OS swap/crash dumps and separately configured engine logs outside app guarantees. |
| 60 | Fixed source / native unverified | onboarding.py included in allowlist and token-free config API shape tested; native bundle test remains gate. |
| 64 | Fixed source | Strict sampling, tools-choice, response-format and integer/bool shape/range checks. Backend-specific additional constraints remain authoritative. |
| 68, 70, 72 | Fixed | stream_options requires stream; none/off aliases normalized including extra body; invalid/reserved lane aliases fail early. |
| 74 | Deferred | Repeated bounded validation/serialization accepted for defense-in-depth; optimize only after profiling and preserving independent worker validation. |
| 76 | Mitigated | UTF-8-aware input estimate, includes tools/response format, not exact tokenizer or all punctuation workloads. |
| 78 | Fixed | Explicit port, rejects zero/empty port, credentials/ambiguous endpoint syntax, repeated slashes. |
| 80 | Intentional restriction | Do not support scoped link-local IPv6; loopback remains useful for local test/setup. No unrestricted remote/public addressing. |
| 82 | Partial | Explicit documented lane defaults and conservative advertised output cap. Dynamic reasoning-budget-aware defaults deferred. |
| 86 | Deferred | Single slot per PC remains intentional safe default; continuous batching requires different audited capacity contract. |
| 88 | Deferred | Local approval holds slot; multi-pending/nonblocking consent requires independent design. |
| 90 | Deferred | Existing bounded 30s wait unchanged; configurable per-lane waiting deferred. |
| 92 | Partial | Admission rejection returns 429 before SSE; worker eligibility/timeout discovered later is SSE error, not retrospectively changed HTTP status. |
| 94 | Partial | Predicted finish refreshed when backend first reports running; queue defer can still reserve idle suitable node pending higher-priority job. Fairness redesign deferred. |
| 96 | Partial | LRU hits move to end, refresh after success, bounded memory and TTL; configurable TTL/ETA thresholds deferred. |
| 98 | Mitigated/documented | Overlapping enabled projects can reserve multiple critical slots; no global QoS guarantee. |
| 100 | Fixed | Valid poll refreshes node last-seen, terminal success waits fresh health before redispatch. |
| 104 | Fixed | All active jobs retained in caller/admin display alongside last 100 terminal entries. |
| 106 | Partial | Denylist saturation disables consent/suppresses all jobs and blocks reauthorization until resolved; other deletion/GC controls deferred. |
| 108 | Mitigated | 48 MiB measured result payload retention, 12 MiB combined per job, 30s freshness grace and admission backpressure; TTL 600s. Not RSS limit. |
| 110 | Deferred | Removed node's public pin may remain orphaned on disk; safe verified-state garbage collection deferred. |
| 112 | Deferred | Local worker state path convention persists and file is revalidated before local RPC; explicit independent local worker path/config needs new contract. |
| 114 | Fixed | Aggregate aliases advertise conservative capability intersection; per-alias limits, lane and eligibility enforced independently. |
| 116, 118 | Fixed source | Observed token bounds consistent up to 262144, usage output count clamped, audit bool/nonfinite timestamps rejected. |
| 120 | Partial | Heartbeat/executor shutdown race fixed. Full active streams drain/remote job cancellation on process termination remains deferred. |
| 122 | Partial/explicit limits | Exact 0.1.5 protocol and in-app capability revision; no external model fingerprint proof, protocol ranges, coordinator HA or durable enrollment nonce. |
| 128–136 | Fixed UI source | Duplicate removed, prefill types/port checked, project disable confirm, caller identity in admin job list, lock on 401, manual clipboard fallback, owner key text, hidden-tab refresh and checked JSON; visual acceptance pending. |
| 138 | Deferred | Edit/delete workflows for workers/callers/projects remain future governance features. |
| 142,144 | Fixed UI source | Per-model output cap persists; reasoning display is safe DOM text. |
| 146 | Fixed source | Authenticated SSE job UUID, targeted caller-owned cancellation when header available, disconnect only if unknown. |
| 148 | Deferred/compatibility | Backend-reported usage shown if supplied; stream_options not automatically sent to unqualified backends. |
| 150,152,154 | Fixed UI source | EOF chunk handling, all purpose labels, 401 lock, lane/ETA/error and checked JSON. |
| 158,160,162 | Fixed UI source | Null-guard approval, remember reviewed caller host grant, revision conflict reload and stale unsaved draft notice. |
| 164 | Fixed UI source | Generic owner-only last error category, observed tok/s and TTFT, denied status audit label; no raw backend/transport secrets. |
| 166 | Partial | Pending approval title label; no intrusive sound/tray/OS notifications. |
| 170 | Partial | UTF-8 lock read, x86-64 Windows/Linux supported build matrix only; other architectures deferred. |
| 172 | Partial | Path separator, UTF-8 manifests, explicit verified source checksum and required runtime notices improved. Tcl discovery/build and real bundle smoke remain native validation; no native 0.1.5 build. |
| 174 | Partial | Cross-platform synthetic GitHub Actions workflow staged, not run; flat source architecture retained. |
| 179,181,183 | Deferred | Persistent relay, multi-slot continuous batching, nonblocking approvals/per-lane queue wait. |
| 185,187 | Deferred | Thinking-budget and SDK compatibility shim, external model-ID/fingerprint probe. |
| 189 | Partial | Bounded EWMA/ETA, LRU hits and fixed affinity TTL/threshold; nonlinear prefill/configurable strategy deferred. |
| 191,193 | Deferred | Explicit backend cancellation hooks and automatic canary recovery; owner verifies after quarantines. |
| 197,199 | Deferred | SSH agent/DPAPI, TTL caller tokens, deletion, per-caller signing. |
| 201 | Mitigated | Connection cap, wall deadlines and failed auth throttling; separate authenticated/unauthenticated quotas remain future. |
| 203,205 | Deferred | Additional VPN/mTLS and dynamic IP transport, per-caller time/token quotas and DRR fairness. |
| 207 | Deferred | Encrypted backup/import/export and structured metrics/audit export. |
| 211 | Deferred | Doctor/live backend and actual resolved runtime checks (synthetic fixtures are not a doctor). |
| 213 | Partial | Timed consent for remembered caller; request count/token budget, battery/thermal/schedule gates not implemented. |
| 215,217,219 | Deferred | System tray/desktop notification, multi-coordinator VRAM arbiter and version-range negotiation. |
| 221 | Deferred | Docker/systemd deployment, macOS lock, signed manifest/SBOM. |
| 223 | Partial | Synthetic CI staged; package refactor, actual native Win32 SSH tests and multi-engine conformance suite deferred/unverified. |

All “Fixed source” items are source-level implementations and synthetic/static regression findings; they do not declare production security certification. Independent final review and actual target testing are still release gates.

## Final storage-failure hardening (independent review follow-up)

Worker settings and permission expansions use a deep-copied prospective record, persisted before committing in-memory state or rotating capability revision. On a failed settings write, prior memory and saved file where unchanged remain valid, worker pauses and explicit Resume is blocked until a successful full settings save. Restrictive revocation is applied and pending/active output suppressed before persistence; storage failure reports process-only scope, pauses and blocks Resume. Coordinator revocations/rotation likewise invalidate running authority and cancel jobs before returning an explicit nondurable error if persistence fails; failed enable does not expose expanded authority. No guarantee can be made that failed writes survive restart. Fault-injection coverage uses generated synthetic configs and mock I/O, no actual data.
