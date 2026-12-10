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

EMAIL = "pat" + "@" + "example.org"


class TestPublicExport(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.config_path = os.path.join(self.temp_dir, "config.json")
        self.project_map_path = os.path.join(self.temp_dir, "project-map.json")
        self.bots_dir = os.path.join(self.temp_dir, "bots")
        self.out_dir = os.path.join(self.temp_dir, "out", "_box-export")
        self.public_config_path = os.path.join(self.temp_dir, "public.json")
        self.src_dir = os.path.join(self.temp_dir, "src")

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

        # Create src dir and files
        os.makedirs(self.src_dir)
        os.makedirs(os.path.join(self.src_dir, "kb", "story"))
        os.makedirs(os.path.join(self.src_dir, "kb", "notes"))
        with open(os.path.join(self.src_dir, "kb", "story", "one.md"), "w") as f:
            f.write("# The Lost Ball\n\nGoldie runs.\n")
        with open(os.path.join(self.src_dir, "kb", "notes", "mail.txt"), "w") as f:
            f.write("keep me\nWrite to " + EMAIL + "\nkeep me too\n")

        # Create public config
        with open(self.public_config_path, "w") as f:
            f.write('''{
    "version": 1,
    "visibility": "world",
    "allow_groups": ["kidbooks","games","dev","travel","fleet"],
    "deny_groups": ["finance-data","danielle-feeds","home-cameras","data-broker-opt-out","family","health"],
    "roots": {"work": "''' + self.src_dir + '''"},
    "limits": {
        "max_file_bytes": 4000,
        "max_total_bytes": 100000,
        "max_dropped_lines": 3
    },
    "deny_paths": [],
    "deny_page_content": [],
    "deny_line_content": [],
    "sources": [
        {
            "id":"books",
            "group":"kidbooks",
            "title":"Kid Books",
            "root":"work",
            "base":"kb",
            "repo":"https://github.com/example-owner/example-repo",
            "include":["story/*.md","notes/*.txt"],
            "exclude":[]
        }
    ]
}''')

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def _cfg(self, public=True):
        cfg = box_export.export_v2.load_v2_config(self.config_path)
        if public:
            cfg["public_projects"] = self.public_config_path
        return cfg

    def test_off_by_default(self):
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

            cfg = self._cfg(public=False)
            bots = {"alphabot": os.path.join(self.bots_dir, "alphabot"), "ledgerbot": os.path.join(self.bots_dir, "ledgerbot")}

            result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

            self.assertEqual(result, 0)
            self.assertFalse(os.path.exists(os.path.join(self.out_dir, "public")))

    def test_dry_run_prints_public_lines(self):
        with patch("box_export.run_log.write_export_run"):
            import io
            stdout_capture = io.StringIO()
            with contextlib.redirect_stdout(stdout_capture):
                cfg = self._cfg(public=True)
                bots = {"alphabot": os.path.join(self.bots_dir, "alphabot"), "ledgerbot": os.path.join(self.bots_dir, "ledgerbot")}
                result = box_export.export_tree(bots, self.out_dir, True, "acct", cfg)
            output = stdout_capture.getvalue()

        self.assertEqual(result, 0)
        self.assertIn("dry-run public group=kidbooks written=3", output)
        self.assertIn("dry-run public total written=3 dropped=0", output)
        self.assertFalse(os.path.exists(self.out_dir))

    def test_real_run_writes_public_pages(self):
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

            cfg = self._cfg(public=True)
            bots = {"alphabot": os.path.join(self.bots_dir, "alphabot"), "ledgerbot": os.path.join(self.bots_dir, "ledgerbot")}

            result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

            self.assertEqual(result, 0)
            self.assertTrue(os.path.exists(os.path.join(self.out_dir, "public", "kidbooks", "books", "story-one.md")))
            self.assertTrue(os.path.exists(os.path.join(self.out_dir, "public", "kidbooks", "books", "notes-mail.md")))
            self.assertTrue(os.path.exists(os.path.join(self.out_dir, "public", "kidbooks", "books", "index.md")))

            with open(os.path.join(self.out_dir, "public", "kidbooks", "books", "story-one.md"), "r") as f:
                content = f.read()
                self.assertIn('visibility: "world"', content)
                self.assertIn("# The Lost Ball", content)

            with open(os.path.join(self.out_dir, "public", "kidbooks", "books", "notes-mail.md"), "r") as f:
                content = f.read()
                self.assertIn("keep me", content)
                self.assertNotIn(EMAIL, content)

    def test_run_log_counts(self):
        run_log_mock = MagicMock()
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run", run_log_mock):
            mock_build_v2.return_value = MagicMock(
                bot_files={},
                bot_meta={},
                account_files={},
                box_files={},
                calls=0,
                stale=[]
            )

            cfg = self._cfg(public=True)
            bots = {"alphabot": os.path.join(self.bots_dir, "alphabot"), "ledgerbot": os.path.join(self.bots_dir, "ledgerbot")}

            result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

            self.assertEqual(result, 0)
            run_log_mock.assert_called()
            # Check the last call's arguments
            call_args = run_log_mock.call_args_list[-1]
            added = call_args[0][5]  # added is 6th positional arg (0-indexed)
            skipped = call_args[0][7]  # skipped is 8th positional arg (0-indexed)
            self.assertGreaterEqual(added, 3)
            self.assertIsInstance(skipped, int)

    def test_bad_public_config_exits(self):
        bad_config_path = os.path.join(self.temp_dir, "bad-public.json")
        with open(bad_config_path, "w") as f:
            f.write('''{
    "version": 1,
    "visibility": "private",
    "allow_groups": ["kidbooks"],
    "deny_groups": [],
    "roots": {"work": "''' + self.src_dir + '''"},
    "limits": {
        "max_file_bytes": 4000,
        "max_total_bytes": 100000,
        "max_dropped_lines": 3
    },
    "deny_paths": [],
    "deny_page_content": [],
    "deny_line_content": [],
    "sources": [
        {
            "id":"books",
            "group":"kidbooks",
            "title":"Kid Books",
            "root":"work",
            "base":"kb",
            "repo":"https://github.com/example-owner/example-repo",
            "include":["story/*.md","notes/*.txt"],
            "exclude":[]
        }
    ]
}''')

        with self.assertRaises(SystemExit) as cm:
            cfg = self._cfg(public=True)
            cfg["public_projects"] = bad_config_path
            bots = {"alphabot": os.path.join(self.bots_dir, "alphabot"), "ledgerbot": os.path.join(self.bots_dir, "ledgerbot")}
            box_export.build_public(cfg)
        self.assertTrue(str(cm.exception.code).startswith("config: public_projects:"))

    def test_secret_guard_on_public_page(self):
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

            with patch("box_export.public_sources.build_public_pages") as mock_build_public:
                mock_build_public.return_value = (
                    {"public/kidbooks/books/x.md": ("x " + EMAIL + "\n").encode()},
                    {
                        "written": {"kidbooks": 1},
                        "dropped": [],
                        "sources": {},
                        "truncated": 0,
                        "lines_dropped": 0,
                        "bytes": 10,
                        "skipped": {"denied_path": 0, "not_text": 0, "missing_root": 0, "no_files": []}
                    }
                )

                cfg = self._cfg(public=True)
                bots = {"alphabot": os.path.join(self.bots_dir, "alphabot"), "ledgerbot": os.path.join(self.bots_dir, "ledgerbot")}

                result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

                self.assertEqual(result, 7)
                self.assertFalse(os.path.exists(self.out_dir))

    def test_dropped_page_counted_and_logged(self):
        dropped_config_path = os.path.join(self.temp_dir, "dropped-public.json")
        with open(dropped_config_path, "w") as f:
            f.write('''{
    "version": 1,
    "visibility": "world",
    "allow_groups": ["kidbooks"],
    "deny_groups": [],
    "roots": {"work": "''' + self.src_dir + '''"},
    "limits": {
        "max_file_bytes": 4000,
        "max_total_bytes": 100000,
        "max_dropped_lines": 3
    },
    "deny_paths": [],
    "deny_page_content": [
        {
            "label":"topic_camera",
            "regex":"(?i)\\\\bcctv\\\\b"
        }
    ],
    "deny_line_content": [],
    "sources": [
        {
            "id":"books",
            "group":"kidbooks",
            "title":"Kid Books",
            "root":"work",
            "base":"kb",
            "repo":"https://github.com/example-owner/example-repo",
            "include":["story/*.md","notes/*.txt"],
            "exclude":[]
        }
    ]
}''')

        with open(os.path.join(self.src_dir, "kb", "notes", "cam.txt"), "w") as f:
            f.write("CCTV")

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

            cfg = self._cfg(public=True)
            cfg["public_projects"] = dropped_config_path
            bots = {"alphabot": os.path.join(self.bots_dir, "alphabot"), "ledgerbot": os.path.join(self.bots_dir, "ledgerbot")}

            import io
            stdout_capture = io.StringIO()
            with contextlib.redirect_stdout(stdout_capture):
                result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

            output = stdout_capture.getvalue()

            self.assertEqual(result, 0)
            self.assertIn("public dropped public/kidbooks/books/notes-cam.md rule=", output)
            self.assertFalse(os.path.exists(os.path.join(self.out_dir, "public", "kidbooks", "books", "notes-cam.md")))


if __name__ == "__main__":
    unittest.main()
