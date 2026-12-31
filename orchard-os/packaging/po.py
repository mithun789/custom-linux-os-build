#!/usr/bin/env python3
"""Read gettext .po files and write .mo files, with no tools beyond Python.

  po.py compile LANG.po OUT.mo     write the translations that are done
  po.py check   orchard.pot LANG.po  report missing, extra and placeholder problems

Entries marked "#, fuzzy" (drafts waiting for a review) and empty ones are left
out of the .mo, so the program shows English for them.
"""
import ast
import struct
import sys
from pathlib import Path


def parse(path):
    """[{msgid, msgstr, fuzzy}] from a .po or .pot file (the header is msgid "")."""
    entries, cur, field = [], None, None

    def done():
        if cur is not None and "msgid" in cur:
            entries.append(cur)
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            done()
            cur, field = None, None
            continue
        if cur is None:
            cur = {"fuzzy": False}
        if line.startswith("#,"):
            cur["fuzzy"] = "fuzzy" in line[2:].split(",") or "fuzzy" in line
        elif line.startswith("#"):
            continue
        elif line.startswith("msgid "):
            field = "msgid"
            cur[field] = ast.literal_eval(line[6:])
        elif line.startswith("msgstr "):
            field = "msgstr"
            cur[field] = ast.literal_eval(line[7:])
        elif line.startswith('"') and field:
            cur[field] += ast.literal_eval(line)
    done()
    return entries


def write_mo(entries, out):
    """GNU .mo file of the finished entries (and the header)."""
    pairs = {}
    for e in entries:
        if e.get("msgid") == "":
            pairs[""] = e.get("msgstr", "")
        elif e.get("msgstr") and not e["fuzzy"]:
            pairs[e["msgid"]] = e["msgstr"]
    keys = sorted(pairs)
    ids = b"".join(k.encode() + b"\0" for k in keys)
    strs = b"".join(pairs[k].encode() + b"\0" for k in keys)
    n = len(keys)
    start = 7 * 4 + 16 * n
    offsets, o = [], 0
    for k in keys:
        offsets.append((len(k.encode()), start + o))
        o += len(k.encode()) + 1
    toffsets, o = [], 0
    for k in keys:
        v = pairs[k].encode()
        toffsets.append((len(v), start + len(ids) + o))
        o += len(v) + 1
    data = struct.pack("<7I", 0x950412de, 0, n, 7 * 4, 7 * 4 + 8 * n, 0, 0)
    data += b"".join(struct.pack("<2I", *x) for x in offsets)
    data += b"".join(struct.pack("<2I", *x) for x in toffsets)
    data += ids + strs
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_bytes(data)
    return len([k for k in keys if k])


def check(pot, po):
    """Problems with a translation against the template, as a list of strings."""
    want = {e["msgid"] for e in parse(pot) if e["msgid"]}
    have = {e["msgid"]: e for e in parse(po) if e["msgid"]}
    problems = [f"missing: {m!r}" for m in sorted(want - set(have))]
    problems += [f"not in the template any more: {m!r}" for m in sorted(set(have) - want)]
    for m, e in have.items():
        if e.get("msgstr") and e["msgstr"].count("{}") != m.count("{}"):
            problems.append(f"placeholder {{}} lost or added: {m!r}")
    return problems


def main(argv):
    if len(argv) == 3 and argv[0] == "compile":
        n = write_mo(parse(argv[1]), argv[2])
        print(f"{argv[2]}: {n} translated")
        return 0
    if len(argv) == 3 and argv[0] == "check":
        problems = check(argv[1], argv[2])
        print("\n".join(problems) or "ok")
        return 1 if problems else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
