#!/usr/bin/env python3
"""Make the Orchard OS apt repository from a folder of .deb files.

Usage: make-apt-repo.py DEBDIR OUTDIR [--sign KEYID] [--suite noble]

Writes the standard layout that apt reads:
  OUTDIR/pool/main/<package>_<version>_<arch>.deb
  OUTDIR/dists/<suite>/main/binary-{amd64,arm64}/Packages(.gz)
  OUTDIR/dists/<suite>/Release, InRelease and Release.gpg (when --sign is given)
  OUTDIR/orchard-archive-keyring.gpg and .asc (the public key, when --sign is given)

Packages built for "all" are listed for every architecture. Only the newest
version of each package is kept.
"""
import argparse
import datetime as dt
import gzip
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ARCHES = ["amd64", "arm64"]
COMPONENT = "main"


def control(deb):
    out = subprocess.run(["dpkg-deb", "-f", str(deb)], capture_output=True, text=True, check=True).stdout
    fields, key = {}, None
    order = []
    for line in out.splitlines():
        if line[:1] in (" ", "\t") and key:
            fields[key] += "\n" + line
        elif ":" in line:
            key, val = line.split(":", 1)
            fields[key] = val.strip()
            order.append(key)
    return fields, order


def newer(a, b):
    """True if version a is newer than version b (dpkg rules)."""
    return subprocess.run(["dpkg", "--compare-versions", a, "gt", b]).returncode == 0


def digest(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("debdir")
    ap.add_argument("outdir")
    ap.add_argument("--sign", help="GnuPG key id to sign the repository with")
    ap.add_argument("--suite", default="noble")
    args = ap.parse_args(argv)

    out = Path(args.outdir)
    pool = out / "pool" / COMPONENT
    pool.mkdir(parents=True, exist_ok=True)

    best = {}
    for deb in sorted(Path(args.debdir).glob("*.deb")):
        fields, order = control(deb)
        key = (fields["Package"], fields["Architecture"])
        if key not in best or newer(fields["Version"], best[key][0]["Version"]):
            best[key] = (fields, order, deb)
    if not best:
        sys.exit("no .deb files found")

    entries = []
    for (name, arch), (fields, order, deb) in sorted(best.items()):
        dest = pool / f"{name}_{fields['Version']}_{arch}.deb"
        if dest.resolve() != deb.resolve():
            shutil.copyfile(deb, dest)
        rel = dest.relative_to(out).as_posix()
        stanza = [f"{k}: {fields[k]}" for k in order if k != "Description"]
        stanza += [f"Filename: {rel}", f"Size: {dest.stat().st_size}",
                   f"MD5sum: {digest(dest, 'md5')}", f"SHA256: {digest(dest, 'sha256')}"]
        if "Description" in fields:
            stanza.append(f"Description: {fields['Description']}")
        entries.append((arch, "\n".join(stanza) + "\n"))

    dist = out / "dists" / args.suite
    index_files = []
    for arch in ARCHES:
        d = dist / COMPONENT / f"binary-{arch}"
        d.mkdir(parents=True, exist_ok=True)
        text = "\n".join(s for a, s in entries if a in (arch, "all"))
        (d / "Packages").write_text(text)
        with gzip.GzipFile(d / "Packages.gz", "wb", mtime=0) as f:
            f.write(text.encode())
        (d / "Release").write_text(f"Archive: {args.suite}\nComponent: {COMPONENT}\nOrigin: Orchard OS\n"
                                   f"Label: Orchard OS\nArchitecture: {arch}\n")
        index_files += [d / "Packages", d / "Packages.gz", d / "Release"]

    now = dt.datetime.now(dt.timezone.utc).strftime("%a, %d %b %Y %H:%M:%S UTC")
    lines = ["Origin: Orchard OS", "Label: Orchard OS", f"Suite: {args.suite}", f"Codename: {args.suite}",
             f"Date: {now}", f"Architectures: {' '.join(ARCHES)}", f"Components: {COMPONENT}",
             "Description: Orchard OS packages (Orchard's own tools)"]
    for algo, title in (("md5", "MD5Sum"), ("sha256", "SHA256")):
        lines.append(f"{title}:")
        for p in index_files:
            lines.append(f" {digest(p, algo)} {p.stat().st_size:>16} {p.relative_to(dist).as_posix()}")
    release = dist / "Release"
    release.write_text("\n".join(lines) + "\n")

    if args.sign:
        for f in ("InRelease", "Release.gpg"):
            (dist / f).unlink(missing_ok=True)
        gpg = ["gpg", "--batch", "--yes", "--pinentry-mode", "loopback", "--local-user", args.sign]
        subprocess.run(gpg + ["--clearsign", "-o", str(dist / "InRelease"), str(release)], check=True)
        subprocess.run(gpg + ["-abs", "-o", str(dist / "Release.gpg"), str(release)], check=True)
        subprocess.run(["gpg", "--batch", "--yes", "--export", "-o", str(out / "orchard-archive-keyring.gpg"),
                        args.sign], check=True)
        subprocess.run(["gpg", "--batch", "--yes", "--armor", "--export", "-o",
                        str(out / "orchard-archive-keyring.asc"), args.sign], check=True)
    count = len(best)
    print(f"apt repository with {count} packages in {out} ({'signed' if args.sign else 'NOT signed'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
