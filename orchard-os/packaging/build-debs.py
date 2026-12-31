#!/usr/bin/env python3
"""Build the Orchard OS .deb packages from overlay/ and branding/.

Every file in overlay/ belongs to exactly one package (see RULES). The ISO
build installs these packages, and the Orchard apt repository publishes them,
so installed systems get Orchard fixes as normal updates.

Usage:
  build-debs.py --out DIR [--version 1.2.345] [--keyring orchard.gpg]
                [--themes-dir DIR] [--no-artwork]

  --version     package version; default ORCHARD_VERSION.<commit count>
  --keyring     public key (binary or ASCII) of the Orchard archive; builds
                orchard-archive-keyring with the apt source in it
  --themes-dir  a folder with usr/share/themes and usr/share/icons (made by
                stage-themes.sh); builds orchard-themes
  --no-artwork  skip generated wallpapers, logos and sounds (needs no Pillow,
                rsvg-convert or ImageMagick; for quick tests)

Packages:
  orchard-branding  boot splash, GRUB theme, wallpapers, logos, login chime
  orchard-themes    WhiteSur GTK, icon and cursor themes (pinned revisions)
  orchard-desktop   the macOS-style desktop: dock, menu bar, Launchpad,
                    Spotlight, Control Centre, Welcome, appearance switch
  orchard-ai        Orchard Agent, orchard-ai model manager, voice, Find Files
  orchard-system    Autopilot, Doctor, Guard, restore points, memory tuning
  orchard-identity  the Orchard OS name in /etc/os-release and the login text
  orchard-live      live session and installer settings (removed on install)
  orchard-jetson    NVIDIA Jetson setup (arm64 only)
  orchard-os        installs the whole Orchard desktop
  orchard-archive-keyring  key and apt source of the Orchard repository
"""
import argparse
import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                      # orchard-os/
OVERLAY = ROOT / "overlay"
BRANDING = ROOT / "branding"
SCRIPTS = HERE / "scripts"              # maintainer scripts, one folder per package
PO = ROOT / "po"                        # translations of Orchard's windows

MAINTAINER = "Orchard OS <orchard-os@users.noreply.github.com>"
HOMEPAGE = "https://github.com/mithun789/custom-linux-os-build"
APT_URL = "https://mithun789.github.io/custom-linux-os-build/apt"

