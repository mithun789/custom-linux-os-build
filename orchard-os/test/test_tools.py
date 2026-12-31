#!/usr/bin/env python3
"""Unit tests for Orchard tools that run without a VM: orchard-find and orchard-doctor.

  python3 orchard-os/test/test_tools.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "overlay" / "usr" / "lib" / "orchard"
sys.path.insert(0, str(LIB))

import orchard_find as of  # noqa: E402
import orchard_doctor as od  # noqa: E402

import subprocess  # noqa: E402

RESTORE = LIB.parent.parent / "bin" / "orchard-restore"

FAKE_TIMESHIFT = r"""#!/usr/bin/env python3
import json, os, sys
state = os.environ["FAKE_TS_STATE"]
db = json.load(open(state)) if os.path.exists(state) else {"snaps": [], "n": 0}
a = sys.argv[1:]
with open(state + ".calls", "a") as f:
    f.write(" ".join(a) + "\n")
def opt(name):
    return a[a.index(name) + 1] if name in a else ""
if "--list" in a:
    print("Device : " + opt("--snapshot-device"))
    print(f"{len(db['snaps'])} snapshots\n\nNum     Name                 Tags  Description\n" + "-" * 60)
    for i, s in enumerate(db["snaps"]):
        print(f"{i:<4} >  {s['name']}  {s['tags']:<4}  {s['comment']}")
elif "--create" in a:
    db["n"] += 1
    db["snaps"].append({"name": f"2026-12-{db['n']:02d}_10-00-00", "tags": opt("--tags"),
                        "comment": opt("--comments")})
elif "--delete" in a:
    db["snaps"] = [s for s in db["snaps"] if s["name"] != opt("--snapshot")]
json.dump(db, open(state, "w"))
"""

FAKE_FINDMNT = """#!/bin/sh
case "$*" in
  *SOURCE*) echo '/dev/vda2[/@]' ;;
  *FSTYPE*) echo "${FAKE_FSTYPE:-btrfs}" ;;
  *OPTIONS*) echo 'rw,relatime,ssd,subvol=/@' ;;
esac
"""

NOW = dt.datetime(2026, 12, 13, 15, 30)


class RestorePoints(unittest.TestCase):
    """orchard-restore against a stand-in timeshift: old Orchard points are removed, others stay."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        bin_ = base / "bin"
        bin_.mkdir()
        for name, text in (("timeshift", FAKE_TIMESHIFT), ("findmnt", FAKE_FINDMNT)):
            (bin_ / name).write_text(text)
            (bin_ / name).chmod(0o755)
        self.state = base / "ts.json"
        self.env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "FAKE_TS_STATE": str(self.state),
                    "ORCHARD_RESTORE_TEST": "1", "ORCHARD_RESTORE_STATE": str(base / "state"),
                    "ORCHARD_RESTORE_CONF": str(base / "restore.conf"), "ORCHARD_RESTORE_LOG": str(base / "log")}
        self.base = base

    def tearDown(self):
        self.tmp.cleanup()

    def run_restore(self, *args, **env):
        return subprocess.run(["bash", str(RESTORE), *args], env={**self.env, **env}, capture_output=True,
                              text=True, timeout=60)

    def snaps(self):
        return json.loads(self.state.read_text())["snaps"]

    def seed(self, snaps):
        self.state.write_text(json.dumps({"snaps": snaps, "n": len(snaps)}))

    def test_keeps_newest_and_leaves_user_points(self):
        (self.base / "restore.conf").write_text("# test\nKEEP=3\n")
        self.seed([{"name": "2026-12-01_10-00-00", "tags": "O", "comment": "Before package changes"},
                   {"name": "2026-12-02_10-00-00", "tags": "O", "comment": "My own point"},
                   {"name": "2026-12-03_10-00-00", "tags": "D", "comment": ""},
                   {"name": "2026-12-04_10-00-00", "tags": "O", "comment": "Before security fixes 2026-12-04"}])
        for i in range(3):
            r = self.run_restore("create", f"Restore point")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        names = [s["name"] for s in self.snaps()]
        comments = [s["comment"] for s in self.snaps()]
        self.assertIn("My own point", comments)                # made by the user: never removed
        self.assertIn("2026-12-03_10-00-00", names)            # Timeshift's own daily point stays
        orchard = [s for s in self.snaps() if s["comment"] != "My own point" and s["tags"] == "O"]
        self.assertEqual(len(orchard), 3)
        self.assertNotIn("2026-12-01_10-00-00", names)         # oldest Orchard points went first
        self.assertNotIn("2026-12-04_10-00-00", names)
        ledger = (self.base / "state" / "restore-points").read_text().splitlines()
        self.assertEqual(len(ledger), 3)

    def test_default_keep_is_five(self):
        for i in range(7):
            self.run_restore("create")
        self.assertEqual(len(self.snaps()), 5)

    def test_btrfs_mode_and_plain_device(self):
        self.run_restore("create")
        calls = (self.base / "ts.json.calls").read_text()
        self.assertIn("--btrfs", calls)
        self.assertNotIn("--rsync", calls)
        self.assertIn("--snapshot-device /dev/vda2", calls)
        self.assertNotIn("[/@]", calls)
        (self.base / "ts.json.calls").unlink()
        self.run_restore("create", FAKE_FSTYPE="ext4")
        self.assertIn("--rsync", (self.base / "ts.json.calls").read_text())

    def test_pending_update_point_is_kept(self):
        self.seed([{"name": f"2026-12-0{i}_10-00-00", "tags": "O", "comment": "Before package changes"}
                   for i in range(1, 4)])
        pend = self.base / "state" / "autopilot"
        pend.mkdir(parents=True)
        (pend / "pending-check.json").write_text(json.dumps({"snapshot": "2026-12-01_10-00-00", "boots": 0}))
        self.run_restore("prune", ORCHARD_RESTORE_KEEP="1")
        self.assertEqual([s["name"] for s in self.snaps()], ["2026-12-01_10-00-00", "2026-12-03_10-00-00"])

    def test_doctor_counts_btrfs_points_from_the_list(self):
        ledger = self.base / "points"
        ledger.write_text("2026-12-01_10-00-00\tBefore package changes\n2026-12-03_10-00-00\tRestore point\n")
        times = od.snapshot_times(snap_dir=self.base / "missing", ledger=ledger)
        self.assertEqual(len(times), 2)
        self.assertLess(times[0], times[1])


