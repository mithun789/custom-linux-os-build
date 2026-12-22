#!/usr/bin/env bash
# Runs inside the image chroot after the Orchard packages are installed (ISO-only settings).
set -euo pipefail
echo "[hook] Orchard OS $ORCHARD_VERSION ($ORCHARD_CODENAME)"

# ---- Identity ---------------------------------------------------------------
# /usr/lib/os-release, /etc/issue and the login header come from orchard-identity.
ln -sf ../usr/lib/os-release /etc/os-release
# lsb-release keeps DISTRIB_ID=Ubuntu so add-apt-repository and PPAs keep working.
sed -i "s/^DISTRIB_DESCRIPTION=.*/DISTRIB_DESCRIPTION=\"Orchard OS $ORCHARD_VERSION ($ORCHARD_CODENAME)\"/" /etc/lsb-release

# Console login message: drop Ubuntu help, ESM and news adverts.
for f in 10-help-text 50-motd-news 90-updates-available 91-contract-ua-esm-status 50-landscape-sysinfo 91-release-upgrade 95-hwe-eol 98-fsck-at-reboot 98-reboot-required; do
    [[ -f /etc/update-motd.d/$f ]] && chmod -x /etc/update-motd.d/$f
done
sed -i 's/^ENABLED=.*/ENABLED=0/' /etc/default/motd-news 2>/dev/null || true
cat > /etc/legal <<'LEGAL'

Orchard OS is built from free software. The license of each program is in
/usr/share/doc/*/copyright. Orchard OS comes with ABSOLUTELY NO WARRANTY,
to the extent permitted by applicable law.

LEGAL

# ---- Locale ---------------------------------------------------------------
# English, plus Sinhala and Tamil (Sri Lanka and India) so apps can show dates,
# numbers and sorting in those languages.
# (SUPPORTED lists English as en_US.UTF-8 but Sinhala and Tamil as si_LK, ta_LK, ta_IN.)
ORCHARD_LOCALES='^(en_US\.UTF-8|en_GB\.UTF-8|si_LK|ta_LK|ta_IN) UTF-8$'
{
    echo "# Locales to generate. Uncomment a line and run 'sudo locale-gen'."
    grep -E "$ORCHARD_LOCALES" /usr/share/i18n/SUPPORTED
    grep -vE "$ORCHARD_LOCALES" /usr/share/i18n/SUPPORTED | sed 's/^/# /'
} > /etc/locale.gen.tmp
mv /etc/locale.gen.tmp /etc/locale.gen
locale-gen
update-locale LANG=en_US.UTF-8

# ---- Desktop defaults --------------------------------------------------------
# xfconf system defaults, GTK settings, dconf, the boot splash, the cursor and
# the tidy app menu are set by the orchard-desktop, orchard-themes and
# orchard-branding packages, so updates reach installed systems too.

# ---- Software sources -------------------------------------------------------
if command -v flatpak >/dev/null; then
    timeout 60 flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo \
        || echo "[hook] Flathub not reachable at build time. Users can enable it from the Welcome app."
fi

# ---- Typing in other languages ---------------------------------------------
# IBus starts with the session (im-config), so Sinhala and Tamil work in every app.
im-config -n ibus 2>/dev/null || true

# ---- Services ---------------------------------------------------------------
systemctl set-default graphical.target
systemctl enable NetworkManager lightdm 2>/dev/null || true
systemctl disable systemd-networkd 2>/dev/null || true
# Security and memory services (Orchard's own timers are enabled by orchard-system).
systemctl enable earlyoom auditd clamav-freshclam power-profiles-daemon cups ipp-usb 2>/dev/null || true
# Firewall on: block incoming connections, allow outgoing.
if [[ -f /etc/ufw/ufw.conf ]]; then
    sed -i 's/^ENABLED=.*/ENABLED=yes/' /etc/ufw/ufw.conf
    sed -i 's/^DEFAULT_INPUT_POLICY=.*/DEFAULT_INPUT_POLICY="DROP"/; s/^DEFAULT_OUTPUT_POLICY=.*/DEFAULT_OUTPUT_POLICY="ACCEPT"/' /etc/default/ufw
    systemctl enable ufw 2>/dev/null || true
fi
# NetworkManager manages every interface (Ubuntu minimal defaults to netplan/networkd).
mkdir -p /etc/netplan
cat > /etc/netplan/01-network-manager-all.yaml <<'NP'
network:
  version: 2
  renderer: NetworkManager
NP
chmod 600 /etc/netplan/01-network-manager-all.yaml

# ---- Initramfs ----------------------------------------------------------------
update-initramfs -u -k all
echo "[hook] done"
