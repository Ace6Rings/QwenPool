<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->
# QwenPool coordinated private preview — verification

**Status as of 2027-01-01:** controlled qualification only; not a production
security certification, not a public release, and not proof of an installed
friend-device deployment. Follow the [current setup guide](QUICKSTART-PREVIEW.md).

## Verified runtime candidate

The tested fair-queue runtime source archive has SHA-256
`0433161c35cbc826ed282a30c58143461c3f5ec5856ea881feb378f478d107b9`.
The runtime code stayed unchanged for the subsequent documentation revision.
Its independently verified unsigned Windows bundle and Linux AppImage passed
their packaged startup checks.

| Environment / check | Observed result |
| --- | --- |
| Linux source suite | 325 passed, 14 skips (339 total) |
| Native Windows source suite | 328 passed, 11 skips (339 total) |
| Packaged synthetic pilot | 12 individually approved jobs, all completed |
| Windows executable integrity | 1,182 manifest-listed files independently matched |
| Linux AppImage | Built, extracted and packaged `--check` passed |
| Native Windows UI | Desktop chat and headless 390px mobile fixture passed |
| Windows close during work | Eight repeated close-in-flight cycles passed on the preceding runtime snapshot |
| Coordinator persistence | Completed usage and revocation survived a controlled restart |

Platform-specific and optional skips are not failures but are not completed
tests. The later documentation-only snapshot passed 327 Linux tests with 14
skips (341 total), including two new active-guide guards and the 12-job pilot.
The table describes these specific snapshots, not every release or machine.

## Actual local model transport and saturation

Three matched pairs of four real SmolLM2-135M CPU worker processes
were run in one isolated Linux VM using disposable state and synthetic loopback
identities. In each eight-request burst, the old scheduler completed four and
returned four explicit 503 responses. The bounded queue completed eight of
eight in all three repetitions (24/24 versus 12/24). Queued requests waited;
this is an admission/completion improvement, not a token-generation speed claim.

A mixed-model lab with one Qwen2.5-Coder-0.5B and two SmolLM2-135M workers
verified exact-model routing using test-only aliases. An unauthorized
explicit alias returned 403 without dispatching any worker. Eight simultaneous
mixed requests all completed, and worker log counts confirmed that the explicit
rare model was not replaced by another model. Revocation returned 401
and the other key remained usable; the denial survived restart.
These are real inference processes, not separate physical machines or actual
Swift/Basalt performance tests.

The managed CPU lifecycle was tested with actual cold load, warm reuse, idle
unload and relaunch through approved disposable local requests on Windows and
Linux. The qualified Windows pilot is the exact pinned model/runtime documented
in the setup guide. No real GPU-drain attestation, hard GPU utilization cap or
production engine compatibility is implied.

A separate experimental tool-call gateway lab completed simultaneous genuine
Qwen3.5-0.8B structured-call/result exchanges with measured accounting, but
this is **not enabled in the coordinated application**, and T3 Code integration
has not yet been field-qualified.

## Subsequent independently reviewed repairs

The host-review candidate was developed and tested separately from the
queued-identity candidate. Independent source audit approved both narrowly
scoped changes. The host-review Linux suite passed 338 tests, with 14 skips
(352 total), and the packaged 12-job pilot. The queued-identity Linux source
suite passed 337 tests, with 14 skips (351 total). These are individual
candidate results, not a substitute for checking their integration.

- The old native UI callbacks displayed only 4,013 characters (owner,
  including a truncation notice) or 16,000 characters (remote host) of an
  18,000-character fixture while permitting approval. The repair shows a
  complete escaped bounded preview, including caller device alias as a
  coordinator assertion, model/output cap and all messages. An over-cap
  request declines before managed inference. Managed review expires after
  120 seconds; decisions and clear events are bound to exact tickets and
  final authorization rechecks occur before proceeding.
