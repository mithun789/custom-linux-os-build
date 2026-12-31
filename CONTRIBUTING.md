# Contributing to Orchard OS

Thanks for helping. Bug reports, fixes, translations and ideas are all welcome.

## Where things are

| Path | What it is |
|---|---|
| `orchard-os/build-iso.sh` | builds the ISO from Ubuntu 24.04 |
| `orchard-os/config/` | package lists and build settings |
| `orchard-os/overlay/` | every file Orchard adds to the system (tools in `usr/bin`, Python in `usr/lib/orchard`) |
| `orchard-os/branding/` | artwork |
| `orchard-os/packaging/` | turns the overlay into Debian packages and the apt repository |
| `orchard-os/test/` | unit tests and the QEMU boot and install tests |
| `.github/workflows/` | CI: ISO build and tests, apt packages, real-model agent tests, lint |
| `legacy/` | the old 2025 Buildroot prototype; not built any more |

[orchard-os/README.md](orchard-os/README.md) explains the build in detail, and
[orchard-os/packaging/README.md](orchard-os/packaging/README.md) the packages.

## Before you open a pull request

Run the fast tests (no VM, about a minute):

```sh
python3 orchard-os/test/test_tools.py
python3 orchard-os/test/test_ui.py
python3 orchard-os/test/test_agent.py       # install bubblewrap first for the sandbox tests
python3 orchard-os/test/test_packaging.py   # needs dpkg-deb
```

and the linters CI runs:

```sh
shellcheck -S warning -e SC2046,SC1090 <the shell scripts you changed>
ruff check --select E9,F63,F7,F82,F401,F841 orchard-os
```

Every pull request also builds the ISO, boots it in QEMU (BIOS, UEFI, Secure Boot), runs a full graphical
install and takes UI screenshots. That takes about two hours; the results are on the pull request.

## Rules of thumb

- Every new file in `overlay/` needs a package rule at the top of `packaging/build-debs.py`;
  `test_packaging.py` fails until it has one.
- Anything that changes the system asks the user first. Orchard Agent's approval rules are in
  `orchard_agent.py` (`ALWAYS_ASK`, `READ_ONLY`, `is_read_only`); add a test for every rule you change.
- Write messages for people, in plain words: say what happened and what to do next.
- Keep each pull request to one change, with tests, and describe it as *Before* and *After*.
- Don't commit secrets, keys or anything from your own `~/.config/orchard`.

## Reporting problems

Use the issue forms on GitHub. Security problems go privately: see [SECURITY.md](SECURITY.md).