class RuleParse(unittest.TestCase):
    def p(self, q):
        return of.rule_parse(q, now=NOW)

    def test_kind_date_folder(self):
        f = self.p("pdfs I downloaded last week")
        self.assertEqual(f["kinds"], ["pdf"])
        self.assertEqual(f["folder"], "DOWNLOAD")
        self.assertEqual(f["modified_after"], "2026-12-06T00:00")
        self.assertEqual(f["name_words"], [])

    def test_size(self):
        f = self.p("photos bigger than 5 MB from this month")
        self.assertEqual(f["kinds"], ["image"])
        self.assertEqual(f["min_size"], 5 * 1024 ** 2)
        self.assertEqual(f["modified_after"], "2026-12-01T00:00")
        f = self.p("videos smaller than 200mb in downloads")
        self.assertEqual(f["max_size"], 200 * 1024 ** 2)
        self.assertEqual(f["folder"], "DOWNLOAD")
        self.assertEqual(f["name_words"], [])

    def test_folder_word_is_not_a_kind(self):
        f = self.p("blender models in Documents")
        self.assertEqual(f["kinds"], ["3d"])
        self.assertEqual(f["folder"], "DOCUMENTS")

    def test_text_inside(self):
        f = self.p("notes containing 'exam'")
        self.assertEqual(f["text"], "exam")
        self.assertEqual(f["kinds"], ["text"])

    def test_yesterday_and_name(self):
        f = self.p("invoice spreadsheets from yesterday")
        self.assertEqual(f["name_words"], ["invoice"])
        self.assertEqual(f["modified_after"], "2026-12-12T00:00")
        self.assertEqual(f["modified_before"], "2026-12-13T00:00")

    def test_extension_and_older_than(self):
        f = self.p(".blend files older than 2 years")
        self.assertEqual(f["extensions"], [".blend"])
        self.assertEqual(f["kinds"], [])
        self.assertTrue(f["modified_before"].startswith("2024-12-13"))


class CleanAndMerge(unittest.TestCase):
    def test_clean_drops_bad_values(self):
        f = of.clean_filters({"kinds": ["image", "bogus"], "extensions": [".PNG", "../x"], "min_size": -3,
                              "modified_after": "yesterday", "folder": "rm -rf", "text": 5})
        self.assertEqual(f["kinds"], ["image"])
        self.assertEqual(f["extensions"], [".png"])
        self.assertIsNone(f["min_size"])
        self.assertIsNone(f["modified_after"])
        self.assertIsNone(f["folder"])
        self.assertEqual(f["text"], "")

    def test_rules_fill_gaps(self):
        ai = of.clean_filters({"kinds": ["pdf"]})
        rules = of.rule_parse("pdfs in downloads bigger than 1 MB", now=NOW)
        f = of.merge(ai, rules)
        self.assertEqual(f["kinds"], ["pdf"])
        self.assertEqual(f["folder"], "DOWNLOAD")
        self.assertEqual(f["min_size"], 1024 ** 2)


