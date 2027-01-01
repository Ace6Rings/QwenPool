<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->
# QwenPool

A small, private inference pool for friends: contribute an approved local model,
use an approved shared model in chat or a compatible text API, and let a
coordinator choose a compatible worker. No model weights are combined across PCs.

**Private preview, not a production release.** Use the same independently
verified package on every participating computer. Native Windows and Linux
testing has been completed in controlled environments; fresh-machine setup and
authorized real cross-device networking are still release gates. Do not deploy
this preview as a public service or use it for sensitive work.

## Quick start

Read the [current setup guide](QUICKSTART-PREVIEW.md), including the first-use
synthetic test and troubleshooting steps.

1. Keep the entire verified Windows applet directory together and run
   `qwenpool.exe` using a normal account, or run the verified Linux AppImage on a
   compatible machine. The portable source alternative is `python applet.py`
   with a supported local Python and Tk installation. Do not use a historical
   executable with these instructions.
2. Choose **Start here / setup help**. The role-specific diagnostic checks
   readiness without modifying network or system settings.
3. On the approved private Tailscale network, the owner opens **Coordinator →
   Open coordinated owner**. Start with the local synthetic demo and approve
   each participant's actual role. Joining the tailnet does not grant access.
4. A contributor opens **Host a model → Open coordinated host**, checks and
   approves the exact coordinator, and starts the synthetic demo first. The
   owner must approve the Host role. Review the initial request manually.
5. A caller opens **Use a model → Open coordinated caller**, approves the exact
   coordinator, and receives Caller role approval. Start the caller's
   loopback API, issue a short-lived scoped key or paste an authorized key,
   and choose **Use key in chat**. Keep the bearer private.

The coordinator and serving host can read submitted prompts. Only use trusted
devices and trusted participants. Keep authentication, inference and admin
interfaces private. Never publish the preview through a public listener,
Tailscale Funnel, or an unrestricted firewall rule.

## What the coordinated preview supports

- **Deterministic fleet routing:** explicit model aliases are honored; auto
  chooses a currently eligible real model ahead of a simulation. A busy real
  fleet is not replaced with demo output. One active slot per host; bounded
  pre-dispatch eligibility window (five seconds, 32 queued globally, four per key).
  Fresh caller and host proofs precede dispatch; proof latency can exceed the
  window, in which case no submission starts. Five seconds is not an
  end-to-end latency guarantee.
  Competing keys share opportunities and scarce exact-model capacity is
  preserved where possible. A lost or ambiguous submission is never silently
  replayed.
- **Access controls:** coordinator-authenticated role grants, short-lived
  revocable bearer credentials and bounded request/token limits. Selecting
  the auto alias permits flexible model selection within the approved fleet;
  use only explicit aliases if a key must be restricted to those aliases.
  No anonymous issuance or automatic approval for tailnet membership.
- **Local chat and API:** use built-in bounded in-memory chat or connect an
  existing text-only client to its local adapter. The current API supports
  model discovery and chat completions, ordinary replies and buffered SSE.
  Tool calling, vision, structured output and the Responses API are not
  enabled in this candidate. The mobile browser is a separate disabled-by-
  default preview; real approved-device transport and TLS are still required.
- **Usage visibility:** coordinator key origin alias, age, active/completed
  requests, actual worker-reported token counts and errors. No prompt, response
  or plaintext bearer is retained in coordinator accounting. Hosts control
  review and can revoke permission. Runtime logging is a separate concern.
- **Managed hosting:** the guarded verified CPU connection-test profile can
  load on an approved demand, reuse its own warm process and unload after
  verified idle. Users may choose safe local admission thresholds, schedules
  and token budgets. These are not operating-system hard utilization caps.
  GPU/VRAM sensor thresholds fail closed when an adapter is unqualified.
- **Guarded setup:** deterministic hardware-fit recommendations are not
  benchmark results. The Windows automated pilot is specifically the pinned
  llama.cpp CPU runtime and SmolLM2 135M connection-test model. Swift/Basalt,
  Glimmer and KiCad recommendations require individual runtime qualification.
  Downloads and start-at-login are explicit opt-ins. Login only opens the
  applet; it does not grant permissions, share or load a model.

