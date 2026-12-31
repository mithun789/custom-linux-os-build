#!/usr/bin/env python3
"""Orchard Doctor: a health check for this computer, explained in plain words.

  orchard-doctor              run every check and show what needs attention
  orchard-doctor --explain    also ask the AI (local by default) what the problems mean
  orchard-doctor --fix        hand the problems to Orchard Agent, which asks before each step
  orchard-doctor --json       machine-readable report
  orchard-doctor --gui        show the report in a window

The checks never change anything. Each problem comes with the command that
usually fixes it, so you can also fix things yourself.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

OK, INFO, WARN, FAIL = "ok", "info", "warn", "fail"
MARK = {OK: "\033[32m✔\033[0m", INFO: "\033[36mi\033[0m", WARN: "\033[33m!\033[0m", FAIL: "\033[31m✘\033[0m"}
PLAIN = {OK: "OK  ", INFO: "INFO", WARN: "WARN", FAIL: "FAIL"}
GUARD_ALERTS = Path("/var/log/orchard/guard-alerts.log")


def sh(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def have(cmd):
    return shutil.which(cmd) is not None


class Report:
    def __init__(self):
        self.items = []

    def add(self, area, status, summary, detail="", fix=""):
        self.items.append({"area": area, "status": status, "summary": summary, "detail": detail, "fix": fix})

    def problems(self):
        return [i for i in self.items if i["status"] in (WARN, FAIL)]


def check_services(r):
    if not have("systemctl"):
        return
    code, out, _ = sh("systemctl --failed --no-legend --plain 2>/dev/null")
    units = [line.split()[0] for line in out.splitlines() if line.strip()]
    if units:
        r.add("Services", FAIL, f"{len(units)} system service(s) failed: {', '.join(units[:5])}",
              out[:1500], f"systemctl status {units[0]}   then   sudo systemctl restart {units[0]}")
    else:
        r.add("Services", OK, "No failed system services")
    code, out, _ = sh("systemctl --user --failed --no-legend --plain 2>/dev/null")
    units = [line.split()[0] for line in out.splitlines() if line.strip()]
    if units:
        r.add("Services", WARN, f"{len(units)} of your desktop services failed: {', '.join(units[:5])}",
              out[:1500], f"systemctl --user restart {units[0]}")


def check_disks(r):
    seen = set()
    for mount in ("/", str(Path.home()), "/boot", "/boot/efi"):
        try:
            st = os.statvfs(mount)
        except OSError:
            continue
        key = (st.f_fsid if hasattr(st, "f_fsid") else mount)
        if key in seen:
            continue
        seen.add(key)
        total = st.f_blocks * st.f_frsize
        if total == 0:
            continue
        free = st.f_bavail * st.f_frsize
        used_pct = 100 - free * 100 / total
        msg = f"{mount}: {used_pct:.0f}% used, {free / 1024 ** 3:.1f} GB free"
        if used_pct >= 95 or (mount == "/" and free < 2 * 1024 ** 3):
            r.add("Disk", FAIL, msg, fix="orchard-clean   (removes caches, old kernels and logs)")
        elif used_pct >= 85:
            r.add("Disk", WARN, msg, fix="orchard-clean")
        else:
            r.add("Disk", OK, msg)


def check_memory(r):
    try:
        info = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
        total = int(info["MemTotal"].split()[0]) * 1024
        avail = int(info["MemAvailable"].split()[0]) * 1024
        swap_total = int(info["SwapTotal"].split()[0]) * 1024
    except (OSError, KeyError, ValueError):
        return
    pct = avail * 100 / total
    msg = f"{avail / 1024 ** 3:.1f} of {total / 1024 ** 3:.1f} GB memory free"
    if pct < 10:
        r.add("Memory", WARN, msg, sh("ps -eo comm,%mem --sort=-%mem | head -6")[1],
              "Close the apps at the top of this list, or open Activity Monitor (Ctrl+Shift+Esc)")
    else:
        r.add("Memory", OK, msg)
    if swap_total == 0:
        r.add("Memory", WARN, "No swap or zram is active, so the desktop can freeze when memory runs out",
              fix="sudo systemctl restart systemd-zram-setup@zram0")
    if have("systemctl") and sh("systemctl is-active earlyoom")[1] not in ("active", ""):
        r.add("Memory", WARN, "earlyoom is not running (it stops runaway apps before the desktop freezes)",
              fix="sudo systemctl enable --now earlyoom")


def check_packages(r):
    if not have("dpkg"):
        return
    code, out, _ = sh("dpkg --audit 2>/dev/null")
    if out:
        r.add("Software", FAIL, "Some packages are half-installed", out[:1500],
              "sudo dpkg --configure -a && sudo apt-get -f install")
    else:
        r.add("Software", OK, "Package database is consistent")
    code, out, _ = sh("apt list --upgradable 2>/dev/null | grep -c upgradable", timeout=30)
    n = int(out) if out.isdigit() else 0
    if n:
        sec = sh("apt list --upgradable 2>/dev/null | grep -c -- '-security'", timeout=30)[1]
        sec = int(sec) if sec.isdigit() else 0
        status = WARN if sec else INFO
        r.add("Software", status, f"{n} update(s) waiting" + (f", {sec} of them security fixes" if sec else ""),
              fix="sudo orchard-autopilot apply (makes a restore point first)")
    if Path("/var/run/reboot-required").exists():
        pkgs = ""
        p = Path("/var/run/reboot-required.pkgs")
        if p.exists():
            pkgs = ", ".join(sorted(set(p.read_text().split()))[:6])
        r.add("Software", WARN, "Restart needed to finish installing updates" + (f" ({pkgs})" if pkgs else ""),
              fix="Save your work, then restart")
    pending = Path("/var/lib/orchard/autopilot/pending-check.json")
    if pending.exists():
        try:
            info = json.loads(pending.read_text())
        except (OSError, ValueError):
            info = {}
        if info.get("boots", 0) > 0:
            r.add("Software", FAIL, "Autopilot found problems after the last update",
                  f"Restore point: {info.get('snapshot') or 'none'}",
                  "sudo orchard-autopilot rollback")


def check_network(r):
    if have("nmcli"):
        state = sh("nmcli -t -f STATE general 2>/dev/null")[1]
        if state and not state.startswith("connected"):
            r.add("Network", WARN, f"Network is {state}", fix="Click the network icon in the menu bar and pick a network")
            return
    code, out, _ = sh("getent hosts github.com", timeout=10)
    if code == 0:
        r.add("Network", OK, "Online, and names resolve (DNS works)")
    else:
        r.add("Network", WARN, "Can't look up internet names (DNS), or this computer is offline",
              sh("resolvectl status 2>/dev/null | head -20")[1],
              "nmcli networking off && nmcli networking on")


def check_security(r):
    if have("systemctl"):
        if not have("ufw") and not Path("/usr/sbin/ufw").exists():
            r.add("Security", WARN, "No firewall is installed", fix="sudo apt install ufw && sudo ufw enable")
        elif sh("systemctl is-active ufw")[1] == "active":
            r.add("Security", OK, "Firewall is on")
        else:
            r.add("Security", WARN, "Firewall (ufw) is off", fix="sudo ufw enable")
        if sh("systemctl is-active orchard-guard.timer")[1] != "active" and Path("/etc/systemd/system/orchard-guard.timer").exists():
            r.add("Security", WARN, "Orchard Guard checks are not scheduled", fix="sudo systemctl enable --now orchard-guard.timer")
    if GUARD_ALERTS.exists():
        try:
            lines = GUARD_ALERTS.read_text(errors="replace").splitlines()
        except OSError:
            lines = []
        cutoff = time.time() - 86400
        recent = []
        for line in lines[-200:]:
            m = re.match(r"(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})", line)
            if m:
                try:
                    if time.mktime(time.strptime(m.group(1).replace("T", " "), "%Y-%m-%d %H:%M:%S")) >= cutoff:
                        recent.append(line)
                except ValueError:
                    pass
        if recent:
            r.add("Security", WARN, f"Orchard Guard raised {len(recent)} alert(s) in the last 24 hours",
                  "\n".join(recent[-10:]), "orchard-guard   (shows details)")


def check_journal(r):
    if not have("journalctl"):
        return
    code, out, _ = sh("journalctl -b -p err --no-pager -q -o cat 2>/dev/null | tail -n 400", timeout=30)
    lines = [line for line in out.splitlines() if line.strip()]
    if not lines:
        r.add("System log", OK, "No errors logged since this boot")
        return
    counts = {}
    for line in lines:
        key = re.sub(r"\d+", "N", line)[:140]
        counts[key] = counts.get(key, 0) + 1
    top = sorted(counts.items(), key=lambda kv: -kv[1])[:5]
    detail = "\n".join(f"{n}x  {k}" for k, n in top)
    status = WARN if len(lines) > 50 else INFO
    r.add("System log", status, f"{len(lines)} error message(s) since this boot ({len(counts)} different)", detail,
          "orchard-doctor --explain   (the AI says which ones matter)")


def check_time(r):
    if have("timedatectl"):
        out = sh("timedatectl show -p NTPSynchronized --value")[1]
        if out == "no":
            r.add("Clock", WARN, "The clock is not synchronised with the internet", fix="sudo timedatectl set-ntp true")


def check_graphics(r):
    if not have("lspci"):
        return
    gpus = sh("lspci -nn | grep -Ei 'vga|3d|display'")[1]
    if re.search(r"\[10de:", gpus):
        if sh("lsmod | grep -q '^nvidia '")[0] != 0:
            r.add("Graphics", WARN, "NVIDIA graphics found, but its fast driver is not in use",
                  gpus, "orchard-drivers install   (then restart)")
        else:
            r.add("Graphics", OK, "NVIDIA driver is active")
    if Path("/proc/device-tree/model").exists():
        model = Path("/proc/device-tree/model").read_text(errors="ignore").strip("\0\n ")
        r.add("Graphics", INFO, f"Board: {model}")


def check_ai(r):
    ollama = have("ollama") or Path("/usr/local/bin/ollama").exists()
    if not ollama:
        r.add("Local AI", INFO, "Local AI is not set up yet (Orchard Agent can still use a cloud provider)",
              fix="orchard-ai setup")
        return
    code, out, _ = sh("curl -fsS --max-time 3 http://127.0.0.1:11434/api/tags")
    if code != 0:
        r.add("Local AI", WARN, "Ollama is installed but not answering", fix="sudo systemctl restart ollama   or   orchard-ai repair")
        return
    try:
        models = [m["name"] for m in json.loads(out).get("models", [])]
    except (json.JSONDecodeError, AttributeError):
        models = []
    if models:
        r.add("Local AI", OK, f"Ollama is running with {len(models)} model(s): {', '.join(models[:4])}")
    else:
        r.add("Local AI", WARN, "Ollama is running but no model is downloaded", fix="orchard-ai recommend")


def snapshot_times(snap_dir=Path("/timeshift/snapshots"), ledger=None):
    """When each restore point was made, oldest first. rsync points are folders in /timeshift/snapshots;
    btrfs points live inside the btrfs volume, so orchard-restore keeps a list of them."""
    ledger = ledger or Path(os.environ.get("ORCHARD_RESTORE_STATE", "/var/lib/orchard")) / "restore-points"
    names = []
    try:
        if snap_dir.is_dir():
            names = [p.name for p in snap_dir.iterdir()]
        if not names and ledger.is_file():
            names = [line.split("\t")[0] for line in ledger.read_text().splitlines() if line.strip()]
    except OSError:
        return []
    times = []
    for n in names:
        try:
            times.append(time.mktime(time.strptime(n, "%Y-%m-%d_%H-%M-%S")))
        except ValueError:
            continue
    return sorted(times)


def check_snapshots(r):
    if not have("timeshift"):
        return
    times = snapshot_times()
    if times:
        age = (time.time() - times[-1]) / 86400
        if age > 30:
            r.add("Restore points", WARN, f"Newest restore point is {age:.0f} days old", fix="orchard-restore create")
        else:
            r.add("Restore points", OK, f"{len(times)} restore point(s), newest {age:.0f} day(s) old")
        return
    r.add("Restore points", INFO, "No restore point yet (one is made before the next software change)",
          fix="orchard-restore create")


CHECKS = [check_services, check_disks, check_memory, check_packages, check_network, check_security,
          check_journal, check_time, check_graphics, check_ai, check_snapshots]


def run_checks():
    r = Report()
    for chk in CHECKS:
        try:
            chk(r)
        except Exception as e:  # one broken check must not hide the others
            r.add(chk.__name__.replace("check_", "").title(), INFO, f"check could not run: {e}")
    return r


def render(r, color=True):
    lines = []
    probs = r.problems()
    head = ("Everything looks healthy." if not probs else
            f"{len(probs)} thing(s) need attention, {sum(1 for i in probs if i['status'] == FAIL)} of them serious.")
    lines.append(head)
    lines.append("")
    order = {FAIL: 0, WARN: 1, INFO: 2, OK: 3}
    for i in sorted(r.items, key=lambda i: order[i["status"]]):
        mark = MARK[i["status"]] if color else PLAIN[i["status"]]
        lines.append(f"{mark} {i['area']}: {i['summary']}")
        if i["status"] in (WARN, FAIL) and i["fix"]:
            lines.append(f"     fix: {i['fix']}")
    return "\n".join(lines)


EXPLAIN_PROMPT = """You are Orchard Doctor on Orchard OS (Ubuntu 24.04 based, XFCE desktop).
Here is a health report as JSON. In plain, friendly words for a non-expert:
1. Say in one sentence whether the computer is healthy.
2. For each problem, in order of importance: what it means, whether it matters, and the exact command to fix it.
Keep it under 250 words. Do not invent problems that are not in the report.

