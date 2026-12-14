#!/usr/bin/env python3
"""Orchard Find: search your files by describing them in plain words.

  orchard-find "pdfs I downloaded last week"
  orchard-find "photos bigger than 5 MB from this month"
  orchard-find "blender models in Documents"
  orchard-find "notes containing 'exam'" --gui

The words are turned into filters (kind of file, date, size, folder, name
and text inside the file). Orchard's own rules handle common phrases with no
AI at all. When a local model is set up (orchard-ai), it reads the request
first and the rules fill in anything it missed. Nothing leaves this computer
unless you chose a cloud provider in orchard-agent.
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()

KINDS = {
    "pdf": [".pdf"],
    "document": [".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".pages", ".epub"],
    "text": [".txt", ".md", ".log", ".rst"],
    "image": [".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".bmp", ".svg", ".tif", ".tiff"],
    "video": [".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v"],
    "audio": [".mp3", ".flac", ".ogg", ".wav", ".m4a", ".opus", ".aac"],
    "spreadsheet": [".xls", ".xlsx", ".ods", ".csv"],
    "presentation": [".ppt", ".pptx", ".odp", ".key"],
    "code": [".py", ".js", ".ts", ".c", ".cpp", ".h", ".hpp", ".cs", ".java", ".go", ".rs", ".sh",
             ".rb", ".php", ".html", ".css", ".json", ".yaml", ".yml", ".toml", ".gd", ".lua"],
    "archive": [".zip", ".tar", ".gz", ".tgz", ".xz", ".bz2", ".7z", ".rar", ".zst"],
    "3d": [".blend", ".fbx", ".obj", ".glb", ".gltf", ".stl", ".dae", ".usd", ".usdz", ".3ds"],
    "font": [".ttf", ".otf", ".woff", ".woff2"],
    "disk image": [".iso", ".img", ".qcow2", ".vdi", ".vmdk"],
    "installer": [".deb", ".rpm", ".appimage", ".flatpakref", ".run", ".exe", ".msi"],
}
KIND_WORDS = {
    "pdf": "pdf", "pdfs": "pdf",
    "document": "document", "documents": "document", "doc": "document", "docs": "document",
    "word": "document", "report": "document", "reports": "document",
    "text": "text", "note": "text", "notes": "text",
    "image": "image", "images": "image", "photo": "image", "photos": "image", "picture": "image",
    "pictures": "image", "pic": "image", "pics": "image", "screenshot": "image", "screenshots": "image",
    "wallpaper": "image", "wallpapers": "image",
    "video": "video", "videos": "video", "movie": "video", "movies": "video", "clip": "video",
    "clips": "video", "recording": "video", "recordings": "video",
    "audio": "audio", "music": "audio", "song": "audio", "songs": "audio", "sound": "audio",
    "sounds": "audio", "podcast": "audio", "podcasts": "audio",
    "spreadsheet": "spreadsheet", "spreadsheets": "spreadsheet", "excel": "spreadsheet",
    "sheet": "spreadsheet", "sheets": "spreadsheet", "csv": "spreadsheet",
    "presentation": "presentation", "presentations": "presentation", "slides": "presentation",
    "slide": "presentation", "powerpoint": "presentation", "deck": "presentation",
    "code": "code", "script": "code", "scripts": "code", "source": "code", "program": "code",
    "archive": "archive", "archives": "archive", "zip": "archive", "zips": "archive",
    "compressed": "archive", "backup": "archive", "backups": "archive",
    "3d": "3d", "model": "3d", "models": "3d", "mesh": "3d", "meshes": "3d", "blender": "3d",
    "blend": "3d", "fbx": "3d", "asset": "3d", "assets": "3d",
    "font": "font", "fonts": "font",
    "iso": "disk image", "isos": "disk image",
    "installer": "installer", "installers": "installer", "package": "installer", "packages": "installer",
    "appimage": "installer", "deb": "installer",
}
FOLDER_WORDS = {
    "downloads": "DOWNLOAD", "download": "DOWNLOAD", "downloaded": "DOWNLOAD",
    "documents": "DOCUMENTS", "desktop": "DESKTOP", "pictures": "PICTURES", "photos": "PICTURES",
    "music": "MUSIC", "videos": "VIDEOS", "templates": "TEMPLATES", "public": "PUBLICSHARE",
    "home": "HOME",
}
STOP = set("""a an the my me i all any some find show get list search look for of in on at from to
with and or that which were was is are be been this these those it its file files folder folders
than bigger larger smaller over under above below more less about around last past ago recent
recently since before after today yesterday week weeks month months year years day days hour hours
new newest old oldest latest edited modified changed created saved made opened got received
named called containing contain contains mention mentions mentioning text inside where what
please can you kb mb gb tb bytes size big small huge large older newer bigger biggest largest
smallest got any every""".split())
UNITS = {"b": 1, "byte": 1, "bytes": 1, "kb": 1024, "k": 1024, "mb": 1024 ** 2, "m": 1024 ** 2,
         "gb": 1024 ** 3, "g": 1024 ** 3, "tb": 1024 ** 4}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".cache", ".local/share/Trash", "snap",
             ".venv", "venv", ".mozilla", ".npm", ".cargo", ".rustup", ".ollama", "Library",
             ".steam", ".var", "site-packages", ".gradle", ".m2", "Temp", "obj"}

FILTER_KEYS = ("kinds", "extensions", "name_words", "text", "modified_after", "modified_before",
               "min_size", "max_size", "folder")


def xdg_dir(key):
    if key == "HOME":
        return HOME
    if shutil.which("xdg-user-dir"):
        try:
            out = subprocess.run(["xdg-user-dir", key], capture_output=True, text=True, timeout=5).stdout.strip()
            if out and Path(out) != HOME:
                return Path(out)
        except (OSError, subprocess.SubprocessError):
            pass
    name = {"DOWNLOAD": "Downloads", "PUBLICSHARE": "Public"}.get(key, key.title())
    return HOME / name


def empty_filters():
    return {"kinds": [], "extensions": [], "name_words": [], "text": "", "modified_after": None,
            "modified_before": None, "min_size": None, "max_size": None, "folder": None}


def parse_size(num, unit):
    return int(float(num) * UNITS.get(unit.lower().rstrip("s") if unit.lower() not in UNITS else unit.lower(), 1))


def rule_parse(query, now=None):
    """Turn a plain-words request into filters with simple rules (no AI)."""
    now = now or dt.datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    f = empty_filters()
    q = query.strip()
    low = q.lower()

    # Text inside the file: quoted phrase after containing/mentioning/with text, or any quoted phrase.
    m = re.search(r"(?:contain(?:s|ing)?|mention(?:s|ing)?|with (?:the )?(?:text|word|words)|that say(?:s)?|about)\s+[\"'“‘]([^\"'”’]+)[\"'”’]", q, re.I)
    if m:
        f["text"] = m.group(1)
        low = low.replace(m.group(0).lower(), " ")
    else:
        m = re.search(r"[\"“]([^\"”]+)[\"”]", q)
        if m:
            f["name_words"].append(m.group(1).lower())
            low = low.replace(m.group(0).lower(), " ")

    # Sizes.
    for m in re.finditer(r"(bigger|larger|more|over|above|greater|at least|smaller|less|under|below|at most)\s+(?:than\s+)?(\d+(?:\.\d+)?)\s*(tb|gb|mb|kb|bytes?|[gmk]b?)\b", low):
        n = parse_size(m.group(2), m.group(3))
        if m.group(1) in ("smaller", "less", "under", "below", "at most"):
            f["max_size"] = n
        else:
            f["min_size"] = n
    if f["min_size"] is None and re.search(r"\b(huge|large|big|biggest|largest)\b", low):
        f["min_size"] = 100 * 1024 ** 2

    # Dates.
    def after(d):
        f["modified_after"] = d.isoformat(timespec="minutes")
    m = re.search(r"\b(?:last|past|previous)\s+(\d+)\s+(hour|day|week|month|year)s?\b", low)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        days = {"hour": 1 / 24, "day": 1, "week": 7, "month": 30, "year": 365}[unit] * n
        after(now - dt.timedelta(days=days))
    elif re.search(r"\btoday\b", low):
        after(today)
    elif re.search(r"\byesterday\b", low):
        after(today - dt.timedelta(days=1))
        f["modified_before"] = today.isoformat(timespec="minutes")
    elif re.search(r"\bthis week\b", low):
        after(today - dt.timedelta(days=today.weekday()))
    elif re.search(r"\b(last|past|previous) week\b", low):
        after(today - dt.timedelta(days=7))
    elif re.search(r"\bthis month\b", low):
        after(today.replace(day=1))
    elif re.search(r"\b(last|past|previous) month\b", low):
        after(today - dt.timedelta(days=31))
    elif re.search(r"\bthis year\b", low):
        after(today.replace(month=1, day=1))
    elif re.search(r"\b(last|past|previous) year\b", low):
        after(today - dt.timedelta(days=365))
    elif re.search(r"\b(recent|recently|latest|newest|new)\b", low):
        after(today - dt.timedelta(days=14))
    m = re.search(r"\b(?:since|after)\s+(\d{4}-\d{2}-\d{2})\b", low)
    if m:
        f["modified_after"] = m.group(1) + "T00:00"
    m = re.search(r"\bbefore\s+(\d{4}-\d{2}-\d{2})\b", low)
    if m:
        f["modified_before"] = m.group(1) + "T00:00"
    m = re.search(r"\bolder than\s+(\d+)\s+(day|week|month|year)s?\b", low)
    if m:
        days = {"day": 1, "week": 7, "month": 30, "year": 365}[m.group(2)] * int(m.group(1))
        f["modified_before"] = (now - dt.timedelta(days=days)).isoformat(timespec="minutes")

    # Explicit extensions: ".blend", "png files".
    for m in re.finditer(r"(?<![\w/])\.([a-z0-9]{1,6})\b", low):
        f["extensions"].append("." + m.group(1))

    words = re.findall(r"[a-z0-9][a-z0-9_+-]*", low)
    # Folder: "in Downloads", "from my Documents"; "downloaded" alone also means Downloads.
    folder_word = None
    m = re.search(r"\b(?:in|from|inside|under|on)\s+(?:my\s+|the\s+)?([a-z]+)\b", low)
    if m and m.group(1) in FOLDER_WORDS:
        folder_word = m.group(1)
    elif re.search(r"\bdownload(?:ed|s)?\b", low):
        folder_word = "downloaded"
    if folder_word:
        f["folder"] = FOLDER_WORDS[folder_word]
    explicit = {e.lstrip(".") for e in f["extensions"]}
    for w in words:
        if w == folder_word or w in explicit:
            continue
        if w in KIND_WORDS and KIND_WORDS[w] not in f["kinds"]:
            f["kinds"].append(KIND_WORDS[w])
    for w in words:
        if (w in STOP or w in KIND_WORDS or w in FOLDER_WORDS or w.isdigit() or w in UNITS
                or len(w) < 2 or w in explicit or re.fullmatch(r"\d+(?:\.\d+)?(?:[kmgt]b?|bytes?)", w)
                or re.fullmatch(r"\d{4}-\d{2}-\d{2}", w)):
            continue
        f["name_words"].append(w)
    return f


AI_PROMPT = """Turn a request to find files into JSON filters. Today is {today}.
Reply with one JSON object and nothing else, using only these keys:
"kinds": list from {kinds},
"extensions": list like [".blend"],
"name_words": words the file NAME should contain (not dates, sizes, kinds or folders),
"text": text that should be INSIDE the file, or "",
"modified_after" / "modified_before": "YYYY-MM-DDTHH:MM" or null,
"min_size" / "max_size": bytes or null,
"folder": one of DOWNLOAD, DOCUMENTS, DESKTOP, PICTURES, MUSIC, VIDEOS, HOME, an absolute path, or null.
Request: {query}"""


def ai_parse(query, timeout=60):
    """Ask the model chosen in orchard-agent to read the request. Returns filters or None."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import orchard_agent as oa
    except ImportError:
        return None
    os.environ.setdefault("ORCHARD_AGENT_TIMEOUT", str(timeout))
    try:
        oa.load_keys()
        cfg = oa.load_config()
        client = oa.Client(cfg["provider"], cfg.get("model") or "",
                           cfg.get("custom_base_url") if cfg["provider"] == "custom" else None)
        msg = client.chat([
            {"role": "system", "content": "You convert file search requests to JSON. Output JSON only."},
            {"role": "user", "content": AI_PROMPT.format(today=dt.date.today().isoformat(),
                                                         kinds=sorted(KINDS), query=query)}])
    except Exception:  # no model, no network, bad config: the rules still work
        return None
    text = re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return clean_filters(data)


