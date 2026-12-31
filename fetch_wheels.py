#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Explicitly fetch the exact official PyPI build wheels in build_wheels.lock.json."""
import argparse,hashlib,json,urllib.request,urllib.parse
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def approved_url(url):
    u=urllib.parse.urlsplit(url)
    return u.scheme=="https" and u.hostname=="files.pythonhosted.org" and u.port in (None,443) and not u.username and not u.password
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        raise ValueError("Build wheel download redirects are refused")
OPENER=urllib.request.build_opener(NoRedirect())
def platform_rows(name):
    data=json.loads((ROOT/"build_wheels.lock.json").read_text(encoding="utf-8"))
    rows=[x for x in data["wheels"] if name in x["platforms"]]
    if not rows:raise ValueError("Unsupported build platform")
    for r in rows:
        if Path(r["filename"]).name!=r["filename"] or not r["filename"].endswith(".whl"):raise ValueError("Invalid wheel lock filename")
        if not approved_url(r["url"]):raise ValueError("Unapproved wheel source")
    return rows
def verify(path,row):
    if not path.is_file() or path.stat().st_size!=row["size"]:return False
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()==row["sha256"]
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--platform",required=True,choices=["linux-x86_64","windows-x86_64"]);p.add_argument("--wheelhouse",default=str(ROOT/"wheelhouse"));a=p.parse_args()
    dst=Path(a.wheelhouse).resolve();dst.mkdir(parents=True,exist_ok=True)
    for row in platform_rows(a.platform):
        target=dst/row["filename"]
        if target.exists():
            if not verify(target,row):raise SystemExit("Existing wheel does not match lock: "+target.name)
            print("Verified existing",target.name);continue
        tmp=target.with_name(target.name+".part")
        if tmp.exists():raise SystemExit("Remove your own interrupted .part file first")
        try:
            with OPENER.open(row["url"],timeout=40) as response,tmp.open("xb") as f:
                if not approved_url(response.geturl()) or response.geturl()!=row["url"]:raise ValueError("Unexpected download redirect")
                total=0
                while True:
                    b=response.read(1024*1024)
                    if not b:break
                    total+=len(b)
                    if total>row["size"]:raise ValueError("Download exceeds locked size")
                    f.write(b)
            if not verify(tmp,row):raise ValueError("Downloaded wheel digest does not match lock")
            tmp.replace(target);print("Verified",target.name,row["sha256"])
        finally:
            if tmp.exists():tmp.unlink()
if __name__=="__main__":main()
