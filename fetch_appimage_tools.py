#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Fetch explicitly pinned official AppImage build assets by size and SHA-256."""
import argparse
import hashlib
from pathlib import Path
import urllib.request
import urllib.parse

# Immutable asset ID and official API digest recorded 2026-12-30.
ASSETS = {
    "appimagetool-x86_64.AppImage": ("appimagetool", 715388534, 15133176, "e8c1169c4af66c3184d7ee110713d4be04befe671fa358e2c1591ee840553b03"),
    "runtime-x86_64": ("type2-runtime", 657374641, 944632, "617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46"),
    "runtime-x86_64.sig": ("type2-runtime", 657374763, 119, "4c38bbfd3c8fe7b43cd37483544e5aa682b5932674d89e53fcccd2d3fc3a8f12"),
}
REDIRECT_HOSTS = {"github.com", "api.github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


def approved_url(url):
    u = urllib.parse.urlsplit(url)
    return (u.scheme == "https" and u.hostname in REDIRECT_HOSTS and u.port in (None, 443)
            and u.username is None and u.password is None and not u.fragment)


class RestrictedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not approved_url(newurl):
            raise ValueError("Unapproved AppImage download redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def verify(path, name):
    _, _, size, expected = ASSETS[name]
    p = Path(path)
    if not p.is_file() or p.is_symlink() or p.stat().st_size != size:
        return False
    digest = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == expected


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tool-dir", required=True, type=Path)
    a = p.parse_args(argv)
    root = a.tool_dir.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    opener = urllib.request.build_opener(RestrictedRedirect())
    for name, (repo, asset_id, size, digest) in ASSETS.items():
        dst = root / name
        if dst.exists():
            if not verify(dst, name):
                raise SystemExit("Existing file does not match lock: " + name)
            print("Verified existing", name, digest)
            continue
        url = f"https://api.github.com/repos/AppImage/{repo}/releases/assets/{asset_id}"
        request = urllib.request.Request(url, headers={"Accept": "application/octet-stream", "User-Agent": "QwenPool-AppImage-verified-build"})
        part = dst.with_suffix(dst.suffix + ".part")
        # Exclusive open. Never delete an unrelated interrupted download.
        with part.open("xb") as out:
            try:
                with opener.open(request, timeout=45) as stream:
                    if not approved_url(stream.geturl()):
                        raise ValueError("Unexpected AppImage download host")
                    read = 0
                    while chunk := stream.read(1024 * 1024):
                        read += len(chunk)
                        if read > size:
                            raise ValueError("Asset exceeds pinned size")
                        out.write(chunk)
                out.flush()
                if not verify(part, name):
                    raise ValueError("Asset digest differs from pinned official metadata")
            except BaseException:
                out.close()
                part.unlink()
                raise
        # Link exclusively; fail closed if another process created target.
        try:
            dst.hardlink_to(part)
        finally:
            part.unlink()
        if name.endswith(".AppImage"):
            dst.chmod(0o700)
        print("Verified", name, digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
