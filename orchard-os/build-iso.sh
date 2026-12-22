#!/usr/bin/env bash
# Orchard OS ISO builder.
#
# Builds a bootable, installable live ISO (BIOS + UEFI with Secure Boot,
# USB-hybrid) based on Ubuntu 24.04 LTS with a macOS-style XFCE desktop.
#
# Usage: sudo ./build-iso.sh [--work DIR] [--out DIR] [--clean] [--from STAGE]
#
# Stages: base packages debs config squashfs iso
#
# Orchard's own tools, settings and artwork are built into .deb packages
# (packaging/build-debs.py) and installed into the image, the same packages
# the Orchard apt repository serves to installed systems.
#   ORCHARD_PKG_VERSION  package version (default: ORCHARD_VERSION.<commit count>)
#   ORCHARD_KEYRING      public key of the Orchard repository; when set, the
#                        image gets orchard-archive-keyring and the apt source
# Each finished stage leaves a marker in $WORK/.done-<stage>, so a failed
# build resumes where it stopped. Use --from STAGE to force a rerun from a stage.
#
# Host requirements (Ubuntu/Debian):
#   apt-get install debootstrap squashfs-tools xorriso mtools dosfstools git \
#     python3-pil librsvg2-bin imagemagick fonts-inter dpkg-dev
# (GRUB, shim and the boot files come from the image, not from the build host.)

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=config/orchard.conf
source "$HERE/config/orchard.conf"

WORK="${WORK:-/var/tmp/orchard-build}"
OUT="${OUT:-$HERE/out}"
FROM=""
CLEAN=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --work) WORK="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        --from) FROM="$2"; shift 2 ;;
        --clean) CLEAN=1; shift ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }

CHROOT="$WORK/chroot"
ISODIR="$WORK/iso"
SRC="$WORK/src"
STAGES=(base packages debs config squashfs iso)

log() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }


if [[ -n "$FROM" ]]; then
    hit=0
    for s in "${STAGES[@]}"; do
        [[ "$s" == "$FROM" ]] && hit=1
        [[ $hit -eq 1 ]] && rm -f "$WORK/.done-$s"
    done
    [[ $hit -eq 1 ]] || { echo "unknown stage: $FROM" >&2; exit 2; }
fi

mount_chroot() {
    for d in dev dev/pts proc sys run; do
        mkdir -p "$CHROOT/$d"
        mountpoint -q "$CHROOT/$d" || mount --bind "/$d" "$CHROOT/$d"
    done
}

umount_chroot() {
    for d in run sys proc dev/pts dev; do
        mountpoint -q "$CHROOT/$d" 2>/dev/null && umount -l "$CHROOT/$d"
    done
    return 0
}
trap umount_chroot EXIT

if [[ $CLEAN -eq 1 ]]; then
    log "Cleaning $WORK"
    umount_chroot
    for d in dev/pts dev proc sys run; do
        if mountpoint -q "$CHROOT/$d" 2>/dev/null; then
            echo "refusing to delete: $CHROOT/$d still mounted" >&2; exit 1
        fi
    done
    rm -rf --one-file-system "$WORK"
fi
mkdir -p "$WORK" "$OUT" "$SRC"

in_chroot() {
    chroot "$CHROOT" /usr/bin/env -i \
        HOME=/root TERM="${TERM:-xterm}" LANG=C.UTF-8 \
        PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
        DEBIAN_FRONTEND=noninteractive ORCHARD_NO_SNAPSHOT=1 \
        "$@"
}

stage() {
    local name="$1"; shift
    if [[ -f "$WORK/.done-$name" ]]; then
        log "Stage '$name' already done, skipping"
        return 0
    fi
    log "Stage: $name"
    "$@"
    touch "$WORK/.done-$name"
}

# ---------------------------------------------------------------- base
stage_base() {
    rm -rf "$CHROOT"
    debootstrap --arch=amd64 --variant=minbase \
        --components=main,restricted,universe,multiverse \
        "$UBUNTU_SUITE" "$CHROOT" "$UBUNTU_MIRROR"
}

