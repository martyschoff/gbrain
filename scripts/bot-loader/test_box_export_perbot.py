import contextlib
import importlib.util
import io
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location(
    "box_export",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "box-export.py"),
)
box_export = importlib.util.module_from_spec(spec)
sys.modules["box_export"] = box_export
spec.loader.exec_module(box_export)

BOTS = ("alpha", "beta", "gamma")
FAKE_RESULT_ATTRS = dict(
    bot_files={}, bot_meta={}, account_files={}, box_files={}, calls=0, stale=[],
)


def _write_profile(root, bot_id, bot_name):
    d = Path(root) / bot_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "profile.json").write_text(
        json.dumps({"id": bot_id, "name": bot_name}), encoding="utf-8")
    return str(d)


def _make_bots(tmp, names=BOTS):
    return {n: _write_profile(tmp, n, n.title()) for n in names}


def _mock_result(bot_names, bot_meta=None):
    m = MagicMock(**FAKE_RESULT_ATTRS)
    m.bot_files = {n: {"chat_digest.md": f"digest for {n}\n".encode()} for n in bot_names}
    m.bot_meta = bot_meta or {n: {"last_timestamp_ms": 5, "carried_forward": False}
                              for n in bot_names}
    return m


def _fake_build_v2(bot_names, stop_after=None, cb=None,
                   on_error=None, sigterm_bot=None):
    """Return a side_effect for build_v2 that calls cb per bot."""
    def _run(bots, cfg, out_dir, account,
             catch_up=False, stop_check=None, deadline=None, on_bot_done=None):
        done = []
        for i, name in enumerate(bot_names):
            if stop_after is not None and i >= stop_after:
                raise box_export.export_v2.StopReached()
            if on_error is not None and i == on_error:
                raise OSError(f"simulated write failure for {name}")
            if sigterm_bot == name:
                os.kill(os.getpid(), signal.SIGTERM)
            on_bot_done(name,
                        {"chat_digest.md": f"digest for {name}\n".encode()},
                        {"last_timestamp_ms": 5, "carried_forward": False})
            done.append(name)
        return _mock_result(done)
    return _run


def _make_cfg(tmp, **extra):
    cfg = {"export_home": os.path.join(tmp, "export_home")}
    cfg.update(extra)
    return cfg


def _seed_out_dir(out_dir, bot_names, extra_files=None):
    """Pre-create a previous published tree with marker files."""
    for n in bot_names:
        d = Path(out_dir) / n
        d.mkdir(parents=True, exist_ok=True)
        (d / "chat_digest.md").write_text(f"old digest {n}\n")
        (d / "manifest.json").write_text(json.dumps({"id": n}))
    Path(out_dir, "EXPORTED_AT").write_text("2025-01-01T00:00:00Z")
    if extra_files:
        for rel, content in extra_files.items():
            p = Path(out_dir) / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)


def _read(path):
    return Path(path).read_text(encoding="utf-8")


def _exists(path):
    return Path(path).exists()


def _subdirs(path):
    p = Path(path)
    return sorted(d.name for d in p.iterdir() if d.is_dir()) if p.is_dir() else []


def _figurine_tree(tmp):
    """Create a fake designs tree and return its root path."""
    root = os.path.join(tmp, "fake_designs")
    d1 = os.path.join(root, "d1")
    os.makedirs(d1, exist_ok=True)
    Path(d1, "notes.md").write_text("# Design d1\nNotes here.\n")
    Path(d1, "job.json").write_text(json.dumps({"id": "d1", "status": "done"}))
    Path(d1, "concept").mkdir(exist_ok=True)
    Path(d1, "concept", "readme.txt").write_text("concept readme\n")
    Path(d1, "model.stl").write_bytes(b"\x00" * 16)
    Path(d1, "preview.png").write_bytes(b"\x89PNG" + b"\x00" * 12)
    Path(d1, "part.3mf").write_bytes(b"\x00" * 8)
    return root


def _figurine_cfg(tmp, root=None):
    return {"enabled": True, "source": "local",
            "root": root or _figurine_tree(tmp)}


def _fig_out(out_dir, *parts):
    return str(Path(out_dir, "figurines", *parts))


