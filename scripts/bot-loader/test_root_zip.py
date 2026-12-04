import os, unittest, tempfile, zipfile, time
from unittest.mock import patch

import importlib.util
_HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("box_export", os.path.join(_HERE, "box-export.py"))
box_export = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(box_export)

class TestWriteRootZip(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.out_dir = os.path.join(self.tmpdir.name, "out")
        os.makedirs(self.out_dir)
        self.zip_path = os.path.join(self.tmpdir.name, "test.zip")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_basic_zip_structure(self):
        # Setup fake tree
        exported_at = os.path.join(self.out_dir, "EXPORTED_AT")
        with open(exported_at, "w") as f:
            f.write("2023-01-01T00:00:00Z")
        with open(os.path.join(self.out_dir, "project-map.json"), "w") as f:
            f.write("{}")

        bot_dirs = ["friedman", "erasmus"]
        for bot in bot_dirs:
            bot_dir = os.path.join(self.out_dir, bot)
            os.makedirs(bot_dir)
            with open(os.path.join(bot_dir, "profile.json"), "w") as f:
                f.write("{}")
            with open(os.path.join(bot_dir, "memory.md"), "w") as f:
                f.write("# Memory")
            with open(os.path.join(bot_dir, "routines.md"), "w") as f:
                f.write("# Routines")
            with open(os.path.join(bot_dir, "manifest.json"), "w") as f:
                f.write("{}")

        for subdir, fname in (("projects", "gbrain.md"), ("email", "email-digest.md"), ("model-usage", "2026-12-02.csv")):
            os.makedirs(os.path.join(self.out_dir, subdir))
            with open(os.path.join(self.out_dir, subdir, fname), "w") as f:
                f.write("x")

        # Call function
        entry_count, zip_size = box_export.write_root_zip(self.out_dir, self.zip_path)

        # Verify zip contents
        with zipfile.ZipFile(self.zip_path, 'r') as zipf:
            names = zipf.namelist()
            self.assertNotIn("out/", names)
            for name in names:
                self.assertFalse(name.startswith("out/"), f"Entry {name} starts with 'out/'")

            # Check directory entries
            dir_entries = [n for n in names if n.endswith("/")]
            expected_dirs = ["friedman/", "erasmus/", "projects/", "email/", "model-usage/"]
            for expected_dir in expected_dirs:
                self.assertIn(expected_dir, dir_entries)

            # Count files and dirs
            file_count = len(names) - len(dir_entries)
            self.assertEqual(entry_count, file_count + len(dir_entries))

        # Check EXPORTED_AT content preserved
        with open(exported_at, "r") as f:
            exported_content = f.read()
        self.assertIn("2023-01-01T00:00:00Z", exported_content)

    def test_zip_mtime(self):
        # Setup EXPORTED_AT with fixed mtime
        exported_at = os.path.join(self.out_dir, "EXPORTED_AT")
        with open(exported_at, "w") as f:
            f.write("2023-01-01T00:00:00Z")
        old_mtime = time.mktime(time.strptime("2023-01-01 00:00:00", "%Y-%m-%d %H:%M:%S"))
        os.utime(exported_at, (old_mtime, old_mtime))

        # Call function
        box_export.write_root_zip(self.out_dir, self.zip_path)

        # Verify zip mtime matches EXPORTED_AT
        zip_mtime = os.path.getmtime(self.zip_path)
        self.assertAlmostEqual(zip_mtime, old_mtime, delta=1.0)

    def test_failure_preserves_existing_zip(self):
        # Create existing zip
        with open(self.zip_path, "wb") as f:
            f.write(b"existing content")

        # Mock to raise exception
        with patch.object(box_export.zipfile, 'ZipFile') as mock_zip:
            mock_zip.side_effect = OSError("Mocked error")
            with self.assertRaises(OSError):
                box_export.write_root_zip(self.out_dir, self.zip_path)

            # Check existing zip unchanged
            with open(self.zip_path, "rb") as f:
                content = f.read()
            self.assertEqual(content, b"existing content")

            # Check no temp file remains
            temp_files = [f for f in os.listdir(self.tmpdir.name) if f.startswith(".gbrain-box-export.zip.")]
            self.assertEqual(len(temp_files), 0)

    def test_symlinks_skipped(self):
        # Create symlinked files and dirs
        real_file = os.path.join(self.out_dir, "real.txt")
        with open(real_file, "w") as f:
            f.write("real content")

        real_dir = os.path.join(self.out_dir, "real_dir")
        os.makedirs(real_dir)
        with open(os.path.join(real_dir, "file.txt"), "w") as f:
            f.write("dir content")

        symlink_file = os.path.join(self.out_dir, "symlink.txt")
        os.symlink(real_file, symlink_file)

        symlink_dir = os.path.join(self.out_dir, "symlink_dir")
        os.symlink(real_dir, symlink_dir)

        # Call function
        entry_count, zip_size = box_export.write_root_zip(self.out_dir, self.zip_path)

        # Verify symlinks not in zip
        with zipfile.ZipFile(self.zip_path, 'r') as zipf:
            names = zipf.namelist()
            self.assertNotIn("symlink.txt", names)
            self.assertNotIn("symlink_dir/", names)

    def test_no_entry_starts_with_out(self):
        # Setup tree
        exported_at = os.path.join(self.out_dir, "EXPORTED_AT")
        with open(exported_at, "w") as f:
            f.write("2023-01-01T00:00:00Z")
        with open(os.path.join(self.out_dir, "project-map.json"), "w") as f:
            f.write("{}")

        # Call function
        entry_count, zip_size = box_export.write_root_zip(self.out_dir, self.zip_path)

        # Verify no entries start with "out/"
        with zipfile.ZipFile(self.zip_path, 'r') as zipf:
            names = zipf.namelist()
            for name in names:
                self.assertFalse(name.startswith("out/"))

if __name__ == '__main__':
    unittest.main()