def clean_filters(data):
    """Keep only well-formed values from a model's reply."""
    f = empty_filters()
    if not isinstance(data, dict):
        return f
    f["kinds"] = [k for k in data.get("kinds") or [] if isinstance(k, str) and k in KINDS]
    f["extensions"] = ["." + e.lower().lstrip(".") for e in data.get("extensions") or []
                       if isinstance(e, str) and re.fullmatch(r"\.?[A-Za-z0-9]{1,8}", e)]
    f["name_words"] = [w.lower() for w in data.get("name_words") or [] if isinstance(w, str) and w.strip()][:6]
    f["text"] = data.get("text") if isinstance(data.get("text"), str) else ""
    for k in ("modified_after", "modified_before"):
        v = data.get(k)
        if isinstance(v, str):
            try:
                dt.datetime.fromisoformat(v)
                f[k] = v
            except ValueError:
                pass
    for k in ("min_size", "max_size"):
        v = data.get(k)
        if isinstance(v, (int, float)) and v >= 0:
            f[k] = int(v)
    v = data.get("folder")
    if isinstance(v, str) and (v in FOLDER_WORDS.values() or v.startswith("/") or v.startswith("~")):
        f["folder"] = v
    return f


def merge(ai, rules):
    """The model's reading wins; the rules fill gaps (and catch what small models miss)."""
    if ai is None:
        return rules
    out = dict(ai)
    for k in FILTER_KEYS:
        if not out.get(k) and rules.get(k):
            out[k] = rules[k]
    return out


