# Orchard OS user guide

This guide is for people using Orchard OS day to day. For what is in each release, see the
[releases page](https://github.com/mithun789/custom-linux-os-build/releases); for building the ISO, see
[orchard-os/README.md](../orchard-os/README.md).

## 1. Install

1. Download the newest ISO from [Releases](https://github.com/mithun789/custom-linux-os-build/releases).
   The ISO is larger than GitHub's 2 GiB file limit, so it comes in parts: download every part and the
   `.sha256` file, then join and check them with the commands in that release's notes.
2. Write the ISO to a USB stick (4 GB or more) with balenaEtcher, Rufus (in DD mode) or `dd`.
3. Boot from the stick and pick **Try or Install Orchard OS**.
4. Click **Install Orchard OS** in the Dock and follow the steps. You can erase the disk, install next to
   another system, partition by hand, and encrypt the disk.

Secure Boot can stay on. Passwords need at least 8 characters.

## 2. First login

The **Welcome** app opens on the first login. Its pages walk you through the desktop, setting up local AI,
updates and the health check. You can open it again from Launchpad at any time.

| To do this | Press |
|---|---|
| Search apps, files and settings (Spotlight) | `Super+Space` |
| Show all apps (Launchpad) | `F4` |
| Control Centre (Wi-Fi, sound, appearance, power, typing, accessibility) | `Super+S` |
| Every keyboard shortcut | `Super+/` |
| Find files in plain words | `Super+F` |
| Files / Terminal | `Super+E` / `Super+T` |
| Screenshot of the screen / an area | `Ctrl+Shift+3` / `Ctrl+Shift+4` |
| Snap a window to a half / quarter | `Super+Left/Right` / `Super+Alt+Left/Right` |
| Switch typing language (Sinhala, Tamil, English) | `Super+I` |

## 3. Updates

**Orchard Autopilot** keeps the system up to date with you in charge.

- Security fixes install by themselves once a day, with a restore point first and a health check after.
  Turn this off in Control Centre or with `sudo orchard-autopilot security-auto off`.
- Everything else waits for you. When updates are ready you get a notice; press **Update now** in
  Software updates (Welcome app), or run `sudo orchard-autopilot apply`.
- Before installing, Autopilot checks disk space, battery and package health, then makes a restore point.
  After installing (and again after the next restart) it compares the system's health with before.
- If something broke, it tells you how to go back: `sudo orchard-autopilot rollback`.

`orchard-autopilot plan` shows what would be installed and how risky it is, without installing anything.

## 4. Restore points

Restore points are Timeshift snapshots of the system (not of your personal files). Orchard makes one
before package changes, at most once a day, and before every Autopilot update.

- Make one now: `orchard-restore create "Before my experiment"`
- See them: `orchard-restore list`
- Go back to one: `orchard-restore restore` (pick a point, then restart), or `sudo orchard-autopilot rollback`

Your home folder is not part of a restore point. Back up your own files separately, for example by
copying them to another disk.

## 5. Health check and security

- **Orchard Doctor** (`orchard-doctor`, or Health check in the Welcome app) checks services, disk space,
  memory, updates, network, firewall, Guard alerts, the clock, graphics drivers, local AI and restore
  points, and gives a plain fix for each problem. It changes nothing. `orchard-doctor --fix` hands the
  problems to Orchard Agent, which asks before every change.
- **Orchard Guard** checks every few minutes for new listening ports, failed logins, programs running
  from temporary folders, crypto miners and changes to users, sudo rules, SSH and services. Alerts show as
  notifications and are kept in `/var/log/orchard/guard-alerts.log`.
- ClamAV scans Downloads and temporary folders every day. `orchard-guard scan` scans on demand.
- The firewall (ufw) is on: incoming connections are blocked, outgoing ones are allowed.

## 6. Local AI

Orchard runs AI models on your own computer with Ollama, so nothing leaves it unless you choose a cloud
provider.

1. `orchard-ai setup` installs Ollama (with NVIDIA or AMD GPU support when it finds a GPU).
2. `orchard-ai recommend` picks a model that fits your memory and GPU; `orchard-ai pull MODEL`
   downloads it (the recommend output prints the exact command).
3. `orchard-ai bench` shows how fast it is.

Then:

- **Orchard Agent** (`Super+C`, or `orchard-agent` in a terminal) answers questions and does jobs on the
  computer: runs commands, edits files, writes and tests code, searches the web, checks health and updates.
- **Ask AI** (`Super+A`) for a quick question.
- **Voice** (`Super+V` to talk, or `orchard-voice listen` and say "Jarvis" or "Orchard").

### How much Orchard Agent may do on its own

| Mode | What runs without asking |
|---|---|
| `ask` (default) | nothing; every change needs your OK |
| `auto` | read-only commands (looking, not changing) |
| `plan` | read-only commands, then it shows a plan for you to approve |
| `yolo` | everything except the always-ask list (wiping disks or home folders, system updates, scripts piped from the internet and more) |

Each prompt offers *Yes*, *Yes and don't ask again* and *No, and tell Orchard what to do instead*.
`/undo` puts back the files the last turn changed. Start the agent inside a project folder when you want
it to work on that project; an `ORCHARD.md` file there holds notes it always reads (the start banner shows
which one it loaded).

Cloud providers are optional: `orchard-agent key groq` stores a key (readable only by you) and
`orchard-agent use groq` switches to it. Hugging Face, Groq, OpenRouter, Gemini, Mistral and any
OpenAI-compatible server work.

## 7. Drivers and hardware

- NVIDIA: `orchard-drivers` installs the proprietary driver (and CUDA if you want it). With Secure Boot on,
  you may see a blue "Perform MOK management" screen at the next restart: choose *Enroll MOK* and type the
  password you set.
- Printers and scanners: most work as soon as they are plugged in or on the network.
- Laptops: Balanced, Power saver and Performance modes are in Control Centre.
- NVIDIA Jetson Orin with JetPack 7.2: see the Jetson section of the [README](../README.md#nvidia-jetson-orin-nano).

## 8. Getting help

- Run `orchard-doctor` first; it often names the fix.
- Ask Orchard Agent: "my Wi-Fi keeps disconnecting" or "why is the fan loud".
- See the [FAQ](faq.md).
- Report a problem on [GitHub issues](https://github.com/mithun789/custom-linux-os-build/issues) with the
  bug report form. For a security problem, follow [SECURITY.md](../SECURITY.md) instead.
