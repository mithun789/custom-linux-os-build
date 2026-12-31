# Security

## Reporting a problem

Please don't open a public issue for a security problem. Use GitHub's private reporting instead:
**Security** tab > **Report a vulnerability** on this repository. If that button isn't there, open an issue
that only says you have a security report and how to reach you, with no details, and the maintainer will
contact you.

Please include what is affected (an Orchard tool, the ISO, the apt repository, CI), the Orchard OS
version (`cat /etc/os-release`), and steps to reproduce.

## Supported versions

Fixes go into the newest release and its Orchard packages. Ubuntu's own packages get Ubuntu's security
updates, which Orchard Autopilot installs every day.

## How Orchard protects you

- **Signed packages.** Orchard's own tools come from an apt repository signed with the Orchard key,
  fingerprint `2EE1 5311 CB46 87C5 D5FD  18C8 1DCB DAF3 F4A9 E06A`. `orchard-repo` and
  `orchard-jetson-setup` refuse any other key.
- **Secure Boot.** The ISO and installed systems boot through Ubuntu's signed shim, GRUB and kernel.
- **Orchard Agent asks first.** In the default mode every change needs your approval. Commands it runs on
  its own are limited to read-only ones (or, in `yolo`, run in a sandbox), and a list of dangerous actions
  always asks. API keys are kept out of the commands it runs and out of what it sends to the model.
- **Updates with a way back.** Autopilot makes a restore point before installing and checks the system's
  health after.
- **Watching for trouble.** Orchard Guard, ClamAV, auditd and a firewall that blocks incoming connections.

## Things to know

- Orchard Agent reads web pages and project `ORCHARD.md` files that anyone can write. Treat what it
  suggests from them with care, and prefer `ask` mode for system work.
- With a cloud AI provider, your prompts and the tool results go to that provider.
