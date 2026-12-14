"""Tests for staging_tree.StagingTree."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from staging_tree import StagingTree


class StagingTreeTest(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.out_dir = os.path.join(self.tmpdir, "out")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_out(self, *entries):
        """Create out_dir with optional top-level entries."""
        os.makedirs(self.out_dir, exist_ok=True)
        for e in entries:
            p = os.path.join(self.out_dir, e)
            if e.endswith("/"):
                os.makedirs(p, exist_ok=True)
            else:
                with open(p, "w") as f:
                    f.write("old")

    # ---- begin ----

    def test_begin_creates_staging(self):
        st = StagingTree(self.out_dir)
        result = st.begin()
        self.assertFalse(result)
        self.assertTrue(os.path.isdir(st.path))

    def test_begin_moves_leftover_to_partial(self):
        st = StagingTree(self.out_dir)
        os.makedirs(os.path.join(st.path, "alpha"))
        with open(os.path.join(st.path, "alpha", "manifest.json"), "w") as f:
            f.write('{"bot_id": "alpha"}')
        result = st.begin()
        self.assertTrue(result)
        self.assertTrue(os.path.isdir(st.path))
        self.assertTrue(os.path.isdir(self.out_dir + ".partial"))
        with open(os.path.join(self.out_dir + ".partial", "alpha", "manifest.json")) as f:
            self.assertEqual(f.read(), '{"bot_id": "alpha"}')

    def test_begin_replaces_older_partial(self):
        st = StagingTree(self.out_dir)
        os.makedirs(self.out_dir + ".partial")
        with open(os.path.join(self.out_dir + ".partial", "old"), "w") as f:
            f.write("old")
        os.makedirs(os.path.join(st.path, "alpha"))
        with open(os.path.join(st.path, "alpha", "manifest.json"), "w") as f:
            f.write('{"bot_id": "alpha"}')
        st.begin()
        self.assertFalse(
            os.path.exists(os.path.join(self.out_dir + ".partial", "old"))
        )

    def test_begin_refuses_empty_out_dir(self):
        with self.assertRaises(ValueError):
            StagingTree("")

    def test_begin_refuses_staging_inside_out_dir(self):
        st = StagingTree(self.out_dir)
        st._staging = os.path.join(self.out_dir, "inner")
        with self.assertRaises(ValueError):
            st.begin()

    def test_begin_refuses_staging_equals_out_dir(self):
        st = StagingTree(self.out_dir)
        st._staging = self.out_dir
        with self.assertRaises(ValueError):
            st.begin()

    # ---- write_bot ----

    def test_write_bot_files_and_completed(self):
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("alpha", {"manifest.json": b"{}", "memory.md": b"mem"})
        self.assertEqual(st.completed, ["alpha"])
        self.assertEqual(
            open(os.path.join(st.path, "alpha", "manifest.json"), "rb").read(),
            b"{}",
        )
        self.assertEqual(
            open(os.path.join(st.path, "alpha", "memory.md"), "rb").read(),
            b"mem",
        )

    def test_write_bot_failure_leaves_nothing(self):
        st = StagingTree(self.out_dir)
        st.begin()
        with self.assertRaises(TypeError):
            st.write_bot("bad", {"a": b"ok", "b": 123})
        self.assertEqual(st.completed, [])
        self.assertFalse(os.path.exists(os.path.join(st.path, "bad")))
        for e in os.listdir(st.path):
            self.assertFalse(e.startswith("."), f"leftover {e}")

    def test_write_bot_replaces_existing(self):
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot", {"f": b"v1"})
        st.write_bot("bot", {"f": b"v2"})
        self.assertEqual(st.completed, ["bot"])
        self.assertEqual(
            open(os.path.join(st.path, "bot", "f"), "rb").read(), b"v2"
        )

    def test_write_bot_invalid_name(self):
        st = StagingTree(self.out_dir)
        st.begin()
        for name in ["", "A", "-x", "a" * 65, "a b", "a/b"]:
            with self.assertRaises(ValueError, msg=name):
                st.write_bot(name, {"f": b"v"})

    def test_write_bot_invalid_rel(self):
        st = StagingTree(self.out_dir)
        st.begin()
        for rel in ["../x", "/abs", "a/../b", "a\\b", ""]:
            with self.assertRaises(ValueError, msg=rel):
                st.write_bot("bot", {rel: b"v"})

    # ---- write_files ----

    def test_write_files_creates_dirs(self):
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_files({"projects/x.md": b"data", "EXPORTED_AT": b"stamp\n"})
        self.assertEqual(
            open(os.path.join(st.path, "projects", "x.md"), "rb").read(),
            b"data",
        )
        self.assertEqual(
            open(os.path.join(st.path, "EXPORTED_AT"), "rb").read(),
            b"stamp\n",
        )

    def test_write_files_rejects_bot_folder_key(self):
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("alpha", {"f": b"v"})
        with self.assertRaises(ValueError):
            st.write_files({"alpha/extra": b"no"})

    def test_write_files_invalid_rel(self):
        st = StagingTree(self.out_dir)
        st.begin()
        with self.assertRaises(ValueError):
            st.write_files({"../escape": b"x"})

    # ---- finalize_full ----

    def test_finalize_full_swaps(self):
        self._make_out("old_file")
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot", {"f": b"v"})
        self.assertTrue(st.finalize_full())
        self.assertTrue(
            os.path.isfile(os.path.join(self.out_dir, "bot", "f"))
        )
        self.assertFalse(os.path.exists(st.path))
        self.assertTrue(
            os.path.isfile(os.path.join(self.out_dir + ".bak", "old_file"))
        )

    def test_finalize_full_guard_hit(self):
        self._make_out("old")
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot", {"f": b"v"})
        self.assertFalse(st.finalize_full(guard=lambda p: ["hit"]))
        self.assertTrue(os.path.isdir(st.path))
        self.assertTrue(os.path.isfile(os.path.join(self.out_dir, "old")))

    def test_finalize_full_first_run(self):
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot", {"f": b"v"})
        self.assertTrue(st.finalize_full())
        self.assertTrue(
            os.path.isfile(os.path.join(self.out_dir, "bot", "f"))
        )
        self.assertFalse(os.path.exists(self.out_dir + ".bak"))

    def test_finalize_full_rename_failure_restores_backup(self):
        self._make_out("old")
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot", {"f": b"v"})
        real_rename = os.rename
        calls = [0]

        def flaky(src, dst):
            calls[0] += 1
            if calls[0] == 2:
                raise OSError("simulated")
            real_rename(src, dst)

        with mock.patch("os.rename", side_effect=flaky):
            with self.assertRaises(OSError):
                st.finalize_full()
        self.assertTrue(os.path.isfile(os.path.join(self.out_dir, "old")))

    # ---- ship_partial ----

    def test_ship_partial_two_of_three_bots(self):
        self._make_out("bot-c/", "projects/", "email/")
        with open(os.path.join(self.out_dir, "bot-c", "manifest.json"), "w") as f:
            f.write("old-c")
        with open(os.path.join(self.out_dir, "projects", "p.md"), "w") as f:
            f.write("proj")
        with open(os.path.join(self.out_dir, "email", "e.md"), "w") as f:
            f.write("mail")
        with open(os.path.join(self.out_dir, "EXPORTED_AT"), "w") as f:
            f.write("old-stamp\n")

        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot-a", {"manifest.json": b"a"})
        st.write_bot("bot-b", {"manifest.json": b"b"})

        result = st.ship_partial(
            "timeout", "2025-01-01T00:00:00Z", "svc-user",
            expected_bots=["bot-a", "bot-b", "bot-c"],
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["completed"], ["bot-a", "bot-b"])
        self.assertEqual(result["carried"], ["bot-c"])
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["reason"], "timeout")
        self.assertEqual(result["account"], "svc-user")

        self.assertTrue(os.path.isdir(os.path.join(self.out_dir, "bot-a")))
        self.assertTrue(os.path.isdir(os.path.join(self.out_dir, "bot-b")))
        self.assertTrue(os.path.isdir(os.path.join(self.out_dir, "bot-c")))
        self.assertTrue(os.path.isdir(os.path.join(self.out_dir, "projects")))
        self.assertTrue(os.path.isdir(os.path.join(self.out_dir, "email")))
        self.assertEqual(
            open(os.path.join(self.out_dir, "EXPORTED_AT")).read(),
            "2025-01-01T00:00:00Z\n",
        )
        with open(os.path.join(self.out_dir, "PARTIAL.json")) as f:
            meta = json.load(f)
        self.assertTrue(meta["partial"])
        self.assertEqual(meta["version"], 1)

        self.assertTrue(os.path.isdir(self.out_dir + ".bak"))
        self.assertFalse(os.path.exists(st.path))
        for e in os.listdir(self.tmpdir):
            self.assertFalse(
                ".tmp-" in e or ".partial-" in e, f"leftover {e}"
            )

    def test_ship_partial_zero_completed_returns_none(self):
        self._make_out("old")
        st = StagingTree(self.out_dir)
        st.begin()
        result = st.ship_partial("err", "stamp", "acct")
        self.assertIsNone(result)
        self.assertTrue(os.path.isfile(os.path.join(self.out_dir, "old")))

    def test_ship_partial_guard_hit(self):
        self._make_out("old")
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot", {"f": b"v"})
        result = st.ship_partial("err", "stamp", "acct", guard=lambda p: ["hit"])
        self.assertIsNone(result)
        self.assertTrue(os.path.isfile(os.path.join(self.out_dir, "old")))

    def test_ship_partial_skips_symlinks(self):
        self._make_out("old")
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot", {"f": b"v"})
        os.symlink("/nonexistent", os.path.join(st.path, "link"))
        result = st.ship_partial("err", "stamp", "acct")
        self.assertIsNotNone(result)
        self.assertFalse(os.path.exists(os.path.join(self.out_dir, "link")))

    def test_ship_partial_skips_tmp_dirs(self):
        self._make_out("old")
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot", {"f": b"v"})
        os.makedirs(os.path.join(st.path, ".x.tmp-1"))
        with open(os.path.join(st.path, ".x.tmp-1", "junk"), "w") as f:
            f.write("junk")
        result = st.ship_partial("err", "stamp", "acct")
        self.assertIsNotNone(result)
        self.assertFalse(os.path.exists(os.path.join(self.out_dir, ".x.tmp-1")))

    def test_ship_partial_staging_wins_over_out_dir(self):
        self._make_out("projects/")
        with open(os.path.join(self.out_dir, "projects", "p.md"), "w") as f:
            f.write("old-proj")
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot", {"f": b"v"})
        st.write_files({"projects/p.md": b"new-proj"})
        result = st.ship_partial("err", "stamp", "acct")
        self.assertIsNotNone(result)
        self.assertEqual(
            open(os.path.join(self.out_dir, "projects", "p.md")).read(),
            "new-proj",
        )

    def test_ship_partial_missing_bots(self):
        self._make_out("bot-c")
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot-a", {"f": b"v"})
        result = st.ship_partial(
            "err", "stamp", "acct",
            expected_bots=["bot-a", "bot-b", "bot-c"],
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["missing"], ["bot-b"])

    # ---- keep_unshipped ----

    def test_keep_unshipped_with_completed(self):
        st = StagingTree(self.out_dir)
        st.begin()
        st.write_bot("bot", {"f": b"v"})
        path = st.keep_unshipped()
        self.assertEqual(path, self.out_dir + ".partial")
        self.assertTrue(os.path.isdir(path))
        self.assertFalse(os.path.exists(st.path))

    def test_keep_unshipped_empty_removes_staging(self):
        st = StagingTree(self.out_dir)
        st.begin()
        path = st.keep_unshipped()
        self.assertIsNone(path)
        self.assertFalse(os.path.exists(st.path))

    # ---- discard ----

    def test_discard_removes_staging(self):
        st = StagingTree(self.out_dir)
        st.begin()
        st.discard()
        self.assertFalse(os.path.exists(st.path))


if __name__ == "__main__":
    unittest.main()
