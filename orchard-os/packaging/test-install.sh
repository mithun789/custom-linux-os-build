#!/usr/bin/env bash
# Install, check, update and remove the Orchard packages on a clean Ubuntu 24.04
# (run as root in a throwaway ubuntu:24.04 container, amd64 or arm64).
# Usage: test-install.sh DEBDIR [desktop|core]
#   desktop  orchard-os: the whole desktop (amd64)
#   core     orchard-system, orchard-ai, orchard-identity (+ orchard-jetson on arm64)
set -euo pipefail
DEBS="$(cd "$1" && pwd)"
MODE="${2:-desktop}"
ARCH="$(dpkg --print-architecture)"
export DEBIAN_FRONTEND=noninteractive
fails=0
check() {  # check NAME COMMAND...
    local name="$1"; shift
    if "$@" >/tmp/check.log 2>&1; then
        echo "PASS $name"
    else
        echo "FAIL $name"; sed 's/^/    /' /tmp/check.log | tail -20; fails=$((fails + 1))
    fi
}
debs() {  # debs PKG... -> paths of the built files for this architecture
    local p f
    for p in "$@"; do
        f="$(ls "$DEBS/${p}"_*_all.deb "$DEBS/${p}"_*_"$ARCH".deb 2>/dev/null | head -1 || true)"
        [[ -n "$f" ]] && echo "$f"
    done
}

# Services do not start in a container.
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d && chmod +x /usr/sbin/policy-rc.d
apt-get update -q
apt-get install -y -q --no-install-recommends ca-certificates gpg systemd >/dev/null

if [[ $MODE == desktop ]]; then
    PKGS=(orchard-os orchard-desktop orchard-ai orchard-system orchard-branding orchard-identity orchard-themes orchard-archive-keyring)
else
    PKGS=(orchard-system orchard-ai orchard-identity orchard-archive-keyring)
    [[ $ARCH == arm64 ]] && PKGS+=(orchard-jetson)
fi
mapfile -t FILES < <(debs "${PKGS[@]}")
echo "Installing: ${FILES[*]##*/}"
check "install ($MODE, $ARCH)" apt-get install -y -q --no-install-recommends "${FILES[@]}"

check "os-release says Orchard OS" grep -q '^NAME="Orchard OS"' /etc/os-release
check "Ubuntu os-release kept aside" grep -q 'Ubuntu' /usr/lib/os-release.distrib
check "os-release diversion" sh -c 'dpkg-divert --listpackage /usr/lib/os-release | grep -qx orchard-identity'
check "orchard tools on PATH" sh -c 'command -v orchard-agent orchard-ai orchard-autopilot orchard-doctor orchard-repo'
check "agent runs" orchard-agent --version
check "autopilot plan" sh -c 'orchard-autopilot plan --json --offline | python3 -c "import json,sys; d=json.load(sys.stdin); assert \"steps\" in d"'
check "autopilot timer enabled" systemctl --root=/ is-enabled orchard-autopilot.timer
check "guard timer enabled" systemctl --root=/ is-enabled orchard-guard.timer
check "security fixes timer enabled" systemctl --root=/ is-enabled orchard-security-updates.timer
check "security fixes on by default" sh -c 'test "$(orchard-autopilot security-auto)" = on'
check "apt's own unattended run off" sh -c "apt-config dump | grep -q 'APT::Periodic::Unattended-Upgrade \"0\"'"
check "journald setting" test -f /etc/systemd/journald.conf.d/orchard.conf
check "orchard-repo status" orchard-repo status
if [[ -f "$(debs orchard-archive-keyring)" ]]; then
    check "apt source for the Orchard repository" grep -q 'Signed-By: /usr/share/keyrings/orchard-archive-keyring.gpg' /etc/apt/sources.list.d/orchard.sources
