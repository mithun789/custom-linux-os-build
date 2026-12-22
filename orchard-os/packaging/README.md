# Orchard packages and apt repository

Orchard's own tools are Debian packages, built from `overlay/` and `branding/`:

| Package | What it holds |
|---|---|
| `orchard-desktop` | dock, menu bar, Launchpad, Spotlight, Control Centre, Welcome, appearance switch, desktop defaults |
| `orchard-ai` | Orchard Agent, `orchard-ai` model manager, voice assistant, Find Files |
| `orchard-system` | Autopilot (updates, restore points, security fixes), Doctor, Guard, `orchard-repo`, memory tuning |
| `orchard-branding` | boot splash, GRUB theme, wallpapers, logos, login chime |
| `orchard-themes` | WhiteSur GTK, icon and cursor themes (pinned revisions) |
| `orchard-identity` | the Orchard OS name in `/etc/os-release` and the login text |
| `orchard-live` | live session and installer settings (removed by the installer) |
| `orchard-jetson` | NVIDIA Jetson setup (arm64) |
| `orchard-os` | installs all of the above except `orchard-live` and `orchard-jetson` |
| `orchard-archive-keyring` | the repository key and apt source |

Every file in `overlay/` belongs to exactly one package; the rules are at the
top of `build-debs.py`, and `test/test_packaging.py` fails if a new file has no
rule. Files that Ubuntu packages also ship (for example the XFCE panel default)
are replaced with `dpkg-divert`, so removing the Orchard package brings the
Ubuntu file back.

The package version is `ORCHARD_VERSION.<number of commits>` (for example
`1.2.142`), so every change merged into `main` is a newer version.

## Building

```sh
packaging/stage-themes.sh /tmp/themes            # WhiteSur at the pinned revisions
python3 packaging/build-debs.py --out /tmp/debs --themes-dir /tmp/themes
python3 packaging/make-apt-repo.py /tmp/debs /tmp/repo --sign KEYID
sudo bash packaging/test-install.sh /tmp/debs desktop   # on a throwaway Ubuntu 24.04
```

`build-iso.sh` does the first two steps itself and installs the packages into
the image.

## Publishing (GitHub Pages)

`.github/workflows/orchard-apt.yml` builds and tests the packages on every pull
request, and on every push to `main` publishes the signed repository at
<https://mithun789.github.io/custom-linux-os-build/apt>.

One-time setup by the repository owner:

1. **Turn on Pages:** Settings > Pages > Build and deployment > Source: **GitHub Actions**.
2. **Make a signing key** (on your own computer, used only for this repository):

   ```sh
   gpg --quick-gen-key "Orchard OS Archive <orchard-os@users.noreply.github.com>" ed25519 sign 5y
   gpg --list-secret-keys --keyid-format long          # note the key id
   gpg --armor --export-secret-keys KEYID > orchard-signing-key.asc
   ```

   Keep a backup of this key somewhere safe. Installed systems trust this key,
   so a new key means every system has to be told about it.
3. **Add the secret:** Settings > Secrets and variables > Actions > New repository
   secret, name `ORCHARD_APT_SIGNING_KEY`, value: the whole content of
   `orchard-signing-key.asc`. If the key has a passphrase, also add
   `ORCHARD_APT_SIGNING_PASSPHRASE`. Then delete the `.asc` file.

After that, the next push to `main` publishes the repository, and ISOs built by
CI include `orchard-archive-keyring`, so installed systems get Orchard updates
through Autopilot. Without the secret, everything is still built and tested,
but nothing is published and ISOs have no Orchard apt source.

## Orchard OS 1.2 systems

On a system installed from the 1.2 ISO (its tools were plain files), run once:

```sh
curl -fsSLO https://mithun789.github.io/custom-linux-os-build/apt/orchard-repo
sudo bash orchard-repo adopt
```