class TestPerBotExport(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, "out")
        self.bots = _make_bots(self.tmp)
        self.cfg = _make_cfg(self.tmp)
        self._patches = [
            patch("box_export.export_v2.build_v2"),
            patch("box_export.run_lock.acquire", return_value=MagicMock()),
            patch("box_export.run_lock.release"),
            patch("box_export.run_lock.stop_instant",
                  return_value=datetime.now(timezone.utc)),
            patch("box_export.run_lock.catchup_refusal", return_value=None),
        ]
        self.mocks = [p.start() for p in self._patches]
        self.mock_build = self.mocks[0]

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, dry_run=False, ship_partial=False, **cfg_kw):
        cfg = _make_cfg(self.tmp, **cfg_kw)
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            rc = box_export.export_tree(
                self.bots, self.out, dry_run, "acct", cfg,
                ship_partial=ship_partial)
        return rc, err.getvalue(), out.getvalue()

    # ---- 1. full run with 3 bots ----

    def test_full_run_three_bots(self):
        self.mock_build.side_effect = _fake_build_v2(BOTS)
        rc, _, _ = self._run()
        self.assertEqual(rc, 0)
        for name in BOTS:
            d = Path(self.out) / name
            self.assertTrue(d.is_dir(), f"{name} dir missing")
            self.assertTrue((d / "manifest.json").is_file())
            self.assertTrue((d / "chat_digest.md").is_file())
        self.assertTrue((Path(self.out) / "EXPORTED_AT").is_file())
        self.assertFalse(_exists(self.out + ".staging"))
        self.assertEqual(self.mock_build.call_count, 1)

    # ---- 2. checkpoint written during run ----

    def test_checkpoint_written_during_run(self):
        observed = {}

        def build(bots, cfg, out_dir, account,
                  catch_up=False, stop_check=None, deadline=None, on_bot_done=None):
            on_bot_done("alpha",
                        {"chat_digest.md": b"digest for alpha\n"},
                        {"last_timestamp_ms": 5, "carried_forward": False})
            observed["staging_alpha_manifest"] = _exists(
                os.path.join(out_dir + ".staging", "alpha", "manifest.json"))
            observed["staging_alpha_digest"] = _exists(
                os.path.join(out_dir + ".staging", "alpha", "chat_digest.md"))
            observed["out_dir_absent"] = not _exists(out_dir)
            return _mock_result(["alpha"])

        self.mock_build.side_effect = build
        rc, _, _ = self._run()
        self.assertEqual(rc, 0)
        self.assertTrue(observed["staging_alpha_manifest"])
        self.assertTrue(observed["staging_alpha_digest"])
        self.assertTrue(observed["out_dir_absent"])

    # ---- 3. stop after 2 of 3, ship_partial=False ----

    def test_stop_after_two_no_partial(self):
        _seed_out_dir(self.out, BOTS, {"marker.txt": "keep"})
        self.mock_build.side_effect = _fake_build_v2(BOTS, stop_after=2)
        rc, err, _ = self._run(ship_partial=False)
        self.assertEqual(rc, 6)
        self.assertIn("previous tree kept; publish skipped", err)
        self.assertIn("2 finished bots kept unpublished", err)
        self.assertEqual(_read(os.path.join(self.out, "marker.txt")), "keep")
        partial = self.out + ".partial"
        self.assertTrue(_exists(partial))
        self.assertEqual(_subdirs(partial), ["alpha", "beta"])
        self.assertFalse(_exists(self.out + ".staging"))

    # ---- 4. stop after 2 of 3, ship_partial=True ----

    def test_stop_after_two_with_partial(self):
        _seed_out_dir(self.out, BOTS, {"projects/p.md": "# project"})
        self.mock_build.side_effect = _fake_build_v2(BOTS, stop_after=2)
        rc, err, _ = self._run(ship_partial=True)
        self.assertEqual(rc, 6)
        self.assertIn("partial tree published (2 of 3 bots)", err)
        for name in ("alpha", "beta"):
            self.assertIn("digest for " + name,
                          _read(os.path.join(self.out, name, "chat_digest.md")))
        self.assertIn("old digest gamma",
                      _read(os.path.join(self.out, "gamma", "chat_digest.md")))
        self.assertTrue(_exists(os.path.join(self.out, "projects", "p.md")))
        pj = json.loads(_read(os.path.join(self.out, "PARTIAL.json")))
        self.assertTrue(pj["partial"])
        self.assertEqual(pj["reason"], "stop_reached")
        self.assertEqual(sorted(pj["completed"]), ["alpha", "beta"])
        self.assertEqual(pj["carried"], ["gamma"])
        self.assertTrue(_exists(os.path.join(self.out, "EXPORTED_AT")))
        zp = os.path.join(os.path.dirname(self.out), "gbrain-box-export.zip")
        self.assertTrue(_exists(zp))
        with zipfile.ZipFile(zp) as zf:
            self.assertIn("PARTIAL.json", zf.namelist())
        self.assertTrue(_exists(self.out + ".bak"))
        self.assertFalse(_exists(self.out + ".staging"))

    # ---- 5. stop with zero finished bots, ship_partial=True ----

    def test_stop_zero_bots_partial(self):
        _seed_out_dir(self.out, BOTS)
        self.mock_build.side_effect = _fake_build_v2(BOTS, stop_after=0)
        rc, _, _ = self._run(ship_partial=True)
        self.assertEqual(rc, 6)
        self.assertFalse(_exists(os.path.join(self.out, "PARTIAL.json")))

    # ---- 6. secret in carried file blocks partial ----

    def test_secret_in_carried_file_blocks_partial(self):
        secret = "pass" + "word: hunter2hunter2xx"
        _seed_out_dir(self.out, BOTS, {"projects/leak.txt": secret})
        self.mock_build.side_effect = _fake_build_v2(BOTS, stop_after=2)
        rc, _, _ = self._run(ship_partial=True)
        self.assertEqual(rc, 6)
        self.assertFalse(_exists(os.path.join(self.out, "PARTIAL.json")))

    # ---- 7. OSError during write_bot ----

    def test_oserror_during_write_bot(self):
        real_write = box_export.staging_tree.StagingTree.write_bot
        call_n = [0]

        def flaky(self, name, files):
            call_n[0] += 1
            if call_n[0] == 2:
                raise OSError("disk full")
            return real_write(self, name, files)

        self.mock_build.side_effect = _fake_build_v2(BOTS)
        with patch.object(box_export.staging_tree.StagingTree,
                          "write_bot", flaky):
            with self.assertRaises(OSError):
                self._run(ship_partial=False)
        self.assertFalse(_exists(os.path.join(self.out + ".staging", "beta")))
        self.assertTrue(_exists(os.path.join(self.out + ".partial", "alpha")))

    # ---- 8. SIGTERM handling ----

    def test_sigterm_returns_6(self):
        old_handler = signal.getsignal(signal.SIGTERM)
        self.mock_build.side_effect = _fake_build_v2(
            BOTS, sigterm_bot="beta")
        if threading.current_thread() is not threading.main_thread():
            self.skipTest("SIGTERM test requires main thread")
        rc, _, _ = self._run(ship_partial=False)
        self.assertEqual(rc, 6)
        self.assertTrue(_exists(os.path.join(self.out + ".partial", "alpha")))
        self.assertIs(signal.getsignal(signal.SIGTERM), old_handler)

    # ---- 9. leftover staging from killed run ----

    def test_leftover_staging_moved_aside(self):
        stale = os.path.join(self.out + ".staging", "zed")
        os.makedirs(stale)
        Path(stale, "manifest.json").write_text('{"bot_id": "zed"}')
        self.mock_build.side_effect = _fake_build_v2(BOTS)
        rc, err, _ = self._run()
        self.assertEqual(rc, 0)
        self.assertIn("kept leftover staging", err)
        self.assertNotIn("zed", _subdirs(self.out))

    # ---- 10. figurines full run ----

    def test_figurines_full_run(self):
        froot = _figurine_tree(self.tmp)
        self.mock_build.side_effect = _fake_build_v2(BOTS)
        rc, _, stdout = self._run(figurines=_figurine_cfg(self.tmp, froot))
        self.assertEqual(rc, 0)
        for rel in ("d1/notes.md", "d1/job.json", "d1/concept/readme.txt"):
            self.assertTrue(_exists(_fig_out(self.out, *rel.split("/"))),
                            f"missing {rel}")
        self.assertTrue(_exists(_fig_out(self.out, "manifest.json")))
        for dirpath, _, filenames in os.walk(self.out):
            for fn in filenames:
                self.assertNotIn(Path(fn).suffix,
                                 (".stl", ".png", ".3mf"),
                                 f"binary leaked: {fn}")
        self.assertTrue(any(line.startswith("figurines ")
                            for line in stdout.splitlines()))

    # ---- 11. figurines secret handling ----

    def test_figurines_secret_scrubbed(self):
        froot = _figurine_tree(self.tmp)
        secret = "pass" + "word: hunter2hunter2xx"
        Path(froot, "d1", "notes.md").write_text(
            f"# Design d1\n{secret}\nSafe line here.\n")
        self.mock_build.side_effect = _fake_build_v2(BOTS)
        rc, _, _ = self._run(figurines=_figurine_cfg(self.tmp, froot))
        self.assertEqual(rc, 0)
        notes = _read(_fig_out(self.out, "d1", "notes.md"))
        self.assertNotIn("hunter2hunter2xx", notes)
        self.assertIn("Safe line here.", notes)
        self.assertEqual(box_export.scan_tree(self.out), [])

    # ---- 12. figurines source unavailable ----

    def test_figurines_source_unavailable(self):
        bad_root = os.path.join(self.tmp, "nonexistent_dir")
        _seed_out_dir(self.out, BOTS,
                      {"figurines/d1/old.md": "old figurine"})
        self.mock_build.side_effect = _fake_build_v2(BOTS)
        rc, err, _ = self._run(ship_partial=True,
                               figurines=_figurine_cfg(self.tmp, bad_root))
        self.assertEqual(rc, 0)
        self.assertIn("source unavailable", err)
        self.assertTrue(_exists(_fig_out(self.out, "d1", "old.md")))

    # ---- 13. dry_run with figurines ----

    def test_dry_run_figurines(self):
        froot = _figurine_tree(self.tmp)
        self.mock_build.side_effect = _fake_build_v2(BOTS)
        rc, _, stdout = self._run(dry_run=True,
                                  figurines=_figurine_cfg(self.tmp, froot))
        self.assertEqual(rc, 0)
        self.assertIn("dry-run figurines", stdout)
        self.assertFalse(_exists(self.out))
        self.assertFalse(_exists(self.out + ".staging"))

    # ---- 14a. no figurines key ----

    def test_no_figurines_key(self):
        self.mock_build.side_effect = _fake_build_v2(BOTS)
        rc, _, stdout = self._run()
        self.assertEqual(rc, 0)
        self.assertFalse(_exists(os.path.join(self.out, "figurines")))
        self.assertFalse(any("figurines" in ln for ln in stdout.splitlines()))

    # ---- 14b. invalid figurines config ----

    def test_invalid_figurines_config(self):
        self.mock_build.side_effect = _fake_build_v2(BOTS)
        with self.assertRaises(ValueError) as ctx:
            self._run(figurines={"enabled": True, "source": "local"})
        self.assertIn("root", str(ctx.exception))

    # ---- 15a. main() rejects --ship-partial ----

    def test_main_rejects_ship_partial(self):
        cfg_path = os.path.join(self.tmp, "cfg.json")
        Path(cfg_path).write_text(json.dumps({
            "bots": {"alpha": self.bots["alpha"]},
            "export_home": os.path.join(self.tmp, "eh"),
        }))
        with self.assertRaises(SystemExit) as ctx:
            box_export.main([
                cfg_path, "--out", self.out, "--account", "x",
                "--ship-partial", "--fail-closed", "--source", "s"])
        self.assertIn("--ship-partial", str(ctx.exception))

    # ---- 15b. main() passes ship_partial to export_tree ----

    def test_main_passes_ship_partial(self):
        cfg_path = os.path.join(self.tmp, "cfg.json")
        Path(cfg_path).write_text(json.dumps({
            "bots": {"alpha": self.bots["alpha"]},
            "export_home": os.path.join(self.tmp, "eh"),
        }))
        with patch.object(box_export, "export_tree", return_value=0) as mock_et:
            box_export.main([
                cfg_path, "--out", self.out, "--account", "x",
                "--ship-partial"])
            mock_et.assert_called_once()
            _, kwargs = mock_et.call_args
            self.assertTrue(kwargs.get("ship_partial"))


if __name__ == "__main__":
    unittest.main()
