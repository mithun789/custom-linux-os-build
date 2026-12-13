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

NOW = dt.datetime(2026, 12, 13, 15, 30)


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
