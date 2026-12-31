# Orchard OS FAQ

**Is Orchard OS a new Linux distribution?**
It is Ubuntu 24.04 LTS with the XFCE desktop, Orchard's own look, tools and local AI on top. Ubuntu's
packages and security updates work as on Ubuntu; Orchard's own tools come from the signed Orchard apt
repository. Ubuntu 24.04 is supported until 2029.

**Which computers does it run on?**
64-bit x86 PCs with 4 GB of RAM or more (8 GB for local AI), on BIOS or UEFI, with or without Secure Boot,
and in VirtualBox, VMware, QEMU/KVM and Hyper-V. NVIDIA Jetson Orin boards run Orchard on top of NVIDIA's
JetPack 7.2 with `orchard-jetson-setup`.

**The download has `.part00` and `.part01` files. What do I do?**
GitHub allows at most 2 GiB per file, so the ISO is split. Download every part and the `.sha256` file into
one folder and follow the join and check commands in the release notes (Linux, macOS and Windows are
covered). Then write the joined `.iso` to the USB stick.

**Can I keep Windows?**
Yes. Pick the dual-boot option in the installer. Both systems show in the boot menu, and Secure Boot can
stay on.

**Can I install it next to Ubuntu, Linux Mint, Zorin or Pop!_OS?**
Yes, but both systems use the same `EFI/ubuntu` boot folder, so whichever was installed or updated last
owns the boot menu. That menu usually still lists the other system. If one goes missing, run
`sudo update-grub` in the system whose menu you see. Putting each system on its own disk avoids this.

**Does the AI send my data anywhere?**
Not by default. Orchard Agent, Ask AI, Find Files and the voice assistant use Ollama on your own computer.
They use the internet only if you choose a cloud provider (`orchard-agent use groq`, for example) or ask
the agent to search the web. Speech recognition (Vosk) is offline.

**Can Orchard Agent break my system?**
In the default `ask` mode it asks before every change and shows you the exact command or file diff. In
`auto` and `plan` it runs only read-only commands on its own. `yolo` runs most things on its own, so use it
in a project folder, not for system work. Some actions always ask in every mode: wiping disks or your home
folder, scripts piped from the internet, and every system update. `/undo` restores files the last turn
changed, and Autopilot's restore points cover the system.

**Which model should I use?**
Run `orchard-ai recommend`. It looks at your RAM and GPU. On a laptop without a GPU, a 1.7B to 4B model
(for example `qwen3:4b`) is a good start; with a 6 GB+ NVIDIA GPU, larger ones are fast.

**An update broke something. How do I go back?**
Autopilot made a restore point before the update. Run `sudo orchard-autopilot rollback`, or
`orchard-restore restore` to pick a point. Your home folder is not changed.

**Why are security fixes installed without asking?**
Because they fix holes that are being used against computers now. A restore point is made first and the
system's health is checked after. Turn it off in Control Centre or with
`sudo orchard-autopilot security-auto off`; then they wait for you like every other update.

**The disk is getting full.**
Run `orchard-clean`. It empties the trash and thumbnail cache, removes unused packages and Flatpak
runtimes, clears apt's download cache and keeps two weeks of system logs, then says how much it freed.

**Launchpad or Spotlight looks flat in a virtual machine.**
Without 3D acceleration, Orchard uses the Frost material (no blur). Turn on 3D acceleration in the VM's
settings for the Glass material.

**How do I type Sinhala or Tamil?**
Press `Super+I` to switch, or use the Typing tile in Control Centre. Sinhala has Wijesekara and Singlish
layouts; Tamil has Sri Lankan Renganathan and Tamil 99.

**Where do I report a bug?**
On [GitHub issues](https://github.com/mithun789/custom-linux-os-build/issues), with the bug report form.
Security problems go privately, as [SECURITY.md](../SECURITY.md) explains.
