import shutil
import tempfile
import unittest

from export_v2 import StopReached, bot_digest_one, build_v2, load_v2_config
from test_export_v2 import FakeClient, TestExportV2


class TestPerBotDelivery(unittest.TestCase):
    def setUp(self):
        self.h = TestExportV2("test_basic_functionality")
        self.h.setUp()
        self.out_dir = tempfile.mkdtemp()

    def tearDown(self):
        self.h.tearDown()
        shutil.rmtree(self.out_dir, ignore_errors=True)

    def _run(self, on_bot_done=None, stop_check=None, fresh_cache=False):
        if not hasattr(self, "bots"):
            self.h.create_db()
            self.config_path = self.h.create_config()
            self.bots = self.h.create_agent_dirs()
        cfg = load_v2_config(self.config_path)
        if fresh_cache:
            cfg = dict(cfg)
            cfg["export_home"] = tempfile.mkdtemp()
        client = FakeClient(cfg["summary_hosts"])
        result = build_v2(
            self.bots,
            cfg,
            self.out_dir,
            "personalgrok",
            catch_up=True,
            client=client,
            stop_check=stop_check,
            on_bot_done=on_bot_done,
        )
        return self.bots, cfg, client, result

    def test_callback_called_once_per_bot_in_order(self):
        seen = []
        bots, _cfg, _client, _result = self._run(
            on_bot_done=lambda bot, files, meta: seen.append((bot, files, meta))
        )
        self.assertEqual([bot for bot, _, _ in seen], list(bots.keys()))
        self.assertEqual(len(seen), len(bots))
        for _bot, files, meta in seen:
            self.assertEqual(list(files.keys()), ["chat_digest.md"])
            self.assertIsInstance(files["chat_digest.md"], bytes)
            self.assertEqual(set(meta.keys()), {"last_timestamp_ms", "carried_forward"})

    def test_callback_digest_matches_bot_files(self):
        cb_files = {}
        cb_meta = {}

        def cb(bot, files, meta):
            cb_files[bot] = files["chat_digest.md"]
            cb_meta[bot] = meta

        bots, _cfg, _client, result = self._run(on_bot_done=cb)
        for bot in bots:
            self.assertEqual(cb_files[bot], result.bot_files[bot]["chat_digest.md"])
            self.assertEqual(cb_meta[bot], result.bot_meta[bot])

    def test_stop_mid_run_first_bot_delivered(self):
        seen = []

        def cb(bot, files, meta):
            seen.append((bot, files["chat_digest.md"]))

        def stop_check():
            return bool(seen)

        with self.assertRaises(StopReached):
            self._run(on_bot_done=cb, stop_check=stop_check)
        self.assertEqual([bot for bot, _ in seen], ["alpha"])
        self.assertTrue(seen[0][1])

    def test_complete_run_outputs_unchanged(self):
        _bots, _cfg, client1, r1 = self._run()
        _bots, _cfg, client2, r2 = self._run(fresh_cache=True)
        self.assertEqual(r1.account_files, r2.account_files)
        self.assertEqual(r1.bot_files, r2.bot_files)
        self.assertEqual(r1.stale, r2.stale)
        self.assertEqual(client1.calls, client2.calls)

    def test_missing_db_no_callback(self):
        self.config_path = self.h.create_config()
        bots = self.h.create_agent_dirs()
        cfg = load_v2_config(self.config_path)
        client = FakeClient(cfg["summary_hosts"])
        seen = []
        result = build_v2(
            bots,
            cfg,
            self.out_dir,
            "personalgrok",
            catch_up=True,
            client=client,
            on_bot_done=lambda *a: seen.append(a),
        )
        self.assertEqual(seen, [])
        self.assertEqual(set(result.bot_files.keys()), set(bots.keys()))
        for meta in result.bot_meta.values():
            self.assertFalse(meta["carried_forward"])

    def test_callback_exception_propagates(self):
        def cb(bot, files, meta):
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            self._run(on_bot_done=cb)

    def test_bot_digest_one_carry_forward_on_failed(self):
        prev = {"exists": True, "last_timestamp_ms": 5, "digest": b"old"}
        files, meta = bot_digest_one("alpha", [("slug", "a", "b")], ["slug"], True, prev, 99)
        self.assertEqual(files, {"chat_digest.md": b"old"})
        self.assertEqual(meta, {"last_timestamp_ms": 99, "carried_forward": False})

    def test_bot_digest_one_empty_facts_renders_reason(self):
        prev = {"exists": False, "last_timestamp_ms": 0, "digest": None}
        files, meta = bot_digest_one("alpha", [], [], True, prev, 42)
        self.assertIn(b"no kept messages", files["chat_digest.md"])
        self.assertEqual(meta, {"last_timestamp_ms": 42, "carried_forward": False})

    def test_bot_digest_one_db_unreadable_carry(self):
        prev = {"exists": True, "last_timestamp_ms": 5, "digest": b"old"}
        files, meta = bot_digest_one("alpha", [], [], False, prev, 99)
        self.assertEqual(files["chat_digest.md"], b"old")
        self.assertEqual(meta["carried_forward"], True)
        self.assertEqual(meta["last_timestamp_ms"], 5)

    def test_project_facts_ordering_identical(self):
        _bots, _cfg, _c1, r1 = self._run()
        _bots, _cfg, _c2, r2 = self._run(fresh_cache=True)
        self.assertIsNotNone(r1.account_files.get("projects/gbrain.md"))
        self.assertEqual(
            r1.account_files.get("projects/gbrain.md"),
            r2.account_files.get("projects/gbrain.md"),
        )