# ------------------------------------------------------------ packages
stage_packages() {
    cat > "$CHROOT/etc/apt/sources.list" <<EOF
deb $UBUNTU_MIRROR $UBUNTU_SUITE main restricted universe multiverse
deb $UBUNTU_MIRROR $UBUNTU_SUITE-updates main restricted universe multiverse
deb $UBUNTU_MIRROR $UBUNTU_SUITE-backports main restricted universe multiverse
deb $UBUNTU_SECURITY_MIRROR $UBUNTU_SUITE-security main restricted universe multiverse
EOF
    # Keep snapd out. Orchard OS uses deb + Flatpak.
    mkdir -p "$CHROOT/etc/apt/preferences.d"
    cp "$HERE/overlay/etc/apt/preferences.d/orchard-no-snap.pref" "$CHROOT/etc/apt/preferences.d/"
    echo "orchard" > "$CHROOT/etc/hostname"

    mount_chroot
    # Do not start services inside the chroot.
    printf '#!/bin/sh\nexit 101\n' > "$CHROOT/usr/sbin/policy-rc.d"
    chmod +x "$CHROOT/usr/sbin/policy-rc.d"

    in_chroot apt-get update
    in_chroot apt-get -y upgrade
    in_chroot apt-get -y install --no-install-recommends \
        $(grep -v '^\s*#' "$HERE/config/packages.list" | grep -v '^\s*$' | tr '\n' ' ')
    in_chroot apt-get -y purge snapd 2>/dev/null || true
    in_chroot apt-get -y autoremove --purge
    in_chroot apt-get clean
}

# ---------------------------------------------------------------- debs
stage_debs() {
    rm -rf "$WORK/debs" "$WORK/themes-root"
    "$HERE/packaging/stage-themes.sh" "$WORK/themes-root" "$SRC"
    local args=(--out "$WORK/debs" --themes-dir "$WORK/themes-root")
    [[ -n "${ORCHARD_PKG_VERSION:-}" ]] && args+=(--version "$ORCHARD_PKG_VERSION")
    [[ -n "${ORCHARD_KEYRING:-}" && -s "${ORCHARD_KEYRING:-}" ]] && args+=(--keyring "$ORCHARD_KEYRING")
    python3 "$HERE/packaging/build-debs.py" "${args[@]}"
}

# -------------------------------------------------------------- config
setup_vendor_repos() {
    # Visual Studio Code from Microsoft's apt repository.
    local key
    if key="$(curl -fsSL --max-time 30 https://packages.microsoft.com/keys/microsoft.asc)"; then
        mkdir -p "$CHROOT/usr/share/keyrings"
        printf '%s\n' "$key" | gpg --dearmor --yes -o "$CHROOT/usr/share/keyrings/microsoft.gpg"
        cat > "$CHROOT/etc/apt/sources.list.d/vscode.sources" <<'SRC'
Types: deb
URIs: https://packages.microsoft.com/repos/code
Suites: stable
Components: main
Architectures: amd64
Signed-By: /usr/share/keyrings/microsoft.gpg
SRC
        # Keep our repo entry; do not let the package add a second one.
        echo "code code/add-microsoft-repo boolean false" | in_chroot debconf-set-selections
        return 0
    fi
    echo "WARNING: packages.microsoft.com unreachable, building without VS Code" >&2
    return 1
}

