#!/usr/bin/env python3
"""Tests for the Orchard packages and apt repository (no root, no network).

  python3 orchard-os/test/test_packaging.py
"""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "packaging"
sys.path.insert(0, str(PKG))
import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("build_debs", PKG / "build-debs.py")
bd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bd)


def contents(deb):
    out = subprocess.run(["dpkg-deb", "-c", str(deb)], capture_output=True, text=True, check=True).stdout
    return {line.split()[5].lstrip(".") for line in out.splitlines() if not line.endswith("/")}


def field(deb, name):
    return subprocess.run(["dpkg-deb", "-f", str(deb), name], capture_output=True, text=True,
                          check=True).stdout.strip()


class Layout(unittest.TestCase):
    def test_every_overlay_file_has_one_package(self):
        targets = {}
        for rel in bd.overlay_files():
            pkg, target = bd.package_for(rel)
            self.assertIn(pkg, bd.PACKAGES, rel)
            self.assertNotIn(target, targets, f"{rel} and {targets.get(target)} install to the same path")
            targets[target] = rel

    def test_programs_go_to_the_right_package(self):
        self.assertEqual(bd.package_for("usr/bin/orchard-agent")[0], "orchard-ai")
        self.assertEqual(bd.package_for("usr/bin/orchard-autopilot")[0], "orchard-system")
        self.assertEqual(bd.package_for("usr/bin/orchard-launchpad")[0], "orchard-desktop")
        self.assertEqual(bd.package_for("usr/bin/orchard-install")[0], "orchard-live")
        self.assertEqual(bd.package_for("usr/lib/os-release.orchard"), ("orchard-identity", "usr/lib/os-release"))

    def test_diverted_files_are_shipped(self):
        shipped = {bd.package_for(r)[1]: bd.package_for(r)[0] for r in bd.overlay_files()}
        for pkg, paths in bd.DIVERTS.items():
            for p in paths:
                if p == "etc/xdg/autostart/picom.desktop":
                    continue  # moved aside on purpose, nothing replaces it
                self.assertEqual(shipped.get(p), pkg, p)

    def test_accounts_daemon_waits_for_logind(self):
        # accounts-daemon failed with 226/NAMESPACE when it started before
        # systemd-logind had made /run/systemd/seats.
        rel = "etc/systemd/system/accounts-daemon.service.d/50-orchard.conf"
        self.assertEqual(bd.package_for(rel), ("orchard-system", rel))
        lines = [l.strip() for l in (ROOT / "overlay" / rel).read_text().splitlines()
                 if l.strip() and not l.startswith("#")]
        self.assertIn("After=systemd-logind.service", lines)
        ro = [l for l in lines if l.startswith("ReadOnlyPaths=")]
        self.assertEqual(ro[0], "ReadOnlyPaths=", "the stock list must be reset first")
        paths = " ".join(l.split("=", 1)[1] for l in ro).split()
        self.assertIn("-/run/systemd/seats/", paths)
        self.assertNotIn("/run/systemd/seats/", paths)
        for p in ("/usr/share/accountsservice/interfaces/", "/usr/share/dbus-1/interfaces/", "-/var/log/wtmp"):
            self.assertIn(p, paths)

    def test_os_release_matches_the_build_version(self):
        conf = bd.orchard_conf()
        osr = (ROOT / "overlay/usr/lib/os-release.orchard").read_text()
        self.assertIn(f'VERSION_ID="{conf["ORCHARD_VERSION"]}"', osr)
        self.assertIn(conf["ORCHARD_CODENAME"], osr)

    def test_version_is_the_same_everywhere(self):
        v = bd.orchard_conf()["ORCHARD_VERSION"]
        self.assertIn(f"Orchard OS {v} ", (ROOT / "overlay/etc/issue.orchard").read_text())
        self.assertEqual((ROOT / "overlay/etc/issue.net.orchard").read_text().strip(), f"Orchard OS {v}")
        brand = (ROOT / "overlay/etc/calamares/branding/orchard/branding.desc").read_text()
        self.assertIn(f'shortVersion:        "{v}"', brand)
        self.assertIn(f'versionedName:       "Orchard OS {v}"', brand)

    def test_grub_dropin_keeps_kernel_options_alone(self):
        cfg = (ROOT / "overlay/etc/default/grub.d/50-orchard.cfg").read_text()
        self.assertNotIn("GRUB_CMDLINE", cfg)  # the installer writes those in /etc/default/grub
        self.assertIn("GRUB_THEME=", cfg)