- At 32 waiting tickets, a matched controlled synthetic proof-latency
  experiment (40 ms transport WHOIS, 40 ms status, 200 ms serialized issuer
  status) observed baseline queue-only maximum 10.037 seconds versus 5.003
  seconds after the repair. Baseline performed 153 proof stages during the
  wait; the candidate performed none while workers stayed occupied. Initial
  eligibility, fresh actual dispatch/egress checks and exact authorization
  remain required. The test measured injected latency, not actual Tailscale
  performance. The five-second window is a predispatch cutoff, not an absolute
  response time. A lost or possibly started submission remains uncertain;
  no replay or fallback.
- A third clean Windows Sandbox trial via the official CLI established a
  normal-user session with networking and all redirection disabled and only
  a read-only package mapping. It successfully copied and independently
  verified all 1,182 files of the tested runtime package. The guest's access/
  trust/policy controls blocked execution of the unsigned applet. The session
  was stopped without changing trust controls; executable startup in a fresh
  guest is still unverified. Do not attribute the failure to a specific
  Windows protection without further documented evidence.

## Remaining release gates

- Fresh Windows-machine onboarding: a protected offline Windows Sandbox
  verified package integrity but blocked executable launch. Native package
  checks do not substitute for a clean guest. Trusted signing/clean-device
  validation remains a release decision; do not bypass security protections.
- A mutually approved real multi-device Tailscale test, including connection
  recovery and correct revocation, on the exact reconciled candidate. No
  public endpoints, actual peer permission changes or live swarm release
  were made during the isolated testing.
- Actual phone/remote browser behavior and authenticated private transport/TLS
  qualification; current mobile preview remains disabled.
- Real GPU/Swift/Basalt hardware profiles, actual physical cancellation
  verification, and the third-party coding-harness workflow with independent
  concurrent tool-using agents.

Do not infer these are complete from a passing synthetic suite.

## Historical verification (archived, not current release claims)

# Qwen Pool 0.1.5 candidate — verification
<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->

**Environment:** isolated Linux cloud workspace, Python 3.12.16, OpenSSH client and server available, Node.js 24.24.0. No friend's machine, user hardware, actual T3/OpenCode installation, production repo or local model credentials were accessed for testing.

## Pass

Version 0.1.3 retains the security fixes of 0.1.1 and adds heterogeneous lane scheduling; 0.1.0 remains withdrawn. Independent review identified owner-token exposure and disable/dispatch races. Both are now covered by explicit regression fixtures.


- 20/20 existing Python standard-library security/transport tests:
  - default pause, explicit owner consent, project allowlists/decline, duplicate ID deduplication and one worker slot
  - tool, model, reasoning, context/output and project limits
  - cancellation keeps the slot held until a blocking synthetic backend returns
  - two concurrent jobs route to two different workers; faster ready worker selected first, explicit alias overrides speed
  - reasoning effort is a capability filter
  - worker and caller token auth, fail-closed host/origin checks, project disable; admin denied without its UI token
  - genuine localhost HTTP to an independent mock OpenAI endpoint, streaming SSE, tool-call schema/fragmented function arguments and usage unchanged, Off mapped to none
  - direct local worker registration without SSH and authenticated relay subprocess entrypoint
  - actual coordinator CLI launch, admin/caller HTML served on separate local ports
  - private-only address validation, strict SSH flags, pinned file, stale/failed heartbeat indicates Offline
  - unauthenticated worker/admin HTML contains no owner key; missing/wrong owner key rejected; correct key authenticated
  - disable after HTTP auth but before body/queue refused; stale authorization epoch rejected after re-enable; revoke between reservation and dispatch prevents send; revoke waits for in-flight bounded submit and cancels it
  - malformed timed-consent request leaves worker paused
  - child stdout and stderr capped while running, timeout kills owned process; invalid SSE chunk framing rejected and valid JSON reserialized
