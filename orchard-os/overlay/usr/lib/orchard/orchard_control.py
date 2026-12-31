#!/usr/bin/env python3
"""Orchard Control Centre: quick settings in one small panel.

Like Control Centre on macOS, Quick Settings on Windows 11 and GNOME, or the
COSMIC and elementary panel menus: the switches people reach for every day,
one click from the menu bar (or Super+S), without opening System Settings.

  orchard-control                 open the panel (toggles it when already open)
  orchard-control status [--json] print every setting
  orchard-control SETTING on|off|toggle
      SETTING is one of: wifi, bluetooth, dark, dnd, nightlight,
      transparency, largetext, screenreader, keyboard (on-screen keyboard),
      security (security fixes install by themselves)
  orchard-control power [next|balanced|power-saver|performance]
  orchard-control typing [next|ENGINE]   typing language (English, Sinhala, Tamil)

The command line works without a display for the settings that do not
need one, so the panel and the tests share the same code.
"""
import gettext
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Translations: /usr/share/locale/<language>/LC_MESSAGES/orchard.mo. Labels below are marked with N_()
# and translated where the window shows them, so `orchard-control status` stays in English for scripts.
_ = gettext.translation("orchard", localedir=os.environ.get("ORCHARD_LOCALEDIR", "/usr/share/locale"),
                        fallback=True).gettext


def N_(text):
    return text

STATE = Path.home() / ".config" / "orchard"
NIGHT = STATE / "night-light"
LARGE_DPI, NORMAL_DPI = 120, 96

# Night light: warm the screen through the X gamma ramp (no extra daemon).
NIGHT_GAMMA = "1.0:0.82:0.64"


