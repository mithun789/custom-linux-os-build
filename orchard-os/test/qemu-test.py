#!/usr/bin/env python3
"""Boot and install tests for Orchard OS images in QEMU.

Runs headless on any Linux server (KVM is used when /dev/kvm exists, TCG
otherwise). Drives the guest over the serial console and takes screenshots
through the QEMU monitor.

Tests:
  iso-menu    ISO boots through GRUB on BIOS and UEFI (menu shows on serial)
  secureboot  ISO boots with Secure Boot on (shim, signed GRUB and kernel) to a login
  live        live session reaches the desktop (xfdesktop, plank, panel run)
  install     orchard-install writes the system to a virtual disk
  installed   installed disk boots on BIOS, UEFI and UEFI with Secure Boot to the login screen
  gui-install graphical installer (Calamares): erase disk, create user,
              install, then boot the installed disk and log in
  ui          screenshot tour: desktop and every Orchard window, light and
              dark, at 1024x768, 1280x800 and 1920x1080

Usage:
  qemu-test.py ISO [--tests iso-menu,live,install,installed] [--out DIR]
"""
import argparse
import base64
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pexpect

KVM = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.W_OK)
SLOW = 1 if KVM else 4  # timeout multiplier for software emulation
OVMF_CODE = next((p for p in ["/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_CODE.fd"]
                  if os.path.exists(p)), None)
OVMF_VARS = next((p for p in ["/usr/share/OVMF/OVMF_VARS_4M.fd", "/usr/share/OVMF/OVMF_VARS.fd"]
                  if os.path.exists(p)), None)
# Secure Boot firmware with Microsoft's keys enrolled (Secure Boot on, enforcing).
OVMF_SB_CODE = next((p for p in ["/usr/share/OVMF/OVMF_CODE_4M.secboot.fd", "/usr/share/OVMF/OVMF_CODE.secboot.fd"]
                     if os.path.exists(p)), None)
OVMF_SB_VARS = next((p for p in ["/usr/share/OVMF/OVMF_VARS_4M.ms.fd", "/usr/share/OVMF/OVMF_VARS.ms.fd"]
                     if os.path.exists(p)), None)

RESULTS = []


def log(msg):
    print(f"\n\033[1;34m[test]\033[0m {msg}", flush=True)


