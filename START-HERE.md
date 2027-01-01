<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->
# QwenPool Devices | Windows preview

Use the same Devices build on both PCs. This pairing protocol replaces the earlier Quick Sessions invitation. Both participants need Tailscale and Python 3.10+ with Tk. Use trusted single-user computers. Approval covers the selected computer and any process on it.

1. Extract the outer ZIP. Run Host.cmd on the model PC and User.cmd on the caller PC. Keep the bundled inner ZIP intact. From the source package use START-HERE.cmd and choose H or J.
2. **Network admin** — open Manage access. Invite the person as a member if needed, then check the Tailscale Machines approval queue. Verify who owns the device. Approve expected devices only. Remove or leave unknown requests pending. Allow only TCP 18766 from caller to host. In a tailnet with the QwenPool role policy, use tag:qwenpool-host and tag:qwenpool-caller for dedicated machines. A personal PC can use a narrow address grant instead.
3. **On both PCs** — refresh, verify the device name and IP, then choose Approve & remember. Never accept a device based on its name alone. Deny saves a block. Reapproval is explicit. If a PC does not appear, check membership, device approval and the access policy.
4. **Host** — choose Start hosting. The default simulated model needs no model installation. For real use select Real llama.cpp and follow the host terminal prompts for a dedicated keyed local server with /slots. Its local backend key stays on the host. Use simulated prompts first.
5. **Caller** — choose Connect, type a message, and press Enter. The host reviews each prompt before inference. Type /new to clear conversation history.
6. **Revoke** ends the local pairing for the selected role. Stop ends just the session. For network-wide removal use Manage access and remove the machine or its grants in Tailscale. Stop cannot retract prompts already delivered or guarantee immediate cancellation of running model work.

No shared QwenPool password or invitation is generated for this flow. A fresh gateway credential remains local to the host. Saved decisions use the device ID, account ID, network ID and address in %LOCALAPPDATA%/QwenPoolDevices. Reapprove after an identity change. Backend settings for real models persist under %LOCALAPPDATA%/QwenPoolQuick/worker. Tailscale sign-in and key expiry still apply. No admin credential is included in the app.

Check.cmd runs the local synthetic diagnostic. No automatic firewall changes. Live two-PC operation and real inference still need field verification.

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

The worker checks all reported slots before dispatch and after a clean reply. The server is trusted to report accurately. This is not a hardware release guarantee. Generic OpenAI-compatible endpoints and Swift/PolyStrata have not been qualified for this mode. If the worker pauses, inspect the endpoint, server credentials and slot support locally. If quarantined, stop dispatch, retain recovery files and have the owner investigate the backend. Never clear a marker, switch state folders or force a retry to bypass quarantine. A lost connection can leave the model working.

## For maintainers

The included skill, dispatch contract and OpenCode configuration are references. No global configurations are installed. Keep independent checks outside model control and review tool access before enabling it. Tests use disposable state. Run `python -B -X utf8 -m unittest discover -v` in a private checkout with Node available and a private temp folder. Browser checks are opt-in with Playwright and QWENPOOL_TEST_CHROMIUM set to a local Chromium executable. No prompts, keys or diagnostic data should accompany a bug report. Record version, role, step number, expected/actual behavior and sanitized error category.

Build a new candidate after edits with python -B make_pilot.py ../candidate.zip in a reviewed private source tree. The builder runs tests and a 12-job pilot in a fresh extraction before publishing the ZIP locally. Use the extracted release for the checksummed launcher.
