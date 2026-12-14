import importlib
import io
import json
import os
import stat
import subprocess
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
from test_pr24_r1_fixes import _make_bots, _make_cfg, _write_cfg  # noqa: E402

SCRIPT = str(_HERE / "box-export.py")
HERE = str(_HERE)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _build_figurines(out_dir, designs, make_unreadable=None):
    """
    Create out_dir/figurines/ with manifest and design files.

    *designs* is a dict  {design_name: {rel_path: content_bytes}}.
    *make_unreadable* is an optional set of (design, rel) tuples to chmod 000.
    Returns the manifest dict that was written.
    """
    fig_dir = Path(out_dir) / "figurines"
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
            full = fig_dir / design / rel
            os.chmod(str(full), 0o000)

    return manifest


def _chmod_dir(path, mode):
    """chmod a directory, preserving ability to restore later."""
    os.chmod(path, mode)


def _restore_tree(root):
    """Restore permissions so temp dirs can be removed."""
    for dirpath, dirnames, filenames in os.walk(root):
        for d in dirnames:
            try:
                os.chmod(os.path.join(dirpath, d), 0o755)
            except OSError:
                pass
        for f in filenames:
            try:
                os.chmod(os.path.join(dirpath, f), 0o644)
            except OSError:
                pass
    try:
        os.chmod(root, 0o755)
    except OSError:
        pass


# ===========================================================================
# L-a: carry_figurines and export run
# ===========================================================================