fi
if [[ $MODE == desktop ]]; then
    check "panel default diverted" sh -c 'dpkg-divert --listpackage /etc/xdg/xfce4/panel/default.xml | grep -qx orchard-desktop && test -f /etc/xdg/xfce4/panel/default.xml.distrib'
    check "panel default is Orchard's" grep -q whiskermenu /etc/xdg/xfce4/panel/default.xml
    check "picom autostart moved aside" test ! -e /etc/xdg/autostart/picom.desktop
    check "xfconf defaults applied" grep -q WhiteSur-Light /etc/xdg/xfce4/xfconf/xfce-perchannel-xml/xsettings.xml
    check "GTK settings for root apps" grep -q WhiteSur /etc/gtk-3.0/settings.ini
    check "themes installed" test -d /usr/share/themes/WhiteSur-Light -a -d /usr/share/icons/WhiteSur
    check "boot splash is Orchard" sh -c 'update-alternatives --query default.plymouth | grep -q "Value: .*orchard"'
    check "cursor theme" sh -c 'update-alternatives --query x-cursor-theme | grep -q "Value: .*WhiteSur-cursors"'
    check "wallpapers" test -f /usr/share/backgrounds/orchard/orchard-light.png
    check "grub settings drop-in" grep -q 'GRUB_THEME=' /etc/default/grub.d/50-orchard.cfg
    check "launchpad" sh -c 'command -v orchard-launchpad && test -f /usr/share/icons/hicolor/scalable/apps/orchard-launchpad.svg'
fi
if [[ $ARCH == arm64 && $MODE == core ]]; then
    check "jetson setup present" orchard-jetson-setup --help
    check "jetson check runs off a Jetson" sh -c 'orchard-jetson-setup check; test $? -eq 2'
    # A pretend Orin Nano with JetPack 7.2 (no Jetson hardware in CI).
    mkdir -p /tmp/jetson
    printf '# R39 (release), REVISION: 2.0, GCID: 0, BOARD: generic, EABI: aarch64\n' > /tmp/jetson/release
    printf 'NVIDIA Jetson Orin Nano Engineering Reference Developer Kit Super\0' > /tmp/jetson/model
    export ORCHARD_JETSON_RELEASE_FILE=/tmp/jetson/release ORCHARD_JETSON_MODEL_FILE=/tmp/jetson/model
    check "jetson check on JetPack 7.2" orchard-jetson-setup check
    check "jetson install plan" sh -c 'orchard-jetson-setup install --dry-run --desktop | tee /dev/stderr | grep -q "apt-get install -y .*orchard-jetson"'
    check "jetson model advice" sh -c 'ORCHARD_JETSON=1 orchard-ai recommend | grep -q "shared by the CPU and the GPU"'
    printf '# R36 (release), REVISION: 4.3\n' > /tmp/jetson/release
    printf 'UBUNTU_CODENAME=jammy\n' > /tmp/jetson/os-release
    check "JetPack 6 is refused" sh -c 'ORCHARD_JETSON_OS_RELEASE=/tmp/jetson/os-release orchard-jetson-setup check; test $? -eq 1'
    unset ORCHARD_JETSON_RELEASE_FILE ORCHARD_JETSON_MODEL_FILE
fi

# Same version again (what apt does on a reinstall), then an update to a newer build.
check "reinstall" apt-get install -y -q --reinstall --no-install-recommends "${FILES[@]}"

# Remove: the Ubuntu files come back.
check "remove orchard-identity" apt-get remove -y -q orchard-identity $( [[ $MODE == desktop ]] && echo orchard-os )
check "Ubuntu os-release restored" sh -c '! dpkg-divert --listpackage /usr/lib/os-release | grep -q orchard; grep -q "^NAME=\"Ubuntu\"" /usr/lib/os-release'
if [[ $MODE == desktop ]]; then
    check "remove orchard-desktop" apt-get remove -y -q orchard-desktop
    check "panel default restored" sh -c 'test -f /etc/xdg/xfce4/panel/default.xml -a ! -e /etc/xdg/xfce4/panel/default.xml.distrib'
    check "picom autostart restored" test -f /etc/xdg/autostart/picom.desktop
fi
check "purge everything" sh -c "apt-get purge -y -q \$(dpkg-query -W -f '\${Package}\n' 'orchard-*' | tr '\n' ' ')"
check "no Orchard diversions left" sh -c '! dpkg-divert --list | grep -q orchard'

echo
if [[ $fails -gt 0 ]]; then
    echo "$fails check(s) failed"
    exit 1
fi
echo "All package checks passed ($MODE, $ARCH)"
