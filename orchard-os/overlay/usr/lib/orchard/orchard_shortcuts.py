#!/usr/bin/env python3
"""Orchard Shortcuts: every keyboard shortcut on one searchable sheet.

Like the shortcut overlays in COSMIC, GNOME and KDE: press Super+/ to see
what each key does. The list is read live from the keyboard settings, so a
shortcut the user changes shows up here too.

  orchard-shortcuts           open the sheet
  orchard-shortcuts --list    print the shortcuts (also used by the tests)
"""
import re
import subprocess
import sys

# Friendly names for the commands Orchard binds. Anything else is shown as its command.
COMMANDS = [
    ("Search", r"^orchard-spotlight", "Spotlight: find apps, files and settings"),
    ("Search", r"^orchard-launchpad", "Launchpad: all apps in a grid"),
    ("Search", r"^orchard-find", "Find files by describing them"),
    ("Orchard AI", r"^orchard-ai spotlight", "Ask Orchard AI"),
    ("Orchard AI", r"orchard-agent", "Orchard Agent in a terminal"),
    ("Orchard AI", r"^orchard-voice", "Voice assistant (push to talk)"),
    ("System", r"^orchard-control", "Control Centre: Wi-Fi, dark mode, do not disturb"),
    ("System", r"^orchard-shortcuts", "This list of shortcuts"),
    ("System", r"^xflock4", "Lock the screen"),
    ("System", r"gnome-system-monitor|xfce4-taskmanager", "Activity Monitor"),
    ("System", r"xfce4-session-logout", "Power off, restart or log out"),
    ("Apps", r"^thunar", "Files"),
    ("Apps", r"^xfce4-terminal", "Terminal"),
    ("Screenshots", r"xfce4-screenshooter -f", "Screenshot of the whole screen"),
    ("Screenshots", r"xfce4-screenshooter -r", "Screenshot of an area"),
    ("Screenshots", r"xfce4-screenshooter -w", "Screenshot of a window"),
    ("Screenshots", r"xfce4-screenshooter", "Screenshot"),
]
WINDOW_ACTIONS = {
    "tile_left_key": "Snap window to the left half",
    "tile_right_key": "Snap window to the right half",
    "tile_up_left_key": "Snap window to the top-left quarter",
    "tile_up_right_key": "Snap window to the top-right quarter",
    "tile_down_left_key": "Snap window to the bottom-left quarter",
    "tile_down_right_key": "Snap window to the bottom-right quarter",
    "maximize_window_key": "Maximise or restore window",
    "hide_window_key": "Minimise window",
    "close_window_key": "Close window",
    "cycle_windows_key": "Switch between windows",
    "show_desktop_key": "Show the desktop",
    "fullscreen_key": "Full screen",
    "move_window_key": "Move window",
    "resize_window_key": "Resize window",
}
GROUP_ORDER = ["Search", "Orchard AI", "Windows", "Apps", "Screenshots", "System", "Other"]
KEY_NAMES = {"Primary": "Ctrl", "Super": "Super", "Alt": "Alt", "Shift": "Shift", "space": "Space",
             "slash": "/", "Escape": "Esc", "Delete": "Delete", "Tab": "Tab", "Print": "Print Screen",
             "Left": "←", "Right": "→", "Up": "↑", "Down": "↓", "Return": "Enter"}


def pretty_key(accel):
    """'<Primary><Shift>3' -> 'Ctrl + Shift + 3'."""
    mods = re.findall(r"<(\w+)>", accel)
    key = re.sub(r"<\w+>", "", accel)
    parts = [KEY_NAMES.get(m, m) for m in mods]
    if key:
        parts.append(KEY_NAMES.get(key, key.upper() if len(key) == 1 else key))
    return " + ".join(parts)


