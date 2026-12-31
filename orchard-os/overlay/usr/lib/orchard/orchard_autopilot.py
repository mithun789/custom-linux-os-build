#!/usr/bin/env python3
"""Orchard Autopilot: keeps Orchard OS up to date without breaking it.

It checks for updates by itself and plans them. Security fixes install by
themselves once a day (you can turn that off); everything else waits until you
say yes. Before installing it makes a restore point, afterwards it checks the
system's health, and after a restart it checks again. If something broke, it
tells you and offers to roll back to the restore point.

  orchard-autopilot check            what can be updated (no changes)
  orchard-autopilot plan [--explain] the update plan with its risk; --explain asks the AI
  orchard-autopilot apply [--yes]    make a restore point, install, check health
  orchard-autopilot rollback [NAME]  go back to a restore point (asks first, then restarts)
  orchard-autopilot release-upgrade  move to the next Ubuntu LTS base (asks first)
  orchard-autopilot security         install security fixes now (restore point first)
  orchard-autopilot security-auto [on|off]
                                     security fixes install by themselves once a day (default on)
  orchard-autopilot status           last runs and any pending checks
  orchard-autopilot gui              review and install updates in a window

Add --json to check, plan and status for machine-readable output.
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

STATE_DIR = Path(os.environ.get("ORCHARD_AUTOPILOT_STATE", "/var/lib/orchard/autopilot"))
LOG_FILE = Path(os.environ.get("ORCHARD_AUTOPILOT_LOG", "/var/log/orchard/autopilot.jsonl"))
CONF_FILE = Path("/etc/orchard/autopilot.conf")
PLAN_FILE = STATE_DIR / "plan.json"
PENDING_FILE = STATE_DIR / "pending-check.json"
OS_RELEASE = Path("/etc/os-release")
APT_ENV = {"DEBIAN_FRONTEND": "noninteractive", "LC_ALL": "C"}

DEFAULTS = {
    "NOTIFY": "yes",                 # tell the desktop user when updates are ready
    "CHECK_ORCHARD_RELEASES": "yes",  # look for a newer Orchard OS release on GitHub
    "REPO": "mithun789/custom-linux-os-build",
    "MIN_BATTERY": "30",             # do not update on battery below this percentage
    "SECURITY_AUTO": "yes",          # install security fixes by themselves once a day
    # With "yes", automatic security fixes wait when no restore point can be made.
    # The default installs them anyway (and says so): an unpatched system is the bigger risk.
    "SECURITY_NEED_RESTORE_POINT": "no",
}
# Packages whose removal would leave the desktop or the system broken.
CORE_PACKAGES = re.compile(r"^(linux-image|linux-generic|systemd|udev|libc6|grub|shim|lightdm|xfce4|"
                           r"xserver-xorg-core|network-manager|sudo|apt|dpkg|calamares|ubuntu-minimal|casper)")
GRAPHICS = re.compile(r"^(nvidia|libnvidia|mesa|libgl1-mesa|xserver-xorg-video|libdrm)")
KERNEL = re.compile(r"^linux-(image|modules|headers|generic|hwe)")


# ------------------------------------------------------------------ helpers
def sh(cmd, timeout=600, env=None):
    """Run a shell command and return (exit code, stdout, stderr)."""
    try:
        p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, **APT_ENV, **(env or {})})
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout}s"


def is_root():
    return os.geteuid() == 0


def is_live():
    try:
        return "boot=casper" in Path("/proc/cmdline").read_text()
    except OSError:
        return False


def load_conf():
    conf = dict(DEFAULTS)
    if CONF_FILE.exists():
        for line in CONF_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip().strip('"')
    return conf


def set_conf(key, value):
    """Change one setting in /etc/orchard/autopilot.conf, keeping the rest of the file."""
    lines = CONF_FILE.read_text().splitlines() if CONF_FILE.exists() else [
        "# Orchard Autopilot settings. Defaults are in orchard-autopilot itself."]
    out, done = [], False
    for line in lines:
        if re.match(rf"^\s*{re.escape(key)}\s*=", line):
            if not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(line)
    if not done:
        out.append(f"{key}={value}")
    CONF_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONF_FILE.write_text("\n".join(out) + "\n")
    os.chmod(CONF_FILE, 0o644)


def os_info():
    info = {}
    try:
        for line in OS_RELEASE.read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                info[k] = v.strip('"')
    except OSError:
        pass
    return info


def log(event, **data):
    rec = {"time": dt.datetime.now().isoformat(timespec="seconds"), "event": event, **data}
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass
    return rec


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


# ------------------------------------------------------------------ parsing
INST = re.compile(r"^Inst (\S+) (?:\[(\S+)\] )?\((\S+) (\S+)")
REMV = re.compile(r"^Remv (\S+)")


def parse_simulation(text):
    """Parse `apt-get -s full-upgrade` output into upgrades, new packages and removals."""
    upgrades, new, removals = [], [], []
    for line in text.splitlines():
        m = INST.match(line)
        if m:
            name, old, ver, suite = m.groups()
            item = {"name": name, "from": old, "to": ver, "security": "-security" in suite}
            (upgrades if old else new).append(item)
            continue
        m = REMV.match(line)
        if m:
            removals.append(m.group(1))
    return upgrades, new, removals


def parse_uris(text):
    """Sum the download sizes from `apt-get --print-uris` output."""
    total = 0
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0].startswith("'") and parts[2].isdigit():
            total += int(parts[2])
    return total


def human_size(n):
    if n is None:
        return "unknown size"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def assess(plan):
    """Rate the risk of a plan and explain why."""
    reasons, risk = [], "low"
    # Removing an old kernel is normal when a new one comes in; removing anything else core is not.
    core_removed = [r for r in plan["removals"] if CORE_PACKAGES.match(r)
                    and not (plan["kernel"] and KERNEL.match(r))]
    if core_removed:
        reasons.append("removes core packages: " + ", ".join(core_removed[:5]))
        risk = "high"
    elif len(plan["removals"]) > 5:
        reasons.append(f"removes {len(plan['removals'])} packages")
        risk = "high"
    if plan.get("release_upgrade"):
        pass  # release upgrades are planned separately and always rated high
    if plan["kernel"]:
        reasons.append("installs a new Linux kernel (needs a restart)")
        risk = "medium" if risk == "low" else risk
    if plan["graphics"]:
        reasons.append("updates graphics drivers: " + ", ".join(plan["graphics"][:4]))
        risk = "medium" if risk == "low" else risk
    if plan["count"] > 150:
        reasons.append(f"{plan['count']} packages at once")
        risk = "medium" if risk == "low" else risk
    if not reasons:
        reasons.append("routine package updates")
    return risk, reasons


def build_plan(sim_text, uris_text="", flatpaks=None, reboot_now=False, release=None, orchard_release=None,
               refreshed=False):
    upgrades, new, removals = parse_simulation(sim_text)
    names = [u["name"] for u in upgrades + new]
    plan = {
        "generated": dt.datetime.now().isoformat(timespec="seconds"),
        "refreshed": refreshed,
        "os": os_info().get("PRETTY_NAME", ""),
        "packages": upgrades,
        "new_packages": [n["name"] for n in new],
        "removals": removals,
        "count": len(upgrades) + len(new),
        "security_count": sum(1 for u in upgrades + new if u["security"]),
        "kernel": any(KERNEL.match(n) for n in names),
        "graphics": [n for n in names if GRAPHICS.match(n)],
        # Orchard's own tools come from the Orchard apt repository as orchard-* packages.
        "orchard_updates": [n for n in names if n.startswith("orchard-")],
        "download_bytes": parse_uris(uris_text) if uris_text else None,
        "flatpak": flatpaks or [],
        "reboot_needed_now": reboot_now,
        "release_upgrade": release,
        "orchard_release": orchard_release,
    }
    plan["risk"], plan["risk_reasons"] = assess(plan)
    steps = []
    if plan["count"] or plan["flatpak"]:
        steps.append("Check that the system is healthy and has room for the update")
        steps.append("Make a restore point (Timeshift snapshot of the system, not your files)")
    if plan["count"]:
        sec = f", {plan['security_count']} of them security fixes" if plan["security_count"] else ""
        if plan["orchard_updates"]:
            sec += f", {len(plan['orchard_updates'])} Orchard tool updates"
        steps.append(f"Install {plan['count']} package updates{sec} ({human_size(plan['download_bytes'])} to download)")
    if removals:
        steps.append(f"Remove {len(removals)} packages that are no longer needed: {', '.join(removals[:6])}")
    if plan["flatpak"]:
        steps.append(f"Update {len(plan['flatpak'])} Flatpak apps")
    if plan["count"] or plan["flatpak"]:
        steps.append("Check the system's health again and compare with before")
    if plan["kernel"] or reboot_now:
        steps.append("Restart, then Autopilot checks the system once more and offers a rollback if something broke")
    plan["steps"] = steps
    plan["up_to_date"] = not (plan["count"] or plan["flatpak"])
    return plan


def render_plan(plan):
    out = []
    if plan["up_to_date"]:
        out.append("Orchard OS is up to date.")
    else:
        out.append(f"{plan['count']} package updates ({plan['security_count']} security) and "
                   f"{len(plan['flatpak'])} app updates are ready. Risk: {plan['risk']} "
                   f"({'; '.join(plan['risk_reasons'])}).")
        out.append("")
        out.append("Plan:")
        out += [f"  {i}. {s}" for i, s in enumerate(plan["steps"], 1)]
        if plan["packages"]:
            out.append("")
            out.append("Packages: " + ", ".join(p["name"] for p in plan["packages"][:25])
                       + (f" and {len(plan['packages']) - 25} more" if len(plan["packages"]) > 25 else ""))
    if plan.get("reboot_needed_now"):
        out.append("A restart is already pending from an earlier update.")
    if plan.get("release_upgrade"):
        out.append(f"A new Ubuntu base is available: {plan['release_upgrade']}. "
                   "Run 'orchard-autopilot release-upgrade' to read the plan (big change, asks first).")
    rel = plan.get("orchard_release")
    if rel and rel.get("newer"):
        out.append(f"Orchard OS {rel['latest']} is out (you have {rel['current']}). "
                   "It comes as a new ISO; your current system keeps getting package updates.")
    if not plan.get("refreshed"):
        out.append("(Based on the last package list download. Run with sudo to refresh it first.)")
    return "\n".join(out)


# ------------------------------------------------------------ gathering
def refresh_lists():
    code, _, err = sh("apt-get update -q", timeout=900)
    return code == 0, err.strip()[-500:]


def gather(refresh=None, network=True):
    conf = load_conf()
    refreshed = False
    if refresh is None:
        refresh = is_root()
    if refresh:
        refreshed, _ = refresh_lists()
    nolock = "-o Debug::NoLocking=1"
    _, sim, _ = sh(f"apt-get -s {nolock} full-upgrade", timeout=300)
    _, uris, _ = sh(f"apt-get -qq --print-uris {nolock} full-upgrade", timeout=300)
    flatpaks = []
    if network and shutil.which("flatpak"):
        code, out, _ = sh("flatpak remote-ls --updates --columns=application 2>/dev/null", timeout=120)
        if code == 0:
            flatpaks = sorted({l.strip() for l in out.splitlines() if l.strip() and "Application" not in l})
    release = None
    if network and shutil.which("do-release-upgrade"):
        code, out, _ = sh("do-release-upgrade -c 2>&1", timeout=120)
        m = re.search(r"New release '([^']+)' available", out)
        if m:
            release = m.group(1)
    orchard_release = None
    if network and conf["CHECK_ORCHARD_RELEASES"] == "yes":
        orchard_release = check_orchard_release(conf["REPO"])
    plan = build_plan(sim, uris, flatpaks, Path("/var/run/reboot-required").exists(), release,
                      orchard_release, refreshed)
    if is_root():
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            PLAN_FILE.write_text(json.dumps(plan, indent=1))
            os.chmod(PLAN_FILE, 0o644)
        except OSError:
            pass
    return plan


def check_orchard_release(repo):
    current = os_info().get("VERSION_ID", "")
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest",
                                     headers={"Accept": "application/vnd.github+json",
                                              "User-Agent": "orchard-autopilot"})
        with urllib.request.urlopen(req, timeout=15) as r:
            tag = json.loads(r.read().decode()).get("tag_name", "")
    except Exception:
        return None
    if not tag:
        return None
    return {"current": current, "latest": tag, "newer": version_tuple(tag) > version_tuple(current)}


# --------------------------------------------------------------- health
def failed_units():
    _, out, _ = sh("systemctl --failed --no-legend --plain 2>/dev/null | awk '{print $1}'", timeout=30)
    return sorted(u for u in out.split() if u.endswith((".service", ".mount", ".socket", ".timer")))


def health_snapshot():
    """The facts compared before and after an update."""
    code, out, _ = sh("dpkg --audit", timeout=120)
    dm = sh("systemctl is-active display-manager 2>/dev/null", timeout=20)[1].strip()
    net = sh("nmcli -t -f STATE general 2>/dev/null", timeout=20)[1].strip()
    return {"failed_units": failed_units(), "dpkg_ok": not out.strip(),
            "display_manager": dm, "network": net}


def compare_health(before, after):
    problems = []
    new_failed = sorted(set(after["failed_units"]) - set(before.get("failed_units", [])))
    if new_failed:
        problems.append("services that stopped working: " + ", ".join(new_failed))
    if not after["dpkg_ok"]:
        problems.append("some packages are only half installed (dpkg --audit)")
    if before.get("display_manager") == "active" and after["display_manager"] != "active":
        problems.append("the login screen (display manager) is not running")
    if before.get("network", "").startswith("connected") and not after["network"].startswith("connected"):
        problems.append("the network is not connected any more")
    return problems


def preflight(plan):
    problems = []
    total, used, free = shutil.disk_usage("/")
    need = (plan.get("download_bytes") or 0) * 3 + 1_500_000_000
    if free < need:
        problems.append(f"only {human_size(free)} free on the system disk; about {human_size(need)} is needed")
    for bat in Path("/sys/class/power_supply").glob("BAT*"):
        try:
            cap = int((bat / "capacity").read_text())
            status = (bat / "status").read_text().strip()
        except (OSError, ValueError):
            continue
        if status == "Discharging" and cap < int(load_conf()["MIN_BATTERY"]):
            problems.append(f"battery is at {cap}% and not charging; plug in the charger first")
    if sh("dpkg --audit", timeout=120)[1].strip():
        problems.append("a previous install was interrupted; fix it first with: sudo dpkg --configure -a")
    if sh("fuser /var/lib/dpkg/lock-frontend 2>/dev/null", timeout=20)[0] == 0:
        problems.append("another program is installing software right now; try again when it has finished")
    return problems


# -------------------------------------------------------------- snapshot
def root_device():
    # A btrfs root shows as /dev/sda2[/@]; Timeshift wants the device alone.
    return re.sub(r"\[.*\]$", "", sh("findmnt -no SOURCE /", timeout=10)[1].strip())


def snapshot_mode():
    """--btrfs on the installer's btrfs layout (@ and @home), so restore points are instant; else --rsync."""
    fstype = sh("findmnt -no FSTYPE /", timeout=10)[1].strip()
    opts = sh("findmnt -no OPTIONS /", timeout=10)[1].strip()
    return "--btrfs" if fstype == "btrfs" and re.search(r"(^|,)subvol=/?@(,|$)", opts) else "--rsync"


