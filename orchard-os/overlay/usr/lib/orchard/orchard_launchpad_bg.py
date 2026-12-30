#!/usr/bin/env python3
"""Launchpad background: the desktop wallpaper, softly blurred, at screen size.

Launchpad (rofi) used to rely on "real" transparency to show the desktop
through its dimmed backdrop. rofi 1.7 picks the last 32-bit visual the X
server lists, and with software OpenGL (VMs without 3D acceleration) that is
one of Mesa's GLX visuals with no alpha channel. The compositor then draws the
window as solid, so Launchpad was a flat dark sheet. Drawing our own picture
behind the grid works with any visual, compositor or GPU, and matches macOS,
whose Launchpad sits over the blurred wallpaper rather than over open windows.

rofi draws a picture onto that alpha-less visual with red and blue swapped
(its pixel order is blue-green-red), so on such a screen the picture is saved
with the two swapped in advance and comes out right.

  orchard_launchpad_bg.py            print the path of the background PNG
  orchard_launchpad_bg.py --size WxH make it for this size (tests)

The picture is cached in ~/.cache/orchard/launchpad/ per wallpaper and size,
so only the first opening after a wallpaper or resolution change makes one.
Prints nothing and exits 1 when there is no wallpaper to use.
"""
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_WALLPAPER = "/usr/share/backgrounds/orchard/orchard-light.png"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "orchard" / "launchpad"
BLUR = 28  # shrink factor of the blur pass: larger is softer
KEEP = 6   # cached pictures to keep


def wallpaper():
    """The image xfdesktop shows (Orchard sets the same one on every monitor)."""
    try:
        out = subprocess.run(["xfconf-query", "-c", "xfce4-desktop", "-l", "-v"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    paths = [line.split(None, 1)[1].strip() for line in sorted(out.splitlines())
             if line.split(None, 1)[0].endswith("/last-image") and len(line.split(None, 1)) == 2]
    for p in paths + [DEFAULT_WALLPAPER]:
        if p and os.path.isfile(p):
            return p
    return None


def screen_size():
    """Size in pixels of the monitor under the pointer (where rofi opens)."""
    import gi
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk
    display = Gdk.Display.get_default()
    if display is None:
        return None
    seat = display.get_default_seat()
    monitor = None
    if seat is not None and seat.get_pointer() is not None:
        _, x, y = seat.get_pointer().get_position()
        monitor = display.get_monitor_at_point(x, y)
    monitor = monitor or display.get_primary_monitor() or display.get_monitor(0)
    if monitor is None:
        return None
    geo, scale = monitor.get_geometry(), monitor.get_scale_factor()
    return geo.width * scale, geo.height * scale


def rofi_visual_is_bgr(xdpyinfo=None):
    """True when the visual rofi will use stores pixels blue-green-red.

    rofi 1.7 takes the last TrueColor, 32-bit, 8-bits-per-colour visual of
    the screen, in the order the X server lists them (as xdpyinfo prints them).
    """
    if xdpyinfo is None:
        try:
            xdpyinfo = subprocess.run(["xdpyinfo"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return False
    screen0 = re.split(r"\nscreen #[1-9]", xdpyinfo)[0]
    red = None
    for block in re.split(r"\n\s*visual:\s*\n", screen0)[1:]:
        if (re.search(r"class:\s+TrueColor", block) and re.search(r"depth:\s+32 planes", block)
                and re.search(r"significant bits in color specification:\s+8 bits", block)):
            m = re.search(r"red, green, blue masks:\s+(0x[0-9a-fA-F]+)", block)
            red = int(m.group(1), 16) if m else None
    return red == 0xFF


def cache_path(image, width, height, bgr=False):
    st = os.stat(image)
    key = f"{image}\0{st.st_mtime_ns}\0{st.st_size}\0{width}x{height}\0{BLUR}\0{'bgr' if bgr else 'rgb'}"
    return CACHE / f"bg-{width}x{height}-{hashlib.sha1(key.encode()).hexdigest()[:16]}.png"


def swap_red_blue(pix):
    """A copy of an RGB pixbuf (no alpha) with the red and blue channels swapped."""
    from gi.repository import GdkPixbuf, GLib
    w, h, rs = pix.get_width(), pix.get_height(), pix.get_rowstride()
    data = bytearray(pix.get_pixels())
    for y in range(h):
        row = data[y * rs:y * rs + w * 3]
        row[0::3], row[2::3] = row[2::3], row[0::3]
        data[y * rs:y * rs + w * 3] = row
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(data)), GdkPixbuf.Colorspace.RGB,
                                           False, 8, w, h, rs)


def render(image, width, height, dest, bgr=False):
    """Fill width x height like xfdesktop's "zoomed" style, then blur."""
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    src = GdkPixbuf.Pixbuf.new_from_file(image)
    scale = max(width / src.get_width(), height / src.get_height())
    w, h = max(width, round(src.get_width() * scale)), max(height, round(src.get_height() * scale))
    filled = src.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
    filled = filled.new_subpixbuf((w - width) // 2, (h - height) // 2, width, height)
    # Blur: shrink a lot, then grow back smoothly (two passes hide the blockiness).
    small = filled.scale_simple(max(1, width // BLUR), max(1, height // BLUR), GdkPixbuf.InterpType.HYPER)
    mid = small.scale_simple(max(1, width // 4), max(1, height // 4), GdkPixbuf.InterpType.BILINEAR)
    out = mid.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
    if out.get_has_alpha():  # flatten onto black: rofi gets an opaque RGB picture
        flat = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, width, height)
        flat.fill(0x000000FF)
        out.composite(flat, 0, 0, width, height, 0, 0, 1, 1, GdkPixbuf.InterpType.NEAREST, 255)
        out = flat
    if bgr:
        out = swap_red_blue(out)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(f".{os.getpid()}.tmp")
    out.savev(str(tmp), "png", ["compression"], ["1"])
    os.replace(tmp, dest)


def tidy(keep):
    old = sorted(CACHE.glob("bg-*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in old[KEEP:]:
        if p != keep:
            p.unlink(missing_ok=True)


def main(argv):
    size = None
    if len(argv) == 2 and argv[0] == "--size":
        w, _, h = argv[1].partition("x")
        size = int(w), int(h)
    elif argv:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    image = wallpaper()
    if image is None:
        return 1
    size = size or screen_size()
    if not size or min(size) <= 0:
        return 1
    bgr = rofi_visual_is_bgr()
    dest = cache_path(image, *size, bgr=bgr)
    if not dest.exists():
        render(image, size[0], size[1], dest, bgr=bgr)
        tidy(dest)
    else:
        os.utime(dest)
    print(dest)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:  # never keep Launchpad from opening
        print(f"orchard_launchpad_bg: {exc}", file=sys.stderr)
        sys.exit(1)