def sh(cmd, timeout=10):
    """Run a command, return (exit code, stdout). Missing commands give 127."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return 127, ""


def xfconf_get(channel, prop):
    rc, out = sh(["xfconf-query", "-c", channel, "-p", prop])
    return out if rc == 0 else None


def xfconf_set(channel, prop, kind, value):
    return sh(["xfconf-query", "-c", channel, "-p", prop, "--create", "-t", kind, "-s", str(value)])[0] == 0


# ---- Settings: each has get() -> bool|None (None = not available) and set(bool) ----

def wifi_get():
    rc, out = sh(["nmcli", "radio", "wifi"])
    return None if rc else out == "enabled"


def wifi_set(on):
    return sh(["nmcli", "radio", "wifi", "on" if on else "off"])[0] == 0


def bluetooth_get():
    if not shutil.which("bluetoothctl"):
        return None
    rc, out = sh(["bluetoothctl", "show"], timeout=5)
    if rc or "Controller" not in out:
        return None  # no adapter
    return bool(re.search(r"Powered:\s*yes", out))


def bluetooth_set(on):
    return sh(["bluetoothctl", "power", "on" if on else "off"], timeout=8)[0] == 0


def dark_get():
    theme = xfconf_get("xsettings", "/Net/ThemeName")
    return None if theme is None else "dark" in theme.lower()


def dark_set(on):
    return sh(["orchard-appearance", "dark" if on else "light"], timeout=60)[0] == 0


def dnd_get():
    v = xfconf_get("xfce4-notifyd", "/do-not-disturb")
    return v == "true" if v is not None else False


def dnd_set(on):
    return xfconf_set("xfce4-notifyd", "/do-not-disturb", "bool", "true" if on else "false")


def outputs():
    rc, out = sh(["xrandr", "--query"])
    return [line.split()[0] for line in out.splitlines() if " connected" in line] if rc == 0 else []


def nightlight_get():
    return NIGHT.exists()


def nightlight_set(on, apply_only=False):
    STATE.mkdir(parents=True, exist_ok=True)
    if not apply_only:
        if on:
            NIGHT.touch()
        else:
            NIGHT.unlink(missing_ok=True)
    ok = True
    for out in outputs():
        ok &= sh(["xrandr", "--output", out, "--gamma", NIGHT_GAMMA if on else "1:1:1"])[0] == 0
    return ok


def transparency_get():
    """True when 'Reduce transparency' is on."""
    return (STATE / "reduce-transparency").exists()


def transparency_set(on):
    return sh(["orchard-appearance", "transparency", "off" if on else "on"], timeout=60)[0] == 0


def largetext_get():
    v = xfconf_get("xsettings", "/Xft/DPI")
    try:
        return int(v) >= LARGE_DPI
    except (TypeError, ValueError):
        return False


def largetext_set(on):
    return xfconf_set("xsettings", "/Xft/DPI", "int", LARGE_DPI if on else NORMAL_DPI)


AUTOSTART = Path.home() / ".config" / "autostart"


def _autostart(name, command, on):
    """Start an accessibility helper at every login (or stop doing so)."""
    f = AUTOSTART / f"orchard-{name}.desktop"
    if on:
        AUTOSTART.mkdir(parents=True, exist_ok=True)
        f.write_text(f"[Desktop Entry]\nType=Application\nName=Orchard {name}\nExec={command}\n"
                     "NoDisplay=true\nX-GNOME-Autostart-enabled=true\n")
    else:
        f.unlink(missing_ok=True)


def _running(proc):
    return sh(["pgrep", "-x", proc])[0] == 0


def screenreader_get():
    if not shutil.which("orca"):
        return None
    return (AUTOSTART / "orchard-screenreader.desktop").exists() or _running("orca")


def screenreader_set(on):
    _autostart("screenreader", "orca --replace", on)
    if on:
        # Apps only talk to the screen reader when assistive technologies are on.
        xfconf_set("xfce4-session", "/general/StartAssistiveTechnologies", "bool", "true")
        subprocess.Popen(["orca", "--replace"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    sh(["orca", "--quit"])
    sh(["pkill", "-x", "orca"])
    return True


def keyboard_get():
    if not shutil.which("onboard"):
        return None
    return (AUTOSTART / "orchard-keyboard.desktop").exists() or _running("onboard")


def keyboard_set(on):
    _autostart("keyboard", "onboard", on)
    if on:
        subprocess.Popen(["onboard"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    sh(["pkill", "-x", "onboard"])
    return True


# ---- Settings with more than two values: get() -> str|None, set(value), next() ----

POWER_LABELS = {"power-saver": N_("Power saver"), "balanced": N_("Balanced"), "performance": N_("Performance")}


def power_profiles():
    rc, out = sh(["powerprofilesctl", "list"])
    if rc:
        return []
    found = re.findall(r"^\*?\s*(power-saver|balanced|performance):", out, re.M)
    return [p for p in POWER_LABELS if p in found]


def power_get():
    rc, out = sh(["powerprofilesctl", "get"])
    return out if rc == 0 and out in POWER_LABELS else None


def power_set(value):
    return sh(["powerprofilesctl", "set", value])[0] == 0


TYPING_LABELS = {"xkb:us::eng": N_("English"), "m17n:si:wijesekera": N_("Sinhala (Wijesekara)"),
                 "m17n:si:singlish": N_("Sinhala (Singlish)"), "m17n:ta:lk-renganathan": N_("Tamil (Sri Lanka)"),
                 "m17n:ta:tamil99": N_("Tamil 99")}


def typing_engines():
    rc, out = sh(["gsettings", "get", "org.freedesktop.ibus.general", "preload-engines"])
    found = re.findall(r"'([^']+)'", out) if rc == 0 else []
    return found or (list(TYPING_LABELS) if shutil.which("ibus") else [])


def typing_get():
    if not shutil.which("ibus"):
        return None
    rc, out = sh(["ibus", "engine"])
    return out if rc == 0 and out else None


def typing_set(value):
    return sh(["ibus", "engine", value])[0] == 0


def _next(values, current):
    if not values:
        return None
    return values[(values.index(current) + 1) % len(values)] if current in values else values[0]


CHOICES = {
    # key: (label, icon, get, set, values, label_of)
    "power": (N_("Power mode"), "power-profile-balanced-symbolic", power_get, power_set, power_profiles,
              lambda v: POWER_LABELS.get(v, v)),
    "typing": (N_("Typing"), "input-keyboard-symbolic", typing_get, typing_set, typing_engines,
               lambda v: TYPING_LABELS.get(v, v.split(":")[-1])),
}


AUTOPILOT_CONF = Path("/etc/orchard/autopilot.conf")


def security_get():
    """True when Autopilot installs security fixes by itself (the default)."""
    if not shutil.which("orchard-autopilot"):
        return None
    try:
        found = re.findall(r'^\s*SECURITY_AUTO\s*=\s*"?(\w+)', AUTOPILOT_CONF.read_text(), re.M)
    except OSError:
        found = []
    return (found[-1] if found else "yes") == "yes"


def security_set(on):
    # A system setting: pkexec asks for the administrator password.
    return sh(["pkexec", "orchard-autopilot", "security-auto", "on" if on else "off"], timeout=120)[0] == 0


SETTINGS = {
    # key: (label, icon, get, set)
    "wifi": (N_("Wi-Fi"), "network-wireless-symbolic", wifi_get, wifi_set),
    "bluetooth": (N_("Bluetooth"), "bluetooth-active-symbolic", bluetooth_get, bluetooth_set),
    "dark": (N_("Dark mode"), "weather-clear-night-symbolic", dark_get, dark_set),
    "dnd": (N_("Do not disturb"), "notifications-disabled-symbolic", dnd_get, dnd_set),
    "nightlight": (N_("Night light"), "night-light-symbolic", nightlight_get, nightlight_set),
    "transparency": (N_("Reduce transparency"), "view-reveal-symbolic", transparency_get, transparency_set),
    "largetext": (N_("Larger text"), "format-text-larger-symbolic", largetext_get, largetext_set),
    "screenreader": (N_("Screen reader"), "preferences-desktop-accessibility-symbolic", screenreader_get,
                     screenreader_set),
    "keyboard": (N_("On-screen keyboard"), "input-keyboard-symbolic", keyboard_get, keyboard_set),
    "security": (N_("Security fixes"), "security-high-symbolic", security_get, security_set),
}


def status():
    return {k: v[2]() for k, v in SETTINGS.items()}


def choice_status():
    return {k: v[2]() for k, v in CHOICES.items()}


# ---- Volume and brightness ----

def volume_get():
    rc, out = sh(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
    m = re.search(r"(\d+)%", out)
    return int(m.group(1)) if rc == 0 and m else None


def volume_set(pct):
    sh(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"])
    return sh(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{int(pct)}%"])[0] == 0


def brightness_device():
    base = Path("/sys/class/backlight")
    devs = sorted(base.iterdir()) if base.is_dir() else []
    return devs[0] if devs else None


def brightness_get():
    dev = brightness_device()
    if not dev:
        return None
    try:
        cur = int((dev / "brightness").read_text())
        top = int((dev / "max_brightness").read_text())
        return round(100 * cur / top) if top else None
    except (OSError, ValueError):
        return None


def brightness_set(pct):
    dev = brightness_device()
    if not dev:
        return False
    top = int((dev / "max_brightness").read_text())
    return sh(["pkexec", "xfpm-power-backlight-helper", "--set-brightness",
               str(max(1, round(top * pct / 100)))])[0] == 0


# ---- The panel ----

CSS = b"""
.oc-window { background-color: @theme_bg_color; border-radius: 16px;
             border: 1px solid alpha(@theme_fg_color, 0.12); }
