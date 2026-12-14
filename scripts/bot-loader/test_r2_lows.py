import importlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

# ---------------------------------------------------------------------------
# Module loading
# ---------------------------------------------------------------------------
_HERE = Path(__file__).resolve().parent

if "box_export" not in sys.modules:
    _spec = importlib.util.spec_from_file_location(
        "box_export", str(_HERE / "box-export.py")
    )
    _mod = importlib.util.module_from_spec(_spec)
    sys.modules["box_export"] = _mod
    _spec.loader.exec_module(_mod)

box_export = sys.modules["box_export"]

import staging_tree  # noqa: E402
import test_followup_lows as t  # noqa: E402


# ---------------------------------------------------------------------------
# 1. staging_tree._has_finished_bot
# ---------------------------------------------------------------------------
class TestHasFinishedBot(unittest.TestCase):
    """Tests for staging_tree._has_finished_bot(staging_dir)."""

    def _write_manifest(self, staging_dir, subdir, data):
        """Create *staging_dir/subdir* and write *data* as manifest.json."""
        d = staging_dir / subdir
        d.mkdir(parents=True, exist_ok=True)
        (d / "manifest.json").write_text(json.dumps(data), encoding="utf-8")

    def _write_raw_manifest(self, staging_dir, subdir, raw_text):
        d = staging_dir / subdir
        d.mkdir(parents=True, exist_ok=True)
        (d / "manifest.json").write_text(raw_text, encoding="utf-8")

    # -- "bots" directory ---------------------------------------------------

    def test_bots_no_bot_id_returns_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_manifest(staging, "bots", {"version": 1})
            self.assertFalse(staging_tree._has_finished_bot(staging))

    def test_bots_with_bot_id_returns_false(self):
        """Round 3 L-b: auxiliary dir names are excluded even with a bot_id."""
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_manifest(staging, "bots", {"bot_id": "bots"})
            self.assertFalse(staging_tree._has_finished_bot(staging))

    # -- "repos" directory --------------------------------------------------

    def test_repos_no_bot_id_returns_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_manifest(staging, "repos", {"version": 1})
            self.assertFalse(staging_tree._has_finished_bot(staging))

    def test_repos_with_bot_id_returns_false(self):
        """Round 3 L-b: auxiliary dir names are excluded even with a bot_id."""
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_manifest(staging, "repos", {"bot_id": "my-repo"})
            self.assertFalse(staging_tree._has_finished_bot(staging))

    # -- "routines" directory -----------------------------------------------

    def test_routines_no_bot_id_returns_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_manifest(staging, "routines", {"version": 1})
            self.assertFalse(staging_tree._has_finished_bot(staging))

    def test_routines_with_bot_id_returns_false(self):
        """Round 3 L-b: auxiliary dir names are excluded even with a bot_id."""
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_manifest(staging, "routines", {"bot_id": "my-routine"})
            self.assertFalse(staging_tree._has_finished_bot(staging))

    # -- figurines exclusion ------------------------------------------------

    def test_figurines_with_bot_id_returns_false(self):
        """figurines/ is always skipped even when manifest has bot_id."""
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_manifest(staging, "figurines", {"bot_id": "x"})
            self.assertFalse(staging_tree._has_finished_bot(staging))

    # -- invalid / edge-case manifests --------------------------------------

    def test_invalid_json_returns_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_raw_manifest(staging, "bots", "data")
            self.assertFalse(staging_tree._has_finished_bot(staging))

    def test_empty_bot_id_returns_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_manifest(staging, "bots", {"bot_id": ""})
            self.assertFalse(staging_tree._has_finished_bot(staging))

    def test_non_string_bot_id_returns_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_manifest(staging, "bots", {"bot_id": 5})
            self.assertFalse(staging_tree._has_finished_bot(staging))

    # -- normal alpha bot ---------------------------------------------------

    def test_normal_alpha_bot_returns_true(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            self._write_manifest(staging, "alpha", {"bot_id": "alpha-001"})
            self.assertTrue(staging_tree._has_finished_bot(staging))


# ---------------------------------------------------------------------------
# 2. box_export.carry_figurines
# ---------------------------------------------------------------------------
class TestCarryFigurines(unittest.TestCase):
    """Tests for box_export.carry_figurines(out_dir)."""

    @staticmethod
    def _build_figurines(out_dir, designs, make_unreadable=None):
        """
        Create out_dir/figurines/ with manifest and design files.

        *designs* is a dict  {design_name: {rel_path: content_bytes}}.
        *make_unreadable* is an optional set of (design, rel) tuples to chmod 000.
        Returns the manifest dict that was written.
        """
        fig_dir = out_dir / "figurines"
        fig_dir.mkdir(parents=True, exist_ok=True)

        designs_meta = {}
        total_files = 0
        total_bytes = 0

        for design, files in designs.items():
            file_entries = {}
            for rel, content in files.items():
                full = fig_dir / design / rel
                full.parent.mkdir(parents=True, exist_ok=True)
                full.write_bytes(content)
                size = len(content)
                import hashlib
                sha = hashlib.sha256(content).hexdigest()
                file_entries[rel] = {"size": size, "sha256": sha}
                total_files += 1
                total_bytes += size
            designs_meta[design] = {"files": file_entries}

        manifest = {
            "version": 1,
            "designs": designs_meta,
            "file_count": total_files,
            "byte_count": total_bytes,
        }
        manifest_path = fig_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        if make_unreadable:
            for design, rel in make_unreadable:
                p = fig_dir / design / rel
                os.chmod(p, 0o000)

        return manifest

    def _restore_perms(self, *paths):
        for p in paths:
            try:
                os.chmod(p, 0o644)
            except OSError:
                pass

    def test_unreadable_file_skipped_and_manifest_rewritten(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("cannot test unreadable files as root")

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            d1_content = b"# notes for d1\n"
            d2_content = b"# readme for d2\n"

            self._build_figurines(
                out_dir,
                designs={
                    "d1": {"notes.md": d1_content},
                    "d2": {"readme.txt": d2_content},
                },
                make_unreadable={("d1", "notes.md")},
            )

            unreadable_path = out_dir / "figurines" / "d1" / "notes.md"
            stderr_buf = io.StringIO()
            try:
                with redirect_stderr(stderr_buf):
                    result = box_export.carry_figurines(out_dir)
            finally:
                self._restore_perms(unreadable_path)

            # d1/notes.md must NOT be in result
            self.assertNotIn("figurines/d1/notes.md", result)
            # d2/readme.txt must be in result
            self.assertIn("figurines/d2/readme.txt", result)
            self.assertEqual(result["figurines/d2/readme.txt"], d2_content)

            # Manifest must list only d2/readme.txt
            manifest_bytes = result.get("figurines/manifest.json")
            self.assertIsNotNone(manifest_bytes)
            manifest = json.loads(manifest_bytes)
            self.assertEqual(manifest["file_count"], 1)
            self.assertEqual(manifest["byte_count"], len(d2_content))
            self.assertNotIn("d1", manifest["designs"])
            self.assertIn("d2", manifest["designs"])

            # stderr must mention skipped unreadable
            stderr_text = stderr_buf.getvalue()
            self.assertIn("skipped unreadable: 1", stderr_text)

    def test_all_readable_manifest_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            d1_content = b"# notes\n"
            d2_content = b"# readme\n"

            self._build_figurines(
                out_dir,
                designs={
                    "d1": {"notes.md": d1_content},
                    "d2": {"readme.txt": d2_content},
                },
            )

            # Capture original manifest bytes
            original_manifest = (out_dir / "figurines" / "manifest.json").read_bytes()

            stderr_buf = io.StringIO()
            with redirect_stderr(stderr_buf):
                result = box_export.carry_figurines(out_dir)

            # All files present
            self.assertIn("figurines/d1/notes.md", result)
            self.assertIn("figurines/d2/readme.txt", result)
            self.assertEqual(result["figurines/d1/notes.md"], d1_content)
            self.assertEqual(result["figurines/d2/readme.txt"], d2_content)

            # Manifest bytes must be identical
            self.assertEqual(result["figurines/manifest.json"], original_manifest)

            # No "incomplete" message
            self.assertNotIn("incomplete", stderr_buf.getvalue())

    def test_invalid_manifest_plus_unreadable_drops_manifest(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("cannot test unreadable files as root")

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            fig_dir = out_dir / "figurines"
            fig_dir.mkdir(parents=True)

            # Write invalid manifest
            (fig_dir / "manifest.json").write_text("NOT JSON", encoding="utf-8")

            # Write a readable file
            d1 = fig_dir / "d1"
            d1.mkdir()
            (d1 / "ok.txt").write_bytes(b"ok")

            # Write an unreadable file
            (d1 / "bad.txt").write_bytes(b"bad")
            bad_path = d1 / "bad.txt"
            os.chmod(bad_path, 0o000)

            try:
                stderr_buf = io.StringIO()
                with redirect_stderr(stderr_buf):
                    result = box_export.carry_figurines(out_dir)
            finally:
                self._restore_perms(bad_path)

            # Manifest must be dropped (invalid JSON)
            self.assertNotIn("figurines/manifest.json", result)
            # Readable file should be present
            self.assertIn("figurines/d1/ok.txt", result)
            # Unreadable file should be absent
            self.assertNotIn("figurines/d1/bad.txt", result)


# ---------------------------------------------------------------------------
# 3. Rollback guard: write_root_zip failure after ship_partial
# ---------------------------------------------------------------------------
class TestRollbackGuard(unittest.TestCase):
    def test_rollback_failure_returns_8(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            t._seed_out_dir(out, t.BOT_NAMES, extra_files={"KEEP.txt": b"previous-marker\n"})
            cfg = t._make_cfg(tmp)
            builder = t.make_builder(
                deliver_names=t.BOT_NAMES[:1],
                stop_after=1,
                checkpoint_files={"chat_digest.md": b"checkpoint\n"},
                final_files={"chat_digest.md": b"final\n"},
            )

            def boom(*args, **kwargs):
                raise OSError("zip write failed")

            real_rename = os.rename

            def bad_rename(src, dst, *a, **k):
                if str(dst).endswith(".partial"):
                    raise OSError("rename fail")
                return real_rename(src, dst, *a, **k)

            with mock.patch.object(os, "rename", side_effect=bad_rename):
                rc, err = t._run_export_tree(
                    t._make_bots(tmp), out, cfg, ship_partial=True,
                    builder=builder, write_root_zip=boom,
                )
            self.assertEqual(rc, 8)
            self.assertIn("partial publish rollback failed", err)
            self.assertNotIn("Traceback", err)