@unittest.skipIf(os.geteuid() == 0, "chmod 000 has no effect as root")
class TestCarryFigurinesUnreadable(unittest.TestCase):
    """L-a cases 1-4: carry_figurines with unreadable dirs/files."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        _restore_tree(self.tmp)
        self._tmp.cleanup()

    # ------------------------------------------------------------------
    # L-a case 1: Previous figurines dir itself unreadable
    # ------------------------------------------------------------------
    def test_figurines_dir_unreadable(self):
        """carry_figurines returns {}, stderr mentions unreadable/unavailable,
        and does NOT contain 'skipped unreadable: 0'."""
        out_dir = os.path.join(self.tmp, "out")
        fig_dir = os.path.join(out_dir, "figurines")
        os.makedirs(fig_dir, exist_ok=True)
        # Put a file inside so the dir is non-empty
        d1 = os.path.join(fig_dir, "d1")
        os.makedirs(d1, exist_ok=True)
        with open(os.path.join(d1, "notes.md"), "w") as fh:
            fh.write("content")

        # Make figurines dir unreadable
        os.chmod(fig_dir, 0o000)

        stderr_buf = io.StringIO()
        with redirect_stderr(stderr_buf):
            result = box_export.carry_figurines(out_dir)

        self.assertEqual(result, {})
        stderr_text = stderr_buf.getvalue()
        self.assertIn("unreadable", stderr_text)
        self.assertIn("unavailable", stderr_text)
        self.assertNotIn("skipped unreadable: 0", stderr_text)

    # ------------------------------------------------------------------
    # L-a case 2: A design subdirectory unreadable, another readable
    # ------------------------------------------------------------------
    def test_one_design_dir_unreadable(self):
        """d1 unreadable, d2 readable: result has d2 files + manifest,
        stderr says some directories were unreadable and how many files
        were carried; no 'skipped unreadable: 0'."""
        out_dir = os.path.join(self.tmp, "out")
        designs = {
            "d1": {"notes.md": b"old notes d1"},
            "d2": {"readme.md": b"readme d2"},
        }
        _build_figurines(out_dir, designs)

        # Make d1 unreadable
        d1_dir = os.path.join(out_dir, "figurines", "d1")
        os.chmod(d1_dir, 0o000)

        stderr_buf = io.StringIO()
        with redirect_stderr(stderr_buf):
            result = box_export.carry_figurines(out_dir)

        stderr_text = stderr_buf.getvalue()
        # d2 files should be present
        d2_key = os.path.join("figurines", "d2", "readme.md")
        self.assertIn(d2_key, result)
        # manifest should be present
        self.assertIn(os.path.join("figurines", "manifest.json"), result)
        # stderr should mention unreadable directories and file count
        self.assertIn("unreadable", stderr_text)
        self.assertIn("carried", stderr_text)
        self.assertNotIn("skipped unreadable: 0", stderr_text)

    # ------------------------------------------------------------------
    # L-a case 3: Unreadable single file still reports "skipped unreadable: 1"
    # ------------------------------------------------------------------
    def test_unreadable_single_file_reports_skipped(self):
        """A single unreadable file still produces 'skipped unreadable: 1'."""
        out_dir = os.path.join(self.tmp, "out")
        designs = {
            "d1": {"a.md": b"aaa", "b.md": b"bbb"},
        }
        _build_figurines(out_dir, designs, make_unreadable=[("d1", "b.md")])

        stderr_buf = io.StringIO()
        with redirect_stderr(stderr_buf):
            result = box_export.carry_figurines(out_dir)

        stderr_text = stderr_buf.getvalue()
        self.assertIn("skipped unreadable: 1", stderr_text)
        # a.md should still be carried
        self.assertIn(os.path.join("figurines", "d1", "a.md"), result)

    # ------------------------------------------------------------------
    # L-a case 4: End-to-end subprocess test
    # ------------------------------------------------------------------
    def test_end_to_end_figurines_dir_unreadable(self):
        """Run exporter as subprocess with previous out containing figurines
        whose directory is chmod 000 and figurines source unavailable.
        Exit code 0, stderr contains expected messages, no traceback."""
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        cfg_path = _write_cfg(self.tmp, cfg)
        out = os.path.join(self.tmp, "out")

        # Create previous figurines with a design dir
        fig_dir = os.path.join(out, "figurines", "d1")
        os.makedirs(fig_dir, exist_ok=True)
        notes = os.path.join(fig_dir, "notes.md")
        with open(notes, "w", encoding="utf-8") as fh:
            fh.write("old notes")

        # Make the figurines directory unreadable
        os.chmod(os.path.join(out, "figurines"), 0o000)

        try:
            proc = subprocess.run(
                [sys.executable, SCRIPT, cfg_path, "--out", out,
                 "--account", "acct"],
                cwd=HERE, timeout=120, capture_output=True, text=True,
            )
        finally:
            # Restore permissions so cleanup works
            try:
                os.chmod(os.path.join(out, "figurines"), 0o755)
            except OSError:
                pass

        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(
            "source unavailable; carrying previous figurines",
            proc.stderr,
        )
        # Should have an honest unreadable warning
        self.assertIn("unreadable", proc.stderr)
        self.assertNotIn("skipped unreadable: 0", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)


# ===========================================================================
# L-b: staging_tree._has_finished_bot
# ===========================================================================

class TestHasFinishedBot(unittest.TestCase):
    """L-b cases 5-7: _has_finished_bot logic."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.staging = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _make_aux_dir(self, name, bot_id="some-id"):
        """Create an auxiliary directory with a manifest containing bot_id."""
        d = os.path.join(self.staging, name)
        os.makedirs(d, exist_ok=True)
        manifest = {"bot_id": bot_id}
        with open(os.path.join(d, "manifest.json"), "w") as fh:
            json.dump(manifest, fh)
        return d

    # ------------------------------------------------------------------
    # L-b case 5: Each auxiliary name with bot_id -> False
    # ------------------------------------------------------------------
    def test_auxiliary_names_with_bot_id_return_false(self):
        aux_names = [
            "figurines", "bots", "machines", "models", "repos",
            "routines", "projects", "email", "model-usage", "public",
            "summary-cache",
        ]
        for name in aux_names:
            with self.subTest(aux_name=name):
                # Fresh staging for each
                staging = os.path.join(self.staging, name + "_test")
                os.makedirs(staging, exist_ok=True)
                d = os.path.join(staging, name)
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "manifest.json"), "w") as fh:
                    json.dump({"bot_id": "test-id"}, fh)
                self.assertFalse(
                    staging_tree._has_finished_bot(staging),
                    f"Auxiliary dir '{name}' with bot_id should return False",
                )

    # ------------------------------------------------------------------
    # L-b case 6: Real bot dir with bot_id -> True; without -> False;
    #             hidden ".x" with bot_id -> False
    # ------------------------------------------------------------------
    def test_real_bot_with_bot_id(self):
        d = os.path.join(self.staging, "alpha")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "manifest.json"), "w") as fh:
            json.dump({"bot_id": "alpha-001"}, fh)
        self.assertTrue(staging_tree._has_finished_bot(self.staging))

    def test_real_bot_without_bot_id(self):
        d = os.path.join(self.staging, "alpha")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "manifest.json"), "w") as fh:
            json.dump({"name": "alpha"}, fh)
        self.assertFalse(staging_tree._has_finished_bot(self.staging))

    def test_hidden_dir_with_bot_id(self):
        d = os.path.join(self.staging, ".x")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "manifest.json"), "w") as fh:
            json.dump({"bot_id": "hidden-id"}, fh)
        self.assertFalse(staging_tree._has_finished_bot(self.staging))

    # ------------------------------------------------------------------
    # L-b case 7: Auxiliary dir with bot_id + real bot with bot_id -> True
    # ------------------------------------------------------------------
    def test_aux_plus_real_bot_returns_true(self):
        # Create auxiliary dir
        aux = os.path.join(self.staging, "bots")
        os.makedirs(aux, exist_ok=True)
        with open(os.path.join(aux, "manifest.json"), "w") as fh:
            json.dump({"bot_id": "aux-id"}, fh)
        # Create real bot
        real = os.path.join(self.staging, "alpha")
        os.makedirs(real, exist_ok=True)
        with open(os.path.join(real, "manifest.json"), "w") as fh:
            json.dump({"bot_id": "alpha-001"}, fh)
        self.assertTrue(staging_tree._has_finished_bot(self.staging))