.oc-tile { border-radius: 14px; padding: 10px 12px; min-height: 40px;
           background-image: none; background-color: alpha(@theme_fg_color, 0.07);
           border: none; box-shadow: none; }
.oc-tile:hover { background-color: alpha(@theme_fg_color, 0.12); }
.oc-tile.on { background-color: @theme_selected_bg_color; color: @theme_selected_fg_color; }
.oc-tile.on label, .oc-tile.on image { color: @theme_selected_fg_color; }
.oc-tile.off-na { opacity: 0.45; }
.oc-title { font-weight: 700; }
.oc-sub { font-size: 11px; opacity: 0.75; }
.oc-card { border-radius: 14px; padding: 10px 14px; background-color: alpha(@theme_fg_color, 0.05); }
.oc-round { border-radius: 999px; padding: 8px; min-width: 20px; min-height: 20px; }
"""


def gui():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    class Panel(Gtk.Window):
        def __init__(self):
            super().__init__(type=Gtk.WindowType.TOPLEVEL, title=_("Control Centre"))
            self.set_wmclass("orchard-control", "Orchard Control")
            self.set_decorated(False)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            self.set_keep_above(True)
            self.set_resizable(False)
            self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
            self.set_icon_name("preferences-system")
            prov = Gtk.CssProvider()
            prov.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov,
                                                     Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self.get_style_context().add_class("oc-window")
            self.connect("key-press-event", self._key)
            self.connect("focus-out-event", self._focus_out)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=14)
            self.add(box)
            grid = Gtk.Grid(column_spacing=10, row_spacing=10, column_homogeneous=True)
            box.pack_start(grid, False, False, 0)
            self.tiles = {}
            keys = list(SETTINGS) + list(CHOICES)
            cols = 3 if len(keys) > 8 else 2   # stays short enough for a 768-pixel screen
            for i, key in enumerate(keys):
                label, icon = (SETTINGS.get(key) or CHOICES[key])[:2]
                tile = self._tile(key, _(label), icon)
                grid.attach(tile, i % cols, i // cols, 1, 1)
            self.refresh()

            for name, icon, get, setter in ((_("Sound"), "audio-volume-high-symbolic", volume_get, volume_set),
                                            (_("Display"), "display-brightness-symbolic", brightness_get, brightness_set)):
                value = get()
                if value is None:
                    continue
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                card.get_style_context().add_class("oc-card")
                title = Gtk.Label(label=name, xalign=0)
                title.get_style_context().add_class("oc-title")
                row = Gtk.Box(spacing=8)
                row.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU), False, False, 0)
                scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 5)
                scale.set_draw_value(False)
                scale.set_value(min(100, value))
                scale.connect("value-changed", lambda s, f=setter: f(s.get_value()))
                scale.get_accessible().set_name(_("{} level").format(name))
                row.pack_start(scale, True, True, 0)
                card.pack_start(title, False, False, 0)
                card.pack_start(row, False, False, 0)
                box.pack_start(card, False, False, 0)

            actions = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
            for icon, tip, cmd in (("applets-screenshooter-symbolic", _("Screenshot"), ["xfce4-screenshooter"]),
                                   ("preferences-system-symbolic", _("All settings"), ["xfce4-settings-manager"]),
                                   ("input-keyboard-symbolic", _("Keyboard shortcuts"), ["orchard-shortcuts"]),
                                   ("system-lock-screen-symbolic", _("Lock screen"), ["xflock4"]),
                                   ("system-shutdown-symbolic", _("Power off, restart or log out"), ["xfce4-session-logout"])):
                b = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
                b.set_tooltip_text(tip)
                b.get_accessible().set_name(tip)
                b.get_style_context().add_class("oc-round")
                b.connect("clicked", self._launch, cmd)
                actions.pack_start(b, False, False, 0)
            box.pack_start(actions, False, False, 0)
            self.show_all()
            self._place()
            GLib.timeout_add_seconds(3, lambda: (self.refresh(), True)[1])

        def _tile(self, key, label, icon):
            b = Gtk.Button()
            b.get_style_context().add_class("oc-tile")
            inner = Gtk.Box(spacing=10)
            inner.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.LARGE_TOOLBAR), False, False, 0)
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
            t = Gtk.Label(label=label, xalign=0)
            t.get_style_context().add_class("oc-title")
            sub = Gtk.Label(xalign=0)
            sub.get_style_context().add_class("oc-sub")
            texts.pack_start(t, False, False, 0)
            texts.pack_start(sub, False, False, 0)
            inner.pack_start(texts, True, True, 0)
            b.add(inner)
            b.connect("clicked", self._toggle, key)
            self.tiles[key] = (b, sub, label)
            return b

        def refresh(self):
            for key, value in choice_status().items():
                b, sub, label = self.tiles[key]
                ctx = b.get_style_context()
                ctx.remove_class("off-na")
                if value is None:
                    sub.set_text(_("Not available"))
                    ctx.add_class("off-na")
                    b.set_sensitive(False)
                else:
                    sub.set_text(_(CHOICES[key][5](value)))
                    ctx.remove_class("on")
                    if value not in ("balanced", "xkb:us::eng"):   # highlighted when not the usual
                        ctx.add_class("on")
                b.get_accessible().set_name(f"{label}: {sub.get_text()}")
            for key, value in status().items():
                b, sub, label = self.tiles[key]
                ctx = b.get_style_context()
                ctx.remove_class("on")
                ctx.remove_class("off-na")
                if value is None:
                    sub.set_text(_("Not available"))
                    ctx.add_class("off-na")
                    b.set_sensitive(False)
                else:
                    sub.set_text(_("On") if value else _("Off"))
                    if value:
                        ctx.add_class("on")
                b.get_accessible().set_name(f"{label}: {sub.get_text()}")
            return False

        def _toggle(self, _b, key):
            if key in CHOICES:
                choose(key, "next")
                GLib.timeout_add(400, self.refresh)
                return
            get, setter = SETTINGS[key][2], SETTINGS[key][3]
            current = get()
            if current is None:
                return
            setter(not current)
            GLib.timeout_add(400, self.refresh)

        def _launch(self, _b, cmd):
            try:
                subprocess.Popen(cmd, start_new_session=True)
            except FileNotFoundError:
                pass
            Gtk.main_quit()

        def _key(self, _w, ev):
            if ev.keyval == Gdk.KEY_Escape:
                Gtk.main_quit()

        def _focus_out(self, *_):
            GLib.timeout_add(150, self._maybe_close)

        def _maybe_close(self):
            if not self.is_active():
                Gtk.main_quit()
            return False

        def _place(self):
            """Top right, under the menu bar, on the monitor with the pointer."""
            display = Gdk.Display.get_default()
            seat = display.get_default_seat()
            _s, x, y = seat.get_pointer().get_position()
            mon = display.get_monitor_at_point(x, y) or display.get_primary_monitor()
            geo = mon.get_workarea() if mon else Gdk.Rectangle()
            w, _h = self.get_size()
            self.move(geo.x + geo.width - w - 10, geo.y + 8)

    # One panel at a time: a second call closes the open one (menu bar button toggles).
    lock = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "orchard-control.pid"
    try:
        old = int(lock.read_text())
        os.kill(old, 0)
        os.kill(old, 15)
        return 0
    except (OSError, ValueError):
        pass
    lock.write_text(str(os.getpid()))
    try:
        Panel()
        Gtk.main()
    finally:
        lock.unlink(missing_ok=True)
    return 0


def choose(key, want):
    """Set a multi-value setting; want is a value or 'next'."""
    _label, _icon, get, setter, values, _name = CHOICES[key]
    current = get()
    if current is None:
        return None
    options = values()
    if want == "next":
        want = _next(options, current)
    if want not in options:
        return False
    return setter(want)


def main(argv):
    if not argv:
        return gui()
    if argv[0] in CHOICES:
        label, _icon, get, _setter, values, name = CHOICES[argv[0]]
        if len(argv) == 1:
            v = get()
            if v is None:
                print(f"{label}: not available")
                return 1
            print(f"{label}: {name(v)} ({v}); choices: {', '.join(values())}")
            return 0
        r = choose(argv[0], argv[1])
        if r is None:
            print(f"{label} is not available on this computer.", file=sys.stderr)
            return 1
        if r is False:
            print(f"{argv[1]} is not one of: {', '.join(values())}", file=sys.stderr)
            return 2
        return 0
    if argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "status":
        st = status()
        if "--json" in argv:
            print(json.dumps({**st, **choice_status()}))
        else:
            for k, v in st.items():
                print(f"{SETTINGS[k][0]:22s} {'n/a' if v is None else ('on' if v else 'off')}")
            for k, v in choice_status().items():
                print(f"{CHOICES[k][0]:22s} {'n/a' if v is None else CHOICES[k][5](v)}")
        return 0
    if argv[0] == "restore":
        # Called at login: put back the night light (xrandr forgets gamma).
        if nightlight_get():
            nightlight_set(True, apply_only=True)
        return 0
    if argv[0] in SETTINGS and len(argv) == 2 and argv[1] in ("on", "off", "toggle"):
        _label, _icon, get, setter = SETTINGS[argv[0]]
        current = get()
        if current is None:
            print(f"{SETTINGS[argv[0]][0]} is not available on this computer.", file=sys.stderr)
            return 1
        want = (not current) if argv[1] == "toggle" else argv[1] == "on"
        return 0 if setter(want) else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
