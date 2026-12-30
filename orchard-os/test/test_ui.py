#!/usr/bin/env python3
"""Unit tests for the Orchard desktop tools that need no display:
Control Centre (orchard-control), the shortcuts sheet (orchard-shortcuts)
and the desktop files and panel layout that point at them.

  python3 orchard-os/test/test_ui.py
"""
import configparser
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
OVERLAY = ROOT / "overlay"
sys.path.insert(0, str(OVERLAY / "usr" / "lib" / "orchard"))

import orchard_control as oc  # noqa: E402
import orchard_shortcuts as osc  # noqa: E402

XFCONF = """\
/commands/custom/<Primary><Alt>Delete   gnome-system-monitor
/commands/custom/<Primary><Shift>3      xfce4-screenshooter -f
/commands/custom/<Primary><Shift>4      xfce4-screenshooter -r
/commands/custom/<Primary><Shift>Escape gnome-system-monitor
/commands/custom/<Primary>space         orchard-spotlight
/commands/custom/<Super>c               xfce4-terminal -T "Orchard Agent" -x orchard-agent
/commands/custom/<Super>s               orchard-control
/commands/custom/<Super>slash           orchard-shortcuts
/commands/custom/<Super>space           orchard-spotlight
/commands/custom/F4                     orchard-launchpad
/commands/custom/<Super>z               my-own-script --flag
/commands/custom/override               true
/xfwm4/custom/<Super>Left               tile_left_key
/xfwm4/custom/<Super><Alt>Left          tile_up_left_key
/xfwm4/custom/<Alt>F7                   some_rare_key
"""


class Shortcuts(unittest.TestCase):
    def setUp(self):
        self.rows = osc.parse(XFCONF)
        self.by_label = {label: (group, keys) for group, label, keys in self.rows}

    def test_pretty_keys(self):
        self.assertEqual(osc.pretty_key("<Primary><Shift>3"), "Ctrl + Shift + 3")
        self.assertEqual(osc.pretty_key("<Super>space"), "Super + Space")
        self.assertEqual(osc.pretty_key("<Super>slash"), "Super + /")
        self.assertEqual(osc.pretty_key("F4"), "F4")
        self.assertEqual(osc.pretty_key("<Super><Alt>Left"), "Super + Alt + ←")

    def test_friendly_names_and_merged_keys(self):
        group, keys = self.by_label["Spotlight: find apps, files and settings"]
        self.assertEqual(group, "Search")
        self.assertEqual(sorted(keys), ["Ctrl + Space", "Super + Space"])
        self.assertEqual(len(self.by_label["Activity Monitor"][1]), 2)
        self.assertIn("Control Centre: Wi-Fi, dark mode, do not disturb", self.by_label)
        self.assertEqual(self.by_label["Orchard Agent in a terminal"][0], "Orchard AI")
        self.assertEqual(self.by_label["Screenshot of an area"][1], ["Ctrl + Shift + 4"])

    def test_windows_and_unknown(self):
        self.assertEqual(self.by_label["Snap window to the left half"], ("Windows", ["Super + ←"]))
        self.assertNotIn("some_rare_key", str(self.rows))      # unknown window actions left out
        self.assertEqual(self.by_label["my-own-script --flag"][0], "Other")  # user's own commands kept
        self.assertNotIn("true", self.by_label)                # the "override" flag is not a shortcut

    def test_group_order(self):
        groups = [g for g, _l, _k in self.rows]
        order = [g for g in osc.GROUP_ORDER if g in groups]
        self.assertEqual(sorted(groups, key=order.index), groups)


