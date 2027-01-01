# Third-party build and runtime notices
<!-- SPDX-License-Identifier: AGPL-3.0-only; Author/Maintainer: Ace6Rings (AI-assisted development) -->

The unfrozen source application uses only CPython standard-library modules (including Tkinter where available) and the separately installed system OpenSSH client/server. It includes no model weights or proprietary inference runtime. No third-party packages are required by the portable source release.

Native releases are built on the target OS with CPython 3.11 or 3.12 and the official, hash-pinned PyInstaller 6.22.3 wheel plus its exact build dependencies in build_wheels.lock.json. The wheel lock records SHA-256 values from official PyPI release metadata. This verifies integrity against that metadata, not independent signature/provenance; the PyInstaller project reports no provenance metadata for its 6.22.3 wheels. No UPX is used. The custom application binary is unsigned.

- CPython: Python Software Foundation License (actual runtime's LICENSE.txt accompanies native builds).
- Tcl/Tk (if bundled): Tcl/Tk permissive license. Exact official upstream 9.0.5 notices are included for the controlled Linux build: https://raw.githubusercontent.com/tcltk/tcl/core-9-0-5/license.terms (SHA256 c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16) and https://raw.githubusercontent.com/tcltk/tk/core-9-0-5/license.terms (SHA256 2cde822b93ca16ae535c954b7dfe658b4ad10df2a193628d1b358f1765e8b198). Other native build environments must supply the corresponding vendor/runtime notices before public distribution.
- PyInstaller: GPL-2.0-or-later with the PyInstaller bootloader distribution exception. See the original wheel's license and https://pyinstaller.org/en/latest/license.html.
- PyInstaller's build dependencies (altgraph, packaging, pyinstaller-hooks-contrib, setuptools, and on Windows pefile and pywin32-ctypes): original notices from hash-verified wheels are copied when present.
- Native Python extensions may rely on OS shared libraries. For Debian-package-owned files selected in a Linux build, corresponding installed distribution notices are copied where available. The native archive includes the exact source tree and build recipe; system libraries retain their own licenses. Inspect the generated library notices and bundle contents before distributing on another OS.

The application's original code is AGPL-3.0-only. Third-party code retains its respective licenses. Nothing in this document grants rights over models, data, credentials, logs, or separately installed tools.


Linux AppImage tooling: the official pinned AppImage type-2 runtime retains its MIT license and the original upstream publisher key; both are included verbatim under runtime-notices. The build verifies the runtime asset digest and detached publisher signature. Appimagetool is a build-only official checksum-pinned artifact; the resulting QwenPool AppImage is unsigned. The license and verified original publisher key are deliberately not relabeled as QwenPool AGPL code.
