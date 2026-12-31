#!/usr/bin/env python3
"""Download the packages of one suite of the published Orchard apt repository.

Usage: fetch-apt-repo.py URL SUITE DESTDIR --keyring KEYRING.gpg [--allow-missing]

GitHub Pages replaces the whole site on every deploy, so the publish job first
downloads what is already published (the stable suite and the older versions it
keeps) and builds the new site from that plus the new packages.

Every file is checked before it is used: Release must carry a good signature from
KEYRING, each Packages index must match its SHA256 in Release, and each .deb must
match its SHA256 in Packages. Any mismatch stops with an error, so a broken or
tampered download is never published again.

--allow-missing: a suite that does not exist yet (HTTP 404) is not an error;
DESTDIR is left empty.
"""
import argparse
import hashlib
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ARCHES = ["amd64", "arm64"]


class Missing(Exception):
    pass


def get(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise Missing(url) from e
            if i == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if i == tries - 1:
                raise
        time.sleep(2 * (i + 1))
    raise RuntimeError("unreachable")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def release_hashes(text):
    """{path: (sha256, size)} from a Release file's SHA256 section."""
    out, inside = {}, False
    for line in text.splitlines():
        if line.startswith("SHA256:"):
            inside = True
            continue
        if inside:
            if not line.startswith(" "):
                break
            h, size, path = line.split()
            out[path] = (h, int(size))
    return out


def stanzas(text):
    for block in text.strip().split("\n\n"):
        fields = {}
        for line in block.splitlines():
            if ":" in line and not line.startswith(" "):
                k, v = line.split(":", 1)
                fields[k] = v.strip()
        if fields:
            yield fields


def fetch(url, suite, dest, keyring, allow_missing=False):
    url = url.rstrip("/")
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    base = f"{url}/dists/{suite}"
    try:
        release = get(f"{base}/Release")
        sig = get(f"{base}/Release.gpg")
    except Missing:
        if allow_missing:
            print(f"{suite}: not published yet")
            return []
        sys.exit(f"{suite}: {base}/Release is missing")
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / "Release").write_bytes(release)
        (Path(t) / "Release.gpg").write_bytes(sig)
        r = subprocess.run(["gpgv", "--keyring", str(Path(keyring).resolve()), str(Path(t) / "Release.gpg"),
                            str(Path(t) / "Release")], capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f"{suite}: Release signature is not good:\n{r.stderr}")
    hashes = release_hashes(release.decode())
    got = []
    for arch in ARCHES:
        rel = f"main/binary-{arch}/Packages"
        if rel not in hashes:
            continue
        data = get(f"{base}/{rel}")
        if sha256(data) != hashes[rel][0]:
            sys.exit(f"{suite}: {rel} does not match its checksum in Release")
        for f in stanzas(data.decode()):
            name = Path(f["Filename"]).name
            target = dest / name
            if target.exists() and sha256(target.read_bytes()) == f["SHA256"]:
                continue
            deb = get(f"{url}/{f['Filename']}")
            if sha256(deb) != f["SHA256"]:
                sys.exit(f"{suite}: {f['Filename']} does not match its checksum in Packages")
            target.write_bytes(deb)
            got.append(name)
    print(f"{suite}: {len(list(dest.glob('*.deb')))} packages in {dest}")
    return got


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("suite")
    ap.add_argument("dest")
    ap.add_argument("--keyring", required=True, help="public key (binary .gpg) the repository is signed with")
    ap.add_argument("--allow-missing", action="store_true")
    args = ap.parse_args(argv)
    fetch(args.url, args.suite, args.dest, args.keyring, args.allow_missing)
    return 0


if __name__ == "__main__":
    sys.exit(main())