# ===========================================================================
# L-c: manifest rewrite in carry_figurines
# ===========================================================================

@unittest.skipIf(os.geteuid() == 0, "chmod 000 has no effect as root")
class TestManifestRewrite(unittest.TestCase):
    """L-c cases 8-10: manifest rewriting behaviour."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        _restore_tree(self.tmp)
        self._tmp.cleanup()

    # ------------------------------------------------------------------
    # L-c case 8: Extra top-level keys preserved after rewrite
    # ------------------------------------------------------------------
    def test_extra_keys_preserved_after_rewrite(self):
        """Manifest with extra top-level keys keeps them after rewrite;
        designs filtered to kept files; file_count/byte_count updated."""
        out_dir = os.path.join(self.tmp, "out")
        fig_dir = Path(out_dir) / "figurines"
        fig_dir.mkdir(parents=True, exist_ok=True)

        # Create two designs with files
        designs = {
            "d1": {"a.md": b"aaa", "b.md": b"bbb"},
            "d2": {"c.md": b"ccc"},
        }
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

        # Build manifest with extra keys
        manifest = {
            "version": 1,
            "designs": designs_meta,
            "file_count": total_files,
            "byte_count": total_bytes,
            "generated_by": "synthetic",
            "note": {"k": 1},
        }
        manifest_path = fig_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        # Make one file unreadable
        os.chmod(str(fig_dir / "d1" / "b.md"), 0o000)

        stderr_buf = io.StringIO()
        with redirect_stderr(stderr_buf):
            result = box_export.carry_figurines(out_dir)

        # Check manifest was rewritten
        manifest_key = os.path.join("figurines", "manifest.json")
        self.assertIn(manifest_key, result)
        rewritten = json.loads(result[manifest_key].decode("utf-8"))

        # Extra keys preserved
        self.assertEqual(rewritten["generated_by"], "synthetic")
        self.assertEqual(rewritten["note"], {"k": 1})

        # d1/b.md should be gone, d1/a.md and d2/c.md kept
        self.assertIn("d1", rewritten["designs"])
        self.assertIn("a.md", rewritten["designs"]["d1"]["files"])
        self.assertNotIn("b.md", rewritten["designs"]["d1"]["files"])
        self.assertIn("d2", rewritten["designs"])
        self.assertIn("c.md", rewritten["designs"]["d2"]["files"])

        # file_count and byte_count updated
        # a.md = 3 bytes, c.md = 3 bytes -> 2 files, 6 bytes
        self.assertEqual(rewritten["file_count"], 2)
        self.assertEqual(rewritten["byte_count"], 6)

    # ------------------------------------------------------------------
    # L-c case 9: Manifest whose "designs" is a list -> unchanged
    # ------------------------------------------------------------------
    def test_designs_list_left_as_is(self):
        """Manifest whose 'designs' is a list: carried manifest bytes are
        unchanged (left as-is), no emptying."""
        out_dir = os.path.join(self.tmp, "out")
        fig_dir = Path(out_dir) / "figurines"
        fig_dir.mkdir(parents=True, exist_ok=True)

        # Create a design with a file
        d1 = fig_dir / "d1"
        d1.mkdir(parents=True, exist_ok=True)
        (d1 / "a.md").write_bytes(b"aaa")

        # Manifest with designs as a list
        manifest = {
            "version": 1,
            "designs": ["d1", "d2"],
            "file_count": 1,
            "byte_count": 3,
        }
        manifest_path = fig_dir / "manifest.json"
        original_bytes = json.dumps(manifest).encode("utf-8")
        manifest_path.write_bytes(original_bytes)

        # Make one file unreadable to trigger rewrite logic
        os.chmod(str(d1 / "a.md"), 0o000)

        stderr_buf = io.StringIO()
        with redirect_stderr(stderr_buf):
            result = box_export.carry_figurines(out_dir)

        # The manifest should be dropped (not a dict with dict designs)
        # or left as-is. Per the code: if designs is not a dict, the
        # manifest is deleted from result. Let's verify it's not emptied.
        manifest_key = os.path.join("figurines", "manifest.json")
        # Must be kept, byte-identical (not dropped, not emptied)
        self.assertIn(manifest_key, result)
        self.assertEqual(result[manifest_key], original_bytes)

    # ------------------------------------------------------------------
    # L-c case 10: Rewritten manifest is indented JSON ending with newline
    # ------------------------------------------------------------------
    def test_rewritten_manifest_indented_with_trailing_newline(self):
        """Rewritten manifest is indented JSON (contains '\\n  ') and ends
        with a newline."""
        out_dir = os.path.join(self.tmp, "out")
        fig_dir = Path(out_dir) / "figurines"
        fig_dir.mkdir(parents=True, exist_ok=True)

        # Create two designs
        designs = {
            "d1": {"a.md": b"aaa", "b.md": b"bbb"},
            "d2": {"c.md": b"ccc"},
        }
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

        # Make one file unreadable to trigger rewrite
        os.chmod(str(fig_dir / "d1" / "b.md"), 0o000)

        stderr_buf = io.StringIO()
        with redirect_stderr(stderr_buf):
            result = box_export.carry_figurines(out_dir)

        manifest_key = os.path.join("figurines", "manifest.json")
        self.assertIn(manifest_key, result)
        raw = result[manifest_key].decode("utf-8")

        # Should be indented (contains newline + two spaces)
        self.assertIn("\n  ", raw)
        # Should end with a newline
        self.assertTrue(raw.endswith("\n"))


if __name__ == "__main__":
    unittest.main()
