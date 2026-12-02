import json
import os
import tempfile
import shutil
import unittest
import io
from contextlib import redirect_stderr
from unittest.mock import patch, MagicMock

import run_log
from email_collect import collect, main as collect_main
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
             patch("box_export.run_lock.fail_reason", return_value="lock_held"), \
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


    def _cli_collect_inputs(self):
        inbox = os.path.join(self.temp_dir, "email-inbox")
        os.makedirs(inbox)
        senders = os.path.join(self.temp_dir, "senders.json")
        with open(senders, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "senders": {"ann": {"addresses": ["ann@example.org"], "confirmed": True}}}, f)
        inp = os.path.join(self.temp_dir, "input.jsonl")
        with open(inp, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "gmail_id": "18c0000000000001",
                "thread_id": "thread123",
                "internal_date_ms": 1234567890,
                "from": "Ann <ann@example.org>",
                "labels": [],
            }) + "\n")
        lock = os.path.join(self.export_home, "locks", "x.lock")
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        return ["collect", "--senders", senders, "--inbox", inbox, "--lock", lock,
                "--mode", "incremental", "--input", inp, "--account", "testaccount"]

    def test_collect_cli_writes_run_log(self):
        argv = self._cli_collect_inputs()
        with redirect_stderr(io.StringIO()):
            rc = collect_main(argv)
        self.assertEqual(rc, 0)
        # inbox is <temp>/email-inbox, so default path is <temp>/logs/runs.jsonl
        path = os.path.join(self.temp_dir, "logs", "runs.jsonl")
        self.assertTrue(os.path.exists(path))
        data = json.loads(open(path).read().splitlines()[-1])
        self.assertEqual((data["mode"], data["status"], data["writer"], data["account"]),
                         ("email-incremental", "ok", "collector", "testaccount"))
        self.assertGreaterEqual(data["added"], 1)

    def test_collect_cli_honours_env(self):
        argv = self._cli_collect_inputs()
        override = os.path.join(self.temp_dir, "custom-runs.jsonl")
        with patch.dict(os.environ, {"GBRAIN_BOX_EXPORT_RUNLOG": override}), redirect_stderr(io.StringIO()):
            rc = collect_main(argv)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(override))
        data = json.loads(open(override).read().splitlines()[-1])
        self.assertEqual((data["mode"], data["status"], data["writer"], data["account"]),
                         ("email-incremental", "ok", "collector", "testaccount"))
        self.assertGreaterEqual(data["added"], 1)


    def test_build_v2_exception_writes_line(self):
        with patch("box_export.export_v2.build_v2", side_effect=RuntimeError("boom")), \
             patch("box_export.run_lock.acquire", return_value=MagicMock()), \
             patch("box_export.run_lock.release"), \
             redirect_stderr(io.StringIO()):
            with self.assertRaises(RuntimeError):
                box_export.export_tree({"testbot": self.root}, self.out_dir, False, "testaccount", self.cfg)
        data = self._last()
        self.assertEqual((data["status"], data["reason"], data["mode"]), ("failed", "exception", "snapshot"))

    def test_bad_summary_config_writes_line(self):
        cfg_path = os.path.join(self.temp_dir, "box-export.json")
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({
                "export_home": self.export_home,
                "bots": {"testbot": self.root},
                "summary_timeout_catchup_s": -1,
            }, f)
        with self.assertRaises(ValueError), redirect_stderr(io.StringIO()):
            box_export.main([cfg_path, "--out", self.out_dir, "--account", "testaccount"])
        data = self._last()
        self.assertEqual((data["status"], data["reason"]), ("failed", "exception"))

    def test_guard_timeout_reason(self):
        with patch("box_export.run_lock.acquire", return_value=None), \
             patch("box_export.run_lock.fail_reason", return_value="guard_timeout"), \
             redirect_stderr(io.StringIO()):
            code = box_export.export_tree({"testbot": self.root}, self.out_dir, False, "testaccount", self.cfg)
        self.assertEqual(code, 5)
        data = self._last()
        self.assertEqual((data["status"], data["reason"]), ("skipped", "guard_timeout"))


    def test_export_tree_writes_exported_at(self):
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
        path = os.path.join(self.out_dir, "EXPORTED_AT")
        self.assertTrue(os.path.isfile(path))
        text = open(path, encoding="utf-8").read()
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(text.count("\n"), 1)
        stamp = text.strip()
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
        self.assertFalse(stamp.endswith("Z"))
        manifest = json.loads(open(os.path.join(self.out_dir, "testbot", "manifest.json"), encoding="utf-8").read())
        self.assertEqual(stamp, manifest["exported_at"])

    def test_collect_cli_account_layout_uses_export_home(self):
        export_home = os.path.join(self.temp_dir, "prod-home")
        inbox = os.path.join(export_home, "email-inbox", "testaccount")
        os.makedirs(inbox)
        senders = os.path.join(export_home, "email-inbox", "email-senders.json")
        with open(senders, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "senders": {"ann": {"addresses": ["ann@example.org"], "confirmed": True}}}, f)
        inp = os.path.join(self.temp_dir, "input-account.jsonl")
        with open(inp, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "gmail_id": "18c0000000000002",
                "thread_id": "thread456",
                "internal_date_ms": 1234567890,
                "from": "Ann <ann@example.org>",
                "labels": [],
            }) + "\n")
        lock = os.path.join(export_home, "locks", "x.lock")
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        argv = ["collect", "--senders", senders, "--inbox", inbox, "--lock", lock,
                "--mode", "incremental", "--input", inp, "--account", "testaccount"]
        with redirect_stderr(io.StringIO()):
            rc = collect_main(argv)
        self.assertEqual(rc, 0)
        path = os.path.join(export_home, "logs", "runs.jsonl")
        self.assertTrue(os.path.isfile(path))
        self.assertFalse(os.path.exists(os.path.join(export_home, "email-inbox", "logs", "runs.jsonl")))
        data = json.loads(open(path, encoding="utf-8").read().splitlines()[-1])
        self.assertEqual((data["mode"], data["status"], data["writer"], data["account"]),
                         ("email-incremental", "ok", "collector", "testaccount"))
        self.assertGreaterEqual(data["added"], 1)

    def test_email_collect_guard_timeout_reason(self):
        inbox = os.path.join(self.temp_dir, "inbox-gt")
        os.makedirs(inbox)
        path = run_log.default_path(self.export_home)
        with patch("email_collect.acquire", return_value=None), \
             patch("email_collect.fail_reason", return_value="guard_timeout"), \
             redirect_stderr(io.StringIO()):
            result = collect(inbox, [], {"senders": {}}, "incremental", os.path.join(self.export_home, "locks", "x.lock"),
                             run_log_path=path, account="testaccount")
        self.assertEqual(result.get("skipped"), "lock")
        data = self._last()
        self.assertEqual((data["status"], data["reason"], data["mode"]),
                         ("skipped", "guard_timeout", "email-incremental"))

    def test_email_collect_lock_hung_reason(self):
        inbox = os.path.join(self.temp_dir, "inbox-lh")
        os.makedirs(inbox)
        path = run_log.default_path(self.export_home)
        with patch("email_collect.acquire", return_value=None), \
             patch("email_collect.fail_reason", return_value="lock_hung"), \
             redirect_stderr(io.StringIO()):
            result = collect(inbox, [], {"senders": {}}, "incremental", os.path.join(self.export_home, "locks", "x.lock"),
                             run_log_path=path, account="testaccount")
        self.assertEqual(result.get("skipped"), "lock")
        data = self._last()
        self.assertEqual((data["status"], data["reason"], data["mode"]),
                         ("skipped", "lock_hung", "email-incremental"))



if __name__ == "__main__":
    unittest.main()