class Search(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "Docs").mkdir()
        (root / ".hidden").mkdir()
        old = time.time() - 40 * 86400
        files = {
            "Docs/exam-notes.txt": (b"Revise for the DIP exam", None),
            "Docs/report.pdf": (b"%PDF-1.4", None),
            "Docs/old-report.pdf": (b"%PDF-1.4", old),
            "Docs/castle.blend": (b"\0" * 2048, None),
            "big.mp4": (b"\0" * (3 * 1024 * 1024), None),
            ".hidden/secret.txt": (b"exam", None),
        }
        for name, (data, mtime) in files.items():
            p = root / name
            p.write_bytes(data)
            if mtime:
                os.utime(p, (mtime, mtime))
        self.root = root

    def tearDown(self):
        self.tmp.cleanup()

    def names(self, query):
        f = of.rule_parse(query)
        return sorted(p.name for _, _, p in of.search(f, root=self.root))

    def test_kind_and_date(self):
        self.assertEqual(self.names("pdfs from the last 7 days"), ["report.pdf"])
        self.assertEqual(self.names("pdfs"), ["old-report.pdf", "report.pdf"])

    def test_text_and_hidden(self):
        self.assertEqual(self.names("files containing 'dip exam'"), ["exam-notes.txt"])

    def test_size_and_3d(self):
        self.assertEqual(self.names("files bigger than 2 MB"), ["big.mp4"])
        self.assertEqual(self.names("blender models"), ["castle.blend"])


class MockModel(BaseHTTPRequestHandler):
    reply = "{}"

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        out = json.dumps({"choices": [{"message": {"role": "assistant", "content": MockModel.reply}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)


class AiParse(unittest.TestCase):
    def test_ai_reply_is_validated(self):
        srv = HTTPServer(("127.0.0.1", 0), MockModel)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as home:
            conf = Path(home) / ".config" / "orchard"
            conf.mkdir(parents=True)
            (conf / "agent.json").write_text(json.dumps({
                "provider": "custom", "model": "mock",
                "custom_base_url": f"http://127.0.0.1:{srv.server_port}/v1"}))
            import orchard_agent as oa
            saved = (oa.CONF_FILE, oa.KEYS_FILE)
            oa.CONF_FILE, oa.KEYS_FILE = conf / "agent.json", conf / "keys.env"
            try:
                MockModel.reply = ('<think>hmm</think>Sure: {"kinds": ["video", "nonsense"], '
                                   '"name_words": ["holiday"], "min_size": 1000, "folder": "VIDEOS"}')
                f = of.ai_parse("holiday videos over 1 KB in my videos")
                self.assertEqual(f["kinds"], ["video"])
                self.assertEqual(f["name_words"], ["holiday"])
                self.assertEqual(f["folder"], "VIDEOS")
                MockModel.reply = "I can't help with that"
                self.assertIsNone(of.ai_parse("anything"))
            finally:
                oa.CONF_FILE, oa.KEYS_FILE = saved
                srv.shutdown()
                srv.server_close()


class Doctor(unittest.TestCase):
    def test_report_shape(self):
        r = od.run_checks()
        self.assertTrue(r.items)
        for i in r.items:
            self.assertIn(i["status"], (od.OK, od.INFO, od.WARN, od.FAIL))
            self.assertTrue(i["summary"])
        text = od.render(r, color=False)
        self.assertTrue(text.splitlines()[0].endswith("."))

    def test_fix_prompt_lists_problems(self):
        r = od.Report()
        r.add("Disk", od.FAIL, "/: 97% used", fix="orchard-clean")
        r.add("Network", od.OK, "Online")
        prompt = od.fix_prompt(r)
        self.assertIn("97% used", prompt)
        self.assertIn("orchard-clean", prompt)
        self.assertNotIn("Online", prompt)

    def test_broken_check_does_not_stop_others(self):
        def boom(r):
            raise RuntimeError("kaput")
        saved = od.CHECKS
        od.CHECKS = [boom, od.check_disks]
        try:
            r = od.run_checks()
        finally:
            od.CHECKS = saved
        self.assertTrue(any("kaput" in i["summary"] for i in r.items))
        self.assertTrue(any(i["area"] == "Disk" for i in r.items))


if __name__ == "__main__":
    unittest.main(verbosity=2)