def resolve_folder(folder):
    if not folder:
        return HOME
    if folder in FOLDER_WORDS.values():
        return xdg_dir(folder)
    p = Path(os.path.expanduser(folder))
    return p if p.is_dir() else HOME


def wanted_exts(f):
    exts = set(f["extensions"])
    for k in f["kinds"]:
        exts.update(KINDS[k])
    return exts


def file_has_text(path, text, limit=4 * 1024 ** 2):
    try:
        if path.stat().st_size > limit:
            return False
        if path.suffix.lower() == ".pdf" and shutil.which("pdftotext"):
            out = subprocess.run(["pdftotext", "-q", str(path), "-"], capture_output=True, timeout=20).stdout
            return text.lower() in out.decode(errors="ignore").lower()
        with open(path, "rb") as fh:
            data = fh.read()
        if b"\0" in data[:4096]:
            return False
        return text.lower() in data.decode(errors="ignore").lower()
    except (OSError, subprocess.SubprocessError):
        return False


def search(f, root=None, limit=50, max_seconds=30, show_hidden=False):
    root = Path(root) if root else resolve_folder(f["folder"])
    exts = wanted_exts(f)
    after = dt.datetime.fromisoformat(f["modified_after"]).timestamp() if f["modified_after"] else None
    before = dt.datetime.fromisoformat(f["modified_before"]).timestamp() if f["modified_before"] else None
    words = [w.lower() for w in f["name_words"]]
    hits, start = [], time.monotonic()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel = os.path.relpath(dirpath, root)
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and (show_hidden or not d.startswith("."))
                       and os.path.join(rel, d).lstrip("./") not in SKIP_DIRS]
        for name in filenames:
            if not show_hidden and name.startswith("."):
                continue
            low = name.lower()
            if exts and not any(low.endswith(e) for e in exts):
                continue
            if words and not all(w in low or w in os.path.basename(dirpath).lower() for w in words):
                continue
            p = Path(dirpath, name)
            try:
                st = p.stat()
            except OSError:
                continue
            if after and st.st_mtime < after or before and st.st_mtime >= before:
                continue
            if f["min_size"] is not None and st.st_size < f["min_size"]:
                continue
            if f["max_size"] is not None and st.st_size > f["max_size"]:
                continue
            if f["text"] and not file_has_text(p, f["text"]):
                continue
            hits.append((st.st_mtime, st.st_size, p))
        if time.monotonic() - start > max_seconds:
            break
    hits.sort(key=lambda h: h[0], reverse=True)
    return hits[:limit]


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def describe(f):
    parts = []
    if f["kinds"] or f["extensions"]:
        parts.append("kind: " + ", ".join(f["kinds"] + f["extensions"]))
    if f["name_words"]:
        parts.append("name has: " + " ".join(f["name_words"]))
    if f["text"]:
        parts.append(f"contains: \"{f['text']}\"")
    if f["modified_after"]:
        parts.append("changed after " + f["modified_after"].replace("T", " "))
    if f["modified_before"]:
        parts.append("changed before " + f["modified_before"].replace("T", " "))
    if f["min_size"] is not None:
        parts.append("over " + human(f["min_size"]))
    if f["max_size"] is not None:
        parts.append("under " + human(f["max_size"]))
    parts.append("in " + str(resolve_folder(f["folder"])).replace(str(HOME), "~", 1))
    return "; ".join(parts)


