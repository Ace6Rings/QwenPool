<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->
# QwenPool | Start here

For the current peer-to-peer prototype, use the standalone Applet and the host/caller quick start in [README.md](README.md). A coordinator is optional for administration; it is not required for direct inference. Use only trusted approved participants in a private Tailscale network, and start with the synthetic demo. Cross-PC real inference has not yet been qualified.

## Historical coordinator-only Windows preview (legacy)

The instructions below apply to the older coordinator relay and its matching legacy release, not the current Applet.

Use the same Coordinator build on three separate trusted Windows PCs. Extract the outer ZIP on each PC. Leave the inner ZIP intact. The launchers check Python 3.10+ with Tk and Tailscale. The older Devices release cannot join this build. Previous direct pair approvals are ignored.

## First connection

1. **Coordinator** — run Coordinator.cmd and leave it open. This is the only desktop role listening on Tailscale TCP 18766. The dashboard shows the address, device list and activity. The source launcher equivalent is C.
2. **Network admin** — invite each participant to the same tailnet and approve their device in Tailscale. Permit TCP 18766 from each approved host and caller to the coordinator only. No host-to-caller rule or public port is needed. Check the coordinator firewall if registration fails. Keep host and caller on separate devices.
3. **Coordinator** — refresh the list, verify the device ID, select the machine and its role (Host or Caller), then Approve. Approvals persist independently for each role. Deny blocks a device for that role. Revoke withdraws its approval. Removing a machine from Tailscale also cuts network access.
4. **Host** — run Host.cmd (H), choose the coordinator, verify its address with the admin, then Approve & remember and Register model. Leave the window open. The default model gives a simulated reply. Real llama.cpp needs a separate dedicated keyed loopback server with /slots. Enter the backend key only on the host.
5. **Caller** — run User.cmd (J), approve the same coordinator and choose Connect after the host registers. Send a short message. The host reviews each request. Type /new to clear the chat history.

## Session behavior

Both PCs initiate outbound connections to the coordinator. The host keeps its connection open. The caller contacts the coordinator for discovery and each chat request. The coordinator relays messages over the registered connection and never gives either side a direct connection to the other. Both coordinator and host can read prompts. No gateway credential is sent to either client over the tailnet. Each device approval covers the entire computer.

One host can register at a time. Requests are serialized. If the host changes or the coordinator restarts, reconnect before sending further messages. No automatic replay. Revocation cannot retract data already delivered or guarantee cancellation of running inference. Network sign-in and key expiry still apply. Device decisions are stored under %LOCALAPPDATA%/QwenPoolDevices. Real backend settings stay under %LOCALAPPDATA%/QwenPoolQuick/worker.

Check.cmd runs a local synthetic diagnostic. This is a desktop chat preview. Physical three-PC networking and real inference still require field verification. The underlying pilot displays 0.1.6-rc2. The legacy numbered modes below are separate tools and are not needed for this flow.

---
# QwenPool 0.1.6-rc2 • Friends pilot

Start with the disposable local test. Move to a second approved PC with the synthetic model only after both machines pass locally. This unsigned Python source build assumes trusted operators, private machines and synthetic data. No public listener, external telemetry, model download or automatic machine configuration is included.

## First five minutes

1. Extract the entire ZIP into a new private, writable folder on a local disk. Use Windows with Python 3.10+ on fixed NTFS. Run as your normal account. Keep all files together. Use **START-HERE.cmd**, skipping the older installer and START-WORKER / START-COORDINATOR launchers.
2. Choose **1**. Expect source integrity checks, authenticated discovery, four approvals, both response formats, worker reuse and a rejected revoked token after restart. The automated approvals exist only for this disposable local test.
3. Choose **2**. The terminal shows two temporary loopback addresses and credentials. Open both in separate tabs. Use the owner key only on the host page. Paste the individual token in the caller page. Send a short message, switch to the host tab and choose **Approve this job**. The caller should see “Synthetic quickstart passed. No real model ran.” Try again. Test Decline too.
4. Press Enter in the terminal to finish. Close both tabs. Never send the keys, terminal screenshot or state folder to anyone.

The equivalent commands are `python -B -X utf8 pilot.py check` and `python -B -X utf8 pilot.py demo`. The demo uses fresh random ports and credentials. For a longer test, run `python -B -X utf8 pilot.py check --jobs 20`. Checksums catch accidental changes. Verify the ZIP hash with the sender over a trusted channel before running anything.

## Persistent test with a coordinator and a worker

Use the same version everywhere. One machine can perform both roles. Open a separate terminal per service. The launcher prints the private state folder, separate from 0.1.5. RC2 retains the RC1 state path to preserve restrictions. Stop all previous services before upgrading. Use one version across the pool.