# First matching rule wins. A target of None keeps the overlay path.
RULES = [
    # ---- live session and installer
    ("orchard-live", "usr/bin/orchard-install", None),
    ("orchard-live", "usr/bin/orchard-installer-launch", None),
    ("orchard-live", "usr/share/applications/orchard-install.desktop", None),
    ("orchard-live", "etc/calamares/*", None),
    ("orchard-live", "etc/casper.conf", None),
    # ---- identity
    ("orchard-identity", "usr/lib/os-release.orchard", "usr/lib/os-release"),
    ("orchard-identity", "etc/issue.orchard", "etc/issue"),
    ("orchard-identity", "etc/issue.net.orchard", "etc/issue.net"),
    ("orchard-identity", "etc/update-motd.d/00-header.orchard", "etc/update-motd.d/00-header"),
    # ---- AI
    ("orchard-ai", "usr/bin/ai", None),
    ("orchard-ai", "usr/bin/ai-models", None),
    ("orchard-ai", "usr/bin/jarvis", None),
    ("orchard-ai", "usr/bin/orchard-agent", None),
    ("orchard-ai", "usr/bin/orchard-ai", None),
    ("orchard-ai", "usr/bin/orchard-find", None),
    ("orchard-ai", "usr/bin/orchard-voice", None),
    ("orchard-ai", "usr/lib/orchard/orchard_agent.py", None),
    ("orchard-ai", "usr/lib/orchard/orchard_find.py", None),
    ("orchard-ai", "usr/lib/orchard/orchard_voice.py", None),
    ("orchard-ai", "usr/lib/orchard/orchard-askpass", None),
    ("orchard-ai", "etc/apparmor.d/orchard-bwrap", None),
    ("orchard-ai", "usr/share/applications/orchard-agent.desktop", None),
    ("orchard-ai", "usr/share/applications/orchard-ai.desktop", None),
    ("orchard-ai", "usr/share/applications/orchard-ask-ai.desktop", None),
    ("orchard-ai", "usr/share/applications/orchard-find.desktop", None),
    ("orchard-ai", "usr/share/applications/orchard-voice.desktop", None),
    # ---- Jetson
    ("orchard-jetson", "usr/bin/orchard-jetson-setup", None),
    ("orchard-jetson", "usr/lib/orchard/jetson/*", None),
    # ---- system
    ("orchard-system", "usr/bin/orchard-autopilot", None),
    ("orchard-system", "usr/bin/orchard-doctor", None),
    ("orchard-system", "usr/bin/orchard-guard", None),
    ("orchard-system", "usr/bin/orchard-clean", None),
    ("orchard-system", "usr/bin/orchard-update", None),
    ("orchard-system", "usr/bin/orchard-restore", None),
    ("orchard-system", "usr/bin/orchard-drivers", None),
    ("orchard-system", "usr/bin/orchard-repo", None),
    ("orchard-system", "usr/lib/orchard/orchard_autopilot.py", None),
    ("orchard-system", "usr/lib/orchard/orchard_doctor.py", None),
    ("orchard-system", "usr/lib/orchard/boot/*", None),
    ("orchard-system", "usr/share/applications/orchard-autopilot.desktop", None),
    ("orchard-system", "usr/share/applications/orchard-doctor.desktop", None),
    ("orchard-system", "usr/share/applications/orchard-guard.desktop", None),
    ("orchard-system", "usr/share/applications/orchard-clean.desktop", None),
    ("orchard-system", "etc/xdg/autostart/orchard-autopilot-watch.desktop", None),
    ("orchard-system", "etc/xdg/autostart/orchard-guard-notify.desktop", None),
    ("orchard-system", "etc/xdg/autostart/orchard-drivers-check.desktop", None),
    ("orchard-system", "etc/systemd/*", None),
    ("orchard-system", "etc/apt/*", None),
    ("orchard-system", "etc/audit/*", None),
    ("orchard-system", "etc/sysctl.d/*", None),
    ("orchard-system", "etc/default/earlyoom", None),
    ("orchard-system", "etc/modprobe.d/*", None),
    ("orchard-system", "etc/orchard/*", None),
    ("orchard-system", "etc/security/*", None),
    # ---- branding
    ("orchard-branding", "usr/share/plymouth/*", None),
    ("orchard-branding", "usr/share/grub/*", None),
    ("orchard-branding", "etc/default/grub.d/*", None),
    # ---- everything else is the desktop
    ("orchard-desktop", "*", None),
]

# Files that other Ubuntu packages also ship. Orchard's version replaces them
# through dpkg-divert: the original is kept as FILE.distrib and comes back when
# the Orchard package is removed. Orchard's file is shipped under REPLACED and
# put in place by postinst (a symlink in /etc, so dpkg never sees two packages'
# conffiles at one path; a copy elsewhere).
DIVERTS = {
    "orchard-system": ["etc/default/earlyoom", "etc/systemd/zram-generator.conf"],
    # picom starts its own copy with stock settings; orchard-compositor decides which compositor runs.
    "orchard-desktop": ["etc/xdg/xfce4/panel/default.xml", "etc/xdg/autostart/picom.desktop"],
    "orchard-live": ["etc/casper.conf"],
    "orchard-identity": ["usr/lib/os-release", "etc/issue", "etc/issue.net", "etc/update-motd.d/00-header"],
}

REPLACED = "usr/share/orchard/replaced"