def record(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    mark = "\033[1;32mPASS\033[0m" if ok else "\033[1;31mFAIL\033[0m"
    print(f"{mark} {name} {detail}", flush=True)


class VM:
    def __init__(self, workdir, name, disk=None, iso=None, uefi=False, kernel=None,
                 initrd=None, append=None, mem=4096, logfile=None, secureboot=False, allow_reboot=False):
        self.workdir = Path(workdir)
        self.name = name
        self.mon_path = str(self.workdir / f"{name}.mon")
        args = ["qemu-system-x86_64", "-m", str(mem), "-smp", "4",
                "-display", "none", "-vga", "std",
                "-serial", "stdio", "-monitor", f"unix:{self.mon_path},server,nowait",
                "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0"]
        if not allow_reboot:
            args += ["-no-reboot"]
        if KVM:
            args += ["-enable-kvm", "-cpu", "host"]
        else:
            args += ["-accel", "tcg,thread=multi", "-cpu", "max"]
        if secureboot:
            # Secure Boot needs the q35 machine with SMM and the secure flash.
            vars_copy = self.workdir / f"{name}-vars.fd"
            shutil.copy(OVMF_SB_VARS, vars_copy)
            args += ["-machine", "q35,smm=on", "-global", "driver=cfi.pflash01,property=secure,value=on",
                     "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={OVMF_SB_CODE}",
                     "-drive", f"if=pflash,format=raw,unit=1,file={vars_copy}"]
        elif uefi:
            vars_copy = self.workdir / f"{name}-vars.fd"
            shutil.copy(OVMF_VARS, vars_copy)
            args += ["-drive", f"if=pflash,format=raw,readonly=on,file={OVMF_CODE}",
                     "-drive", f"if=pflash,format=raw,file={vars_copy}"]
        if disk:
            args += ["-drive", f"file={disk},if=virtio,format=qcow2"]
        if iso:
            args += ["-drive", f"file={iso},media=cdrom,readonly=on"]
            if not kernel:
                args += ["-boot", "d"]
        if kernel:
            args += ["-kernel", kernel, "-initrd", initrd, "-append", append]
        self.args = args
        self.child = pexpect.spawn(args[0], args[1:], encoding="utf-8", codec_errors="replace",
                                   timeout=60, maxread=65536)
        self.child.logfile_read = logfile or sys.stdout

    def expect(self, pattern, timeout):
        return self.child.expect(pattern, timeout=timeout * SLOW)

    def send(self, line):
        self.child.sendline(line)

    def monitor(self, cmd):
        for _ in range(50):
            try:
                s = socket.socket(socket.AF_UNIX)
                s.connect(self.mon_path)
                break
            except OSError:
                time.sleep(0.2)
        s.recv(4096)
        s.sendall((cmd + "\n").encode())
        time.sleep(1)
        out = s.recv(65536).decode(errors="replace")
        s.close()
        return out

    def screenshot(self, path):
        ppm = str(Path(path).with_suffix(".ppm"))
        self.monitor(f"screendump {ppm}")
        for _ in range(20):
            if os.path.exists(ppm) and os.path.getsize(ppm) > 0:
                break
            time.sleep(0.5)
        time.sleep(1)
        subprocess.run(["convert", ppm, str(path)], check=False)
        if os.environ.get("ORCHARD_LOG_SCREENSHOTS"):
            # Small JPEG in the job log, for when the uploaded artifacts can't be opened.
            jpg = str(Path(path).with_suffix(".log.jpg"))
            subprocess.run(["convert", ppm, "-resize", "800x", "-quality", "55", jpg], check=False)
            if os.path.exists(jpg):
                data = base64.encodebytes(Path(jpg).read_bytes()).decode()
                print(f"\n===SCREENSHOT {Path(path).name} BEGIN===\n{data}===SCREENSHOT END===", flush=True)
                os.unlink(jpg)
        os.unlink(ppm)
        log(f"screenshot: {path}")

    def run(self, cmd, timeout=120, prompt=r"ORCHARD_OK_(\d+)"):
        """Run a shell command on the serial console, return its exit code."""
        self.send(f"{cmd}; echo ORCHARD_OK_$?")
        self.expect(prompt, timeout)
        return int(self.child.match.group(1))

    def kill(self):
        try:
            self.monitor("quit")
        except Exception:
            pass
        self.child.close(force=True)


def login(vm, user, password, timeout=600):
    vm.expect(r"login:", timeout)
    time.sleep(2)
    vm.send(user)
    i = vm.child.expect([r"[Pp]assword:", r"\$ $", r"\$\s"], timeout=60 * SLOW)
    if i == 0:
        vm.send(password)
        vm.expect(r"\$ ", 120)
    vm.send("export PS1='$ ' TERM=dumb; stty cols 200")
    vm.expect(r"\$ ", 30)


def extract_boot_files(iso, workdir):
    k = Path(workdir) / "vmlinuz"
    i = Path(workdir) / "initrd"
    for src, dst in (("/casper/vmlinuz", k), ("/casper/initrd", i)):
        subprocess.run(["xorriso", "-osirrox", "on", "-indev", iso, "-extract", src, str(dst)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return str(k), str(i)


def test_iso_menu(iso, work, out):
    for fw in ("bios", "uefi"):
        if fw == "uefi" and not OVMF_CODE:
            record("iso-menu-uefi", False, "OVMF not installed")
            continue
        vm = VM(work, f"isomenu-{fw}", iso=iso, uefi=(fw == "uefi"))
        try:
            vm.expect(r"Try or Install Orchard OS", 180)
            time.sleep(3)
            vm.screenshot(out / f"iso-grub-{fw}.png")
            record(f"iso-menu-{fw}", True)
        except pexpect.TIMEOUT:
            record(f"iso-menu-{fw}", False, "GRUB menu not seen on serial")
        finally:
            vm.kill()


SB_CHECK = "mokutil --sb-state 2>&1 | tee /dev/stderr | grep -q 'SecureBoot enabled'"


def test_secureboot_iso(iso, work, out):
    """The ISO starts with Secure Boot on: shim, signed GRUB, signed kernel, then the live system."""
    if not (OVMF_SB_CODE and OVMF_SB_VARS):
        record("iso-secureboot", False, "Secure Boot OVMF firmware not installed")
        return
    vm = VM(work, "isosb", iso=iso, secureboot=True)
    try:
        vm.expect(r"Try or Install Orchard OS", 240)
        time.sleep(3)
        vm.screenshot(out / "iso-grub-secureboot.png")
        record("iso-menu-secureboot", True, "shim and signed GRUB started with Secure Boot on")
        # Third entry: text console on the serial port.
        for _ in range(2):
            vm.child.send("\x1b[B")
            time.sleep(1)
        vm.child.send("\r")
        login(vm, "orchard", "", timeout=900)
        record("iso-secureboot-kernel", True, "signed kernel booted to a login")
        record("iso-secureboot-state", vm.run(SB_CHECK) == 0, "mokutil reports Secure Boot enabled")
        vm.send("sudo poweroff")
        time.sleep(5)
    except pexpect.TIMEOUT as exc:
        vm.screenshot(out / "iso-secureboot-timeout.png")
        record("iso-secureboot", False, f"timeout: {str(exc).splitlines()[0]}")
    finally:
        vm.kill()


def test_live_and_install(iso, work, out, do_install):
    disk = work / "disk.qcow2"
    subprocess.run(["qemu-img", "create", "-f", "qcow2", str(disk), "20G"], check=True,
                   stdout=subprocess.DEVNULL)
    kernel, initrd = extract_boot_files(iso, work)
    append = "boot=casper quiet splash console=tty0 console=ttyS0,115200n8"
    vm = VM(work, "live", disk=str(disk), iso=iso, kernel=kernel, initrd=initrd, append=append)
    try:
        login(vm, "orchard", "", timeout=900)
        record("live-boot", True, "serial login as live user")

        ok = False
        deadline = time.time() + 600 * SLOW
        while time.time() < deadline:
            if vm.run("pgrep -x xfdesktop >/dev/null && pgrep -x plank >/dev/null && pgrep -x xfce4-panel >/dev/null") == 0:
                ok = True
                break
            time.sleep(10)
        time.sleep(30 * SLOW)  # let the welcome window and wallpaper settle
        vm.screenshot(out / "live-desktop.png")
        record("live-desktop", ok, "xfdesktop + xfce4-panel + plank running")
        if not ok:  # what the session started, and what it said
            vm.run("pgrep -a -u orchard | head -60; tail -60 ~/.xsession-errors; true")

        checks = {
            "live-os-release": "grep -q 'Orchard OS' /etc/os-release",
            "live-theme": "test -d /usr/share/themes/WhiteSur-Light -a -d /usr/share/icons/WhiteSur",
            "live-no-snap": "! dpkg -l snapd 2>/dev/null | grep -q '^ii'",
            "live-tools": "command -v orchard-install orchard-ai orchard-appearance orchard-welcome >/dev/null",
            "live-network": "nmcli -t -f STATE general | grep -q connected",
            "live-ai-tools": "command -v orchard-agent orchard-voice orchard-guard orchard-restore orchard-drivers >/dev/null",
            "live-agent-cli": "orchard-agent providers | grep -q huggingface",
            "live-guard-check": "sudo orchard-guard check && test -f /var/log/orchard/guard-alerts.log",
            "live-zram": "swapon --show | grep -q zram",
            "live-firewall": "sudo ufw status | grep -q 'Status: active'",
            "live-earlyoom": "systemctl is-active earlyoom",
            "live-compositor": "pgrep -x picom || DISPLAY=:0 XAUTHORITY=/home/orchard/.Xauthority xfconf-query -c xfwm4 -p /general/use_compositing | grep -q true",
            "live-kernel-hwe": "uname -r | grep -qE '^(7|[89])\\.'",
            "live-vscode": "test -x /usr/bin/code || { echo 'VS Code missing (vendor repo unreachable at build time?)'; false; }",
            "live-global-menu": "ls /usr/lib/x86_64-linux-gnu/gtk-3.0/modules/ | grep -q appmenu",
            "live-launchpad": "command -v orchard-launchpad && test -f /usr/share/icons/hicolor/scalable/apps/orchard-launchpad.svg",
            "live-glass-css": "test -f /usr/share/orchard/gtk/glass.css -a -f /usr/share/orchard/gtk/frost.css",
            "live-ollama-deps": "command -v zstd",
            "live-installer-layout": "grep -q partitionLayout /etc/calamares/modules/partition.conf",
            "live-clamav": "clamscan --version",
            "live-vbox-guest": "test -e /usr/bin/VBoxClient",
            "live-doctor": "orchard-doctor --json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d[\"problems\"], \"problem(s)\"); assert d[\"items\"]'",
            "live-find": "mkdir -p ~/Documents && echo 'orchard exam notes' > ~/Documents/orchard-test-note.txt && "
                         "orchard-find --no-ai --json \"notes containing 'exam' in documents\" | grep -q orchard-test-note",
            "live-find-pdf-text": "command -v pdftotext",
            "live-tiling": "DISPLAY=:0 XAUTHORITY=/home/orchard/.Xauthority xfconf-query -c xfwm4 -p /general/tile_on_move | grep -q true",
            "live-agent-version": "orchard-agent --version | grep -q 2.0",
            "live-agent-tools": "python3 -c 'import sys; sys.path.insert(0, \"/usr/lib/orchard\"); import orchard_agent as a; "
                                "n={t[\"function\"][\"name\"] for t in a.TOOLS}; assert {\"os_updates\",\"os_health\",\"todo_write\",\"edit_file\"} <= n'",
            "live-autopilot-plan": "orchard-autopilot plan --json --offline | python3 -c 'import json,sys; d=json.load(sys.stdin); "
                                   "print(d[\"count\"], \"updates,\", d[\"risk\"], \"risk\"); assert \"steps\" in d'",
            "live-autopilot-timers": "systemctl is-enabled orchard-autopilot.timer orchard-autopilot-boot-check.timer",
            "live-autopilot-needs-yes": "sudo orchard-autopilot apply </dev/null; test $? -eq 3",
            "live-autopilot-status": "orchard-autopilot status",
            "live-orchard-packages": "dpkg-query -W -f '${Status}\\n' orchard-os orchard-live orchard-desktop orchard-ai "
                                     "orchard-system orchard-themes | grep -vc 'install ok installed' | grep -qx 0",
            "live-security-fixes-timer": "systemctl is-enabled orchard-security-updates.timer && "
                                         "test \"$(orchard-autopilot security-auto)\" = on && command -v unattended-upgrade",
            "live-typing-sinhala-tamil": "test -f /usr/share/m17n/si-wijesekera.mim -a -f /usr/share/m17n/ta-lk-renganathan.mim && "
                                         "command -v ibus && locale -a | grep -qi '^si_LK' && "
                                         "dconf read /desktop/ibus/general/hotkey/triggers | grep -q Super",
            "live-accessibility": "command -v orca onboard",
            "live-power-modes": "powerprofilesctl get",
            "live-printers": "command -v hp-setup && test -d /usr/share/ppd -o -d /usr/lib/cups/driver",
            "live-control-centre": "orchard-control status | tee /dev/stderr | grep -q 'Power mode'",
            "live-orchard-desktop-defaults": "grep -q WhiteSur-Light /etc/xdg/xfce4/xfconf/xfce-perchannel-xml/xsettings.xml",
        }
        checks.update(accounts_daemon_checks("live", "sudo"))
        for name, cmd in checks.items():
            record(name, vm.run(cmd) == 0)
        # Diagnostics for the desktop compositor.
        vm.run("cat ~/.config/orchard/picom.log; pgrep -a -f orchard-compositor; "
               "DISPLAY=:0 XAUTHORITY=/home/orchard/.Xauthority xfconf-query -c xfwm4 -p /general/use_compositing; "
               "glxinfo -B 2>&1 | head -5")

        # Dark appearance switch inside the running session.
        env = "DISPLAY=:0 XAUTHORITY=/home/orchard/.Xauthority DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u)/bus"
        rc = vm.run(f"{env} orchard-appearance dark")
        time.sleep(8 * SLOW)
        vm.screenshot(out / "live-desktop-dark.png")
        record("live-appearance-dark", rc == 0)
        # Apps in both appearances: Files and VS Code over the desktop.
        vm.run("pkill -f orchard-welcome; true")
        vm.run(f"({env} thunar ~ >/dev/null 2>&1 &); sleep 2; ({env} code --disable-gpu --no-sandbox --user-data-dir=/tmp/vsc /etc >/dev/null 2>&1 &)")
        time.sleep(40 * SLOW)
        vm.run(f"{env} xdotool search --name 'Thunar' windowactivate --sync windowmove 80 70 windowsize 820 520; true")
        time.sleep(5 * SLOW)
        vm.screenshot(out / "live-apps-dark.png")
        vm.run(f"{env} orchard-appearance light")
        time.sleep(12 * SLOW)
        vm.screenshot(out / "live-apps-light.png")
        vm.run("pkill -x thunar; pkill -f '/usr/share/code/code'; true")

        # Software Updates window (Orchard Autopilot) over the desktop.
        vm.run(f"({env} orchard-autopilot gui >/tmp/autopilot-gui.log 2>&1 &)")
        time.sleep(60 * SLOW)
        vm.screenshot(out / "live-autopilot.png")
        vm.run("cat /tmp/autopilot-gui.log; pkill -f 'orchard-autopilot gui'; pkill -x zenity; true")

        # Graphical installer starts.
        vm.run(f"(sudo -E env {env} calamares >/tmp/calamares.log 2>&1 &)")
        started = False
        for _ in range(30):
            time.sleep(5 * SLOW)
            if vm.run(f"{env} xdotool search --name 'Installer' >/dev/null 2>&1 && pgrep -x calamares >/dev/null") == 0:
                started = True
                break
        time.sleep(10 * SLOW)
        vm.screenshot(out / "live-installer.png")
        record("live-calamares", started, "Calamares window open")
        vm.run("sudo pkill -x calamares; true")

        if do_install:
            vm.send("sudo orchard-install --disk /dev/vda --user tester --password orchard123 "
                    "--hostname orchard-test --timezone Europe/London --serial --yes "
                    "; echo INSTALL_RESULT_$?")
            vm.child.expect(r"INSTALL_RESULT_(\d+)", timeout=3600 * SLOW)
            rc = int(vm.child.match.group(1))
            record("install", rc == 0, f"orchard-install to /dev/vda (exit {rc})")
        vm.send("sudo poweroff")
        time.sleep(5)
    except pexpect.TIMEOUT as exc:
        vm.screenshot(out / "live-timeout.png")
        record("live", False, f"timeout: {str(exc).splitlines()[0]}")
    finally:
        vm.kill()
    return disk


def test_installed(disk, work, out):
    for fw in ("bios", "uefi", "secureboot"):
        if fw == "uefi" and not OVMF_CODE:
            record("installed-uefi", False, "OVMF not installed")
            continue
        if fw == "secureboot" and not (OVMF_SB_CODE and OVMF_SB_VARS):
            record("installed-secureboot", False, "Secure Boot OVMF firmware not installed")
            continue
        # On UEFI, shim's fallback may add a boot entry and restart once.
        vm = VM(work, f"installed-{fw}", disk=str(disk), uefi=(fw == "uefi"), secureboot=(fw == "secureboot"),
                allow_reboot=(fw != "bios"))
        try:
            login(vm, "tester", "orchard123", timeout=900)
            record(f"installed-boot-{fw}", True)
            checks = {
                f"installed-{fw}-hostname": "test \"$(hostname)\" = orchard-test",
                f"installed-{fw}-sudo": "echo orchard123 | sudo -S -v",
                f"installed-{fw}-no-casper": "! dpkg -l casper 2>/dev/null | grep -q '^ii'",
                f"installed-{fw}-lightdm": "systemctl is-active lightdm",
                f"installed-{fw}-timezone": "test \"$(cat /etc/timezone)\" = Europe/London",
                f"installed-{fw}-swap": "swapon --show | grep -q swapfile",
                f"installed-{fw}-network": "nmcli -t -f STATE general | grep -q connected",
                f"installed-{fw}-guard-timer": "systemctl is-active orchard-guard.timer",
                f"installed-{fw}-firewall": "echo orchard123 | sudo -S ufw status | grep -q 'Status: active'",
                f"installed-{fw}-restore": "test -x /usr/bin/timeshift -a -x /usr/bin/orchard-restore",
                f"installed-{fw}-kernel-hwe": "uname -r | grep -qE '^(7|[89])\\.'",
                f"installed-{fw}-autopilot-timer": "systemctl is-enabled orchard-autopilot.timer",
                f"installed-{fw}-autopilot-boot-check": "echo orchard123 | sudo -S orchard-autopilot boot-check",
                # Orchard Agent's sandbox works for a normal user (Ubuntu limits user namespaces with AppArmor).
                f"installed-{fw}-agent-sandbox": "python3 -c 'import sys; sys.path.insert(0, \"/usr/lib/orchard\"); "
                                                 "import orchard_agent as a; sys.exit(0 if a.sandbox_available() else 1)'",
                # The sandboxed units start (a missing folder or a read-only path would fail them).
                f"installed-{fw}-sandboxed-units": "echo orchard123 | sudo -S systemctl start orchard-guard.service "
                                                   "orchard-autopilot-boot-check.service && "
                                                   "test \"$(systemctl show -p Result --value orchard-guard.service)\" = success",
                f"installed-{fw}-autopilot-plan": "orchard-autopilot plan --offline",
                f"installed-{fw}-security-fixes": "systemctl is-enabled orchard-security-updates.timer && "
                                                  "apt-config dump | grep -q 'APT::Periodic::Unattended-Upgrade \"0\"'",
                f"installed-{fw}-password-rule": "grep -q 'minlen = 8' /etc/security/pwquality.conf.d/50-orchard.conf && "
                                                 "grep -q pam_pwquality /etc/pam.d/common-password",
                f"installed-{fw}-orchard-packages": "dpkg-query -W -f '${Status}' orchard-os | grep -q 'install ok installed'",
                f"installed-{fw}-signed-boot-files": "echo orchard123 | sudo -S test -f /boot/efi/EFI/ubuntu/shimx64.efi -a "
                                                      "-f /boot/efi/EFI/BOOT/BOOTX64.EFI",
                f"installed-{fw}-no-live-package": "! dpkg-query -W -f '${Status}' orchard-live 2>/dev/null | grep -q 'ok installed'",
            }
            checks.update(accounts_daemon_checks(f"installed-{fw}", "echo orchard123 | sudo -S"))
            if fw == "secureboot":
                checks[f"installed-{fw}-state"] = SB_CHECK
            for name, cmd in checks.items():
                record(name, vm.run(cmd, timeout=180) == 0)
            if fw == "bios":
                # Autopilot's refresh unit, sandboxed, downloads package lists: give it longer.
                record(f"installed-{fw}-sandboxed-refresh",
                       vm.run("echo orchard123 | sudo -S systemctl start orchard-autopilot.service && "
                              "test \"$(systemctl show -p Result --value orchard-autopilot.service)\" = success",
                              timeout=900) == 0)
            vm.run("systemctl --failed --no-legend | tee /dev/stderr | wc -l")
            time.sleep(20 * SLOW)
            vm.screenshot(out / f"installed-login-{fw}.png")
            vm.send("echo orchard123 | sudo -S poweroff")
            time.sleep(5)
        except pexpect.TIMEOUT as exc:
            vm.screenshot(out / f"installed-{fw}-timeout.png")
            record(f"installed-boot-{fw}", False, f"timeout: {str(exc).splitlines()[0]}")
        finally:
            vm.kill()



GUI_USER, GUI_PASS = "tester", "Orchard-2026!x"


def accounts_daemon_checks(prefix, sudo):
    """accounts-daemon started cleanly this boot, and its sandbox copes without /run/systemd/seats.

    Before Orchard's drop-in it could start before systemd-logind had made
    /run/systemd/seats and fail with 226/NAMESPACE; the login screen then had
    to start it again over D-Bus. The second check takes the folder away for a
    moment and restarts the service, which failed every time without the fix.
    """
    clean = (f"systemctl is-active accounts-daemon && ! {{ {sudo} journalctl -b -u accounts-daemon --no-pager | "
             "grep -E 'NAMESPACE|mount namespacing|Failed to start'; }")
    no_seats = (f"{sudo} sh -c 'mv /run/systemd/seats /run/systemd/seats.orchard-test && "
                "systemctl restart accounts-daemon; rc=$?; mv /run/systemd/seats.orchard-test /run/systemd/seats; exit $rc' && "
                "systemctl is-active accounts-daemon")
    return {f"{prefix}-accounts-daemon": clean, f"{prefix}-accounts-daemon-no-seats": no_seats}


def test_gui_install(iso, work, out):
    """Drive Calamares like a person would, then boot what it installed."""
    disk = work / "gui-disk.qcow2"
    subprocess.run(["qemu-img", "create", "-f", "qcow2", str(disk), "25G"], check=True,
                   stdout=subprocess.DEVNULL)
    kernel, initrd = extract_boot_files(iso, work)
    append = "boot=casper quiet splash console=tty0 console=ttyS0,115200n8"
    vm = VM(work, "gui", disk=str(disk), iso=iso, kernel=kernel, initrd=initrd, append=append, mem=6144)
    X = "DISPLAY=:0 XAUTHORITY=/home/orchard/.Xauthority"
    LOG = "/home/orchard/.cache/calamares/session.log"
    ok = False
    try:
        login(vm, "orchard", "", timeout=900)
        for _ in range(60):
            if vm.run("pgrep -x xfce4-panel >/dev/null && pgrep -x plank >/dev/null") == 0:
                break
            time.sleep(10)
        vm.run("pkill -f orchard-welcome; true")
        vm.run(f"(sudo -E env {X} calamares -D 6 >/tmp/cala.out 2>&1 &)")

        def wait_log(pattern, timeout):
            end = time.time() + timeout * SLOW
            while time.time() < end:
                if vm.run(f"grep -qE {pattern!r} {LOG}", timeout=60) == 0:
                    return True
                time.sleep(10)
            return False

        def key(k):
            vm.run(f"{X} xdotool key --delay 200 {k}")

        assert wait_log("All requirements have been checked", 600), "welcome page never became ready"
        vm.screenshot(out / "gui-welcome.png")
        key("alt+n"); time.sleep(15 * SLOW)            # -> Location
        key("alt+n"); time.sleep(15 * SLOW)            # -> Keyboard
        key("alt+n"); time.sleep(25 * SLOW)            # -> Partitions ("Erase disk" is the default)
        vm.screenshot(out / "gui-partitions.png")
        assert wait_log("CreatePartitionJob|Create new .*partition", 120), "erase-disk plan has no partitions"
        key("alt+n"); time.sleep(15 * SLOW)            # -> Users
        # Keyboard only: the name field has focus when the page opens, Tab moves
        # name -> login name -> computer name -> password -> repeat password.
        # (Clicking by position missed the fields and typed everything into the name.)
        def typ(text):
            vm.run(f"{X} xdotool type --delay 60 {shlex.quote(text)}")
        typ("Orchard Tester")
        key("Tab"); key("ctrl+a"); typ(GUI_USER)
        key("Tab")                                     # computer name: keep the suggestion
        key("Tab"); typ(GUI_PASS)
        key("Tab"); typ(GUI_PASS)
        time.sleep(5)
        vm.screenshot(out / "gui-users.png")
        key("alt+n"); time.sleep(15 * SLOW)            # -> Summary
        vm.screenshot(out / "gui-summary.png")
        key("alt+i"); time.sleep(8 * SLOW)             # Install
        vm.screenshot(out / "gui-confirm.png")
        key("alt+i"); time.sleep(5)                    # "Install now" in the confirmation
        if not wait_log("Starting job", 600):
            vm.screenshot(out / "gui-not-started.png")
            raise AssertionError("installation did not start after pressing Install")
        done = False
        end = time.time() + 3600 * SLOW
        while time.time() < end:
            if vm.run(f"grep -qiE 'raised an exception|Installation failed' {LOG}", timeout=60) == 0:
                break
            if vm.run(f"grep -q '( 30 / 30 )' {LOG} && ! pgrep -f 'rsync|unsquashfs' >/dev/null", timeout=60) == 0:
                time.sleep(60 * SLOW)
                done = True
                break
            time.sleep(30)
        vm.screenshot(out / "gui-finished.png")
        failed = vm.run(f"grep -qiE 'raised an exception|Installation failed' {LOG}", timeout=60) == 0
        record("gui-install", done and not failed, "Calamares erase-disk install, 30/30 steps")
        if not (done and not failed):
            vm.run(f"grep -iE -B2 -A8 'exception|failed' {LOG} | tail -40", timeout=60)
            return
        # Let the installed system talk on the serial console for the boot test.
        vm.run("sudo mount /dev/vda1 /mnt && for d in dev proc sys; do sudo mount --bind /$d /mnt/$d; done && "
               "sudo sed -i 's/^GRUB_CMDLINE_LINUX=.*/GRUB_CMDLINE_LINUX=\"console=tty0 console=ttyS0,115200n8\"/' /mnt/etc/default/grub && "
               "sudo chroot /mnt update-grub >/dev/null 2>&1; sudo umount -R /mnt", timeout=600)
        vm.send("sudo poweroff")
        time.sleep(10)
        ok = True
    except (pexpect.TIMEOUT, AssertionError) as exc:
        vm.screenshot(out / "gui-timeout.png")
        record("gui-install", False, str(exc).splitlines()[0][:120])
        try:
            vm.run(f"echo ==CALAMARES-LOG==; tail -n 150 {LOG}; echo ==CALAMARES-OUT==; tail -n 60 /tmp/cala.out", timeout=120)
        except Exception:
            pass
    finally:
        vm.kill()
    if not ok:
        return
    vm = VM(work, "gui-installed", disk=str(disk))
    try:
        login(vm, GUI_USER, GUI_PASS, timeout=900)
        record("gui-installed-boot", True, "login as the user created in Calamares")
        checks = {
            "gui-installed-sudo": f"echo '{GUI_PASS}' | sudo -S -v",
            "gui-installed-fstab": "findmnt -n / && grep -q '^UUID=' /etc/fstab",
            "gui-installed-no-casper": "! dpkg -l casper 2>/dev/null | grep -q '^ii'",
            "gui-installed-lightdm": "systemctl is-active lightdm",
            "gui-installed-no-install-icon": "! ls ~/.config/plank/dock1/launchers/ /etc/skel/.config/plank/dock1/launchers/ | grep -i install",
        }
        checks.update(accounts_daemon_checks("gui-installed", f"echo '{GUI_PASS}' | sudo -S"))
        for name, cmd in checks.items():
            record(name, vm.run(cmd, timeout=180) == 0)
        time.sleep(20 * SLOW)
        vm.screenshot(out / "gui-installed-login.png")
    except pexpect.TIMEOUT as exc:
        vm.screenshot(out / "gui-installed-timeout.png")
        record("gui-installed-boot", False, f"timeout: {str(exc).splitlines()[0]}")
    finally:
        vm.kill()

def mean_rgb(png, box):
    """Average colour of a box (fractions x0, y0, x1, y1 of the picture) in a screenshot."""
    try:
        size = subprocess.run(["identify", "-format", "%w %h", str(png)], capture_output=True, text=True).stdout.split()
        w, h = int(size[0]), int(size[1])
        x0, y0, x1, y1 = int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)
        out = subprocess.run(["convert", str(png), "-crop", f"{x1 - x0}x{y1 - y0}+{x0}+{y0}", "+repage",
                              "-resize", "1x1!", "-depth", "8", "txt:-"], capture_output=True, text=True).stdout
        m = re.search(r"\(\s*([\d.]+)%?,\s*([\d.]+)%?,\s*([\d.]+)%?", out.splitlines()[-1])
        return tuple(float(v) for v in m.groups())
    except (IndexError, ValueError, AttributeError, OSError):
        return None


# Launchpad's dimming over the wallpaper: launchpad.rasi's bg, #10141C at 0xB0/255.
LAUNCHPAD_TINT, LAUNCHPAD_ALPHA = (16, 20, 28), 0xB0 / 255
# A strip at the left edge: wallpaper on the desktop, empty margin in Launchpad.
LAUNCHPAD_STRIP = (0.01, 0.2, 0.06, 0.8)


def launchpad_see_through(desktop_png, launchpad_png):
    """(ok, detail): Launchpad shows the dimmed wallpaper, not a flat dark sheet.

    In VMs without 3D acceleration rofi drew its see-through backdrop solid,
    so the whole screen was the tint colour. Only meaningful when the
    wallpaper is light enough for the two to differ (the light appearance)."""
    desk, pad = mean_rgb(desktop_png, LAUNCHPAD_STRIP), mean_rgb(launchpad_png, LAUNCHPAD_STRIP)
    if desk is None or pad is None:
        return False, "could not read the screenshots"
    want = tuple((1 - LAUNCHPAD_ALPHA) * d + LAUNCHPAD_ALPHA * t for d, t in zip(desk, LAUNCHPAD_TINT))
    off = max(abs(a - b) for a, b in zip(pad, want))
    from_tint = max(abs(a - b) for a, b in zip(pad, LAUNCHPAD_TINT))
    detail = (f"strip {tuple(round(v) for v in pad)}, expected about {tuple(round(v) for v in want)} "
              f"from the desktop {tuple(round(v) for v in desk)}")
    # Red and blue swapped (a picture drawn in the wrong pixel order) also fails.
    order_ok = abs(want[2] - want[0]) < 8 or (pad[2] - pad[0]) * (want[2] - want[0]) > 0
    return off <= 22 and from_tint >= 20 and order_ok, detail


# Windows shown in the UI tour: (screenshot name, command, process to stop afterwards).
# pkill -f patterns use [x]yz so they don't match (and kill) the shell running them.
UI_TOUR = [
    ("welcome", "orchard-welcome --tour", "pkill -f '[o]rchard-welcome'"),
    ("welcome-look", "orchard-welcome --page look", "pkill -f '[o]rchard-welcome'"),
    ("welcome-keys", "orchard-welcome --page keys", "pkill -f '[o]rchard-welcome'"),
    ("welcome-tools", "orchard-welcome --page tools", "pkill -f '[o]rchard-welcome'"),
    ("control-centre", "orchard-control", "pkill -f '[o]rchard_control.py'"),
    ("shortcuts", "orchard-shortcuts", "pkill -f '[o]rchard_shortcuts.py'"),
    ("whisker-menu", "xfce4-popup-whiskermenu", "xdotool key Escape"),
    ("launchpad", "orchard-launchpad", "pkill -x rofi"),
    ("spotlight", "orchard-spotlight", "pkill -x rofi"),
    ("files", "thunar ~", "thunar -q; pkill -xi thunar"),
    ("settings", "xfce4-settings-manager", "pkill -f '[x]fce4-settings-manager'"),
    ("find-files", "orchard-find --gui", "pkill -x rofi; pkill -f '[o]rchard_find.py'; pkill -x zenity"),
    ("doctor", "orchard-doctor --gui", "pkill -f '[o]rchard_doctor.py'; pkill -x zenity"),
    ("updates", "orchard-autopilot gui", "pkill -f '[o]rchard-autopilot gui'; pkill -f '[o]rchard_autopilot'; sleep 1; pkill -x zenity"),
    ("agent", "xfce4-terminal -T 'Orchard Agent' -x orchard-agent", "pkill -f '[O]rchard Agent'"),
    ("notification", "notify-send -i orchard-logo 'Updates ready' '3 updates can be installed safely.'", "true"),
]
CLOSE_ALL = ("for w in $(wmctrl -l | grep -vE 'xfce4-panel|Desktop|plank|xfdesktop' | cut -d' ' -f1); "
             "do wmctrl -ic $w; done")
SLOW_WINDOWS = {"updates": 25, "doctor": 25, "find-files": 15, "agent": 20, "notification": 3}
# The full tour runs at the most common laptop size; the others show the desktop and a few windows.
UI_SIZES = [("1280x800", None),
            ("1024x768", {"welcome", "welcome-look", "welcome-tools", "control-centre", "launchpad", "settings", "updates"}),
            ("1920x1080", {"welcome", "welcome-tools", "control-centre", "launchpad", "spotlight", "files"})]


def test_ui_tour(iso, work, out):
    """Screenshots of the desktop and every Orchard window, in light and dark, at three screen sizes."""
    kernel, initrd = extract_boot_files(iso, work)
    append = "boot=casper quiet splash console=tty0 console=ttyS0,115200n8"
    vm = VM(work, "ui", iso=iso, kernel=kernel, initrd=initrd, append=append, mem=6144)
    env = "DISPLAY=:0 XAUTHORITY=/home/orchard/.Xauthority DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u)/bus"
    try:
        login(vm, "orchard", "", timeout=900)
        for _ in range(60):
            if vm.run("pgrep -x xfdesktop >/dev/null && pgrep -x xfce4-panel >/dev/null && pgrep -x plank >/dev/null") == 0:
                break
            time.sleep(10)
        time.sleep(30 * SLOW)
        vm.screenshot(out / "ui-first-login.png")
        record("ui-menu-bar-at-login", vm.run("pgrep -x xfce4-panel") == 0, "xfce4-panel still running after login")
        # Is the desktop composited? Without it, rounded corners and see-through
        # backgrounds draw black.
        composited = ("python3 -c 'import gi; gi.require_version(\"Gdk\", \"3.0\"); from gi.repository import Gdk; "
                      "c = Gdk.Screen.get_default().is_composited(); print(\"composited:\", c); raise SystemExit(0 if c else 1)'")
        vm.run(f"{env} xfconf-query -c xfwm4 -lv | grep -E 'compositing|unredirect|vblank'; cat ~/.config/orchard/picom.log; "
               f"cat ~/.config/orchard/material; pgrep -a picom; grep -iE 'xfwm|composit|glx' ~/.xsession-errors | tail -20; true")
        record("ui-composited", vm.run(f"{env} {composited}") == 0, "Gdk.Screen.is_composited()")
        vm.run(f"{env} xrandr -q | head -30; true")
        vm.run("pkill -f orchard-welcome; true")
        for size, only in UI_SIZES:
            rc = vm.run(f"{env} xrandr -s {size}")
            record(f"ui-size-{size}", rc == 0, "xrandr")
            time.sleep(8 * SLOW)
            for theme in ("light", "dark"):
                vm.run(f"{env} orchard-appearance {theme}")
                time.sleep(8 * SLOW)
                tag = f"{size}-{theme}"
                vm.screenshot(out / f"ui-{tag}-desktop.png")
                for name, cmd, stop in UI_TOUR:
                    if only and name not in only:
                        continue
                    vm.run(f"({env} {cmd} >/tmp/ui-{name}.log 2>&1 &)")
                    time.sleep(SLOW_WINDOWS.get(name, 10) * SLOW)
                    vm.screenshot(out / f"ui-{tag}-{name}.png")
                    if name == "launchpad" and theme == "light":
                        ok, detail = launchpad_see_through(out / f"ui-{tag}-desktop.png", out / f"ui-{tag}-launchpad.png")
                        record(f"ui-{tag}-launchpad-see-through", ok, detail)
                    vm.run(f"{env} sh -c {shlex.quote(stop)} >/dev/null 2>&1; true")
                    # Close whatever the step left open (dialogs that outlive their tool).
                    vm.run(f"{env} sh -c {shlex.quote(CLOSE_ALL)} >/dev/null 2>&1; true")
                    time.sleep(3)
        # Things a person meets that a screenshot can't show.
        checks = {
            "ui-control-status": f"{env} orchard-control status",
            "ui-control-dnd": f"{env} orchard-control dnd on && {env} orchard-control status --json | grep -q '\"dnd\": true' && {env} orchard-control dnd off",
            "ui-control-largetext": f"{env} orchard-control largetext on && {env} xfconf-query -c xsettings -p /Xft/DPI | grep -qx 120 && {env} orchard-control largetext off",
            "ui-shortcuts-list": f"{env} orchard-shortcuts --list | tee /dev/stderr | grep -q 'Control Centre'",
            "ui-no-desktop-trash": f"{env} xfconf-query -c xfce4-desktop -p /desktop-icons/file-icons/show-trash | grep -qx false",
            # The menu bar is still there after the whole tour (a failed panel restart used to remove it).
            "ui-menu-bar": "pgrep -x xfce4-panel",
            "ui-one-compositor": "! { pgrep -x picom && grep -q 'software=1' ~/.config/orchard/picom.log; }",
            "ui-windows-left-open": f"{env} wmctrl -l 2>/dev/null | grep -vE 'xfce4-panel|Desktop|plank|xfdesktop' | tee /dev/stderr | wc -l | grep -qx 0",
            # Every icon named by an Orchard launcher exists in the icon theme (run in a
            # child shell: an "exit" here would end the serial login).
            "ui-icons-resolve": f"{env} python3 -c 'import gi, glob, configparser as cp; gi.require_version(\"Gtk\", \"3.0\"); "
                                "from gi.repository import Gtk; t = Gtk.IconTheme.get_default(); "
                                "icons = [c[\"Desktop Entry\"].get(\"Icon\") for f in glob.glob(\"/usr/share/applications/orchard-*.desktop\") "
                                "for c in [cp.ConfigParser(interpolation=None)] if c.read(f)]; "
                                "missing = [i for i in icons if i and not t.has_icon(i)]; "
                                "print(\"missing icons:\", missing); raise SystemExit(1 if missing else 0)'",
        }
        for name, cmd in checks.items():
            record(name, vm.run(cmd) == 0)
        vm.send("sudo poweroff")
        time.sleep(5)
    except pexpect.TIMEOUT as exc:
        vm.screenshot(out / "ui-timeout.png")
        record("ui-tour", False, f"timeout: {str(exc).splitlines()[0]}")
    finally:
        vm.kill()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("iso")
    ap.add_argument("--tests", default="iso-menu,live,install,installed,gui-install")
    ap.add_argument("--out", default="test-results")
    ap.add_argument("--work", default=None)
    args = ap.parse_args()

    tests = set(args.tests.split(","))
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(args.work or tempfile.mkdtemp(prefix="orchard-test-"))
    work.mkdir(parents=True, exist_ok=True)
    # Work on a private copy so rebuilding the ISO cannot change it under a running VM.
    iso_copy = work / "test.iso"
    shutil.copy(Path(args.iso).resolve(), iso_copy)
    iso = str(iso_copy)
    log(f"ISO {iso}  KVM={'yes' if KVM else 'no (TCG, slow)'}  work={work}")

    if "iso-menu" in tests:
        test_iso_menu(iso, work, out)
    if "secureboot" in tests:
        test_secureboot_iso(iso, work, out)
    disk = work / "disk.qcow2"
    if "live" in tests or "install" in tests:
        disk = test_live_and_install(iso, work, out, "install" in tests)
    if "installed" in tests:
        if disk.exists():
            test_installed(disk, work, out)
        else:
            record("installed", False, "no installed disk")
    if "gui-install" in tests:
        test_gui_install(iso, work, out)
    if "ui" in tests:
        test_ui_tour(iso, work, out)

    print("\n================ Orchard OS test summary ================")
    for name, ok, detail in RESULTS:
        print(f"{'PASS' if ok else 'FAIL'}  {name:32s} {detail}")
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    with open(out / "summary.txt", "w") as f:
        for name, ok, detail in RESULTS:
            f.write(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
