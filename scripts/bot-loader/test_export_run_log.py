import json
import os
import tempfile
import shutil
import unittest
import io
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, MagicMock

import run_log
from email_collect import collect
import test_box_export as tbe  # box_export module is loaded there as box_export

box_export = tbe.box_export


class TestExportRunLog(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.export_home = os.path.join(self.temp_dir, "export_home")
        os.makedirs(self.export_home)
        self.root = os.path.join(self.temp_dir, "root")
        os.makedirs(self.root)
        with open(os.path.join(self.root, "profile.json"), "w") as f:
            f.write('{"id":"testbot","name":"Test Bot"}\n')
        self.out_dir = os.path.join(self.temp_dir, "_box-export")
        self.cfg = {"export_home": self.export_home}

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def _last(self):
        path = run_log.default_path(self.export_home)
        lines = open(path).read().splitlines()
        self.assertEqual(len(lines), 1)
        return json.loads(lines[0])

    def test_snapshot_success(self):
        mock_result = MagicMock()
        mock_result.bot_files = {}
        mock_result.bot_meta = {}
        mock_result.account_files = {"projects/x.md": b"hello\n"}
        mock_result.box_files = {}
        mock_result.calls = 0
        mock_result.stale = []
        with patch("box_export.export_v2.build_v2", return_value=mock_result), \
             patch("box_export.run_lock.acquire", return_value=MagicMock()), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_lock.catchup_refusal", return_value=None), \
             redirect_stderr(io.StringIO()):
            code = box_export.export_tree({"testbot": self.root}, self.out_dir, False, "testaccount", self.cfg)
        self.assertEqual(code, 0)
        data = self._last()
        self.assertEqual((data["status"], data["mode"], data["account"], data["writer"]),
                         ("ok", "snapshot", "testaccount", "exporter"))
        self.assertGreaterEqual(data["added"], 0)
        self.assertRegex(data["start"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
        self.assertRegex(data["end"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
        self.assertNotIn("@", json.dumps(data))
        self.assertNotIn("/" + "home" + "/", json.dumps(data))

    def test_catchup_refused_writes_line(self):
        with patch("box_export.run_lock.catchup_refusal", return_value="window"), \
             redirect_stderr(io.StringIO()):
            code = box_export.export_tree({"testbot": self.root}, self.out_dir, False, "testaccount", self.cfg, catch_up=True)
        self.assertEqual(code, 4)
        data = self._last()
        self.assertEqual(data["status"], "refused")
        self.assertEqual(data["mode"], "catch-up")
        self.assertEqual(data["reason"], "catchup_window")
        self.assertEqual(data["added"], 0)

    def test_lock_held_writes_line(self):
        with patch("box_export.run_lock.acquire", return_value=None), \
             redirect_stderr(io.StringIO()):
            code = box_export.export_tree({"testbot": self.root}, self.out_dir, False, "testaccount", self.cfg)
        self.assertEqual(code, 5)
        data = self._last()
        self.assertEqual((data["status"], data["reason"], data["mode"]), ("skipped", "lock_held", "snapshot"))

    def test_email_collect_lock_skip(self):
        inbox = os.path.join(self.temp_dir, "inbox")
        os.makedirs(inbox)
        path = run_log.default_path(self.export_home)
        with patch("email_collect.acquire", return_value=None), redirect_stderr(io.StringIO()):
            result = collect(inbox, [], {"senders": {}}, "incremental", os.path.join(self.export_home, "locks", "x.lock"),
                             run_log_path=path, account="testaccount")
        self.assertEqual(result.get("skipped"), "lock")
        data = self._last()
        self.assertEqual((data["status"], data["mode"], data["writer"], data["added"]),
                         ("skipped", "email-incremental", "collector", 0))

    def test_email_collect_success(self):
        inbox = os.path.join(self.temp_dir, "inbox")
        os.makedirs(inbox)
        path = run_log.default_path(self.export_home)
        lock = MagicMock()
        with patch("email_collect.acquire", return_value=lock), \
             patch("email_collect.release"), \
             patch("email_collect.catchup_refusal", return_value=None), \
             redirect_stderr(io.StringIO()):
            collect(inbox, [], {"senders": {}}, "backfill", os.path.join(self.export_home, "locks", "x.lock"),
                    run_log_path=path, account="testaccount")
        data = self._last()
        self.assertEqual((data["status"], data["mode"], data["writer"]), ("ok", "email-backfill", "collector"))

    def test_secret_guard_writes_line(self):
        addr = b"alice.demo@example.com"
        # a non-exempt json with an address is refused (exit 7)
        mock_result = MagicMock()
        mock_result.bot_files = {}
        mock_result.bot_meta = {}
        mock_result.account_files = {"projects/x.json": b'{"to":"' + addr + b'"}'}
        mock_result.box_files = {}
        mock_result.calls = 0
        mock_result.stale = []
        with patch("box_export.export_v2.build_v2", return_value=mock_result), \
             patch("box_export.run_lock.acquire", return_value=MagicMock()), \
             patch("box_export.run_lock.release"), \
             redirect_stderr(io.StringIO()):
            code = box_export.export_tree({"testbot": self.root}, self.out_dir, False, "testaccount", self.cfg)
        self.assertEqual(code, 7)
        data = self._last()
        self.assertEqual((data["status"], data["reason"], data["mode"]), ("failed", "secret_guard", "snapshot"))


if __name__ == "__main__":
    unittest.main()