PACKAGES = {
    "orchard-branding": {
        "summary": "Orchard OS artwork: boot splash, GRUB theme, wallpapers and logos",
        "depends": ["plymouth", "plymouth-label"],
        "recommends": [],
    },
    "orchard-themes": {
        "summary": "WhiteSur GTK, icon and cursor themes used by Orchard OS",
        "depends": [],
        "recommends": ["gtk2-engines-murrine", "gtk2-engines-pixbuf"],
    },
    "orchard-desktop": {
        "summary": "Orchard OS desktop: dock, menu bar, Launchpad, Spotlight and Control Centre",
        "depends": ["orchard-branding (= {v})", "orchard-themes", "python3", "python3-gi", "gir1.2-gtk-3.0",
                    "gir1.2-notify-0.7", "xfce4", "xfce4-panel", "xfwm4", "xfce4-terminal", "thunar",
                    "xfce4-whiskermenu-plugin", "xfce4-pulseaudio-plugin", "xfce4-notifyd",
                    "xfce4-appmenu-plugin", "xfce4-power-manager", "appmenu-gtk3-module",
                    "appmenu-registrar", "plank", "picom", "rofi", "zenity", "dconf-cli", "xdotool",
                    "wmctrl", "libnotify-bin", "jq", "fonts-inter", "fonts-jetbrains-mono",
                    "xdg-user-dirs", "x11-xserver-utils", "x11-utils"],
        "recommends": ["orchard-ai (= {v})", "orchard-system (= {v})", "lightdm", "slick-greeter",
                       "qt5-style-plugins", "gnome-system-monitor", "xfce4-screenshooter",
                       "ibus", "ibus-m17n", "im-config", "orca", "onboard", "power-profiles-daemon"],
    },
    "orchard-ai": {
        "summary": "Orchard Agent, local AI model manager, voice assistant and Find Files",
        "depends": ["python3", "curl", "zstd", "ca-certificates", "bubblewrap"],
        "recommends": ["orchard-system (= {v})", "espeak-ng", "sox", "poppler-utils", "libnotify-bin",
                       "zenity"],
    },
    "orchard-system": {
        "summary": "Orchard Autopilot updates, Doctor, Guard and restore points",
        "depends": ["python3", "timeshift"],
        "recommends": ["unattended-upgrades", "libpam-pwquality", "earlyoom", "systemd-zram-generator", "clamav",
                       "clamav-freshclam", "auditd", "ufw", "zenity", "libnotify-bin", "flatpak"],
    },
    "orchard-identity": {
        "summary": "Orchard OS name and version in /etc/os-release and the login text",
        "depends": [],
        "recommends": [],
    },
    "orchard-live": {
        "summary": "Orchard OS live session and installer (Calamares) settings",
        "depends": ["orchard-desktop (= {v})", "calamares", "casper"],
        "recommends": [],
    },
    "orchard-jetson": {
        "summary": "Orchard OS on NVIDIA Jetson (JetPack 7 on Ubuntu 24.04)",
        "depends": ["orchard-ai (= {v})", "orchard-system (= {v})", "python3"],
        "recommends": [],
        "arch": "arm64",
    },
    "orchard-os": {
        "summary": "Orchard OS: the whole desktop, AI tools and system tools",
        "depends": ["orchard-desktop (= {v})", "orchard-ai (= {v})", "orchard-system (= {v})",
                    "orchard-branding (= {v})", "orchard-identity (= {v})", "orchard-themes"],
        "recommends": ["orchard-archive-keyring"],
    },
    "orchard-archive-keyring": {
        "summary": "Key and apt source of the Orchard OS package repository",
        "depends": [],
        "recommends": [],
    },
}



DESCRIPTION_TAIL = (" Orchard OS is an Ubuntu 24.04 based desktop with built-in local AI.\n"
                    " .\n"
                    " This package comes from the Orchard OS apt repository, so fixes arrive\n"
                    " as normal updates through Orchard Autopilot.")


def package_for(rel):
    """The package and installed path for an overlay file (relative path)."""
    for pkg, pattern, target in RULES:
        if fnmatch.fnmatch(rel, pattern):
            return pkg, (target or rel)
    raise SystemExit(f"no package rule for overlay/{rel}")


def overlay_files():
    return sorted(str(p.relative_to(OVERLAY)) for p in OVERLAY.rglob("*") if p.is_file() or p.is_symlink())


def orchard_conf():
    conf = {}
    for line in (ROOT / "config" / "orchard.conf").read_text().splitlines():
        m = re.match(r'^([A-Z_]+)="?([^"]*)"?', line.strip())
        if m:
            conf[m.group(1)] = m.group(2)
    return conf