def show_gui(query, f, hits):
    if not hits:
        subprocess.run(["notify-send", "-i", "system-search", "Orchard Find", f"Nothing found for: {query}"])
        return
    lines = [f"{dt.datetime.fromtimestamp(m):%d %b %H:%M}   {human(s):>9}   {str(p).replace(str(HOME), '~', 1)}"
             for m, s, p in hits]
    if shutil.which("rofi"):
        r = subprocess.run(["rofi", "-dmenu", "-i", "-p", "Open", "-mesg", describe(f), "-format", "i"]
                           + rofi_theme("Filter the results"),
                           input="\n".join(lines), capture_output=True, text=True)
        choice = r.stdout.strip()
    else:
        r = subprocess.run(["zenity", "--list", "--title=Orchard Find", "--width=900", "--height=520",
                            f"--text={describe(f)}", "--column=Modified", "--column=Size", "--column=File",
                            "--print-column=3"]
                           + [x for m, s, p in hits for x in (f"{dt.datetime.fromtimestamp(m):%d %b %H:%M}",
                                                               human(s), str(p))],
                           capture_output=True, text=True)
        choice = r.stdout.strip()
        if choice:
            subprocess.Popen(["xdg-open", choice])
        return
    if choice.isdigit():
        subprocess.Popen(["xdg-open", str(hits[int(choice)][2])])