stage_config() {
    mount_chroot
    setup_vendor_repos && VENDOR_OK=1 || VENDOR_OK=0
    log "Installing any packages added to the list since the packages stage"
    in_chroot apt-get update || true
    in_chroot apt-get -y install --no-install-recommends \
        $(grep -v '^\s*#' "$HERE/config/packages.list" | grep -v '^\s*$' | tr '\n' ' ')
    if [[ $VENDOR_OK -eq 1 ]]; then
        # BUILD_CA_BUNDLE: extra CA for networks that intercept HTTPS (build time only).
        local apt_ca=()
        if [[ -n "${BUILD_CA_BUNDLE:-}" && -f "$BUILD_CA_BUNDLE" ]]; then
            cp "$BUILD_CA_BUNDLE" "$CHROOT/tmp/build-ca.crt"
            apt_ca=(-o Acquire::https::CAInfo=/tmp/build-ca.crt)
        fi
        if ! { in_chroot apt-get "${apt_ca[@]}" update &&
               in_chroot apt-get "${apt_ca[@]}" -y install --no-install-recommends \
                   $(grep -v '^\s*#' "$HERE/config/packages-vendor.list" | grep -v '^\s*$' | tr '\n' ' '); }; then
            echo "WARNING: vendor packages (VS Code) could not be installed; continuing without them" >&2
        fi
        rm -f "$CHROOT/tmp/build-ca.crt"
    fi
    # Keep only the newest kernel (the HWE series) in the image.
    local newest old
    newest="$(ls "$CHROOT/boot" | sed -n 's/^vmlinuz-//p' | sort -V | tail -1)"
    old="$(chroot "$CHROOT" dpkg-query -W -f '${Package}\n' 'linux-image-[0-9]*' 'linux-modules-[0-9]*' \
        'linux-modules-extra-[0-9]*' 'linux-headers-[0-9]*' 'linux-cloud-tools-[0-9]*' 'linux-tools-[0-9]*' 2>/dev/null \
        | grep -v -- "${newest%-generic}" || true)"
    if [[ -n "$old" ]]; then
        in_chroot apt-get -y purge linux-generic linux-image-generic linux-headers-generic linux-cloud-tools-generic $old || true
    fi
    in_chroot apt-get -y autoremove --purge
    log "Installing the Orchard packages"
    rm -rf "$CHROOT/tmp/orchard-debs"
    mkdir -p "$CHROOT/tmp/orchard-debs"
    cp "$WORK"/debs/*_all.deb "$WORK"/debs/*_amd64.deb "$CHROOT/tmp/orchard-debs/" 2>/dev/null || true
    # Dock launchers are replaced as a set, so stale items from older builds go away.
    rm -rf "${CHROOT:?}/etc/skel/.config/plank"
    in_chroot sh -c 'apt-get -y install --no-install-recommends -o Dpkg::Options::=--force-confnew /tmp/orchard-debs/*.deb'
    rm -rf "$CHROOT/tmp/orchard-debs"
    # Without a repository key the image has the packages but no apt source for
    # them (a test build); say so in the build log.
    [[ -f "$CHROOT/etc/apt/sources.list.d/orchard.sources" ]] \
        || echo "NOTE: no Orchard repository key; installed systems will not get Orchard updates" >&2

    log "Running chroot configuration hook"
    cp "$HERE/hooks/configure-chroot.sh" "$CHROOT/tmp/configure-chroot.sh"
    in_chroot ORCHARD_VERSION="$ORCHARD_VERSION" ORCHARD_CODENAME="$ORCHARD_CODENAME" \
        bash /tmp/configure-chroot.sh
    rm -f "$CHROOT/tmp/configure-chroot.sh"
}

# ------------------------------------------------------------ squashfs
stage_squashfs() {
    mount_chroot
    in_chroot apt-get clean
    rm -f "$CHROOT/usr/sbin/policy-rc.d"
    umount_chroot

    # Clean machine-specific and temporary state.
    rm -rf "$CHROOT"/tmp/* "$CHROOT"/var/tmp/* "$CHROOT"/var/lib/apt/lists/* \
           "$CHROOT"/var/cache/apt/*.bin "$CHROOT"/root/.bash_history
    : > "$CHROOT/etc/machine-id"
    rm -f "$CHROOT/var/lib/dbus/machine-id"
    mkdir -p "$CHROOT/var/lib/apt/lists/partial"

    rm -rf "$ISODIR"
    mkdir -p "$ISODIR/casper" "$ISODIR/boot/grub" "$ISODIR/.disk"

    local kver
    kver="$(ls "$CHROOT/boot" | sed -n 's/^vmlinuz-//p' | sort -V | tail -1)"
    cp "$CHROOT/boot/vmlinuz-$kver" "$ISODIR/casper/vmlinuz"
    cp "$CHROOT/boot/initrd.img-$kver" "$ISODIR/casper/initrd"

    chroot "$CHROOT" dpkg-query -W --showformat='${Package} ${Version}\n' > "$ISODIR/casper/filesystem.manifest"
    # Packages removed from the installed system by the installer.
    printf 'casper\ncalamares\n' > "$ISODIR/casper/filesystem.manifest-remove"

    mksquashfs "$CHROOT" "$ISODIR/casper/filesystem.squashfs" \
        -noappend -comp "$SQUASHFS_COMP" $([[ $SQUASHFS_COMP == xz ]] && echo "-Xbcj x86 -Xdict-size 100%") -b 1M -wildcards \
        -e 'proc/*' -e 'sys/*' -e 'dev/*' -e 'run/*' -e 'tmp/*'
    du -sx --block-size=1 "$CHROOT" | cut -f1 > "$ISODIR/casper/filesystem.size"

    echo "Orchard OS $ORCHARD_VERSION \"$ORCHARD_CODENAME\" - amd64 ($(date -u +%Y%m%d))" > "$ISODIR/.disk/info"
    touch "$ISODIR/.disk/base_installable"
    echo "full_cd/single" > "$ISODIR/.disk/cd_type"
}

# ----------------------------------------------------------------- iso
# Boot loaders come from the image itself, so the ISO and the installed system
# use the same versions:
#   UEFI: Ubuntu's Microsoft-signed shim, Canonical-signed GRUB (the CD build,
#         which finds /.disk/info and reads /boot/grub/grub.cfg) and MOK manager,
#         so the ISO starts with Secure Boot on.
#   BIOS: GRUB El Torito image, with an MBR for USB sticks (isohybrid).
efi_file() {  # first existing file among the arguments, relative to the image
    local f
    for f in "$@"; do [[ -f "$CHROOT$f" ]] && { echo "$CHROOT$f"; return 0; }; done
    echo "missing in the image: $*" >&2
    return 1
}

stage_iso() {
    cp "$HERE/config/grub-live.cfg" "$ISODIR/boot/grub/grub.cfg"
    sed -i "s/@VERSION@/$ORCHARD_VERSION/g" "$ISODIR/boot/grub/grub.cfg"
    mkdir -p "$ISODIR/boot/grub/themes/orchard"
    cp "$CHROOT/usr/share/orchard/grub-background.png" "$ISODIR/boot/grub/themes/orchard/background.png"
    cp "$HERE/overlay/usr/share/grub/themes/orchard/theme.txt" "$ISODIR/boot/grub/themes/orchard/theme.txt"
    cp "$(efi_file /usr/share/grub/unicode.pf2)" "$ISODIR/boot/grub/unicode.pf2"

    # ---- UEFI (Secure Boot)
    local shim mm grubcd efiimg="$WORK/efi.img"
    shim="$(efi_file /usr/lib/shim/shimx64.efi.signed.latest /usr/lib/shim/shimx64.efi.signed)"
    mm="$(efi_file /usr/lib/shim/mmx64.efi.signed /usr/lib/shim/mmx64.efi)"
    grubcd="$(efi_file /usr/lib/grub/x86_64-efi-signed/gcdx64.efi.signed)"
    mkdir -p "$ISODIR/EFI/boot"
    cp "$shim" "$ISODIR/EFI/boot/bootx64.efi"
    cp "$mm" "$ISODIR/EFI/boot/mmx64.efi"
    cp "$grubcd" "$ISODIR/EFI/boot/grubx64.efi"
    rm -f "$efiimg"
    mkfs.vfat -C -n ORCHARD_EFI "$efiimg" 8192 >/dev/null
    mmd -i "$efiimg" ::/EFI ::/EFI/boot
    mcopy -i "$efiimg" "$ISODIR/EFI/boot/bootx64.efi" "$ISODIR/EFI/boot/mmx64.efi" \
        "$ISODIR/EFI/boot/grubx64.efi" ::/EFI/boot/

    # ---- BIOS
    mkdir -p "$ISODIR/boot/grub/i386-pc"
    cp "$CHROOT"/usr/lib/grub/i386-pc/*.mod "$CHROOT"/usr/lib/grub/i386-pc/*.lst "$ISODIR/boot/grub/i386-pc/"
    in_chroot grub-mkimage -O i386-pc-eltorito -d /usr/lib/grub/i386-pc -p /boot/grub \
        -o /tmp/eltorito.img biosdisk iso9660 part_msdos part_gpt normal search configfile
    mv "$CHROOT/tmp/eltorito.img" "$ISODIR/boot/grub/i386-pc/eltorito.img"
    cp "$CHROOT/usr/lib/grub/i386-pc/boot_hybrid.img" "$WORK/boot_hybrid.img"

    (cd "$ISODIR" && find . -type f ! -name md5sum.txt ! -path './boot/grub/*' ! -path './EFI/*' -print0 \
        | xargs -0 md5sum > md5sum.txt)

    local iso="$OUT/orchard-os-$ORCHARD_VERSION-amd64.iso"
    rm -f "$iso"
    xorriso -as mkisofs \
        -r -J -joliet-long -iso-level 3 \
        -V "ORCHARD_OS" \
        -o "$iso" \
        --grub2-mbr "$WORK/boot_hybrid.img" \
        -partition_offset 16 \
        --mbr-force-bootable \
        -append_partition 2 0xef "$efiimg" \
        -appended_part_as_gpt \
        -iso_mbr_part_type a2a0d0ebe5b9334487c068b6b72699c7 \
        -c boot/boot.cat \
        -b boot/grub/i386-pc/eltorito.img -no-emul-boot -boot-load-size 4 -boot-info-table --grub2-boot-info \
        -eltorito-alt-boot \
        -e --interval:appended_partition_2:all:: -no-emul-boot \
        "$ISODIR"
    (cd "$OUT" && sha256sum "$(basename "$iso")" > "$(basename "$iso").sha256")
    log "ISO ready: $iso ($(du -h "$iso" | cut -f1))"
}

stage base stage_base
stage packages stage_packages
stage debs stage_debs
stage config stage_config
stage squashfs stage_squashfs
stage iso stage_iso