def default_version():
    base = orchard_conf()["ORCHARD_VERSION"]
    try:
        n = subprocess.run(["git", "-C", str(ROOT), "rev-list", "--count", "HEAD"], capture_output=True,
                           text=True, check=True).stdout.strip()
        if subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--is-shallow-repository"],
                          capture_output=True, text=True).stdout.strip() == "true":
            n = "0"
    except (OSError, subprocess.CalledProcessError):
        n = "0"
    return f"{base}.{n}"


def copy_file(src, dst, rel):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink():
        os.symlink(os.readlink(src), dst)
        return
    shutil.copyfile(src, dst)
    # Programs are executable; everything else (settings, data, desktop files) is not.
    if rel.startswith(("usr/bin/", "usr/sbin/", "etc/update-motd.d/")):
        mode = 0o755
    elif rel.startswith(("usr/lib/orchard/boot/", "usr/lib/orchard/setup/")) or (
            rel.startswith("usr/lib/orchard/") and rel.count("/") == 3):
        mode = 0o755  # the Orchard programs and modules, as the ISO always had them
    else:
        mode = 0o755 if os.stat(src).st_mode & 0o111 else 0o644
    os.chmod(dst, mode)


def run(cmd, **kw):
    subprocess.run(cmd, check=True, **kw)


# ------------------------------------------------------------ translations
def make_translations(root):
    """po/LANG.po -> usr/share/locale/LANG/LC_MESSAGES/orchard.mo. Only reviewed entries (not marked
    fuzzy) are used, so a draft translation shows English until someone has checked it."""
    sys.path.insert(0, str(HERE))
    import po
    for f in sorted(PO.glob("*.po")):
        po.write_mo(po.parse(f), root / "usr/share/locale" / f.stem / "LC_MESSAGES" / "orchard.mo")


# ---------------------------------------------------------------- artwork
def make_artwork(root):
    """Generated images and sounds for orchard-branding (needs Pillow, rsvg-convert, ImageMagick)."""
    bg = root / "usr/share/backgrounds/orchard"
    bg.mkdir(parents=True, exist_ok=True)
    run([sys.executable, str(BRANDING / "make-wallpapers.py"), str(bg)])
    logo = BRANDING / "orchard-logo.svg"
    for s in (16, 22, 24, 32, 48, 64, 128, 256):
        d = root / f"usr/share/icons/hicolor/{s}x{s}/apps"
        d.mkdir(parents=True, exist_ok=True)
        run(["rsvg-convert", "-w", str(s), "-h", str(s), str(logo), "-o", str(d / "orchard-logo.png")])
    sc = root / "usr/share/icons/hicolor/scalable/apps"
    sc.mkdir(parents=True, exist_ok=True)
    shutil.copy(logo, sc / "orchard-logo.svg")
    for icon in sorted((BRANDING / "icons").glob("*.svg")):
        shutil.copy(icon, sc / icon.name)
    pix = root / "usr/share/pixmaps"
    pix.mkdir(parents=True, exist_ok=True)
    run(["rsvg-convert", "-w", "256", "-h", "256", str(logo), "-o", str(pix / "orchard-logo.png")])
    snd = root / "usr/share/sounds/orchard"
    snd.mkdir(parents=True, exist_ok=True)
    run([sys.executable, str(BRANDING / "make-chime.py"), str(snd / "login.wav")])
    share = root / "usr/share/orchard"
    share.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        svg = Path(tmp) / "greeter-logo.svg"
        svg.write_text(f"""<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="360" height="72">
  <image x="0" y="4" width="64" height="64" xlink:href="file://{logo}"/>
  <text x="76" y="48" font-family="Inter, DejaVu Sans, sans-serif" font-size="34" font-weight="700" fill="#FFFFFF">Orchard OS</text>
</svg>
""")
        r = subprocess.run(["rsvg-convert", "--unlimited", str(svg), "-o", str(share / "greeter-logo.png")])
        if r.returncode != 0:
            shutil.copy(pix / "orchard-logo.png", share / "greeter-logo.png")
    run(["convert", str(bg / "orchard-dark.png"), "-resize", "1920x1080", str(share / "grub-background.png")])
    grub = root / "usr/share/grub/themes/orchard"
    grub.mkdir(parents=True, exist_ok=True)
    shutil.copy(share / "grub-background.png", grub / "background.png")
    ply = root / "usr/share/plymouth/themes/orchard"
    ply.mkdir(parents=True, exist_ok=True)
    run(["rsvg-convert", "-w", "160", "-h", "160", str(logo), "-o", str(ply / "logo.png")])