| Choice | Command after python pilot.py | Role |
|---|---|---|
| 3 | coordinator | Admin on 127.0.0.1 port 8764, caller on 8765 |
| 5 | fixture | Synthetic backend on 127.0.0.1 port 8097 |
| 6 | fixture-host | Worker dashboard on 127.0.0.1 port 8766 |
| 7 | probe | Test an authorized caller connection to the demo alias on local port 8765 |
| 4 | worker | Experimental dedicated llama.cpp worker. Use instead of choice 6 only after the synthetic pilot. |

1. On the host, run **5** then **6**. Unlock the dashboard locally. Set endpoint `http://127.0.0.1:8097/v1`, exact model `synthetic-demo`, alias `demo`, no model key, project `pilot`, interactive lane, no tools, 8192 context and 512 output tokens. Review consent, save, and resume with per-job approval. Use demo only for this fixture.
2. Run **3** on the coordinator. Unlock the admin page locally. Add project `pilot` with synthetic-only scope. Register This PC for a same-account worker on this machine. A remote worker requires the pairing step below. Wait until the worker appears online.
3. Grant one named tester a new individual token for pilot, interactive only, maximum one active job. Deliver only that caller token privately. Keep the project free of personal data, real source, secrets and credentials. The coordinator and selected worker can read the input.
4. Test from the coordinator or an approved caller tunnel. Choose **7** and paste the individual token into the hidden prompt. The host must review and approve the synthetic request. The probe requires the exact demo response. It never selects an alternative model.
5. Try chat at `http://127.0.0.1:8765/`. Test decline, pause, and caller disable. Verify the disabled token is rejected again after a coordinator restart. End the trial by disabling the grant, pausing the worker, and closing each service with Ctrl+C. Stop the fixture last.

## Private network boundary

The app does not create a tailnet or enroll devices. Keep your deny-by-default policy. Approve only test devices and the minimum necessary connections. Do not open public ports. A network membership alone never authorizes an inference job.

* A caller needs an owner-approved private tunnel forwarding **only** loopback 8765 to the coordinator's loopback 8765. The Host and Origin checks expect the same local port. A browser on another PC or phone cannot use the coordinator's IP directly. Do not forward owner dashboards or model ports. A phone needs its own approved tunnel.
* A worker needs a separate pinned, restricted SSH relay from the coordinator. See the private SSH section of README.md for the underlying relay format. Run the worker and forced relay under the same dedicated non-admin account. Use a unique coordinator key, verify the host fingerprint out of band, permit only the forced relay, and disable shell and forwarding for this key. Never give callers that key.
* For this pilot add `--state "ABSOLUTE_WORKER_STATE_FOLDER"` to `python entry.py pairing-info` using the exact **worker** state folder printed by option 6. Verify the proposed restricted entry points at this package and folder. The default legacy path is different. Review and install restrictions separately only on a host you administer. Register the pinned host in the coordinator for pilot only. If your platform cannot enforce restrictions, stay with the local test.
* Do not start a real trial until you have tested a second machine, revocation, network loss and restart with the fixture. The local suite cannot qualify your network, SSH configuration or hardware.

## Dedicated model trial

For a separately approved trial use choice 4 with an already running, dedicated, keyed llama.cpp-compatible server that supports a complete JSON /slots inventory. Configure its loopback /v1 address, exact model ID, a distinct alias, actual limits and its local server key on the host only. Keep other clients off this engine. Never reuse a caller key. Start with per-job review and synthetic messages.

Prefer the stricter opt-in launcher `python -B -X utf8 pilot.py worker --strict-metadata` when the dedicated server also exposes authenticated `/v1/models` and integer per-slot `n_ctx` in `/slots`. The sole reported model ID must exactly match host settings; all idle slots must meet the approved context, with the same IDs/contexts at release. Missing or changed metadata blocks dispatch or leaves recovery quarantined. This mode is not hardware attestation and does not permit shared GPU clients.

The worker checks all reported slots before dispatch and after a clean reply. The server is trusted to report accurately. This is not a hardware release guarantee. Generic OpenAI-compatible endpoints and Swift/PolyStrata have not been qualified for this mode. If the worker pauses, inspect the endpoint, server credentials and slot support locally. If quarantined, stop dispatch, retain recovery files and have the owner investigate the backend. Never clear a marker, switch state folders or force a retry to bypass quarantine. A lost connection can leave the model working.

## For maintainers

The included skill, dispatch contract and OpenCode configuration are references. No global configurations are installed. Keep independent checks outside model control and review tool access before enabling it. Tests use disposable state. Run `python -B -X utf8 -m unittest discover -v` in a private checkout with Node available and a private temp folder. Browser checks are opt-in with Playwright and QWENPOOL_TEST_CHROMIUM set to a local Chromium executable. No prompts, keys or diagnostic data should accompany a bug report. Record version, role, step number, expected/actual behavior and sanitized error category.

Build a new candidate after edits with python -B make_pilot.py ../candidate.zip in a reviewed private source tree. The builder runs tests and a 12-job pilot in a fresh extraction before publishing the ZIP locally. Use the extracted release for the checksummed launcher.
