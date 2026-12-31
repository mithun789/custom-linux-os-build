#!/usr/bin/env python3
"""Unit tests for Orchard Agent 2.0 and Orchard Autopilot that run without a VM or a real model.

  python3 orchard-os/test/test_agent.py
"""
import io
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

LIB = Path(__file__).resolve().parent.parent / "overlay" / "usr" / "lib" / "orchard"
sys.path.insert(0, str(LIB))

import orchard_agent as oa  # noqa: E402
import orchard_autopilot as ap  # noqa: E402


class TempHome(unittest.TestCase):
    """Points every file the agent writes at a fresh temporary folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.saved = {k: getattr(oa, k) for k in
                      ("LOG_DIR", "LOG_FILE", "SESSIONS_DIR", "CHECKPOINT_DIR", "LESSONS_FILE", "CONF_FILE")}
        oa.LOG_DIR = base / "agent"
        oa.LOG_FILE = oa.LOG_DIR / "agent.log"
        oa.SESSIONS_DIR = oa.LOG_DIR / "sessions"
        oa.CHECKPOINT_DIR = oa.LOG_DIR / "checkpoints"
        oa.LESSONS_FILE = oa.LOG_DIR / "lessons.jsonl"
        oa.CONF_FILE = base / "agent.json"
        self.base = base

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(oa, k, v)
        self.tmp.cleanup()


def approver(answer="yes", feedback=""):
    calls = []

    def ask(title, detail, why, rule=None):
        calls.append((title, detail, why, rule))
        return answer, feedback
    ask.calls = calls
    return ask


# ------------------------------------------------------------- streaming
class StreamModel(BaseHTTPRequestHandler):
    """Streams one text answer, or one tool call split across several chunks."""

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.bodies.append(body)
        if not body.get("stream"):
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if self.server.mode == "tool":
            chunks = [
                {"choices": [{"delta": {"content": "<think>hmm</think>Let me look."}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function":
                                                         {"name": "read_", "arguments": '{"pa'}}]}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "function":
                                                         {"name": "file", "arguments": 'th": "/etc/hostname"}'}}]}}]},
            ]
        else:
            chunks = [{"choices": [{"delta": {"content": w}}]} for w in ("Hello ", "from ", "Orchard")]
            chunks.append({"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 3}})
        for ch in chunks:
            self.wfile.write(b"data: " + json.dumps(ch).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")


class Streaming(unittest.TestCase):
    def setUp(self):
        self.srv = HTTPServer(("127.0.0.1", 0), StreamModel)
        self.srv.bodies, self.srv.mode = [], "text"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.client = oa.Client("custom", "test", f"http://127.0.0.1:{self.srv.server_port}/v1")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_text_is_streamed(self):
        seen = []
        msg = self.client.chat([{"role": "user", "content": "hi"}], on_text=seen.append)
        self.assertEqual(msg["content"], "Hello from Orchard")
        self.assertEqual(seen, ["Hello ", "from ", "Orchard"])
        self.assertTrue(self.srv.bodies[0]["stream"])

    def test_tool_call_deltas_are_joined(self):
        self.srv.mode = "tool"
        msg = self.client.chat([{"role": "user", "content": "x"}], tools=oa.TOOLS, on_text=lambda t: None)
        call = msg["tool_calls"][0]
        self.assertEqual(call["id"], "c1")
        self.assertEqual(call["function"]["name"], "read_file")
        self.assertEqual(json.loads(call["function"]["arguments"]), {"path": "/etc/hostname"})

    def test_read_stream_direct(self):
        lines = [b'data: {"choices":[{"delta":{"content":"a"}}]}\n', b"\n", b": keep-alive\n",
                 b'data: {"choices":[{"delta":{"content":"b"}}]}\n', b"data: [DONE]\n"]
        msg, usage = oa.read_stream(lines, lambda t: None)
        self.assertEqual(msg, {"role": "assistant", "content": "ab"})
        self.assertIsNone(usage)


class SlowStream(BaseHTTPRequestHandler):
    """Never sends anything for a streamed request; answers plain requests at once."""

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.bodies.append(body)
        if body.get("stream"):
            self.server.release.wait(10)
            return
        data = json.dumps({"choices": [{"message": {"role": "assistant", "content": "plain answer"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class StreamTimeout(unittest.TestCase):
    def test_falls_back_to_one_piece(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), SlowStream)
        srv.bodies, srv.release = [], threading.Event()
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        saved = oa.os.environ.get("ORCHARD_AGENT_TIMEOUT")
        saved_log = oa.LOG_DIR, oa.LOG_FILE
        tmp = tempfile.TemporaryDirectory()
        oa.LOG_DIR = Path(tmp.name)
        oa.LOG_FILE = oa.LOG_DIR / "agent.log"
        oa.os.environ["ORCHARD_AGENT_TIMEOUT"] = "1"
        try:
            client = oa.Client("custom", "t", f"http://127.0.0.1:{srv.server_port}/v1")
            msg = client.chat([{"role": "user", "content": "x"}], on_text=lambda t: None)
            self.assertEqual(msg["content"], "plain answer")
            self.assertEqual([b.get("stream", False) for b in srv.bodies], [True, False])
        finally:
            srv.release.set()
            if saved is None:
                oa.os.environ.pop("ORCHARD_AGENT_TIMEOUT", None)
            else:
                oa.os.environ["ORCHARD_AGENT_TIMEOUT"] = saved
            oa.LOG_DIR, oa.LOG_FILE = saved_log
            srv.shutdown()
            srv.server_close()
            tmp.cleanup()


class FakeClient:
    """Returns scripted replies and records what it was sent."""

    def __init__(self, replies):
        self.replies, self.sent = list(replies), []

    def chat(self, messages, tools=None, on_text=None):
        self.sent.append([dict(m) for m in messages])
        return {"role": "assistant", **self.replies.pop(0)}


class Loop(TempHome):
    def test_empty_thinking_reply_is_retried(self):
        client = FakeClient([{"content": "<think>" + "hmm " * 50}, {"content": "<think>ok</think>Linux"}])
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}]
        ans = oa.agent_turn(client, oa.Tools("ask", approver()), msgs, [True], quiet=True, stream=False)
        self.assertEqual(ans, "Linux")
        self.assertEqual(client.sent[1][-1]["content"], oa.EMPTY_PROMPT)

    def test_check_round_does_not_repeat_answer(self):
        call = {"tool_calls": [{"id": "1", "function": {"name": "list_dir", "arguments": "{}"}}], "content": ""}
        client = FakeClient([call, {"content": "Here are the files in this folder, all fine."}, {"content": "Done."}])
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "list"}]
        ans = oa.agent_turn(client, oa.Tools("ask", approver()), msgs, [True], quiet=True, stream=False)
        self.assertEqual(ans, "Here are the files in this folder, all fine.")
        self.assertEqual(client.sent[2][-1]["content"], oa.VERIFY_PROMPT)


class SmallModels(unittest.TestCase):
    def test_detect(self):
        for name, small in [("qwen3:1.7b", True), ("llama3.2:1b", True), ("qwen2.5:0.5b", True),
                            ("gemma2:2b", True), ("qwen3:4b", False), ("llama3.2:3b", False),
                            ("qwen2.5-coder:7b", False), ("gpt-oss:20b", False), ("qwen3:14b", False)]:
            self.assertEqual(oa.Client("ollama", name).is_small, small, name)

    def test_small_model_gets_core_tools(self):
        srv = HTTPServer(("127.0.0.1", 0), StreamModel)
        srv.bodies, srv.mode = [], "text"
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            client = oa.Client("custom", "qwen3:1.7b", f"http://127.0.0.1:{srv.server_port}/v1")
            client.chat([{"role": "user", "content": "x"}], tools=oa.TOOLS, on_text=lambda t: None)
            names = {t["function"]["name"] for t in srv.bodies[0]["tools"]}
            self.assertEqual(names, oa.SMALL_TOOLS)
            client.small = False
            client.chat([{"role": "user", "content": "x"}], tools=oa.TOOLS, on_text=lambda t: None)
            self.assertEqual(len(srv.bodies[1]["tools"]), len(oa.TOOLS))
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertLess(len(oa.system_prompt("/tmp", True)), len(oa.system_prompt("/tmp")))
        self.assertTrue(oa.SMALL_TOOLS <= {t["function"]["name"] for t in oa.TOOLS})


class Think(unittest.TestCase):
    def test_hidden_across_chunks(self):
        f = oa.ThinkFilter()
        out = "".join(f.feed(p) for p in ["Hi <thi", "nk>secret plan</th", "ink> there", "<", "b>"])
        self.assertEqual(out, "Hi  there<b>")

    def test_strip(self):
        self.assertEqual(oa.strip_think("<think>x</think>Answer"), "Answer")


# ----------------------------------------------------------- permissions
class Permissions(TempHome):
    def test_plan_mode_blocks_changes(self):
        t = oa.Tools("plan", approver())
        self.assertEqual(t.needs_approval_cmd("ls -la")[0], "run")
        self.assertEqual(t.needs_approval_cmd("touch x")[0], "block")
        res = t.call("write_file", {"path": str(self.base / "f.txt"), "content": "x"})
        self.assertIn("Plan mode", res["error"])
        self.assertFalse((self.base / "f.txt").exists())
        self.assertIn("Plan mode", t.call("run_command", {"command": "touch y"})["error"])

    def test_always_ask_even_in_yolo(self):
        t = oa.Tools("yolo", approver())
        for cmd in ("sudo apt-get full-upgrade -y", "sudo orchard-autopilot apply --yes",
                    "sudo do-release-upgrade", "sudo rm -rf /", "sudo timeshift --restore"):
            self.assertEqual(t.needs_approval_cmd(cmd)[0], "ask", cmd)
        self.assertEqual(t.needs_approval_cmd("orchard-autopilot plan --json")[0], "run")

    def test_auto_mode(self):
        t = oa.Tools("auto", approver())
        self.assertEqual(t.needs_approval_cmd("cat /etc/os-release")[0], "run")
        self.assertEqual(t.needs_approval_cmd("orchard-autopilot status")[0], "run")
        self.assertEqual(t.needs_approval_cmd("rm notes.txt")[0], "ask")
        self.assertEqual(t.needs_approval_cmd("cat a > b")[0], "ask")

    def test_allow_and_deny_rules(self):
        t = oa.Tools("ask", approver(), cfg={"allow": ["git status"], "deny": ["rm -rf"]})
        self.assertEqual(t.needs_approval_cmd("git status")[0], "run")
        self.assertEqual(t.needs_approval_cmd("git status --short")[0], "run")
        self.assertEqual(t.needs_approval_cmd("git status; rm x")[0], "ask")   # no chaining past a rule
        self.assertEqual(t.needs_approval_cmd("git statusx")[0], "ask")
        self.assertEqual(t.needs_approval_cmd("rm -rf build")[0], "block")

    def test_always_answer_adds_rule(self):
        ask = approver("always")
        t = oa.Tools("ask", ask)
        res = t.call("run_command", {"command": "echo hello world"})
        self.assertEqual(res["stdout"].strip(), "hello world")
        self.assertIn("echo hello", t.allow)
        t.call("run_command", {"command": "echo hello again"})
        self.assertEqual(len(ask.calls), 1)

    def test_declined_with_feedback(self):
        t = oa.Tools("ask", approver("no", "use trash instead"))
        res = t.call("run_command", {"command": "rm thing"})
        self.assertIn("use trash instead", res["error"])

    def test_rule_needs_prefix_boundary(self):
        self.assertTrue(oa.rule_matches("npm test", "npm test"))
        self.assertFalse(oa.rule_matches("npm testing", "npm test"))
        self.assertFalse(oa.rule_matches("npm test && rm -rf ~", "npm test"))


class Undo(TempHome):
    def test_undo_restores_and_removes(self):
        s = oa.Session("t1", str(self.base))
        t = oa.Tools("yolo", approver(), session=s)
        old = self.base / "old.txt"
        old.write_text("one\n")
        new = self.base / "new.txt"
        s.turn = 1
        t.call("edit_file", {"path": str(old), "old_text": "one", "new_text": "two"})
        t.call("write_file", {"path": str(new), "content": "fresh\n"})
        t.call("write_file", {"path": str(old), "content": "three\n"})
        self.assertEqual(old.read_text(), "three\n")
        restored = t.undo()
        self.assertEqual(old.read_text(), "one\n")
        self.assertFalse(new.exists())
        self.assertEqual(len(restored), 2)
        self.assertEqual(t.undo(), [])

    def test_diff_shows_changes(self):
        lines, add, rem = oa.colored_diff("a\nb\nc\n", "a\nB\nc\nd\n")
        self.assertEqual((add, rem), (2, 1))
        self.assertTrue(any("B" in oa.plain(l) for l in lines))


class Sessions(TempHome):
    def test_save_load_latest(self):
        a = oa.Session("20261214-010000-aaaa", "/home/u/proj")
        a.title, a.turn = "fix wifi", 2
        a.messages = [{"role": "user", "content": "wifi is slow"}]
        a.save()
        b = oa.Session("20261214-020000-bbbb", "/home/u/other")
        b.save()
        got = oa.Session.load(a.id)
        self.assertEqual((got.title, got.turn, got.messages), ("fix wifi", 2, a.messages))
        self.assertEqual(oa.Session.latest("/home/u/proj").id, a.id)
        self.assertEqual({s["id"] for s in oa.Session.list_all()}, {a.id, b.id})

    def test_memory_files(self):
        proj = self.base / "proj" / "sub"
        proj.mkdir(parents=True)
        (self.base / "proj" / "ORCHARD.md").write_text("Use tabs in this project.")
        self.assertEqual(oa.find_project_memory(proj), self.base / "proj" / "ORCHARD.md")
        self.assertIn("Use tabs", oa.memory_text(proj))


# --------------------------------------------------------- self-improvement
class Lessons(TempHome):
    def test_record_and_find(self):
        oa.record_lesson("wifi keeps disconnecting on my laptop", ["ran `nmcli radio wifi off`"], "fixed")
        oa.record_lesson("printer is not printing", ["ran `sudo systemctl restart cups`"], "works")
        found = oa.relevant_lessons("my wifi keeps disconnecting again")
        self.assertEqual(len(found), 1)
        self.assertIn("nmcli", found[0]["actions"][0])
        self.assertIn("may be out of date", oa.lessons_note("wifi keeps disconnecting"))
        self.assertEqual(oa.lessons_note("bake a cake"), "")

    def test_no_lesson_without_actions(self):
        self.assertIsNone(oa.record_lesson("hello", [], "hi"))


class Improve(unittest.TestCase):
    def rec(self, cmd, allowed):
        return {"event": "approval", "title": "Run command", "detail": cmd, "allowed": allowed}

    def test_suggestions(self):
        records = [self.rec("git status --short", True) for _ in range(6)]
        records += [self.rec("sudo apt install foo", True) for _ in range(9)]      # sudo: never suggested
        records += [self.rec("rm -rf node_modules", False) for _ in range(3)]
        records += [{"event": "error", "error": "The model did not answer in time"} for _ in range(3)]
        s = oa.analyze_history(records, {"mode": "ask"}, [])
        changes = [x["change"] for x in s]
        self.assertIn({"key": "allow", "add": "git status"}, changes)
        self.assertIn({"key": "deny", "add": "rm -rf"}, changes)
        self.assertFalse(any(c and c.get("add", "").startswith("sudo") for c in changes))
        self.assertTrue(any("timed out" in x["text"] for x in s))
        self.assertNotIn({"key": "mode", "set": "auto"}, changes)   # something was declined

    def test_auto_mode_suggestion_and_apply(self):
        records = [self.rec(f"ls dir{i}", True) for i in range(30)]
        s = oa.analyze_history(records, {"mode": "ask"}, [])
        self.assertIn({"key": "mode", "set": "auto"}, [x["change"] for x in s])
        cfg = {"mode": "ask", "allow": ["make"]}
        new = oa.apply_changes(cfg, [{"key": "mode", "set": "auto"}, {"key": "allow", "add": "git status"},
                                     {"key": "allow", "add": "make"}, None, {"key": "_lessons", "keep": 200}])
        self.assertEqual(new, {"mode": "auto", "allow": ["make", "git status"]})
        self.assertEqual(cfg, {"mode": "ask", "allow": ["make"]})   # original untouched

    def test_prefix(self):
        self.assertEqual(oa.command_prefix("git commit -m x"), "git commit")
        self.assertEqual(oa.command_prefix("sudo apt install x"), "sudo apt install")
        self.assertEqual(oa.command_prefix("ls"), "ls")


# ---------------------------------------------------------------- autopilot
SIM = """NOTE: This is only a simulation!
Inst libssl3t64 [3.0.13-0ubuntu3.4] (3.0.13-0ubuntu3.5 Ubuntu:24.04/noble-security [amd64])
Inst firefox [1:1snap1-0ubuntu5] (1:1snap1-0ubuntu6 Ubuntu:24.04/noble-updates [amd64])
Inst linux-image-6.8.0-60-generic (6.8.0-60.63 Ubuntu:24.04/noble-updates [amd64])
Remv linux-image-6.8.0-45-generic [6.8.0-45.45]
Conf libssl3t64 (3.0.13-0ubuntu3.5 Ubuntu:24.04/noble-security [amd64])
"""
URIS = """'http://archive.ubuntu.com/ubuntu/pool/main/o/openssl/libssl3t64.deb' libssl3t64.deb 1900000 SHA512:x
'http://archive.ubuntu.com/ubuntu/pool/main/f/firefox/firefox.deb' firefox.deb 100000 SHA512:y
"""


class Autopilot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (ap.STATE_DIR, ap.PENDING_FILE, ap.PLAN_FILE, ap.LOG_FILE)
        ap.STATE_DIR = Path(self.tmp.name)
        ap.PENDING_FILE = ap.STATE_DIR / "pending-check.json"
        ap.PLAN_FILE = ap.STATE_DIR / "plan.json"
        ap.LOG_FILE = ap.STATE_DIR / "autopilot.jsonl"

    def tearDown(self):
        ap.STATE_DIR, ap.PENDING_FILE, ap.PLAN_FILE, ap.LOG_FILE = self.saved
        self.tmp.cleanup()

    def test_parse(self):
        up, new, rem = ap.parse_simulation(SIM)
        self.assertEqual([u["name"] for u in up], ["libssl3t64", "firefox"])
        self.assertTrue(up[0]["security"])
        self.assertFalse(up[1]["security"])
        self.assertEqual([n["name"] for n in new], ["linux-image-6.8.0-60-generic"])
        self.assertEqual(rem, ["linux-image-6.8.0-45-generic"])
        self.assertEqual(ap.parse_uris(URIS), 2000000)

    def test_kernel_plan_is_medium_and_needs_restart(self):
        p = ap.build_plan(SIM, URIS)
        self.assertEqual(p["count"], 3)
        self.assertEqual(p["security_count"], 1)
        self.assertTrue(p["kernel"])
        self.assertEqual(p["risk"], "medium")   # old kernel out, new kernel in: normal
        self.assertTrue(any("Restart" in s for s in p["steps"]))
        p = ap.build_plan(SIM.splitlines()[1] + "\nRemv systemd [255.4-1ubuntu8]\n")
        self.assertEqual(p["risk"], "high")
        p = ap.build_plan("\n".join(SIM.splitlines()[:4]), URIS)
        self.assertEqual(p["risk"], "medium")
        self.assertTrue(any("Restart" in s for s in p["steps"]))
        self.assertTrue(any("restore point" in s for s in p["steps"]))
        self.assertFalse(p["up_to_date"])

    def test_routine_plan_is_low(self):
        p = ap.build_plan(SIM.splitlines()[2] + "\n")
        self.assertEqual((p["risk"], p["risk_reasons"]), ("low", ["routine package updates"]))
        self.assertIsNone(p["download_bytes"])

    def test_orchard_tool_updates_are_named(self):
        sim = "Inst orchard-ai [1.2.40] (1.2.41 Orchard OS:noble [all])\n"
        p = ap.build_plan(sim)
        self.assertEqual(p["orchard_updates"], ["orchard-ai"])
        self.assertTrue(any("1 Orchard tool updates" in s for s in p["steps"]))

    def test_security_updates_are_picked_out(self):
        p = ap.build_plan(SIM, URIS)
        self.assertEqual([u["name"] for u in ap.security_updates(p)], ["libssl3t64"])

    def test_security_auto_setting(self):
        conf = Path(self.tmp.name) / "autopilot.conf"
        with mock.patch.object(ap, "CONF_FILE", conf):
            self.assertEqual(ap.load_conf()["SECURITY_AUTO"], "yes")
            conf.write_text("# mine\nNOTIFY=no\nSECURITY_AUTO=yes\n")
            ap.set_conf("SECURITY_AUTO", "no")
            self.assertEqual(conf.read_text(), "# mine\nNOTIFY=no\nSECURITY_AUTO=no\n")
            self.assertEqual(ap.load_conf()["SECURITY_AUTO"], "no")
            ap.set_conf("MIN_BATTERY", "50")
            self.assertEqual(ap.load_conf()["MIN_BATTERY"], "50")

    def test_security_run_respects_the_switch(self):
        conf = Path(self.tmp.name) / "autopilot.conf"
        conf.write_text("SECURITY_AUTO=no\n")
        with mock.patch.object(ap, "CONF_FILE", conf), mock.patch.object(ap, "need_root"), \
             mock.patch.object(ap, "gather") as gather:
            self.assertEqual(ap.main(["security", "--timer"]), 0)
            gather.assert_not_called()

    def test_disk_full_prunes_restore_points_and_tells_the_user(self):
        plan = ap.build_plan(SIM, URIS)
        full = ["only 900 MB free on the system disk; about 1.5 GB is needed"]
        with mock.patch.object(ap, "need_root"), mock.patch.object(ap, "is_live", return_value=False), \
             mock.patch.object(ap, "gather", return_value=plan), \
             mock.patch.object(ap, "preflight", side_effect=[full, full]), \
             mock.patch.object(ap.shutil, "which", return_value="/usr/bin/orchard-restore"), \
             mock.patch.object(ap, "sh", return_value=(0, "", "")) as sh, \
             mock.patch.object(ap, "notify_users") as notify, \
             mock.patch.object(ap, "install_security") as install:
            self.assertEqual(ap.main(["security", "--timer"]), 5)
        sh.assert_any_call("orchard-restore prune", timeout=1800)
        install.assert_not_called()
        title, body = notify.call_args[0][:2]
        self.assertIn("disk space", title)
        self.assertIn("900 MB free", body)

    def test_disk_freed_by_pruning_lets_fixes_install(self):
        plan = ap.build_plan(SIM, URIS)
        full = ["only 900 MB free on the system disk; about 1.5 GB is needed"]
        healthy = {"failed_units": [], "dpkg_ok": True, "display_manager": "active", "network": "connected"}
        with mock.patch.object(ap, "need_root"), mock.patch.object(ap, "is_live", return_value=False), \
             mock.patch.object(ap, "gather", return_value=plan), \
             mock.patch.object(ap, "preflight", side_effect=[full, []]), \
             mock.patch.object(ap.shutil, "which", return_value="/usr/bin/orchard-restore"), \
             mock.patch.object(ap, "sh", return_value=(0, "", "")), \
             mock.patch.object(ap, "health_snapshot", return_value=healthy), \
             mock.patch.object(ap, "make_snapshot", return_value=("2026-12-31_10-00-00", "")), \
             mock.patch.object(ap, "notify_users"), \
             mock.patch.object(ap, "install_security", return_value=0) as install:
            self.assertEqual(ap.main(["security", "--timer"]), 0)
        install.assert_called_once()

    def test_security_run_installs_with_restore_point(self):
        plan = ap.build_plan(SIM, URIS)
        healthy = {"failed_units": [], "dpkg_ok": True, "display_manager": "active", "network": "connected"}
        with mock.patch.object(ap, "need_root"), mock.patch.object(ap, "is_live", return_value=False), \
             mock.patch.object(ap, "gather", return_value=plan), \
             mock.patch.object(ap, "preflight", return_value=[]), \
             mock.patch.object(ap, "health_snapshot", return_value=healthy), \
             mock.patch.object(ap, "make_snapshot", return_value=("2026-12-22_10-00-00", "")) as snap, \
             mock.patch.object(ap, "install_security", return_value=0) as inst, \
             mock.patch.object(ap, "CONF_FILE", Path(self.tmp.name) / "none.conf"):
            self.assertEqual(ap.main(["security", "--timer"]), 0)
            snap.assert_called_once()
            inst.assert_called_once_with(["libssl3t64"])
        notice = json.loads((ap.STATE_DIR / "notice.json").read_text())
        self.assertEqual(notice["title"], "Security fixes installed")

    def test_up_to_date(self):
        p = ap.build_plan("")
        self.assertTrue(p["up_to_date"])
        self.assertEqual(p["steps"], [])
        self.assertIn("up to date", ap.render_plan(p).lower())

    def test_compare_health(self):
        before = {"failed_units": ["a.service"], "dpkg_ok": True, "display_manager": "active",
                  "network": "connected"}
        same = dict(before)
        self.assertEqual(ap.compare_health(before, same), [])
        worse = {"failed_units": ["a.service", "b.service"], "dpkg_ok": False, "display_manager": "failed",
                 "network": "disconnected"}
        self.assertEqual(len(ap.compare_health(before, worse)), 4)

    def test_boot_check(self):
        self.assertEqual(ap.cmd_boot_check(None), 0)          # nothing pending
        ap.PENDING_FILE.write_text(json.dumps({"before": {"failed_units": [], "dpkg_ok": True}, "snapshot": "s1"}))
        saved = ap.health_snapshot
        try:
            ap.health_snapshot = lambda: {"failed_units": ["lightdm.service"], "dpkg_ok": True,
                                          "display_manager": "failed", "network": ""}
            self.assertEqual(ap.cmd_boot_check(None), 1)
            self.assertEqual(json.loads(ap.PENDING_FILE.read_text())["boots"], 1)
            notice = json.loads((ap.STATE_DIR / "notice.json").read_text())
            self.assertIn("rollback s1", notice["body"])
            ap.health_snapshot = lambda: {"failed_units": [], "dpkg_ok": True, "display_manager": "active",
                                          "network": "connected"}
            self.assertEqual(ap.cmd_boot_check(None), 0)
            self.assertFalse(ap.PENDING_FILE.exists())
        finally:
            ap.health_snapshot = saved

    def test_apply_without_yes_or_terminal_refuses(self):
        saved_root, saved_stdin = ap.is_root, sys.stdin
        try:
            ap.is_root = lambda: True
            sys.stdin = io.StringIO("")
            self.assertEqual(ap.main(["apply"]), 3)
        finally:
            ap.is_root, sys.stdin = saved_root, saved_stdin


if __name__ == "__main__":
    unittest.main(verbosity=2)