def list_snapshots():
    _, out, _ = sh(f"timeshift --list {snapshot_mode()} --snapshot-device {root_device()} 2>/dev/null",
                   timeout=120)
    snaps = []
    for line in out.splitlines():
        m = re.match(r"\s*\d+\s+>?\s*(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\s+(\S*)\s*(.*)", line)
        if m:
            snaps.append({"name": m.group(1), "tags": m.group(2), "comment": m.group(3).strip()})
    return snaps


def make_snapshot(comment):
    if is_live():
        return None, "restore points are not available in the live session"
    if not shutil.which("timeshift"):
        return None, "timeshift is not installed"
    before = {s["name"] for s in list_snapshots()}
    code, out, err = sh(f"orchard-restore create {json.dumps(comment)}", timeout=3600)
    after = list_snapshots()
    made = [s["name"] for s in after if s["name"] not in before]
    if code != 0 or not made:
        return None, (err or out).strip()[-400:] or "timeshift did not create a snapshot"
    Path("/var/lib/orchard").mkdir(parents=True, exist_ok=True)
    Path("/var/lib/orchard/last-apt-snapshot").touch()  # the apt hook need not make another one
    return made[-1], ""


# ----------------------------------------------------------------- ask
def confirm(question, assume_yes=False):
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        return False
    try:
        return input(question + " [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def need_root(args):
    if is_root():
        return
    if shutil.which("sudo"):
        os.execvp("sudo", ["sudo", sys.executable, os.path.abspath(__file__)] + args)
    sys.exit("orchard-autopilot: this needs administrator rights (run it with sudo)")


# ------------------------------------------------------------ commands
def cmd_check(args):
    plan = gather(refresh=args.refresh, network=not args.offline)
    if args.json:
        print(json.dumps(plan, indent=1))
    else:
        print(render_plan(plan))
    return 0


def explain(plan):
    """Ask the configured AI model to explain the plan in plain words."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import orchard_agent as oa
    oa.load_keys()
    cfg = oa.load_config()
    client = oa.Client(cfg["provider"], cfg.get("model", ""),
                       cfg.get("custom_base_url") if cfg["provider"] == "custom" else None)
    slim = {k: plan[k] for k in ("count", "security_count", "kernel", "graphics", "removals", "risk",
                                  "risk_reasons", "steps", "flatpak", "release_upgrade")}
    slim["packages"] = [p["name"] for p in plan["packages"][:40]]
    msg = client.chat([
        {"role": "system", "content": "You explain software updates to a non-expert Orchard OS user. "
                                      "In at most 6 short sentences say what will change, what could go "
                                      "wrong and whether to update now. No markdown tables."},
        {"role": "user", "content": json.dumps(slim)}])
    return re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S).strip()


def cmd_plan(args):
    plan = gather(refresh=args.refresh, network=not args.offline)
    if args.json:
        print(json.dumps(plan, indent=1))
        return 0
    print(render_plan(plan))
    if args.explain and not plan["up_to_date"]:
        try:
            print("\nOrchard AI says:\n" + explain(plan))
        except Exception as e:
            print(f"\n(Orchard AI could not explain the plan: {e})")
    return 0


def cmd_apply(args):
    need_root(sys.argv[1:])
    if not args.yes and not sys.stdin.isatty():
        print("orchard-autopilot: nothing was installed. Run it in a terminal to confirm, "
              "or add --yes when you have already reviewed the plan.", file=sys.stderr)
        return 3
    print("Checking for updates...")
    plan = gather(refresh=True)
    print(render_plan(plan))
    if plan["up_to_date"]:
        log("apply", result="up-to-date")
        return 0
    if plan["risk"] == "high" and not args.allow_high_risk:
        print("\nThis plan is rated high risk, so Autopilot stops here. Review it, then run "
              "'sudo orchard-autopilot apply --allow-high-risk' if you still want it.")
        log("apply", result="stopped-high-risk", reasons=plan["risk_reasons"])
        return 4
    if not confirm("\nInstall these updates now? A restore point is made first.", args.yes):
        print("Nothing was changed.")
        log("apply", result="declined")
        return 1
    problems = preflight(plan)
    if problems:
        print("\nAutopilot stopped before changing anything:\n  - " + "\n  - ".join(problems))
        log("apply", result="preflight-failed", problems=problems)
        return 5
    before = health_snapshot()
    snapshot = None
    if not args.no_snapshot:
        print("\nMaking a restore point (this can take a few minutes the first time)...")
        snapshot, why = make_snapshot(f"Before Autopilot update {dt.date.today()}")
        if not snapshot:
            if is_live():
                print(f"No restore point: {why}.")
            else:
                print(f"\nAutopilot stopped: the restore point could not be made ({why}).\n"
                      "Nothing was changed. Use --no-snapshot only if you accept updating without a way back.")
                log("apply", result="snapshot-failed", reason=why)
                return 6
        else:
            print(f"Restore point {snapshot} is ready.")
    print("\nInstalling updates...")
    code = subprocess.call(["bash", "-c", "apt-get -y -o Dpkg::Options::=--force-confold full-upgrade "
                            "&& apt-get -y autoremove --purge"], env={**os.environ, **APT_ENV})
    fcode = 0
    if plan["flatpak"] and shutil.which("flatpak"):
        print("\nUpdating Flatpak apps...")
        fcode = subprocess.call(["flatpak", "update", "-y", "--noninteractive"])
    after = health_snapshot()
    problems = compare_health(before, after)
    if code != 0:
        problems.insert(0, f"the package installer stopped with an error (exit code {code})")
    if fcode != 0:
        problems.append("some Flatpak apps did not update")
    reboot = Path("/var/run/reboot-required").exists()
    rec = log("apply", result="problems" if problems else "ok", snapshot=snapshot, count=plan["count"],
              security=plan["security_count"], problems=problems, reboot=reboot)
    if reboot and code == 0:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        PENDING_FILE.write_text(json.dumps({"snapshot": snapshot, "started": rec["time"], "boots": 0,
                                            "before": before}))
    if problems:
        print("\nThe update finished, but something looks wrong:\n  - " + "\n  - ".join(problems))
        if snapshot:
            print(f"\nYou can go back to how things were with: sudo orchard-autopilot rollback {snapshot}")
            if sys.stdin.isatty() and confirm("Roll back now? This restores the system files and restarts."):
                return rollback(snapshot)
        return 7
    print("\nDone. The system passed its health check.")
    if reboot:
        print("Restart to finish. After the restart Autopilot checks the system again.")
    return 0


def rollback(name, assume_yes=False):
    if is_live():
        print("Rollback is not available in the live session.")
        return 2
    snaps = list_snapshots()
    if not snaps:
        print("There are no restore points to go back to.")
        return 2
    if not name:
        pending = read_json(PENDING_FILE) or {}
        name = pending.get("snapshot") or snaps[-1]["name"]
    if name not in {s["name"] for s in snaps}:
        print(f"No restore point named {name}. Restore points: " + ", ".join(s["name"] for s in snaps))
        return 2
    print(f"Rolling back restores the system to {name}. Your home folder is not changed. "
          "The computer restarts afterwards.")
    if not confirm("Roll back now?", assume_yes):
        print("Nothing was changed.")
        return 1
    log("rollback", snapshot=name)
    PENDING_FILE.unlink(missing_ok=True)
    return subprocess.call(["timeshift", "--restore", "--snapshot", name, snapshot_mode(), "--snapshot-device",
                            root_device(), "--yes"])


def cmd_rollback(args):
    need_root(sys.argv[1:])
    return rollback(args.name, args.yes)


def read_json(p):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, json.JSONDecodeError):
        return None


def cmd_boot_check(args):
    """Runs a few minutes after each boot (systemd timer) while a check is pending."""
    pending = read_json(PENDING_FILE)
    if not pending:
        return 0
    pending["boots"] = pending.get("boots", 0) + 1
    problems = compare_health(pending.get("before", {}), health_snapshot())
    if not problems:
        PENDING_FILE.unlink(missing_ok=True)
        log("boot-check", result="ok", snapshot=pending.get("snapshot"))
        notify_users("Update finished", "Orchard OS restarted after the update and everything looks healthy.")
        return 0
    PENDING_FILE.write_text(json.dumps(pending))
    log("boot-check", result="problems", problems=problems, boots=pending["boots"])
    snap = pending.get("snapshot")
    notify_users("Something broke after the update",
                 "; ".join(problems) + (f". Roll back with: sudo orchard-autopilot rollback {snap}" if snap else ""),
                 urgent=True)
    return 1


def notify_users(title, body, urgent=False):
    """Write a notice for the desktop notifier (runs as root, so it cannot pop up directly)."""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        f = STATE_DIR / "notice.json"
        f.write_text(json.dumps({"time": time.time(), "title": title, "body": body, "urgent": urgent}))
        os.chmod(f, 0o644)
    except OSError:
        pass


def cmd_refresh(args):
    """Daily timer: download package lists, build the plan and leave a notice. Installs nothing."""
    if not is_root():
        sys.exit("orchard-autopilot refresh runs from its systemd timer as root")
    plan = gather(refresh=True)
    log("refresh", count=plan["count"], security=plan["security_count"], risk=plan["risk"])
    conf = load_conf()
    if not plan["up_to_date"] and conf["NOTIFY"] == "yes":
        auto = conf["SECURITY_AUTO"] == "yes" and plan["security_count"]
        note = " Security fixes install by themselves." if auto else ""
        notify_users("Updates are ready",
                     f"{plan['count']} updates ({plan['security_count']} security), risk {plan['risk']}. "
                     f"Review them in Orchard Autopilot.{note}",
                     urgent=plan["security_count"] > 0 and not auto)
    return 0


def cmd_watch(args):
    """Desktop notifier (autostart): shows Autopilot's notices with a Review button."""
    seen = 0.0
    seen_file = Path.home() / ".config" / "orchard" / ".autopilot-seen"
    try:
        seen = float(seen_file.read_text())
    except (OSError, ValueError):
        pass
    while True:
        notice = read_json(STATE_DIR / "notice.json")
        if notice and notice.get("time", 0) > seen:
            seen = notice["time"]
            seen_file.parent.mkdir(parents=True, exist_ok=True)
            seen_file.write_text(str(seen))
            cmd = ["notify-send", "-a", "Orchard Autopilot", "-i", "system-software-update",
                   "-u", "critical" if notice.get("urgent") else "normal",
                   "--action=review=Review", "--wait", notice["title"], notice["body"]]
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
                if r.stdout.strip() == "review":
                    subprocess.Popen([sys.executable, os.path.abspath(__file__), "gui"])
            except (OSError, subprocess.TimeoutExpired):
                pass
        if args.once:
            return 0
        time.sleep(300)


def cmd_gui(args):
    plan = gather(refresh=False)
    text = render_plan(plan)
    if not shutil.which("zenity"):
        print(text)
        return 0
    if plan["up_to_date"]:
        subprocess.run(["zenity", "--info", "--title=Orchard Autopilot", "--width=420", f"--text={text}"])
        return 0
    r = subprocess.run(["zenity", "--text-info", "--title=Orchard Autopilot", "--width=640", "--height=460",
                        "--ok-label=Update now", "--cancel-label=Later", "--extra-button=Explain"],
                       input=text, text=True, capture_output=True)
    if r.stdout.strip() == "Explain":
        try:
            note = explain(plan)
        except Exception as e:
            note = f"Orchard AI could not explain the plan: {e}"
        subprocess.run(["zenity", "--info", "--title=Orchard Autopilot", "--width=520", f"--text={note}"])
        return cmd_gui(args)
    if r.returncode == 0:
        # Pressing "Update now" is the user's yes; pkexec asks for the password.
        term = shutil.which("xfce4-terminal")
        inner = "pkexec orchard-autopilot apply --yes; echo; read -rp 'Press Enter to close'"
        if term:
            subprocess.Popen([term, "--title=Orchard Autopilot", "-x", "bash", "-c", inner])
        else:
            subprocess.call(["bash", "-c", inner])
    return 0


def security_updates(plan):
    """The updates in a plan that come from the -security pocket."""
    return [p for p in plan["packages"] if p.get("security")]


def install_security(names):
    """Install security fixes. unattended-upgrade picks exactly the security
    origins (as on Ubuntu and Mint); without it, only the listed packages are upgraded."""
    if shutil.which("unattended-upgrade"):
        cmd = ["unattended-upgrade", "-v"]
    else:
        cmd = ["apt-get", "-y", "-o", "Dpkg::Options::=--force-confold", "install", "--only-upgrade"] + names
    return subprocess.call(cmd, env={**os.environ, **APT_ENV})


def cmd_security(args):
    """Daily timer (or by hand): install security fixes with a restore point and health check."""
    need_root(sys.argv[1:])
    conf = load_conf()
    if args.timer and conf["SECURITY_AUTO"] != "yes":
        log("security", result="off")
        return 0
    if is_live():
        print("Security fixes are not installed in the live session.")
        return 0
    plan = gather(refresh=True)
    sec = security_updates(plan)
    if not sec:
        print("No security fixes are waiting.")
        log("security", result="up-to-date")
        return 0
    names = [p["name"] for p in sec]
    print(f"{len(sec)} security fixes: {', '.join(names[:12])}" + (" ..." if len(names) > 12 else ""))
    problems = preflight(plan)
    if any("free on the system disk" in p for p in problems) and shutil.which("orchard-restore"):
        # Old restore points are the usual reason the disk fills up: drop the extra ones and look again.
        sh("orchard-restore prune", timeout=1800)
        problems = preflight(plan)
    if problems:
        # Try again at the next run (battery, disk space, another install running).
        print("Not now:\n  - " + "\n  - ".join(problems))
        log("security", result="postponed", problems=problems, count=len(sec))
        disk = [p for p in problems if "free on the system disk" in p]
        if disk:
            # Nobody may look at the log, and this does not fix itself, so tell the user.
            notify_users("Security fixes are waiting for disk space",
                         f"{len(sec)} security fixes could not be installed: {disk[0]}. Free some space "
                         "(Orchard Clean can help), and Autopilot will install them at its next run.",
                         urgent=True)
        return 5
    before = health_snapshot()
    snapshot, why = make_snapshot(f"Before security fixes {dt.date.today()}")
    if snapshot:
        print(f"Restore point {snapshot} is ready.")
    elif conf["SECURITY_NEED_RESTORE_POINT"] == "yes":
        log("security", result="snapshot-failed", reason=why, count=len(sec))
        notify_users("Security fixes are waiting",
                     f"Autopilot could not make a restore point ({why}), so {len(sec)} security fixes "
                     "were not installed. Open Orchard Autopilot to install them.", urgent=True)
        return 6
    else:
        print(f"No restore point ({why}); installing the security fixes anyway.")
    code = install_security(names)
    after = health_snapshot()
    problems = compare_health(before, after)
    if code != 0:
        problems.insert(0, f"the security update stopped with an error (exit code {code})")
    reboot = Path("/var/run/reboot-required").exists()
    rec = log("security", result="problems" if problems else "ok", snapshot=snapshot, count=len(sec),
              packages=names[:40], problems=problems, reboot=reboot, timer=bool(args.timer))
    if reboot and code == 0:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        PENDING_FILE.write_text(json.dumps({"snapshot": snapshot, "started": rec["time"], "boots": 0,
                                            "before": before}))
    if problems:
        notify_users("Security fixes: something looks wrong",
                     "; ".join(problems) + (f". Roll back with: sudo orchard-autopilot rollback {snapshot}"
                                            if snapshot else ""), urgent=True)
        print("\nSomething looks wrong:\n  - " + "\n  - ".join(problems))
        return 7
    restart = " Restart when it suits you to finish." if reboot else ""
    notify_users("Security fixes installed",
                 f"Autopilot installed {len(sec)} security fixes"
                 + (" after making a restore point." if snapshot else " (no restore point could be made).")
                 + restart)
    print(f"\nDone: {len(sec)} security fixes installed.{restart}")
    return 0


def cmd_security_auto(args):
    if args.state is None:
        on = load_conf()["SECURITY_AUTO"] == "yes"
        print("on" if on else "off")
        return 0
    need_root(sys.argv[1:])
    set_conf("SECURITY_AUTO", "yes" if args.state == "on" else "no")
    log("security-auto", state=args.state)
    print("Security fixes " + ("install by themselves once a day." if args.state == "on"
                               else "wait for you in Orchard Autopilot."))
    return 0


def cmd_release_upgrade(args):
    need_root(sys.argv[1:])
    code, out, _ = sh("do-release-upgrade -c 2>&1", timeout=180)
    m = re.search(r"New release '([^']+)' available", out)
    if not m:
        print("No new Ubuntu LTS base is available yet.")
        return 0
    print(f"Ubuntu {m.group(1)} is available as a new base for Orchard OS.\n"
          "This is a big change: most packages are replaced, it takes an hour or more, and Orchard's own "
          "settings may need repair afterwards. A restore point is made first, and Ubuntu's upgrade tool "
          "asks its own questions as it goes.")
    if not confirm("Start the release upgrade?", False):
        print("Nothing was changed.")
        return 1
    snapshot, why = make_snapshot(f"Before release upgrade to {m.group(1)}")
    if not snapshot:
        print(f"Stopped: no restore point ({why}). Nothing was changed.")
        return 6
    log("release-upgrade", to=m.group(1), snapshot=snapshot)
    os.execvp("do-release-upgrade", ["do-release-upgrade"])


def cmd_status(args):
    runs = []
    try:
        runs = [json.loads(l) for l in LOG_FILE.read_text().splitlines()[-20:] if l.strip()]
    except (OSError, json.JSONDecodeError):
        pass
    pending = read_json(PENDING_FILE)
    plan = read_json(PLAN_FILE)
    if args.json:
        print(json.dumps({"runs": runs, "pending_check": pending, "last_plan": plan}, indent=1))
        return 0
    if plan:
        print(f"Last check {plan['generated']}: {plan['count']} updates, risk {plan['risk']}.")
    if pending:
        print(f"After-restart check pending (restore point {pending.get('snapshot')}).")
    for r in runs[-10:]:
        print(f"{r['time']}  {r['event']:15s} {r.get('result', '')} {r.get('snapshot') or ''}")
    if not (plan or pending or runs):
        print("Autopilot has not run yet. Try: orchard-autopilot check")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="orchard-autopilot", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    for name in ("check", "plan"):
        p = sub.add_parser(name)
        p.add_argument("--json", action="store_true")
        p.add_argument("--offline", action="store_true", help="skip checks that need the internet")
        p.add_argument("--refresh", action="store_true", default=None, help="download package lists first (root)")
        if name == "plan":
            p.add_argument("--explain", action="store_true", help="ask Orchard AI to explain the plan")
    p = sub.add_parser("apply")
    p.add_argument("--yes", action="store_true", help="you have reviewed the plan; do not ask again")
    p.add_argument("--no-snapshot", action="store_true")
    p.add_argument("--allow-high-risk", action="store_true")
    p = sub.add_parser("rollback")
    p.add_argument("name", nargs="?")
    p.add_argument("--yes", action="store_true")
    sub.add_parser("release-upgrade")
    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("security")
    p.add_argument("--timer", action="store_true", help="run from the daily timer (respects SECURITY_AUTO)")
    p = sub.add_parser("security-auto")
    p.add_argument("state", nargs="?", choices=["on", "off"])
    sub.add_parser("boot-check")
    sub.add_parser("refresh")
    p = sub.add_parser("watch")
    p.add_argument("--once", action="store_true")
    sub.add_parser("gui")
    args = ap.parse_args(argv)
    handlers = {"check": cmd_check, "plan": cmd_plan, "apply": cmd_apply, "rollback": cmd_rollback,
                "release-upgrade": cmd_release_upgrade, "status": cmd_status, "boot-check": cmd_boot_check,
                "refresh": cmd_refresh, "watch": cmd_watch, "gui": cmd_gui, "security": cmd_security,
                "security-auto": cmd_security_auto}
    if not args.cmd:
        ap.print_help()
        return 2
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