def make_installer_artwork(root, branding_root):
    """Calamares branding images for orchard-live, made from the wallpapers."""
    cb = root / "etc/calamares/branding/orchard"
    cb.mkdir(parents=True, exist_ok=True)
    bg = branding_root / "usr/share/backgrounds/orchard"
    run(["rsvg-convert", "-w", "128", "-h", "128", str(BRANDING / "orchard-logo.svg"), "-o", str(cb / "logo.png")])
    run(["convert", str(bg / "orchard-light.png"), "-resize", "800x450^", "-gravity", "center",
         "-extent", "800x450", str(cb / "welcome.png")])
    run(["convert", str(bg / "orchard-dark.png"), "-resize", "800x450^", "-gravity", "center",
         "-extent", "800x450", str(cb / "slide1.png")])


# ------------------------------------------------------------------ keyring
def make_keyring(root, keyfile):
    data = Path(keyfile).read_bytes()
    kr = root / "usr/share/keyrings/orchard-archive-keyring.gpg"
    kr.parent.mkdir(parents=True, exist_ok=True)
    if data.lstrip().startswith(b"-----BEGIN PGP"):
        r = subprocess.run(["gpg", "--dearmor"], input=data, capture_output=True, check=True)
        data = r.stdout
    kr.write_bytes(data)
    os.chmod(kr, 0o644)
    src = root / "etc/apt/sources.list.d/orchard.sources"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text(f"""# Orchard OS packages: Orchard's own tools, updated like any other package.
Types: deb
URIs: {APT_URL}
Suites: noble
Components: main
Signed-By: /usr/share/keyrings/orchard-archive-keyring.gpg
""")
    os.chmod(src, 0o644)