def parse(xfconf_lines):
    """Turn `xfconf-query -lv` output into [(group, action, keys)], sorted for display."""
    rows = []
    for line in xfconf_lines.splitlines():
        m = re.match(r"^/(commands|xfwm4)/custom/(\S+)\s+(.*)$", line.strip())
        if not m or m.group(2) == "override":
            continue
        kind, accel, value = m.groups()
        value = value.strip()
        if kind == "xfwm4":
            if value not in WINDOW_ACTIONS:
                continue  # keep the sheet short: only well-known window actions
            rows.append(("Windows", WINDOW_ACTIONS[value], pretty_key(accel)))
            continue
        for group, pattern, label in COMMANDS:
            if re.search(pattern, value):
                rows.append((group, label, pretty_key(accel)))
                break
        else:
            rows.append(("Other", value, pretty_key(accel)))
    # Merge actions that have several keys ("Spotlight: Super + Space, Ctrl + Space").
    merged = {}
    for group, label, keys in rows:
        merged.setdefault((group, label), []).append(keys)
    out = [(g, label, keys) for (g, label), keys in merged.items()]
    out.sort(key=lambda r: (GROUP_ORDER.index(r[0]) if r[0] in GROUP_ORDER else 99, r[1]))
    return out


def load():
    try:
        r = subprocess.run(["xfconf-query", "-c", "xfce4-keyboard-shortcuts", "-lv"],
                           capture_output=True, text=True, timeout=10)
        return parse(r.stdout)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []


CSS = b"""
.os-group { font-weight: 800; font-size: 13px; opacity: 0.65; margin-top: 10px; }
.os-key { font-family: monospace; font-size: 12px; padding: 2px 8px; border-radius: 6px;
          background-color: alpha(@theme_fg_color, 0.08); }
.os-window { background-color: @theme_bg_color; }
"""


def gui():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, Gtk

    rows = load()
    win = Gtk.Window(title="Keyboard Shortcuts")
    win.set_icon_name("input-keyboard")
    win.get_style_context().add_class("os-window")
    prov = Gtk.CssProvider()
    prov.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    screen_h = Gdk.Screen.get_default().get_height()
    win.set_default_size(620, min(680, screen_h - 120))
    win.set_position(Gtk.WindowPosition.CENTER)
    win.connect("destroy", Gtk.main_quit)
    win.connect("key-press-event", lambda w, e: e.keyval == Gdk.KEY_Escape and w.destroy())

    header = Gtk.HeaderBar(title="Keyboard Shortcuts", show_close_button=True)
    edit = Gtk.Button(label="Change…")
    edit.set_tooltip_text("Open the keyboard settings to add or change shortcuts")
    edit.connect("clicked", lambda *_: subprocess.Popen(["xfce4-keyboard-settings"], start_new_session=True))
    header.pack_end(edit)
    win.set_titlebar(header)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=16)
    search = Gtk.SearchEntry(placeholder_text="Search shortcuts")
    box.pack_start(search, False, False, 0)
    listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    listbox.get_style_context().add_class("os-window")
    scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
    scroller.add(listbox)
    box.pack_start(scroller, True, True, 0)
    win.add(box)

    last = None
    for group, label, keys in rows:
        if group != last:
            g = Gtk.Label(label=group, xalign=0)
            g.get_style_context().add_class("os-group")
            r = Gtk.ListBoxRow(activatable=False, selectable=False)
            r.add(g)
            r.group = group
            r.text = group.lower()
            listbox.add(r)
            last = group
        row = Gtk.Box(spacing=12, margin_top=4, margin_bottom=4)
        row.pack_start(Gtk.Label(label=label, xalign=0, wrap=True), True, True, 0)
        keybox = Gtk.Box(spacing=6)
        for k in keys:
            kl = Gtk.Label(label=k)
            kl.get_style_context().add_class("os-key")
            keybox.pack_start(kl, False, False, 0)
        row.pack_end(keybox, False, False, 0)
        r = Gtk.ListBoxRow(activatable=False, selectable=False)
        r.add(row)
        r.group = None
        r.text = f"{group} {label} {' '.join(keys)}".lower()
        listbox.add(r)

    def flt(row):
        q = search.get_text().strip().lower()
        return not q or row.group is None and all(w in row.text for w in q.split())
    listbox.set_filter_func(flt)
    search.connect("search-changed", lambda *_: listbox.invalidate_filter())
    win.show_all()
    search.grab_focus()
    Gtk.main()
    return 0


def main(argv):
    if "--list" in argv:
        for group, label, keys in load():
            print(f"{group:12s} {label:52s} {', '.join(keys)}")
        return 0
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    return gui()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