{report}"""


def explain(r):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import orchard_agent as oa
    oa.load_keys()
    cfg = oa.load_config()
    client = oa.Client(cfg["provider"], cfg.get("model") or "",
                       cfg.get("custom_base_url") if cfg["provider"] == "custom" else None)
    msg = client.chat([{"role": "user", "content": EXPLAIN_PROMPT.format(report=json.dumps(r.items, indent=1)[:12000])}])
    return re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S).strip()


def fix_prompt(r):
    probs = r.problems()
    lines = [f"- {p['area']}: {p['summary']} (suggested fix: {p['fix'] or 'none'})\n{p['detail'][:600]}" for p in probs]
    return ("Orchard Doctor found these problems on this computer. Check each one with read-only commands first, "
            "explain what you find, then fix them one at a time. Ask before any change.\n\n" + "\n".join(lines))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="orchard-doctor", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--explain", action="store_true", help="ask the AI what the problems mean")
    ap.add_argument("--fix", action="store_true", help="let Orchard Agent fix the problems, asking before each step")
    ap.add_argument("--gui", action="store_true", help="show the report in a window")
    args = ap.parse_args(argv)

    r = run_checks()
    if args.json:
        print(json.dumps({"problems": len(r.problems()), "items": r.items}, indent=2))
        return 0
    if args.fix:
        if not r.problems():
            print(render(r, sys.stdout.isatty()))
            return 0
        os.execvp("orchard-agent", ["orchard-agent", "--mode", "ask", fix_prompt(r)])
    text = render(r, sys.stdout.isatty() and not args.gui)
    if args.explain:
        try:
            text += "\n\nWhat this means:\n" + explain(r)
        except Exception as e:
            text += f"\n\n(The AI could not explain the report: {e})"
    if args.gui:
        details = "\n\n".join(f"{i['area']}: {i['summary']}\n{i['detail']}" for i in r.problems() if i["detail"])
        body = text + ("\n\nDetails\n\n" + details if details else "")
        cmd = ["zenity", "--text-info", "--title=Orchard Doctor", "--width=760", "--height=560",
               "--font=Inter 10"]
        if r.problems():
            cmd += ["--ok-label=Fix with Orchard Agent", "--cancel-label=Close"]
        res = subprocess.run(cmd, input=body, text=True)
        if r.problems() and res.returncode == 0:
            subprocess.Popen(["xfce4-terminal", "-T", "Orchard Doctor", "-x", "orchard-doctor", "--fix"])
        return 0
    print(text)
    return 1 if any(i["status"] == FAIL for i in r.items) else 0


if __name__ == "__main__":
    sys.exit(main())