# ---------------------------------------------------------------- packaging
def installed_size(root):
    total = 0
    for p in root.rglob("*"):
        if p.is_file() and not p.is_symlink() and "DEBIAN" not in p.relative_to(root).parts[:1]:
            total += p.stat().st_size
    return max(1, total // 1024)


def write_control(pkg, root, version):
    meta = PACKAGES[pkg]
    arch = meta.get("arch", "all")
    fields = [("Package", pkg), ("Version", version), ("Architecture", arch), ("Maintainer", MAINTAINER),
              ("Installed-Size", str(installed_size(root))), ("Section", "misc"), ("Priority", "optional")]
    if meta["depends"]:
        fields.append(("Depends", ", ".join(d.format(v=version) for d in meta["depends"])))
    if meta["recommends"]:
        fields.append(("Recommends", ", ".join(d.format(v=version) for d in meta["recommends"])))
    fields.append(("Homepage", HOMEPAGE))
    fields.append(("Description", meta["summary"] + "\n" + DESCRIPTION_TAIL))
    deb = root / "DEBIAN"
    deb.mkdir(exist_ok=True)
    (deb / "control").write_text("".join(f"{k}: {v}\n" for k, v in fields))
    conffiles = sorted("/" + str(p.relative_to(root)) for p in root.rglob("*")
                       if (p.is_file() or p.is_symlink()) and p.relative_to(root).parts[0] == "etc")
    if conffiles:
        (deb / "conffiles").write_text("".join(c + "\n" for c in conffiles))
    # Maintainer scripts. Diversions are added in preinst and removed in postrm.
    diverts = DIVERTS.get(pkg, [])
    scripts = {}
    for name in ("preinst", "postinst", "prerm", "postrm", "triggers"):
        f = SCRIPTS / pkg / name
        if f.exists():
            scripts[name] = f.read_text()
    if diverts:
        add = "\n".join(f"    orchard_divert_add /{d}" for d in diverts)
        place = "\n".join(f"    orchard_place /{d}" for d in diverts)
        rem = "\n".join(f"    orchard_divert_remove /{d}" for d in diverts)
        pre = DIVERT_PREINST.format(pkg=pkg, add=add)
        inst = DIVERT_POSTINST.format(pkg=pkg, place=place, replaced=REPLACED)
        post = DIVERT_POSTRM.format(pkg=pkg, rem=rem, replaced=REPLACED)
        scripts["preinst"] = merge_script(pre, scripts.get("preinst"))
        scripts["postinst"] = merge_script(inst, scripts.get("postinst"))
        scripts["postrm"] = merge_script(post, scripts.get("postrm"))
    for name, text in scripts.items():
        p = deb / name
        p.write_text(text)
        os.chmod(p, 0o644 if name == "triggers" else 0o755)
    # md5sums
    lines = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if rel.parts[0] == "DEBIAN" or not p.is_file() or p.is_symlink():
            continue
        lines.append(f"{hashlib.md5(p.read_bytes()).hexdigest()}  {rel}\n")
    if lines:
        (deb / "md5sums").write_text("".join(lines))


def merge_script(generated, extra):
    if not extra:
        return generated
    body = extra.split("\n", 1)[1] if extra.startswith("#!") else extra
    return generated.rstrip("\n") + "\n\n# ---- package script\n" + body


DIVERT_PREINST = """#!/bin/sh
set -e
# Orchard replaces these files that other packages also ship. The original is
# copied to FILE.distrib first and the diversion added without moving anything,
# so the file is never missing (some are part of Essential packages).
orchard_divert_add() {{
    f="$1"
    owner="$(dpkg-divert --listpackage "$f" 2>/dev/null || true)"
    if [ "$owner" = "LOCAL" ]; then
        # Orchard OS 1.2 diverted some files locally from the ISO build.
        # Hand the diversion over without moving any file.
        old="$(dpkg-divert --truename "$f")"
        dpkg-divert --local --quiet --no-rename --remove "$f"
        dpkg-divert --package {pkg} --quiet --no-rename --divert "$old" --add "$f"
    elif [ "$owner" != "{pkg}" ]; then
        if [ -e "$f" ] || [ -L "$f" ]; then
            [ -e "$f.distrib" ] || cp -a "$f" "$f.distrib"
        fi
        dpkg-divert --package {pkg} --quiet --no-rename --divert "$f.distrib" --add "$f"
        # The other package may be unpacked but not configured yet (same apt run):
        # its new conffile waits as FILE.dpkg-new, and dpkg now looks for it under
        # the diverted name.
        if [ -e "$f.dpkg-new" ] && [ ! -e "$f.distrib.dpkg-new" ]; then
            mv "$f.dpkg-new" "$f.distrib.dpkg-new"
        fi
    fi
}}
if [ "$1" = install ] || [ "$1" = upgrade ]; then
{add}
fi
"""

DIVERT_POSTINST = """#!/bin/sh
set -e
# Put Orchard's version in place. In /etc it is a symlink, and a file you put
# there yourself is kept.
orchard_place() {{
    f="$1"
    src="/{replaced}$f"
    if [ ! -e "$src" ]; then
        # Nothing replaces it: the file is only moved aside (kept as FILE.distrib).
        if [ ! -e "$f.distrib" ] || cmp -s "$f" "$f.distrib"; then
            rm -f "$f"
        fi
        return 0
    fi
    case "$f" in
        /etc/*)
            if [ -L "$f" ] && [ "$(readlink "$f")" = "$src" ]; then
                return 0
            fi
            if [ ! -e "$f" ] || [ ! -e "$f.distrib" ] || cmp -s "$f" "$f.distrib"; then
                rm -f "$f"
                ln -s "$src" "$f"
            fi
            ;;
        *)
            cp -a "$src" "$f.orchard-new"
            mv -f "$f.orchard-new" "$f"
            ;;
    esac
}}
if [ "$1" = configure ]; then
{place}
fi
"""

DIVERT_POSTRM = """#!/bin/sh
set -e
orchard_divert_remove() {{
    f="$1"
    if [ "$(dpkg-divert --listpackage "$f" 2>/dev/null || true)" = "{pkg}" ]; then
        if [ -L "$f" ] && [ "$(readlink "$f")" = "/{replaced}$f" ]; then
            rm -f "$f"
        elif [ "${{f#/etc/}}" = "$f" ]; then
            rm -f "$f"   # Orchard's copy outside /etc
        fi
        if [ -e "$f" ]; then
            # A file of your own is there: keep it and leave the original as FILE.distrib.
            dpkg-divert --package {pkg} --quiet --no-rename --remove "$f"
        else
            dpkg-divert --package {pkg} --quiet --rename --remove "$f"
        fi
    fi
}}
if [ "$1" = remove ] || [ "$1" = purge ] || [ "$1" = abort-install ] || [ "$1" = disappear ]; then
{rem}
fi
"""


def add_docs(pkg, root):
    doc = root / "usr/share/doc" / pkg
    doc.mkdir(parents=True, exist_ok=True)
    text = (f"Orchard OS ({pkg})\nSource: {HOMEPAGE}\n\n"
            "Orchard OS tools are written for Orchard OS and published in the repository above.\n")
    if pkg == "orchard-themes":
        text += ("\nWhiteSur GTK theme: MIT license, (c) Vince Liuice, https://github.com/vinceliuice/WhiteSur-gtk-theme\n"
                 "WhiteSur icon theme: GPL-3.0, (c) Vince Liuice, https://github.com/vinceliuice/WhiteSur-icon-theme\n"
                 "WhiteSur cursors: GPL-3.0, (c) Vince Liuice, https://github.com/vinceliuice/WhiteSur-cursors\n"
                 "On Debian systems the GPL-3 text is in /usr/share/common-licenses/GPL-3.\n")
    (doc / "copyright").write_text(text)
    os.chmod(doc / "copyright", 0o644)


def build_deb(pkg, root, version, out):
    add_docs(pkg, root)
    write_control(pkg, root, version)
    for p in [root, *root.rglob("*")]:
        if p.is_dir() and not p.is_symlink():
            os.chmod(p, 0o755)
    arch = PACKAGES[pkg].get("arch", "all")
    deb = out / f"{pkg}_{version}_{arch}.deb"
    run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", str(root), str(deb)],
        stdout=subprocess.DEVNULL)
    print(f"built {deb.name}")
    return deb


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--version")
    ap.add_argument("--keyring")
    ap.add_argument("--themes-dir")
    ap.add_argument("--no-artwork", action="store_true")
    ap.add_argument("--only", help="comma-separated package names to build")
    args = ap.parse_args(argv)

    version = args.version or default_version()
    if not re.fullmatch(r"[0-9][0-9A-Za-z.+~-]*", version):
        raise SystemExit(f"bad version: {version}")
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    only = set(args.only.split(",")) if args.only else None

    with tempfile.TemporaryDirectory(prefix="orchard-debs-") as tmp:
        tmp = Path(tmp)
        roots = {p: tmp / p for p in PACKAGES}
        for r in roots.values():
            r.mkdir()
        for rel in overlay_files():
            pkg, target = package_for(rel)
            if target in DIVERTS.get(pkg, []):
                target = f"{REPLACED}/{target}"
            copy_file(OVERLAY / rel, roots[pkg] / target, target)
        make_translations(roots["orchard-desktop"])
        if not args.no_artwork:
            make_artwork(roots["orchard-branding"])
            make_installer_artwork(roots["orchard-live"], roots["orchard-branding"])
        built = []
        for pkg in PACKAGES:
            if only and pkg not in only:
                continue
            if pkg == "orchard-themes":
                if not args.themes_dir:
                    print("skipping orchard-themes (no --themes-dir)")
                    continue
                shutil.copytree(Path(args.themes_dir), roots[pkg], symlinks=True, dirs_exist_ok=True)
            if pkg == "orchard-archive-keyring":
                if not args.keyring:
                    print("skipping orchard-archive-keyring (no --keyring)")
                    continue
                make_keyring(roots[pkg], args.keyring)
            built.append(build_deb(pkg, roots[pkg], version, out))
    (out / "VERSION").write_text(version + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