See the [setup guide](QUICKSTART-PREVIEW.md) for the exact workflow, resource
settings, verified CPU artifacts, local API restrictions and recovery steps.
The [test report](TEST_REPORT.md) describes controlled validation and its
limitations. The [license](LICENSE) is AGPL-3.0-only.

## Build and verify from source

Use a compatible verified Python 3.11 or 3.12 and the exact pinned wheelhouse.
The build scripts refuse missing or mismatched artifacts. For example:

```sh
python -B -m unittest discover -p 'test_*.py'
python build_applet.py --out NEW_BUILD_DIRECTORY --wheelhouse VERIFIED_WHEELHOUSE
```

For a Linux AppImage, use the checked native bundle and verified AppImage tools
as described by `python build_appimage.py --help`. The packages are unsigned;
do not bypass OS trust controls on the basis of a filename alone.

### Optional repeatable unsigned builds (same environment)

Pin the exact source revision, CPython build, wheelhouse, operating system
libraries and tools. Use the same explicit epoch and environment on each
fresh build. For Linux, from this source directory (replace the artifact
paths with your verified local directories):

```sh
export PYTHONHASHSEED=1 SOURCE_DATE_EPOCH=1798761600 TZ=UTC LC_ALL=C.UTF-8
python -B build_applet.py --out ../native-linux-a --wheelhouse /absolute/verified/wheelhouse
python -B build_applet.py --out ../native-linux-b --wheelhouse /absolute/verified/wheelhouse
python -B build_appimage.py --native-bundle ../native-linux-a/dist/qwenpool --tool-dir /absolute/verified/appimage-tools --build-root ../appimage-a --source-date-epoch "$SOURCE_DATE_EPOCH"
python -B build_appimage.py --native-bundle ../native-linux-b/dist/qwenpool --tool-dir /absolute/verified/appimage-tools --build-root ../appimage-b --source-date-epoch "$SOURCE_DATE_EPOCH"
cmp ../appimage-a/QwenPool-x86_64.AppImage ../appimage-b/QwenPool-x86_64.AppImage
sha256sum ../appimage-{a,b}/QwenPool-x86_64.AppImage
```

Use an existing, trusted build parent and fresh sibling output directories,
never an input source, wheelhouse, tool directory or native bundle. The
explicit AppImage epoch is optional; without it, the ordinary recipe is
unchanged. The fixed-epoch mode normalizes only generated AppDir timestamps,
checks the embedded filesystem epoch, and retains all original verification.

Windows PowerShell equivalents for two native builds (same CPython and
verified Windows wheelhouse):

```powershell
$env:PYTHONHASHSEED = '1'
$env:SOURCE_DATE_EPOCH = '1798761600'
$env:TZ = 'UTC'
$env:LC_ALL = 'C.UTF-8'
python -B build_applet.py --out ..\native-windows-a --wheelhouse C:\absolute\verified\wheelhouse
python -B build_applet.py --out ..\native-windows-b --wheelhouse C:\absolute\verified\wheelhouse
Compare-Object (Get-Content ..\native-windows-a\dist\qwenpool\SHA256SUMS.txt) (Get-Content ..\native-windows-b\dist\qwenpool\SHA256SUMS.txt)
Get-FileHash ..\native-windows-a\dist\qwenpool\qwenpool.exe, ..\native-windows-b\dist\qwenpool\qwenpool.exe -Algorithm SHA256
```

Compare the full checked bundle manifests, including the corresponding
source, and independently verify files against the manifests, not just the
executables. On the preceding AT source snapshot, two controlled same-
environment native builds matched all 1,187 Windows files and 432 Linux files;
a separate fixed-epoch Linux AppImage experiment produced identical image
bytes. These are same-environment checks, not proof of reproducibility
across different computers, CPython/Tcl/Tk versions or toolchains. Packages
remain unsigned; reproducibility and SHA-256 do not provide Authenticode or
replace publisher signature, native startup, or security qualification.

Older release instructions and legacy direct/SSH demonstrations are historical
and not interchangeable with the coordinated preview. The legacy direct
panel is available only with the explicit developer flag `--legacy-preview`;
automatic reconnect and broad same-tailnet access are disabled. Use the
current guide, not old screenshots or setup commands.

## Reporting problems

Include your role, exact build identifier, the setup step and sanitized
diagnostic category. Do not publish credentials, device IDs, IPs, prompts,
responses, raw logs or private model paths.