class Build(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "debs"
        bd.main(["--out", str(cls.out), "--no-artwork", "--version", "1.2.7"])
        cls.debs = {p.name.split("_")[0]: p for p in cls.out.glob("*.deb")}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_packages_built(self):
        for name in ("orchard-desktop", "orchard-ai", "orchard-system", "orchard-branding",
                     "orchard-identity", "orchard-live", "orchard-os", "orchard-jetson"):
            self.assertIn(name, self.debs)
        self.assertNotIn("orchard-themes", self.debs)            # needs --themes-dir
        self.assertNotIn("orchard-archive-keyring", self.debs)   # needs --keyring

    def test_versions_and_architectures(self):
        for name, deb in self.debs.items():
            self.assertEqual(field(deb, "Version"), "1.2.7", name)
            self.assertEqual(field(deb, "Architecture"), "arm64" if name == "orchard-jetson" else "all", name)
        self.assertIn("orchard-ai (= 1.2.7)", field(self.debs["orchard-os"], "Depends"))

    def test_programs_are_executable(self):
        out = subprocess.run(["dpkg-deb", "-c", str(self.debs["orchard-ai"])], capture_output=True,
                             text=True).stdout
        agent = next(l for l in out.splitlines() if l.endswith("./usr/bin/orchard-agent"))
        self.assertTrue(agent.startswith("-rwxr-xr-x"), agent)
        self.assertIn("root/root", agent)

    def test_agent_sandbox_profile(self):
        self.assertIn("/etc/apparmor.d/orchard-bwrap", contents(self.debs["orchard-ai"]))
        self.assertIn("bubblewrap", field(self.debs["orchard-ai"], "Depends"))
        with tempfile.TemporaryDirectory() as t:
            subprocess.run(["dpkg-deb", "-e", str(self.debs["orchard-ai"]), t], check=True)
            self.assertIn("apparmor_parser -r", Path(t, "postinst").read_text())
            self.assertIn("apparmor_parser -R", Path(t, "prerm").read_text())
        prof = (ROOT / "overlay/etc/apparmor.d/orchard-bwrap").read_text()
        self.assertIn("profile orchard-bwrap /usr/bin/bwrap", prof)
        self.assertIn("userns,", prof)

    def test_conffiles_and_diversions(self):
        with tempfile.TemporaryDirectory() as t:
            subprocess.run(["dpkg-deb", "-e", str(self.debs["orchard-system"]), t], check=True)
            conff = Path(t, "conffiles").read_text().split()
            self.assertTrue(all(c.startswith("/etc/") for c in conff))
            # A diverted file is never a conffile of ours (dpkg would ask about it).
            self.assertNotIn("/etc/default/earlyoom", conff)
            self.assertIn("/etc/apt/apt.conf.d/52orchard-security-updates", conff)
            pre = Path(t, "preinst").read_text()
            self.assertIn("orchard_divert_add /etc/default/earlyoom", pre)
            self.assertIn("--no-rename", pre)
            post = Path(t, "postinst").read_text()
            self.assertIn("orchard_place /etc/default/earlyoom", post)
            self.assertIn("deb-systemd-helper enable", post)
        self.assertIn("/usr/share/orchard/replaced/etc/default/earlyoom", contents(self.debs["orchard-system"]))

    def test_identity_ships_os_release(self):
        files = contents(self.debs["orchard-identity"])
        self.assertIn("/usr/share/orchard/replaced/usr/lib/os-release", files)
        self.assertIn("/usr/share/orchard/replaced/etc/update-motd.d/00-header", files)
        self.assertNotIn("/usr/lib/os-release", files)

    def test_live_removed_from_installed_systems(self):
        conf = (ROOT / "overlay/etc/calamares/modules/shellprocess-removelive.conf").read_text()
        self.assertIn("purge orchard-live casper calamares", conf)
        inst = (ROOT / "overlay/usr/bin/orchard-install").read_text()
        self.assertIn("purge orchard-live casper calamares", inst)

    def test_apt_repository(self):
        repo = Path(self.tmp.name) / "repo"
        mk = PKG / "make-apt-repo.py"
        subprocess.run([sys.executable, str(mk), str(self.out), str(repo)], check=True, capture_output=True)
        amd = (repo / "dists/noble/main/binary-amd64/Packages").read_text()
        arm = (repo / "dists/noble/main/binary-arm64/Packages").read_text()
        self.assertIn("Package: orchard-ai", amd)
        self.assertNotIn("Package: orchard-jetson", amd)
        self.assertIn("Package: orchard-jetson", arm)
        self.assertIn("Package: orchard-ai", arm)
        release = (repo / "dists/noble/Release").read_text()
        self.assertRegex(release, r"SHA256:\n [0-9a-f]{64} +\d+ main/binary-amd64/Packages\n")
        files = re.findall(r"^Filename: (\S+)", amd, re.M)
        for f in files:
            self.assertTrue((repo / f).exists(), f)


class Translations(unittest.TestCase):
    """Welcome and Control Centre can be translated; drafts stay English until reviewed."""
    PO = ROOT / "po"

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(PKG))
        import po
        cls.po = po

    def test_template_is_up_to_date(self):
        import shutil as sh
        if not sh.which("xgettext"):
            self.skipTest("gettext not installed")
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["xgettext", "--language=Python", "--keyword=_", "--keyword=N_", "--from-code=UTF-8",
                            "--omit-header", "--sort-by-file", "-o", f"{d}/new.pot",
                            str(ROOT / "overlay/usr/bin/orchard-welcome"),
                            str(ROOT / "overlay/usr/lib/orchard/orchard_control.py")], check=True, cwd=ROOT)
            new = {e["msgid"] for e in self.po.parse(f"{d}/new.pot") if e["msgid"]}
        have = {e["msgid"] for e in self.po.parse(self.PO / "orchard.pot") if e["msgid"]}
        self.assertEqual(new, have, "run orchard-os/po/update.sh")

    def test_translations_match_the_template(self):
        for f in self.PO.glob("*.po"):
            self.assertEqual(self.po.check(self.PO / "orchard.pot", f), [], f.name)

    def test_drafts_are_not_used_until_reviewed(self):
        import gettext
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "si.po"
            src.write_text('msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8\\n"\n\n'
                           'msgid "Back"\nmsgstr "ආපසු"\n\n#, fuzzy\nmsgid "Next"\nmsgstr "ඊළඟ"\n', encoding="utf-8")
            self.po.write_mo(self.po.parse(src), Path(d) / "si/LC_MESSAGES/orchard.mo")
            t = gettext.translation("orchard", d, languages=["si"])
            self.assertEqual(t.gettext("Back"), "ආපසු")
            self.assertEqual(t.gettext("Next"), "Next")

    def test_desktop_package_has_the_translations(self):
        with tempfile.TemporaryDirectory() as d:
            bd.main(["--out", d, "--no-artwork", "--version", "1.2.7", "--only", "orchard-desktop"])
            deb = next(Path(d).glob("orchard-desktop_*.deb"))
            files = contents(deb)
        self.assertIn("/usr/share/locale/si/LC_MESSAGES/orchard.mo", files)
        self.assertIn("/usr/share/locale/ta/LC_MESSAGES/orchard.mo", files)

    def test_windows_use_gettext(self):
        welcome = (ROOT / "overlay/usr/bin/orchard-welcome").read_text()
        control = (ROOT / "overlay/usr/lib/orchard/orchard_control.py").read_text()
        for text in (welcome, control):
            self.assertIn('gettext.translation("orchard"', text)
        self.assertIn('_("Welcome to Orchard OS")', welcome)
        self.assertIn('N_("Dark mode")', control)
