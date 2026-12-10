import contextlib
import importlib.util
import io
import json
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


class TestPublicExportGuard(unittest.TestCase):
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
    "deny_groups": ["finance-data","finance-feeds","home-cameras","data-broker-opt-out","family","health"],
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

    def _report(self):
        """Return the standard report dict shape used by the secret-guard test."""
        return {
            "written": {"kidbooks": 1},
            "dropped": [],
            "sources": {},
            "truncated": 0,
            "lines_dropped": 0,
            "bytes": 10,
            "skipped": {
                "denied_path": 0,
                "not_text": 0,
                "missing_root": 0,
                "no_files": [],
            },
        }

    def _mock_build_v2(self):
        """Return a MagicMock that stands in for build_v2."""
        return MagicMock(
            bot_files={},
            bot_meta={},
            account_files={},
            box_files={},
            calls=0,
            stale=[],
        )

    # ------------------------------------------------------------------ #
    # 1. test_hostport_url_page_exits_7
    # ------------------------------------------------------------------ #
    def test_hostport_url_page_exits_7(self):
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run"):
            mock_build_v2.return_value = self._mock_build_v2()

            with patch("box_export.public_sources.build_public_pages") as mock_build_public:
                mock_build_public.return_value = (
                    {"public/kidbooks/books/x.md": b"reach it at http://alpha1:8126/ now\n"},
                    self._report(),
                )

                cfg = self._cfg(public=True)
                bots = {
                    "alphabot": os.path.join(self.bots_dir, "alphabot"),
                    "ledgerbot": os.path.join(self.bots_dir, "ledgerbot"),
                }

                result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

                self.assertEqual(result, 7)
                self.assertFalse(os.path.exists(self.out_dir))

    # ------------------------------------------------------------------ #
    # 2. test_ipv4_page_exits_7
    # ------------------------------------------------------------------ #
    def test_ipv4_page_exits_7(self):
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run"):
            mock_build_v2.return_value = self._mock_build_v2()

            with patch("box_export.public_sources.build_public_pages") as mock_build_public:
                mock_build_public.return_value = (
                    {"public/kidbooks/books/x.md": ("host " + ("192.0.2" + ".17") + " is up\n").encode()},
                    self._report(),
                )

                cfg = self._cfg(public=True)
                bots = {
                    "alphabot": os.path.join(self.bots_dir, "alphabot"),
                    "ledgerbot": os.path.join(self.bots_dir, "ledgerbot"),
                }

                result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

                self.assertEqual(result, 7)
                self.assertFalse(os.path.exists(self.out_dir))

    # ------------------------------------------------------------------ #
    # 3. test_drive_path_page_exits_7
    # ------------------------------------------------------------------ #
    def test_drive_path_page_exits_7(self):
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run"):
            mock_build_v2.return_value = self._mock_build_v2()

            with patch("box_export.public_sources.build_public_pages") as mock_build_public:
                mock_build_public.return_value = (
                    {"public/kidbooks/books/x.md": (r"see I:\alpha\store here" + "\n").encode()},
                    self._report(),
                )

                cfg = self._cfg(public=True)
                bots = {
                    "alphabot": os.path.join(self.bots_dir, "alphabot"),
                    "ledgerbot": os.path.join(self.bots_dir, "ledgerbot"),
                }

                result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

                self.assertEqual(result, 7)
                self.assertFalse(os.path.exists(self.out_dir))

    # ------------------------------------------------------------------ #
    # 4. test_private_fqdn_page_exits_7
    # ------------------------------------------------------------------ #
    def test_private_fqdn_page_exits_7(self):
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run"):
            mock_build_v2.return_value = self._mock_build_v2()

            with patch("box_export.public_sources.build_public_pages") as mock_build_public:
                mock_build_public.return_value = (
                    {"public/kidbooks/books/x.md": ("box " + "alpha1.lab" + ".local" + " is up\n").encode()},
                    self._report(),
                )

                cfg = self._cfg(public=True)
                bots = {
                    "alphabot": os.path.join(self.bots_dir, "alphabot"),
                    "ledgerbot": os.path.join(self.bots_dir, "ledgerbot"),
                }

                result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

                self.assertEqual(result, 7)
                self.assertFalse(os.path.exists(self.out_dir))

    # ------------------------------------------------------------------ #
    # 5. test_smb_line_page_exits_7
    # ------------------------------------------------------------------ #
    def test_smb_line_page_exits_7(self):
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run"):
            mock_build_v2.return_value = self._mock_build_v2()

            with patch("box_export.public_sources.build_public_pages") as mock_build_public:
                mock_build_public.return_value = (
                    {"public/kidbooks/books/x.md": b"smbclient reaches port 445\n"},
                    self._report(),
                )

                cfg = self._cfg(public=True)
                bots = {
                    "alphabot": os.path.join(self.bots_dir, "alphabot"),
                    "ledgerbot": os.path.join(self.bots_dir, "ledgerbot"),
                }

                result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

                self.assertEqual(result, 7)
                self.assertFalse(os.path.exists(self.out_dir))

    # ------------------------------------------------------------------ #
    # 6. test_clean_page_exits_0_and_writes_tree
    # ------------------------------------------------------------------ #
    def test_clean_page_exits_0_and_writes_tree(self):
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run"):
            mock_build_v2.return_value = self._mock_build_v2()

            with patch("box_export.public_sources.build_public_pages") as mock_build_public:
                mock_build_public.return_value = (
                    {"public/kidbooks/books/x.md": b"# Title\n\nGoldie runs. alpha1 and beta2 stay named.\n"},
                    self._report(),
                )

                cfg = self._cfg(public=True)
                bots = {
                    "alphabot": os.path.join(self.bots_dir, "alphabot"),
                    "ledgerbot": os.path.join(self.bots_dir, "ledgerbot"),
                }

                result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

                self.assertEqual(result, 0)
                self.assertTrue(
                    os.path.exists(
                        os.path.join(self.out_dir, "public", "kidbooks", "books", "x.md")
                    )
                )

    # ------------------------------------------------------------------ #
    # 7. test_stderr_has_no_matched_text
    # ------------------------------------------------------------------ #
    def test_stderr_has_no_matched_text(self):
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run"):
            mock_build_v2.return_value = self._mock_build_v2()

            with patch("box_export.public_sources.build_public_pages") as mock_build_public:
                mock_build_public.return_value = (
                    {"public/kidbooks/books/x.md": b"reach it at http://alpha1:8126/ now\n"},
                    self._report(),
                )

                cfg = self._cfg(public=True)
                bots = {
                    "alphabot": os.path.join(self.bots_dir, "alphabot"),
                    "ledgerbot": os.path.join(self.bots_dir, "ledgerbot"),
                }

                stderr_capture = io.StringIO()
                with contextlib.redirect_stderr(stderr_capture):
                    result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

                stderr_output = stderr_capture.getvalue()

                self.assertEqual(result, 7)
                self.assertNotIn("alpha1:8126", stderr_output)
                self.assertIn("infra rule hit", stderr_output)

    # ------------------------------------------------------------------ #
    # 8. test_run_log_records_infra_guard
    # ------------------------------------------------------------------ #
    def test_run_log_records_infra_guard(self):
        run_log_mock = MagicMock()
        with patch("box_export.export_v2.build_v2") as mock_build_v2, \
             patch("box_export.run_lock.acquire"), \
             patch("box_export.run_lock.release"), \
             patch("box_export.run_log.write_export_run", run_log_mock):
            mock_build_v2.return_value = self._mock_build_v2()

            with patch("box_export.public_sources.build_public_pages") as mock_build_public:
                mock_build_public.return_value = (
                    {"public/kidbooks/books/x.md": b"reach it at http://alpha1:8126/ now\n"},
                    self._report(),
                )

                cfg = self._cfg(public=True)
                bots = {
                    "alphabot": os.path.join(self.bots_dir, "alphabot"),
                    "ledgerbot": os.path.join(self.bots_dir, "ledgerbot"),
                }

                result = box_export.export_tree(bots, self.out_dir, False, "acct", cfg)

                self.assertEqual(result, 7)

                # At least one call should have status "failed" and reason "public_infra_guard"
                found = False
                for call in run_log_mock.call_args_list:
                    args = call[0]
                    if len(args) > 4 and args[3] == "failed" and args[4] == "public_infra_guard":
                        found = True
                        break
                self.assertTrue(found, "Expected a run_log call with status='failed' and reason='public_infra_guard'")

    # ------------------------------------------------------------------ #
    # 9. test_fleet_config_missing_key_is_a_clean_system_exit
    # ------------------------------------------------------------------ #
    def test_fleet_config_missing_key_is_a_clean_system_exit(self):
        fleet_config_path = os.path.join(self.temp_dir, "fleet-public.json")

        # Read the fixture's public.json, add a "fleet" section without "always_on"
        with open(self.public_config_path, "r") as f:
            public_cfg = json.load(f)

        public_cfg["fleet"] = {
            "root": "work",
            "models_file": "fleet-models.md",
            "plan_basis": "x",
        }

        with open(fleet_config_path, "w") as f:
            json.dump(public_cfg, f)

        with self.assertRaises(SystemExit) as cm:
            cfg = self._cfg(public=True)
            cfg["public_projects"] = fleet_config_path
            box_export.build_public(cfg)

        msg = str(cm.exception.code)
        self.assertTrue(msg.startswith("config: public_projects:"))
        self.assertIn("fleet.", msg)

    # ------------------------------------------------------------------ #
    # 10. test_missing_public_config_file_is_a_clean_system_exit
    # ------------------------------------------------------------------ #
    def test_missing_public_config_file_is_a_clean_system_exit(self):
        missing_path = os.path.join(self.temp_dir, "does-not-exist.json")

        with self.assertRaises(SystemExit) as cm:
            cfg = self._cfg(public=True)
            cfg["public_projects"] = missing_path
            box_export.build_public(cfg)

        msg = str(cm.exception.code)
        self.assertTrue(msg.startswith("config: public_projects:"))


if __name__ == "__main__":
    unittest.main()
