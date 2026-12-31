# Orchard OS

A macOS-styled, AI-ready Linux desktop you can install on any PC. Built on Ubuntu 24.04 LTS.

| Light: Files with the global menu bar | Dark: VS Code |
|---|---|
| ![Files in Light mode with app menus in the menu bar](docs/screenshots/light-files.png) | ![VS Code in Dark mode with the Dock](docs/screenshots/dark-vscode.png) |
| ![Launchpad](docs/screenshots/launchpad.png) | ![Installer summary](docs/screenshots/installer.png) |

Screenshots come from the automated QEMU test run.

## What you get

**Look and feel (follows Apple's Human Interface Guidelines on materials)**
- Glass materials in every GTK app: title bars, toolbars and sidebars are translucent and blurred; content and text stay solid. Apps draw macOS-style title bars with traffic-light buttons
- Two materials, picked automatically: **Glass** (real blur, on a GPU) and **Frost** (no blur, readable, used in VMs without 3D acceleration)
- macOS-style menu bar: pineapple menu, the active app's bold name and its menus (File, Edit, View...), status icons, Spotlight, notifications and clock
- macOS-style Dock: compact frosted shelf, magnification on hover, running-app dots, Trash at the end, auto-hide when a window covers it
- Launchpad: full-screen app grid (`F4` or the Dock)
- Rounded window corners, soft shadows, short fade animations
- WhiteSur GTK, icon and cursor themes; Inter and JetBrains Mono fonts
- Light and Dark appearance in one click, plus a "Reduce transparency" switch
- Original artwork: pineapple logo, app icons, wallpapers, boot splash, boot menu, login screen, login chime

**Productivity**
- Spotlight search: `Super+Space`. Launchpad: `F4`. Activity Monitor: `Ctrl+Shift+Esc`
- Screenshots: `Ctrl+Shift+3` (screen), `Ctrl+Shift+4` (area). Files: `Super+E`. Terminal: `Super+T`
- Welcome app on first login with the common setup tasks
- **Find Files** (`Super+F`, `orchard-find`): search your files in plain words, such as "PDFs about taxes from last month" or "photos bigger than 5 MB in Downloads". Works offline with a built-in parser; when Orchard AI is set up, the local model reads harder questions. Looks inside text files and PDFs
- Window tiling: drag a window to a screen edge to snap it, or use `Super+Left/Right` for halves, `Super+Up` to maximize, `Super+Alt+Left/Right` and `Super+Alt+Shift+Left/Right` for quarters

**AI (local first, cloud optional)**
- **Orchard Agent 2.0** (`orchard-agent`, `Super+C`): an AI agent in the terminal that works like Claude Code. Answers stream in as they are written, each step shows as `⏺ Bash(...)` / `⏺ Update(file)` with a coloured diff, and a todo list tracks bigger jobs. It plans, runs commands, reads and edits files, writes and tests code, searches and reads the web, and checks the system's health (`os_health`) and pending updates (`os_updates`)
- Approval modes: `ask` (default, every change needs your OK), `auto` (read-only commands run on their own), `plan` (`/plan` or `--plan`: it only looks around, then shows a plan for you to approve before it changes anything), `yolo` (all automatic, except the always-ask list such as `rm -rf /` or `~`, `dd` to disks, `curl | sh` or `bash <(curl …)`, `sudo` and every system update). Commands that run without asking run in a bubblewrap sandbox: read-only commands see the whole system read-only, and in `yolo` only the project folder and `/tmp` can change and there is no network; if a command needs more, Orchard asks before running it outside the sandbox. API keys, `~/.ssh` and other login files are hidden from those commands, and key values are blanked out of anything sent to the model. Each prompt offers *Yes*, *Yes and don't ask again for this command* or *No, and tell Orchard what to do instead*. `/undo` puts back the files the last turn changed. Sessions are saved (`-c` continues the last one, `/resume` picks one), `ORCHARD.md` files hold notes it always reads (`#note` adds one, `/init` writes one for a project), and `/compact` summarises a long chat. Small models (about 2B and under) get a shorter prompt and only the core tools, so they stay quick on a laptop CPU (`orchard-agent config small true|false` overrides it). Every prompt, tool call and decision is logged to `~/.local/share/orchard/agent/agent.log`
- **Learns from experience**: after a job works it keeps a short lesson (what the problem was and what fixed it) and brings it up the next time a similar problem appears. `orchard-agent improve` (or `/improve`) looks at past sessions and suggests better settings, such as allowing a command you always approve or a smaller model after timeouts; nothing changes until you say yes
- **Orchard Autopilot** (`orchard-autopilot`, Software updates in the Welcome app): self-updating with you in charge. A daily timer checks apt (including Orchard's own packages), Flatpak, new Ubuntu releases and new Orchard releases, and builds a plan with a risk rating (kernel, graphics drivers, removed core packages). **Security fixes install by themselves once a day**, with a restore point first and a health check after (switch it off in Control Centre or with `sudo orchard-autopilot security-auto off`). Everything else waits until you press *Update now* or run `sudo orchard-autopilot apply`. It checks disk space, battery and package health first, makes a Timeshift restore point, installs, compares the system's health before and after, and checks again after the next restart. If something broke it tells you and `sudo orchard-autopilot rollback` goes back. High-risk plans stop for review. Ask Orchard Agent "update my system" and it reads the plan, explains it and asks before running it
- Providers: **Ollama** on your PC (default, private), **Hugging Face**, **Groq**, **OpenRouter** (free models), **Google Gemini**, **Mistral**, or any OpenAI-compatible server (LM Studio, vLLM, llama.cpp). `orchard-agent key groq` stores a key, `orchard-agent use groq` switches
- `orchard-ai`: installs Ollama with NVIDIA CUDA / AMD ROCm support (`orchard-ai repair` fixes a broken install), picks a model that fits your RAM and GPU (`orchard-ai recommend`), downloads current models (Qwen 3, Qwen 2.5 Coder, Llama 3.2, Phi-4 mini, Gemma 3, DeepSeek-R1) or any GGUF from Hugging Face (`orchard-ai pull hf.co/USER/REPO`), measures speed (`orchard-ai bench`)
- **Ask AI** from anywhere: `Super+A`
- **Voice assistant** (`Super+V` push-to-talk, or say "Jarvis"/"Orchard" in hands-free mode with `orchard-voice listen`): offline speech recognition (Vosk) and speech output (eSpeak NG). Opens apps and switches modes directly, and sends everything else to Orchard Agent. System changes still ask for approval in a dialog
- The `ai`, `ai-models` and `jarvis` commands from earlier releases still work

**Security and reliability**
- **Secure Boot**: the ISO and installed systems boot through Ubuntu's Microsoft-signed shim and signed GRUB and kernel, so Secure Boot can stay on (also for Windows 11 dual boot)
- **Orchard updates as packages**: Orchard's own tools (agent, Autopilot, Doctor, desktop, themes) are Debian packages from the signed Orchard apt repository, so fixes reach installed systems as normal updates. Two channels: **stable** (the default) gets each release, **testing** gets every change as soon as it is merged (`sudo orchard-repo channel testing`). The newest 3 versions of each package stay available, so `sudo apt install orchard-system=VERSION` goes back to an earlier one (see [orchard-os/packaging](orchard-os/packaging/README.md))
- **Orchard Doctor** (`orchard-doctor`, or Health check in the Welcome app): one read-only check of services, disk space, memory, updates and pending reboots, network, firewall and Guard alerts, journal errors, clock, graphics drivers, local AI and restore points, with a plain fix for each problem. `--explain` has the AI explain the report, `--fix` hands it to Orchard Agent (every change still asks first)
- **Orchard Guard**: checks every 5 minutes for new listening ports, failed logins and sudo attempts, programs running from `/tmp` or `/dev/shm`, long CPU hogs (crypto miners), and changes to users, sudoers, SSH and services. Alerts show as desktop notifications and go to `/var/log/orchard/guard-alerts.log`
- ClamAV antivirus with daily scans of Downloads and temp folders (`orchard-guard scan` for on-demand scans, ClamTk for a GUI)
- Firewall (ufw) on by default: incoming blocked, outgoing allowed
- auditd records changes to accounts, sudo rules, SSH and services. The journal is kept on disk
- **Restore points**: Timeshift snapshots, made automatically before package changes (once a day at most) and on demand (`orchard-restore create`). Orchard keeps its newest 5 and removes older ones by itself (change it with `KEEP=` in `/etc/orchard/restore.conf`); restore points you make yourself in Timeshift are never removed. On a btrfs install they are instant btrfs snapshots. If the disk is too full for security fixes, Autopilot clears old restore points first and shows a desktop notice when that isn't enough
- Memory management: zram compressed swap, earlyoom (stops the biggest memory hog before the desktop freezes), tuned swappiness

**Hardware**
- Graphics: Intel, AMD and NVIDIA (Nouveau) out of the box with Mesa, VA-API video decoding and Vulkan. `orchard-drivers` installs the proprietary NVIDIA driver and optionally the CUDA toolkit; a notification tells you when an NVIDIA GPU needs it
- Virtual machines: VirtualBox guest additions, VMware tools, QEMU/KVM (virtio, SPICE agent), Hyper-V tools
- Network: Ethernet, Wi-Fi (linux-firmware, NetworkManager), Bluetooth, VPN (OpenVPN)
- Printers and scanners: drivers for most printers (`printer-driver-all`, HP's `hplip`), driverless USB and network printers (`ipp-usb`) and scanners (`sane-airscan`)
- Laptop power modes: Balanced, Power saver and Performance in Control Centre (`power-profiles-daemon`)
- **NVIDIA Jetson Orin** (Orin Nano, Orin NX, AGX Orin) with JetPack 7.2: Orchard installs on top of NVIDIA's system with `orchard-jetson-setup` (below)

**Languages and accessibility**
- Type in **Sinhala** (Wijesekara and Singlish) and **Tamil** (Sri Lankan Renganathan and Tamil 99) in every app: `Super+I` switches, or the Typing tile in Control Centre. Sinhala and Tamil fonts and locales are included
- Screen reader (Orca) and on-screen keyboard (Onboard), each one click in Control Centre, plus Larger text and Reduce transparency
- Welcome and Control Centre can be translated (gettext). Sinhala and Tamil drafts are in [orchard-os/po](orchard-os/po/README.md), waiting for a speaker to check them; until then those windows stay English

**Apps and system**
- Visual Studio Code (from Microsoft's repository), LibreOffice Writer, Calc and Impress
- Activity Monitor (task manager), Text Editor, Image Viewer (Loupe), Clocks, btop
- Epiphany browser, Files (Thunar), Rhythmbox, Celluloid, Evince, Calculator, GParted, Disks
- Software store (GNOME Software) with Flatpak support, no Snap
- Linux kernel 7.0 (Ubuntu hardware enablement series) for new GPUs, Wi-Fi and laptops
- `orchard-update` updates everything through Autopilot (restore point first), `orchard-clean` frees disk space
- Graphical installer (Calamares) with erase disk, dual boot, manual partitioning and disk encryption
- Command-line installer `orchard-install` for servers, VMs and automation
- Boots on BIOS and UEFI, from DVD or USB

## Install

1. Download the newest `orchard-os-<version>-amd64.iso` from [Releases](https://github.com/mithun789/custom-linux-os-build/releases), or build it (below).
   The ISO is bigger than GitHub's 2 GiB file limit, so a release has it in parts (`.iso.part00`, `.iso.part01`). Download all the parts and the `.sha256` file into one folder and join them into the ISO's own name, then check it:
   ```bash
   cat orchard-os-<version>-amd64.iso.part* > orchard-os-<version>-amd64.iso    # Linux and macOS
   sha256sum -c orchard-os-<version>-amd64.iso.sha256                            # macOS: shasum -a 256 -c
   ```
   On Windows, in Command Prompt: `copy /b orchard-os-<version>-amd64.iso.part00 + orchard-os-<version>-amd64.iso.part01 orchard-os-<version>-amd64.iso`, then `certutil -hashfile orchard-os-<version>-amd64.iso SHA256` and compare the number with the `.sha256` file. In PowerShell, put `cmd /c` in front of the `copy /b` line and check with `Get-FileHash orchard-os-<version>-amd64.iso -Algorithm SHA256`. Each release's notes show the exact commands.
2. Write it to a USB stick (4 GB or larger) with balenaEtcher, Rufus (DD mode), or:
   ```bash
   sudo dd if=orchard-os-<version>-amd64.iso of=/dev/sdX bs=4M status=progress conv=fsync
   ```
3. Boot from the USB stick. Pick **Try or Install Orchard OS**.
4. Click **Install Orchard OS** in the Dock or the Welcome window and follow the steps.

| | Minimum | Recommended |
|---|---|---|
| CPU | 64-bit x86, 2 cores | 4+ cores with AVX2 |
| RAM | 4 GB (desktop only) | 8 GB for local AI (6 GB runs 1-3B models) |
| Disk | 20 GB | 50 GB+ (models are 1-5 GB each) |
| GPU | any (Intel, AMD, NVIDIA, VM) | NVIDIA with 6 GB+ VRAM for fast local AI |

Secure Boot can stay on. In the firmware's boot menu the installed system is listed as "ubuntu", because Ubuntu's signed GRUB looks for its files in that folder (Linux Mint does the same); the boot menu itself says Orchard OS. If you install the NVIDIA driver with Secure Boot on and a blue "Perform MOK management" screen appears at the next restart, choose *Enroll MOK* and type the password you set.

Passwords need at least 8 characters.

**Dual boot.** Next to Windows, nothing special is needed: the boot menu lists both. Next to another Ubuntu-based system (Ubuntu, Linux Mint, Zorin, Pop!_OS), both systems use the same `EFI/ubuntu` boot folder, so whichever one was installed or updated last owns the boot menu. Its menu usually still lists the other system (os-prober); if one goes missing, run `sudo update-grub` in the system whose menu you see. To keep them fully apart, put each on its own disk.

Already on Orchard OS 1.2? Switch its tools to the Orchard packages once, so they get updates:

```bash
curl -fsSLO https://mithun789.github.io/custom-linux-os-build/apt/orchard-repo
sudo bash orchard-repo adopt
```

To use Secure Boot on a 1.2 install, run `sudo /usr/lib/orchard/boot/refresh-efi-boot --enable` after that, then turn Secure Boot on in the firmware.

### NVIDIA Jetson Orin Nano

There is no Jetson ISO: flash the Jetson with NVIDIA's JetPack 7.2 USB installer first (Ubuntu 24.04, the same base as Orchard OS), then on the Jetson:

```bash
curl -fsSLO https://mithun789.github.io/custom-linux-os-build/apt/orchard-jetson-setup
sudo bash orchard-jetson-setup check
sudo bash orchard-jetson-setup install            # AI and system tools
sudo bash orchard-jetson-setup install --desktop  # also the Orchard desktop
```

It installs NVIDIA's CUDA libraries (`nvidia-jetpack`), the Orchard packages and Ollama, and picks a model for the Jetson's shared memory (`qwen3:4b` on an 8 GB Orin Nano). `orchard-jetson-setup ai-check` tells you whether Ollama uses the GPU. JetPack 6 (Ubuntu 22.04) is not supported.

Scripted install (erases the whole disk):

```bash
sudo orchard-install --disk /dev/sda --user alice --password 'secret-pass' --hostname my-pc --timezone Europe/Berlin --yes
```

## Help and docs

- [User guide](docs/user-guide.md): install, updates, restore points, local AI, Orchard Agent's modes
- [FAQ](docs/faq.md)
- [Contributing](CONTRIBUTING.md) and [security reports](SECURITY.md)

## Build the ISO

```bash
cd orchard-os
sudo ./build-iso.sh
```

Full instructions, the layout of the build system and how to change things: [orchard-os/README.md](orchard-os/README.md).

## Tests

`orchard-os/test/qemu-test.py` boots the ISO in QEMU on BIOS, UEFI and UEFI with Secure Boot, checks the live desktop and installer, installs to a virtual disk and boots the installed system (also with Secure Boot on). `.github/workflows/orchard-apt.yml` builds the Orchard packages, installs them on clean Ubuntu 24.04 (amd64, and arm64 with a pretend Jetson) and publishes the apt repository: every push to `main` to the testing suite, a `v*` tag (or a manual run with *promote*) to stable. The GitHub Actions workflow `.github/workflows/orchard-iso.yml` runs unit tests for the Orchard tools (`orchard-os/test/test_tools.py`), the build, these tests and a full graphical install with Calamares, and publishes the ISO when you push a `v*` tag only after the graphical install passes. To re-test an ISO from an earlier run without rebuilding, start the workflow by hand with `iso_run_id` set to that run.

## Earlier versions

The first Buildroot-based prototype (scripts and docs) lives in [legacy/](legacy/).

## Credits

- Ubuntu 24.04 LTS base, XFCE desktop, Plank, picom, Calamares
- WhiteSur GTK theme (MIT), WhiteSur icon and cursor themes (GPL-3.0) by vinceliuice
- Ollama for local AI models