- **9/9 heterogeneous fleet/security tests:** eight simultaneous synthetic worker jobs, four lower-capacity bulk-only nodes, two fast qualified critical nodes, two mixed ordinary nodes; two extra queued tasks, critical wins newly free mixed node without preemption and unattended bulk uses that same mixed node when idle. Measured max active inference per worker = 1. Four-worker tests cover context/output/time/tier/tool/effort gating, explicit alias, observed TTFT/decode and contrasting short versus long request routing; offline/restored heartbeat and backend failure, no silent retry, explicit resume, independent project token/model inventory and caller state scope, revoke four active and two queued jobs, malformed health and unqualified critical lane rejection, conflicting output and reasoning options blocked. All data synthetic; no real performance claim. Streaming fixture measured first content rather than role-only packet.
- **Actual temporary OpenSSH daemon test:** uses an unprivileged isolated loopback-only sshd and disposable keys; the helper-generated restricted forced-command entry is accepted, real job routed and independently answered, benign changed requested command cannot override relay, wrong pinned host key fails. System service, firewall, machine account configuration untouched.
- Python compilation of core, worker desktop wrapper and pairing helper successful.
- All three UI script syntax + referenced static element IDs passed Node checks.

- **12/12 additional security/host/license tests:** separate high-entropy caller hashes and same-project job/cancel isolation; lane denial before streaming; old token invalid after rotation, delayed-body revocation; individual admission limit and critical headroom; default fastest qualified critical reserve; authenticated host metadata audit and active/pending preview; specific caller/project revoke; denied output suppression; stale settings revision; bounded persistent idle audit retention; legacy raw shared token invalidation; API-only terminal pruning; total wall deadline with trickle and multiline SSE aggregate cap. No test accessed personal project files or any real peers.

## Not yet verified on intended hardware

- Native Windows Tk launch and Windows batch installer: source provided, not executed in Windows; real target machine test necessary.
- Actual T3 Code/OpenCode adapter binary: official exact T3 v0.1.18 documentation and OpenCode 2 custom provider recipe used, gateway behavior tested with independent mock OpenAI client. Actual model selection and a synthetic coding-agent end-to-end smoke are still required.
- Windows OpenSSH server forced-command behavior: the generated entry works with Linux OpenSSH. Before use on Windows, owner must verify restrictions and run the documented harmless negative test on their installed SSH server. Do not enable the grant if restrictions fail.
- Caller browser full visual smoke: optional fixture created, but cloud Chromium executable missing (launcher pointed to /usr/lib/chromium/chromium, absent; no browser installation attempted). HTML serving, JS syntax and backend interaction tests pass; phone/browser UI rendering requires real browser check.
- Performance on RX6600/Blackwell and WAN/VPN latency: no actual GPU work or remote machine testing performed. Routing tests used synthetic faster/slower worker declarations and controlled delay only.
- No formal security audit. The dependency-free MVP is intentionally inference-only, local loopback, scoped, opt-in. SSH forwarding/account setup is separate owner-controlled deployment and sensitive prompts should remain local unless all relevant owners authorize disclosure.

Commands run:

    python3 -m unittest -v test_pool test_fleet test_security_013
    python3 ssh_fixture.py
    python3 -m py_compile pool.py desktop_worker.pyw pairing_info.py

All 42/42 source tests passed in 15.510 seconds, including the new build downloader source/redirect test. Actual restricted OpenSSH fixture and all three UI script/static ID checks passed.

## Native Linux candidate

- Official pinned PyPI wheels verified by SHA-256 and size before offline installation into a fresh virtual environment. All HTTP redirects are refused by the build downloader.
- Native PyInstaller x86-64 one-directory ELF build (Linux glibc 2.41 build environment, Python 3.12.16); unsigned; compatible OS libraries required. `--version` passed.
- `python3 native_fixture.py path/to/qwenpool`: independent frozen demo-model, worker, coordinator, and relay subprocesses; real loopback HTTP, owner login, named caller, explicit host approval, streaming SSE, audit isolation and shell refusal. Fixed synthetic response received, no real model ran. No real hosts, public ports or personal files accessed.
- GUI rendering is not verified in this cloud environment; Chromium's executable is missing. Native Windows build and test must take place on Windows. No claims of signed binaries or cross-platform ABI compatibility.