class ReleaseSteps(unittest.TestCase):
    """Runs the release job's split and notes steps on a small fake ISO and follows the notes."""

    def test_split_iso_notes_join_and_check(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        import os
        wf = yaml.safe_load((ROOT.parent / ".github" / "workflows" / "orchard-iso.yml").read_text())
        self.assertIn("schedule", wf[True] if True in wf else wf["on"])   # weekly build of main
        steps = {st.get("name"): st["run"] for st in wf["jobs"]["release"]["steps"] if "run" in st}
        split = next(v for k, v in steps.items() if k.startswith("Split ISO"))
        notes = steps["Release notes"].replace("${{ inputs.release_tag || github.ref_name }}", "v9.9")
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            out = d / "out"
            out.mkdir()
            iso = "orchard-os-9.9-amd64.iso"
            (out / iso).write_bytes(os.urandom(3000))
            subprocess.run(f"sha256sum {iso} > {iso}.sha256", shell=True, cwd=out, check=True)
            subprocess.run(["bash", "-e", "-c", split.replace("2147483648", "1000").replace("1900M", "1500")],
                           cwd=d, check=True, capture_output=True)
            self.assertFalse((out / iso).exists())
            subprocess.run(["bash", "-e", "-c", notes], cwd=d, check=True, capture_output=True,
                           env={**os.environ, "RUNNER_TEMP": str(d)})
            text = (d / "release-notes.md").read_text()
            self.assertIn("copy /b orchard-os-9.9-amd64.iso.part00 + orchard-os-9.9-amd64.iso.part01 " + iso, text)
            self.assertIn("certutil -hashfile " + iso, text)
            linux = text.split("```")[1].strip().splitlines()
            res = subprocess.run(" && ".join(linux), shell=True, cwd=out, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn(f"{iso}: OK", res.stdout)
            res = subprocess.run("sha256sum -c orchard-os-9.9-amd64-parts.sha256", shell=True, cwd=out,
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