def rofi_theme(placeholder, lines=None):
    """Spotlight's theme (it follows Light and Dark) with our own placeholder text."""
    theme = HOME / ".config" / "rofi" / "orchard-colors.rasi"
    if not theme.exists():
        theme = Path("/usr/share/orchard/rofi/spotlight.rasi")
    extra = 'entry { placeholder: "%s"; }' % placeholder.replace('"', "'")
    if lines is not None:
        extra += " listview { lines: %d; }" % lines
    else:  # results: show how the request was understood above the list
        extra += (" mainbox { children: [ inputbar, message, listview ]; }"
                  " message { padding: 2px 14px; } textbox { text-color: @fg-dim; }")
    args = ["-theme-str", extra]
    return (["-theme", str(theme)] if theme.exists() else []) + args


def ask_query_gui():
    if shutil.which("rofi"):
        # Same look as Spotlight; the box says what to type (it used to show Spotlight's
        # "Search apps, files and commands", which is not what this box does).
        r = subprocess.run(["rofi", "-dmenu", "-p", "Find files"]
                           + rofi_theme("Describe a file: pdfs from last week, photos in Pictures…", lines=0),
                           input="", capture_output=True, text=True)
    else:
        r = subprocess.run(["zenity", "--entry", "--title=Orchard Find", "--text=Describe the file you want:"],
                           capture_output=True, text=True)
    return r.stdout.strip()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="orchard-find", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query", nargs="*", help="what you are looking for, in plain words")
    ap.add_argument("--no-ai", action="store_true", help="use only Orchard's built-in rules")
    ap.add_argument("--gui", action="store_true", help="ask and show results in a window")
    ap.add_argument("--json", action="store_true", help="print filters and results as JSON")
    ap.add_argument("--explain", action="store_true", help="only show how the request was understood")
    ap.add_argument("--root", help="search this folder instead")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--hidden", action="store_true", help="include hidden files and folders")
    args = ap.parse_args(argv)

    query = " ".join(args.query).strip()
    if not query and args.gui:
        query = ask_query_gui()
    if not query:
        ap.print_usage()
        return 2
    rules = rule_parse(query)
    ai = None if args.no_ai or os.environ.get("ORCHARD_FIND_NO_AI") else ai_parse(query)
    f = merge(ai, rules)
    if args.explain:
        print(("AI + rules: " if ai else "Rules: ") + describe(f))
        return 0
    hits = search(f, root=args.root, limit=args.limit, show_hidden=args.hidden)
    if args.json:
        print(json.dumps({"query": query, "used_ai": ai is not None, "filters": f,
                          "results": [{"path": str(p), "size": s, "modified": dt.datetime.fromtimestamp(m).isoformat(timespec="seconds")}
                                      for m, s, p in hits]}, indent=2))
        return 0 if hits else 1
    if args.gui:
        show_gui(query, f, hits)
        return 0
    print(("Understood (AI + rules): " if ai else "Understood: ") + describe(f))
    if not hits:
        print("Nothing found.")
        return 1
    for m, s, p in hits:
        print(f"{dt.datetime.fromtimestamp(m):%Y-%m-%d %H:%M}  {human(s):>9}  {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