## v0.1.4 candidate status (unreleased)

- The prior 42 source tests remain, plus 14 onboarding and 7 swarm audit tests (63 total) passed in 18.299 seconds. New cases cover token-free scoped config export, child-only token environment and cancellation, enrollment public metadata expiry/nonce reuse, mocked private keygen and no overwrite, version/capability revision drift, malformed ACK fail-closed and definite reject fallback, strict IP/HTTP/CSP, lane admission before stream, and scoped bounded session affinity.
- Actual restricted local OpenSSH fixture passed again after SSH path hardening, exact protocol/revision stamp change, and the AEAD-only cipher allowlist. Debug negotiation recorded chacha20-poly1305@openssh.com in both server-to-client and client-to-server directions; only cipher names were reported. All three UI script syntax and reference-ID checks passed. No private key generation was performed through the new helper because the cloud system executable owner is UID-remapped and the production root-owner gate correctly refuses it. Native Windows ACL/signature checks are unverified; automatic key generation on Windows is intentionally unavailable.
- Linux/Windows GitHub Actions source regression workflow staged, not pushed or run. Native executables for v0.1.4 have not been built or signed; current published 0.1.3 artifacts are unchanged. No real host, actual model, actual T3 runtime, external release or personal file access.
- RPC uses the OpenSSH authenticated encrypted transport and an explicit ChaCha20-Poly1305/AES-GCM cipher allowlist, not a separate application AEAD or cryptographic replay envelope. No automatic key rotation is provided. Native Windows cipher interoperability remains unverified. Enrollment requests are unsigned public metadata, and the per-process nonce guard is not durable or a cryptographic trust assertion. App capability revision protects in-app setting drift only. Socket-close cancellation is not proof the backend GPU stopped.

## v0.1.5 integrated candidate

- Exact v0.1.4 audited source copied into separate workspace, security and UI patch SHA-256 verified; three-way merge retained strict endpoint syntax and fail-closed metadata-audit record validation (including finite values). Exact protocol version bumped to 0.1.5; no mixed-version support.
- **91/91 combined source regressions passed in 32.781, 34.811 and 32.434 seconds across repeated runs**, including 63 prior, 15 runtime, 9 OS/security, 4 UI/packaging test methods. Three UI scripts and referenced IDs passed syntax/static checks. After the third run, the bounded SSH pipe close race was fixed; both targeted subprocess tests passed. These are source/synthetic tests only.
- Actual disposable restricted OpenSSH fixture passed: negotiated chacha20-poly1305@openssh.com both directions, fixed relay dispatch, forced-command override, wrong pinned key rejected. Cloud system executable UID mapping required an explicit **test-process-only** override of the production root-owned executable gate after local fixed path regular/non-writable check; production code retains strict ownership and refuses unverifiable executables. No real peer or credentials.
- Source-only CI workflow staged with all test classes. Not run on GitHub. Native Windows ACL/SSH, actual model/T3 runtime and browser rendering/native 0.1.5 builds not verified. No deployment, publish, signing or actual GPU tests. See CHECKLIST_DISPOSITION.md for limitations.

### Final storage-failure revision

- **95/95 combined regressions passed in 37.745 seconds**, including four added configuration/revocation storage fault-injection methods (one covers caller, project and whole-worker revoke subcases). The existing host revocation fixture now explicitly checks stale capability epochs after restrictive changes and requires fresh metadata after owner-approved restore.
- Repeated exact loopback SSH fixture PASS: negotiated ChaCha20-Poly1305 both directions, fixed relay dispatch, forced-command override and wrong host pin rejection. Test-only cloud UID-map override as documented above; production root-owned executable gate unchanged.
- Worker changes are validated in a deep copy and committed to in-memory configuration/revision only after successful atomic storage write. A failed save pauses and blocks Resume until successful reviewed settings save. Revocation is applied and work suppressed before storage, reports nondurable process-only state on failure; failed restore/enable cannot silently expand permission. No guarantee against sudden power loss or restart with failed persistence.
