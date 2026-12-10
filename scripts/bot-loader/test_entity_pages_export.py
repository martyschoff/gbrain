import contextlib
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location("box_export", os.path.join(HERE, "box-export.py"))
box_export = importlib.util.module_from_spec(spec)
sys.modules["box_export"] = box_export
spec.loader.exec_module(box_export)

import entity_pages  # same module object box_export uses


class TestEntityPagesExport(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.config_path = os.path.join(self.temp_dir, "config.json")
        self.project_map_path = os.path.join(self.temp_dir, "project-map.json")
        self.bots_dir = os.path.join(self.temp_dir, "bots")
        self.out_dir = os.path.join(self.temp_dir, "out", "_box-export")

        # Create config
        with open(self.config_path, "w") as f:
            f.write('{"bots": {"alphabot": "' + self.bots_dir + '/alphabot", "ledgerbot": "' + self.bots_dir + '/ledgerbot"}, "export_home": "' + self.temp_dir + '/home", "summary_hosts": [{"label":"lab-1","url":"http://127.0.0.1:9","model":"qwen3-coder:30b"}], "project_map": "' + self.project_map_path + '"}')

        # Create project map
        with open(self.project_map_path, "w") as f:
            f.write('{"version":1,"projects":[{"slug":"alpha","repo":"toolrepo","prs":[],"terms":[]}]}')


        # Create bots dir and files
        for name in ("alphabot", "ledgerbot"):
            os.makedirs(os.path.join(self.bots_dir, name), exist_ok=True)
        with open(os.path.join(self.bots_dir, "alphabot", "profile.json"), "w") as f:
            f.write('{"name":"Alpha Bot","title":"Coding router"}')
        with open(os.path.join(self.bots_dir, "alphabot", "routines.json"), "w") as f:
            f.write('[{"name":"Nightly digest","schedule":"0 3 * * *","prompt":"p"}]')
        with open(os.path.join(self.bots_dir, "ledgerbot", "profile.json"), "w") as f:
            f.write('{"name":"Ledger","title":"CFO assistant"}')

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def test_dry_run(self):
        with patch("box_export.run_log.write_export_run"):
            import io
            stdout_capture = io.StringIO()
            with contextlib.redirect_stdout(stdout_capture):
                result = box_export.main([self.config_path, "--dry-run", "--account", "acct", "--out", self.out_dir])
            output = stdout_capture.getvalue()

        self.assertEqual(result, 0)
        self.assertIn("dry-run entities type=bot written=2", output)
        self.assertIn("dry-run entities type=routine written=1", output)
        self.assertIn("dry-run entities type=machine written=1", output)
        self.assertIn("dry-run entities type=model written=1", output)
        self.assertIn("dry-run entities type=repo written=1", output)
        self.assertIn("dry-run entities type=trip skipped=no_structured_source", output)
        self.assertFalse(os.path.exists(self.out_dir))

    def test_real_run(self):
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run"):
            mock_build_v2.return_value = MagicMock(
                bot_files={},
                bot_meta={},
                account_files={},
                box_files={},
                calls=0,
                stale=[]
            )

            cfg = box_export.export_v2.load_v2_config(self.config_path)
            bots = {"alphabot": os.path.join(self.bots_dir, "alphabot"), "ledgerbot": os.path.join(self.bots_dir, "ledgerbot")}

            result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

            self.assertEqual(result, 0)
            self.assertTrue(os.path.exists(os.path.join(self.out_dir, "bots", "alphabot.md")))
            self.assertTrue(os.path.exists(os.path.join(self.out_dir, "bots", "ledgerbot.md")))
            self.assertTrue(os.path.exists(os.path.join(self.out_dir, "routines", "alphabot-nightly-digest.md")))
            self.assertTrue(os.path.exists(os.path.join(self.out_dir, "machines", "lab-1.md")))
            self.assertTrue(os.path.exists(os.path.join(self.out_dir, "models", "qwen3-coder-30b.md")))
            self.assertTrue(os.path.exists(os.path.join(self.out_dir, "repos", "toolrepo.md")))

            # Check that ledgerbot.md does not contain routines section
            with open(os.path.join(self.out_dir, "bots", "ledgerbot.md"), "r") as f:
                content = f.read()
                self.assertNotIn("routines:", content)
            self.assertEqual(box_export.scan_tree(self.out_dir), [])

    def test_secret_guard(self):
        real_pages, real_report = entity_pages.build_entity_pages(
            {"alphabot": os.path.join(self.bots_dir, "alphabot")}, {})
        self.assertIn("bots/alphabot.md", real_pages)
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run"), \
             patch("box_export.entity_pages.build_entity_pages") as mock_build_entity_pages:
            # First compute a real report
            cfg = box_export.export_v2.load_v2_config(self.config_path)
            bots = {"alphabot": os.path.join(self.bots_dir, "alphabot"), "ledgerbot": os.path.join(self.bots_dir, "ledgerbot")}

            # Now mock to return a page with secret
            mock_build_entity_pages.return_value = (
                {"bots/alphabot.md": ("x " + "pat" + "@" + "example.org\n").encode()},
                real_report
            )

            mock_build_v2.return_value = MagicMock(
                bot_files={},
                bot_meta={},
                account_files={},
                box_files={},
                calls=0,
                stale=[]
            )

            result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

            self.assertEqual(result, 7)
            self.assertFalse(os.path.exists(self.out_dir))


if __name__ == "__main__":
    unittest.main()