class Control(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.patch = mock.patch.object(oc, "STATE", Path(self.home) / ".config" / "orchard")
        self.patch.start()
        oc.NIGHT = oc.STATE / "night-light"

    def tearDown(self):
        self.patch.stop()

    def test_missing_tools_are_not_available(self):
        with mock.patch.object(oc, "sh", return_value=(127, "")), \
             mock.patch.object(oc.shutil, "which", return_value=None):
            st = oc.status()
        self.assertIsNone(st["wifi"])
        self.assertIsNone(st["bluetooth"])
        self.assertIsNone(st["dark"])
        self.assertFalse(st["dnd"])
        self.assertFalse(st["nightlight"])

    def test_toggle_command(self):
        calls = []

        def fake(cmd, timeout=10):
            calls.append(cmd)
            if cmd[:3] == ["nmcli", "radio", "wifi"] and len(cmd) == 3:
                return 0, "enabled"
            return 0, ""
        with mock.patch.object(oc, "sh", side_effect=fake):
            self.assertEqual(oc.main(["wifi", "toggle"]), 0)
        self.assertIn(["nmcli", "radio", "wifi", "off"], calls)

    def test_unavailable_setting_fails_cleanly(self):
        with mock.patch.object(oc, "sh", return_value=(127, "")):
            self.assertEqual(oc.main(["wifi", "on"]), 1)
        self.assertEqual(oc.main(["nonsense", "on"]), 2)

    def test_security_fixes_switch(self):
        conf = Path(self.home) / "autopilot.conf"
        with mock.patch.object(oc, "AUTOPILOT_CONF", conf), \
             mock.patch.object(oc.shutil, "which", return_value="/usr/bin/orchard-autopilot"):
            self.assertTrue(oc.security_get())          # on by default, no file yet
            conf.write_text("NOTIFY=yes\nSECURITY_AUTO=no\n")
            self.assertFalse(oc.security_get())
            calls = []
            with mock.patch.object(oc, "sh", side_effect=lambda c, timeout=10: (calls.append(c), (0, ""))[1]):
                self.assertEqual(oc.main(["security", "on"]), 0)
            self.assertEqual(calls, [["pkexec", "orchard-autopilot", "security-auto", "on"]])

    def test_power_mode_cycles(self):
        state = {"now": "balanced"}

        def fake(cmd, timeout=10):
            if cmd == ["powerprofilesctl", "list"]:
                return 0, "  performance:\n    Driver: amd_pmf\n\n* balanced:\n    Driver: amd_pmf\n\n  power-saver:\n"
            if cmd == ["powerprofilesctl", "get"]:
                return 0, state["now"]
            if cmd[:2] == ["powerprofilesctl", "set"]:
                state["now"] = cmd[2]
                return 0, ""
            return 127, ""
        with mock.patch.object(oc, "sh", side_effect=fake):
            self.assertEqual(oc.power_profiles(), ["power-saver", "balanced", "performance"])
            self.assertEqual(oc.main(["power", "next"]), 0)
            self.assertEqual(state["now"], "performance")
            self.assertEqual(oc.main(["power", "next"]), 0)
            self.assertEqual(state["now"], "power-saver")
            self.assertEqual(oc.main(["power", "turbo"]), 2)
        with mock.patch.object(oc, "sh", return_value=(127, "")):
            self.assertIsNone(oc.choice_status()["power"])
            self.assertEqual(oc.main(["power", "next"]), 1)

    def test_typing_switches_to_sinhala(self):
        calls = []

        def fake(cmd, timeout=10):
            calls.append(cmd)
            if cmd[:2] == ["gsettings", "get"]:
                return 0, "['xkb:us::eng', 'm17n:si:wijesekera', 'm17n:ta:lk-renganathan']"
            if cmd == ["ibus", "engine"]:
                return 0, "xkb:us::eng"
            return 0, ""
        with mock.patch.object(oc, "sh", side_effect=fake), \
             mock.patch.object(oc.shutil, "which", return_value="/usr/bin/ibus"):
            self.assertEqual(oc.main(["typing", "next"]), 0)
            self.assertIn(["ibus", "engine", "m17n:si:wijesekera"], calls)
            self.assertEqual(oc.CHOICES["typing"][5]("m17n:ta:lk-renganathan"), "Tamil (Sri Lanka)")

    def test_ibus_does_not_take_spotlight_shortcut(self):
        dconf = (OVERLAY / "etc/dconf/db/local.d/00-orchard").read_text()
        self.assertIn("triggers=['<Super>i']", dconf)
        self.assertIn("m17n:si:wijesekera", dconf)
        self.assertIn("m17n:ta:lk-renganathan", dconf)
        setup = (OVERLAY / "usr/bin/orchard-session-setup").read_text()
        self.assertIn("k '<Super>space' orchard-spotlight", setup)

    def test_screen_reader_starts_at_login(self):
        auto = Path(self.home) / "autostart"
        with mock.patch.object(oc, "AUTOSTART", auto), \
             mock.patch.object(oc.shutil, "which", return_value="/usr/bin/orca"), \
             mock.patch.object(oc, "sh", return_value=(1, "")), \
             mock.patch.object(oc.subprocess, "Popen") as popen:
            self.assertFalse(oc.screenreader_get())
            self.assertEqual(oc.main(["screenreader", "on"]), 0)
            self.assertTrue((auto / "orchard-screenreader.desktop").exists())
            popen.assert_called()
            self.assertTrue(oc.screenreader_get())
            self.assertEqual(oc.main(["screenreader", "off"]), 0)
            self.assertFalse((auto / "orchard-screenreader.desktop").exists())

    def test_installer_passwords_need_eight_characters(self):
        users = (OVERLAY / "etc/calamares/modules/users.conf").read_text()
        self.assertIn("minLength: 8", users)
        self.assertIn("allowWeakPasswords: false", users)
        self.assertIn("minlen = 8", (OVERLAY / "etc/security/pwquality.conf.d/50-orchard.conf").read_text())

    def test_night_light_remembers_and_restores(self):
        calls = []

        def fake(cmd, timeout=10):
            calls.append(cmd)
            if cmd == ["xrandr", "--query"]:
                return 0, "Virtual-1 connected primary 1280x800+0+0\nVirtual-2 disconnected"
            return 0, ""
        with mock.patch.object(oc, "sh", side_effect=fake):
            self.assertEqual(oc.main(["nightlight", "on"]), 0)
            self.assertTrue(oc.nightlight_get())
            self.assertIn(["xrandr", "--output", "Virtual-1", "--gamma", oc.NIGHT_GAMMA], calls)
            calls.clear()
            self.assertEqual(oc.main(["restore"]), 0)
            self.assertIn(["xrandr", "--output", "Virtual-1", "--gamma", oc.NIGHT_GAMMA], calls)
            self.assertEqual(oc.main(["nightlight", "off"]), 0)
            self.assertFalse(oc.nightlight_get())
            self.assertIn(["xrandr", "--output", "Virtual-1", "--gamma", "1:1:1"], calls)

    def test_larger_text_uses_dpi(self):
        calls = []

        def fake(cmd, timeout=10):
            calls.append(cmd)
            if cmd[:5] == ["xfconf-query", "-c", "xsettings", "-p", "/Xft/DPI"] and len(cmd) == 5:
                return 0, "96"
            return 0, ""
        with mock.patch.object(oc, "sh", side_effect=fake):
            self.assertFalse(oc.largetext_get())
            self.assertEqual(oc.main(["largetext", "toggle"]), 0)
        self.assertIn(["xfconf-query", "-c", "xsettings", "-p", "/Xft/DPI", "--create", "-t", "int", "-s", "120"], calls)

    def test_dnd_reads_notifyd(self):
        with mock.patch.object(oc, "sh", return_value=(0, "true")):
            self.assertTrue(oc.dnd_get())


def desktop(path):
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    cp.read(path)
    return cp["Desktop Entry"]


class DesktopFiles(unittest.TestCase):
    APPS = OVERLAY / "usr" / "share" / "applications"

    def test_every_orchard_launcher_runs_a_shipped_command(self):
        for f in sorted(self.APPS.glob("orchard-*.desktop")):
            exe = desktop(f)["Exec"].split()[0]
            if exe.startswith("orchard-"):
                self.assertTrue((OVERLAY / "usr" / "bin" / exe).exists(), f"{f.name}: {exe} missing")

    def test_new_tools_have_launchers_and_icons(self):
        self.assertEqual(desktop(self.APPS / "orchard-control.desktop")["Exec"], "orchard-control")
        self.assertEqual(desktop(self.APPS / "orchard-shortcuts.desktop")["Exec"], "orchard-shortcuts")
        self.assertTrue((ROOT / "branding" / "icons" / "orchard-control.svg").exists())
        for name in ("orchard-control", "orchard-shortcuts"):
            self.assertTrue(os.access(OVERLAY / "usr" / "bin" / name, os.X_OK), name)

    def test_panel_has_control_centre_and_skel_launcher(self):
        tree = ET.parse(OVERLAY / "etc" / "xdg" / "xfce4" / "panel" / "default.xml")
        ids = [v.get("value") for v in tree.find("./property[@name='panels']/property[@name='panel-1']"
                                                 "/property[@name='plugin-ids']")]
        plugins = {p.get("name"): p for p in tree.find("./property[@name='plugins']")}
        for i in ids:
            self.assertIn(f"plugin-{i}", plugins, f"plugin-{i} listed but not defined")
            if plugins[f"plugin-{i}"].get("value") == "launcher":
                item = plugins[f"plugin-{i}"].find("./property[@name='items']/value").get("value")
                self.assertTrue((OVERLAY / "etc" / "skel" / ".config" / "xfce4" / "panel" / f"launcher-{i}" / item).exists(),
                                f"launcher-{i}/{item} missing from skel")
        self.assertLess(ids.index("7"), ids.index("11"))   # Spotlight, then Control Centre
        self.assertLess(ids.index("11"), ids.index("8"))   # then notifications

    def test_install_dock_item_is_removed_after_install(self):
        items = [p.name for p in (OVERLAY / "etc" / "skel" / ".config" / "plank" / "dock1" / "launchers").glob("*install*")]
        self.assertTrue(items)
        removelive = (OVERLAY / "etc" / "calamares" / "modules" / "shellprocess-removelive.conf").read_text()
        installer = (OVERLAY / "usr" / "bin" / "orchard-install").read_text()
        import fnmatch
        for name in items:
            self.assertTrue(fnmatch.fnmatch(name, "*install.dockitem"), name)
        self.assertIn("'*install.dockitem'", removelive)
        self.assertIn("'*install.dockitem'", installer)

    def test_session_binds_new_shortcuts(self):
        setup = (OVERLAY / "usr" / "bin" / "orchard-session-setup").read_text()
        self.assertIn("k '<Super>s' orchard-control", setup)
        self.assertIn("k '<Super>slash' orchard-shortcuts", setup)
        self.assertIn("orchard-control restore", setup)
        self.assertIn("/general/unredirect_overlays --create -t bool -s false", setup)
        self.assertIn("show-trash --create -t bool -s false", setup)

    def test_find_files_box_has_its_own_hint(self):
        find = (OVERLAY / "usr" / "lib" / "orchard" / "orchard_find.py").read_text()
        self.assertIn("Describe a file", find)
        self.assertNotIn('"-lines"', find)   # removed in rofi 1.7

    def test_stock_picom_autostart_removed(self):
        # orchard-desktop moves picom's own autostart file aside with dpkg-divert.
        build = (ROOT / "packaging" / "build-debs.py").read_text()
        self.assertIn('"etc/xdg/autostart/picom.desktop"', build)

    def test_compositor_never_restarts_the_panel(self):
        # "xfce4-panel -r" at login, before the panel is on D-Bus, removed the menu bar.
        comp = (OVERLAY / "usr" / "bin" / "orchard-compositor").read_text()
        code = "\n".join(l for l in comp.splitlines() if not l.strip().startswith("#"))
        self.assertNotIn("xfce4-panel -r", code)

    def test_appearance_restarts_only_a_running_panel(self):
        app = (OVERLAY / "usr" / "bin" / "orchard-appearance").read_text()
        self.assertIn("org.xfce.Panel.Terminate boolean:true", app)
        # "xfce4-panel -r" pops up an error box when it races another restart.
        for script in (p for p in (OVERLAY / "usr" / "bin").iterdir() if p.is_file()):
            code = "\n".join(l for l in script.read_text(errors="ignore").splitlines()
                            if not l.strip().startswith("#"))
            self.assertNotIn("xfce4-panel -r", code, script.name)
        self.assertIn("NameHasOwner string:org.xfce.Panel", app)
        setup = (OVERLAY / "usr" / "bin" / "orchard-session-setup").read_text()
        self.assertIn("pgrep -x xfce4-panel >/dev/null || setsid xfce4-panel", setup)

    def test_xfwm4_composites_from_the_start(self):
        hook = (OVERLAY / "usr" / "lib" / "orchard" / "setup" / "desktop-defaults").read_text()
        self.assertIn('("/general/use_compositing", "bool", "true")', hook)
        self.assertIn('("/general/unredirect_overlays", "bool", "false")', hook)

    def test_installer_sidebar_is_light(self):
        brand = next((OVERLAY / "etc" / "calamares" / "branding").glob("*/branding.desc")).read_text()
        self.assertIn('SidebarBackground:        "#EDEFF3"', brand)


class LaunchpadBackground(unittest.TestCase):
    """Launchpad draws the blurred wallpaper itself instead of rofi's see-through
    mode, which showed a flat dark sheet in VMs without 3D acceleration."""

    def test_launcher_passes_the_picture_to_rofi(self):
        lp = (OVERLAY / "usr" / "bin" / "orchard-launchpad").read_text()
        self.assertIn("orchard_launchpad_bg.py", lp)
        self.assertIn('background-image: url(\\"$pic\\", both)', lp)
        # The tint moves to mainbox, so the picture shows through it.
        self.assertIn("mainbox { background-color: @bg;", lp)
        rasi = (OVERLAY / "usr" / "share" / "orchard" / "rofi" / "launchpad.rasi").read_text()
        self.assertIn("bg:     #10141CB0;", rasi)

    def test_picture_is_made_cached_and_tidied(self):
        try:
            import gi
            gi.require_version("GdkPixbuf", "2.0")
            from gi.repository import GdkPixbuf
        except (ImportError, ValueError):
            self.skipTest("GdkPixbuf not installed")
        import orchard_launchpad_bg as lb
        with tempfile.TemporaryDirectory() as tmp:
            wall = Path(tmp) / "wall.png"
            pix = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 64, 40)
            pix.fill(0x3080C0FF)  # a blue the blur must keep, in RGB order
            pix.savev(str(wall), "png", [], [])
            with mock.patch.object(lb, "CACHE", Path(tmp) / "cache"), \
                    mock.patch.object(lb, "rofi_visual_is_bgr", return_value=False), \
                    mock.patch.object(lb, "wallpaper", return_value=str(wall)):
                out = []
                with mock.patch("builtins.print", side_effect=lambda *a, **k: out.append(a[0])):
                    self.assertEqual(lb.main(["--size", "320x200"]), 0)
                    self.assertEqual(lb.main(["--size", "320x200"]), 0)  # cached
                self.assertEqual(out[0], out[1])
                made = GdkPixbuf.Pixbuf.new_from_file(str(out[0]))
                self.assertEqual((made.get_width(), made.get_height()), (320, 200))
                r, g, b = made.get_pixels()[(100 * made.get_rowstride()) + 160 * made.get_n_channels():][:3]
                self.assertEqual((r, g, b), (0x30, 0x80, 0xC0))
                with mock.patch("builtins.print"):
                    for i in range(lb.KEEP + 3):
                        lb.main(["--size", f"{100 + i}x80"])
                self.assertLessEqual(len(list((Path(tmp) / "cache").glob("bg-*.png"))), lb.KEEP)

    def test_picture_is_swapped_for_a_bgr_visual(self):
        try:
            import gi
            gi.require_version("GdkPixbuf", "2.0")
            from gi.repository import GdkPixbuf
        except (ImportError, ValueError):
            self.skipTest("GdkPixbuf not installed")
        import orchard_launchpad_bg as lb
        with tempfile.TemporaryDirectory() as tmp:
            wall = Path(tmp) / "wall.png"
            pix = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 50, 30)
            pix.fill(0x3080C0FF)
            pix.savev(str(wall), "png", [], [])
            dest = Path(tmp) / "out.png"
            lb.render(str(wall), 101, 61, dest, bgr=True)
            made = GdkPixbuf.Pixbuf.new_from_file(str(dest))
            self.assertFalse(made.get_has_alpha())
            px = made.get_pixels()[30 * made.get_rowstride() + 50 * 3:][:3]
            self.assertEqual(tuple(px), (0xC0, 0x80, 0x30))
            self.assertNotEqual(lb.cache_path(str(wall), 10, 10, bgr=True), lb.cache_path(str(wall), 10, 10))

    def test_finds_the_visual_rofi_uses(self):
        import orchard_launchpad_bg as lb

        def visual(vid, depth, red):
            return (f"  visual:\n    visual id:    {vid}\n    class:    TrueColor\n    depth:    {depth} planes\n"
                    f"    available colormap entries:    256 per subfield\n"
                    f"    red, green, blue masks:    {red}, 0xff00, {'0xff' if red != '0xff' else '0xff0000'}\n"
                    f"    significant bits in color specification:    8 bits\n")
        head = "screen #0:\n  dimensions:    1280x800 pixels\n  number of visuals:    4\n"
        # Software OpenGL lists extra 32-bit visuals in blue-green-red order last: rofi takes the last one.
        glx = head + visual("0x21", 24, "0xff0000") + visual("0x40", 32, "0xff0000") + visual("0x21d", 32, "0xff")
        self.assertTrue(lb.rofi_visual_is_bgr(glx))
        plain = head + visual("0x21", 24, "0xff0000") + visual("0x40", 32, "0xff0000")
        self.assertFalse(lb.rofi_visual_is_bgr(plain))
        self.assertFalse(lb.rofi_visual_is_bgr(""))

    def test_no_wallpaper_means_no_picture(self):
        import orchard_launchpad_bg as lb
        with mock.patch.object(lb, "wallpaper", return_value=None):
            self.assertEqual(lb.main([]), 1)

    def test_wallpaper_read_from_xfdesktop(self):
        import orchard_launchpad_bg as lb
        with tempfile.NamedTemporaryFile(suffix=".png") as f:
            listing = (f"/backdrop/screen0/monitorVirtual-1/workspace0/image-style  5\n"
                       f"/backdrop/screen0/monitorVirtual-1/workspace0/last-image   {f.name}\n")
            run = mock.Mock(return_value=mock.Mock(stdout=listing))
            with mock.patch.object(lb.subprocess, "run", run):
                self.assertEqual(lb.wallpaper(), f.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
