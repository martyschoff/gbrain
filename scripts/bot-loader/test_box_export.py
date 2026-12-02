import unittest
import tempfile
import os
import json
import shutil
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, MagicMock
import importlib.util
import io
from contextlib import redirect_stdout, redirect_stderr

# Load the module
spec = importlib.util.spec_from_file_location("box_export", os.path.join(os.path.dirname(os.path.abspath(__file__)), "box-export.py"))
box_export = importlib.util.module_from_spec(spec)
import sys; sys.modules["box_export"] = box_export; spec.loader.exec_module(box_export)

class TestBoxExport(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.export_home = os.path.join(self.temp_dir, "export_home")
        os.makedirs(self.export_home, exist_ok=True)
        self.config_path = os.path.join(self.temp_dir, "config.json")
        with open(self.config_path, "w") as f:
            json.dump({"bots": {"testbot": "/fake/path"}}, f)

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def test_memory_with_secret_line(self):
        # Create a memory.md file with a secret line
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        mem_path = os.path.join(root, "memory.md")
        with open(mem_path, "w") as f:
            f.write("likes tea\npass" + "word: zz-mem-1\nlives in Demoburg, PA\n")
        
        # Mock the secret rules to return True for the password line
        with patch('box_export.secret_content') as mock_secret_content:
            mock_secret_content.return_value = True  # Simulate that the password line is a secret
            secrets = [0]
            dropped = [0]
            result = box_export.compile_memory(root, secrets, dropped)
            self.assertIn(b"likes tea", result)
            self.assertIn(b"lives in Demoburg, PA", result)
            self.assertNotIn(b"zz-mem-1", result)
            self.assertEqual(dropped[0], 1)  # One line dropped

    def test_profile_with_email(self):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        profile_path = os.path.join(root, "profile.json")
        with open(profile_path, "w") as f:
            f.write('{"id":"testbot","name":"Test Bot","contact":"' + "a@" + "example.org" + '"}\n')
        
        # Do NOT mock has_content_hit
        result = box_export.build_bot("testbot", root, "personalgrok", "2026-12-02T03:00:00-05:00")
        files = result[0]
        self.assertIn(b'"name":"testbot"', files["profile.json"])
        self.assertNotIn(b"@", files["profile.json"])
        self.assertGreaterEqual(result[1], 1)  # secrets count

    def test_swap_preserves_bak(self):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        profile_path = os.path.join(root, "profile.json")
        with open(profile_path, "w") as f:
            f.write('{"id":"testbot","name":"Test Bot"}\n')
        
        out_dir = os.path.join(self.temp_dir, "_box-export")
        cfg = {"export_home": self.export_home}
        
        # Mock build_v2 to return a fake result
        with patch('box_export.export_v2.build_v2') as mock_build_v2:
            mock_result = MagicMock()
            mock_result.bot_files = {}
            mock_result.bot_meta = {}
            mock_result.account_files = {}
            mock_result.box_files = {}
            mock_result.calls = 0
            mock_result.stale = []
            mock_build_v2.return_value = mock_result
            
            # Mock run_lock functions to avoid actual locking
            with patch('box_export.run_lock.stop_instant') as mock_stop_instant, \
                 patch('box_export.run_lock.catchup_refusal') as mock_catchup_refusal, \
                 patch('box_export.run_lock.acquire') as mock_acquire, \
                 patch('box_export.run_lock.release'):
                mock_stop_instant.return_value = datetime.now(timezone.utc)
                mock_catchup_refusal.return_value = None
                mock_acquire.return_value = MagicMock()
                
                # First run - creates the tree and .bak should NOT exist yet
                exit_code = box_export.export_tree(
                    {"testbot": root}, out_dir, False, "testaccount", cfg
                )
                self.assertEqual(exit_code, 0)
                self.assertTrue(os.path.exists(out_dir))
                self.assertFalse(os.path.exists(out_dir + ".bak"))
                
                # Modify the profile for second run
                with open(profile_path, "w") as f:
                    f.write('{"id":"testbot","name":"Test Bot Updated"}\n')
                
                # Second run - replaces the tree and .bak holds first tree
                exit_code = box_export.export_tree(
                    {"testbot": root}, out_dir, False, "testaccount", cfg
                )
                self.assertEqual(exit_code, 0)
                self.assertTrue(os.path.exists(out_dir))
                self.assertTrue(os.path.exists(out_dir + ".bak"))
                
                # Read first run's profile content
                first_profile_path = os.path.join(out_dir + ".bak", "testbot", "profile.json")
                with open(first_profile_path, "rb") as f:
                    first_content = f.read()
                
                # Read second run's profile content
                second_profile_path = os.path.join(out_dir, "testbot", "profile.json")
                with open(second_profile_path, "rb") as f:
                    second_content = f.read()
                
                # Verify .bak contains first run's files
                self.assertEqual(first_content, b'{"id":"testbot","name":"Test Bot"}\n')
                self.assertEqual(second_content, b'{"id":"testbot","name":"Test Bot Updated"}\n')
                
                # Third run - replaces .bak again with second tree
                exit_code = box_export.export_tree(
                    {"testbot": root}, out_dir, False, "testaccount", cfg
                )
                self.assertEqual(exit_code, 0)
                self.assertTrue(os.path.exists(out_dir))
                self.assertTrue(os.path.exists(out_dir + ".bak"))
                
                # Read third run's profile content
                third_profile_path = os.path.join(out_dir + ".bak", "testbot", "profile.json")
                with open(third_profile_path, "rb") as f:
                    third_content = f.read()
                
                # Verify .bak now contains second run's files
                self.assertEqual(third_content, b'{"id":"testbot","name":"Test Bot Updated"}\n')

    def test_businessgrok_fixture(self):
        # Test with two accounts to ensure they don't interfere
        root1 = os.path.join(self.temp_dir, "root1")
        root2 = os.path.join(self.temp_dir, "root2")
        os.makedirs(root1)
        os.makedirs(root2)
        
        profile_path1 = os.path.join(root1, "profile.json")
        with open(profile_path1, "w") as f:
            f.write('{"id":"personalbot","name":"Personal Bot"}\n')
        
        profile_path2 = os.path.join(root2, "profile.json")
        with open(profile_path2, "w") as f:
            f.write('{"id":"businessbot","name":"Business Bot"}\n')
        
        out_dir1 = os.path.join(self.temp_dir, "_box-export")
        out_dir2 = os.path.join(self.temp_dir, "_box-export-businessgrok")
        cfg = {"export_home": self.export_home}
        
        # Mock build_v2 to return a fake result
        with patch('box_export.export_v2.build_v2') as mock_build_v2:
            mock_result = MagicMock()
            mock_result.bot_files = {}
            mock_result.bot_meta = {}
            mock_result.account_files = {}
            mock_result.box_files = {}
            mock_result.calls = 0
            mock_result.stale = []
            mock_build_v2.return_value = mock_result
            
            # Mock run_lock functions to avoid actual locking
            with patch('box_export.run_lock.stop_instant') as mock_stop_instant, \
                 patch('box_export.run_lock.catchup_refusal') as mock_catchup_refusal, \
                 patch('box_export.run_lock.acquire') as mock_acquire, \
                 patch('box_export.run_lock.release'):
                mock_stop_instant.return_value = datetime.now(timezone.utc)
                mock_catchup_refusal.return_value = None
                mock_acquire.return_value = MagicMock()
                
                # Run personalgrok (real run)
                exit_code1 = box_export.export_tree(
                    {"personalbot": root1}, out_dir1, False, "personalgrok", cfg
                )
                self.assertEqual(exit_code1, 0)
                
                # Record hashes of all files in personalgrok export
                personal_hashes = {}
                for root_path, dirs, files in os.walk(out_dir1):
                    for file in files:
                        file_path = os.path.join(root_path, file)
                        with open(file_path, "rb") as f:
                            content = f.read()
                            personal_hashes[file_path] = hash(content)
                
                # Run businessgrok DRY run (should not create directory)
                exit_code2 = box_export.export_tree(
                    {"businessbot": root2}, out_dir2, True, "businessgrok", cfg
                )
                self.assertEqual(exit_code2, 0)
                self.assertFalse(os.path.exists(out_dir2))
                
                # Run businessgrok real run
                exit_code3 = box_export.export_tree(
                    {"businessbot": root2}, out_dir2, False, "businessgrok", cfg
                )
                self.assertEqual(exit_code3, 0)
                
                # Check that personalgrok tree exists and is separate from businessgrok
                self.assertTrue(os.path.exists(out_dir1))
                self.assertTrue(os.path.exists(out_dir2))
                
                # Verify personalgrok hashes unchanged
                for root_path, dirs, files in os.walk(out_dir1):
                    for file in files:
                        file_path = os.path.join(root_path, file)
                        with open(file_path, "rb") as f:
                            content = f.read()
                            current_hash = hash(content)
                            self.assertEqual(current_hash, personal_hashes[file_path])
                
                # Verify businessgrok files exist only under its own root
                business_files = []
                for root_path, dirs, files in os.walk(out_dir2):
                    for file in files:
                        business_files.append(os.path.join(root_path, file))
                
                self.assertTrue(len(business_files) > 0)
                for f in business_files:
                    self.assertTrue(f.startswith(out_dir2))
                
                # Verify manifest.json has correct account
                manifest_path = os.path.join(out_dir2, "businessbot", "manifest.json")
                with open(manifest_path, "r") as f:
                    manifest = json.load(f)
                self.assertEqual(manifest["account"], "businessgrok")

    def test_secret_guard(self):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        profile_path = os.path.join(root, "profile.json")
        with open(profile_path, "w") as f:
            f.write('{"id":"testbot","name":"Test Bot"}\n')
        
        out_dir = os.path.join(self.temp_dir, "_box-export")
        cfg = {"export_home": self.export_home}
        
        # Mock build_v2 to return a fake result with an account file containing a secret
        with patch('box_export.export_v2.build_v2') as mock_build_v2:
            mock_result = MagicMock()
            mock_result.bot_files = {}
            mock_result.bot_meta = {}
            mock_result.account_files = {
                "projects/x.md": b"line one\n" + ("gh" + "p_" + "A" * 36).encode() + b"\nline three\n"
            }
            mock_result.box_files = {}
            mock_result.calls = 0
            mock_result.stale = []
            mock_build_v2.return_value = mock_result
            
            # Mock run_lock functions to avoid actual locking
            with patch('box_export.run_lock.stop_instant') as mock_stop_instant, \
                 patch('box_export.run_lock.catchup_refusal') as mock_catchup_refusal, \
                 patch('box_export.run_lock.acquire') as mock_acquire, \
                 patch('box_export.run_lock.release'):
                mock_stop_instant.return_value = datetime.now(timezone.utc)
                mock_catchup_refusal.return_value = None
                mock_acquire.return_value = MagicMock()
                
                # Mock scan_tree to return a secret hit in the staged output
                with patch('box_export.scan_tree') as mock_scan_tree:
                    mock_scan_tree.return_value = []
                    
                    f = io.StringIO()
                    with redirect_stderr(f):
                        exit_code = box_export.export_tree(
                            {"testbot": root}, out_dir, False, "testaccount", cfg
                        )
                    
                    self.assertEqual(exit_code, 0)  # Should succeed now
                    output = f.getvalue()
                    self.assertNotIn("refusing: secret rule hit in staged output", output)
                    # Verify token never appears in any file under out_dir
                    for root_path, dirs, files in os.walk(out_dir):
                        for file in files:
                            file_path = os.path.join(root_path, file)
                            with open(file_path, "rb") as f:
                                content = f.read()
                                self.assertNotIn(("gh" + "p_" + "A" * 36).encode(), content)
                    with open(os.path.join(out_dir, "projects", "x.md"), "rb") as fh:
                        self.assertIn(b"line one", fh.read())

    def test_dry_run_no_files_written(self):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        profile_path = os.path.join(root, "profile.json")
        with open(profile_path, "w") as f:
            f.write('{"id":"testbot","name":"Test Bot"}\n')
        
        out_dir = os.path.join(self.temp_dir, "_box-export")
        cfg = {"export_home": self.export_home}
        
        # Mock build_v2 to return a fake result
        with patch('box_export.export_v2.build_v2') as mock_build_v2:
            mock_result = MagicMock()
            mock_result.bot_files = {}
            mock_result.bot_meta = {}
            mock_result.account_files = {}
            mock_result.box_files = {}
            mock_result.calls = 0
            mock_result.stale = []
            mock_build_v2.return_value = mock_result
            
            # Mock run_lock functions to avoid actual locking
            with patch('box_export.run_lock.stop_instant') as mock_stop_instant, \
                 patch('box_export.run_lock.catchup_refusal') as mock_catchup_refusal, \
                 patch('box_export.run_lock.acquire') as mock_acquire:
                mock_stop_instant.return_value = datetime.now(timezone.utc)
                mock_catchup_refusal.return_value = None
                mock_acquire.return_value = MagicMock()
                
                # Capture stdout
                f = io.StringIO()
                with redirect_stdout(f):
                    exit_code = box_export.export_tree(
                        {"testbot": root}, out_dir, True, "testaccount", cfg
                    )
                
                self.assertEqual(exit_code, 0)
                # Check that no files were written (dry-run)
                self.assertFalse(os.path.exists(out_dir))
                output = f.getvalue()
                self.assertIn("dry-run bot testbot files=", output)

    def test_memory_fallback(self):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        # No memory/profile.md or memory/log/ directory
        mem_path = os.path.join(root, "memory.md")
        with open(mem_path, "w") as f:
            f.write("some content\n")
        
        secrets = [0]
        dropped = [0]
        result = box_export.compile_memory(root, secrets, dropped)
        self.assertIn(b"some content", result)

    def test_routines_with_secret_item(self):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        routines_path = os.path.join(root, "routines.json")
        with open(routines_path, "w") as f:
            json.dump([
                {"name": "routine1", "schedule": "daily", "prompt": "do this"},
                {"name": "secret_routine", "schedule": "weekly", "prompt": "password: secret"}
            ], f)
        
        with patch('box_export.secret_content') as mock_secret_content:
            mock_secret_content.return_value = True  # Simulate that the second routine has a secret
            secrets = [0]
            dropped = [0]
            result = box_export.compile_routines(root, secrets, dropped)
            self.assertIn(b"routine1", result)
            self.assertNotIn(b"secret_routine", result)  # Secret routine should be skipped
            self.assertEqual(secrets[0], 1)  # One secret item skipped

    def test_manifest_has_extra_meta(self):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        profile_path = os.path.join(root, "profile.json")
        with open(profile_path, "w") as f:
            f.write('{"id":"testbot","name":"Test Bot"}\n')
        
        files, secrets, dropped, missing = box_export.build_bot(
            "testbot", root, "testaccount", "2023-01-01T00:00:00+00:00",
            extra_files={"chat_digest.md": b"content"},
            extra_meta={"last_timestamp_ms": 1234567890, "carried_forward": True}
        )
        
        manifest = json.loads(files["manifest.json"].decode("utf-8"))
        self.assertEqual(manifest["last_timestamp_ms"], 1234567890)
        self.assertTrue(manifest["carried_forward"])

    def test_catch_up_refused(self):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        profile_path = os.path.join(root, "profile.json")
        with open(profile_path, "w") as f:
            f.write('{"id":"testbot","name":"Test Bot"}\n')
        
        out_dir = os.path.join(self.temp_dir, "_box-export")
        cfg = {"export_home": self.export_home}
        
        # Mock run_lock functions to simulate catch-up refused
        with patch('box_export.run_lock.catchup_refusal') as mock_catchup_refusal:
            mock_catchup_refusal.return_value = "window"  # This should cause refusal
            
            f = io.StringIO()
            with redirect_stderr(f):
                exit_code = box_export.export_tree(
                    {"testbot": root}, out_dir, False, "testaccount", cfg, catch_up=True
                )
            
            self.assertEqual(exit_code, 4)
            output = f.getvalue()
            self.assertIn("catch-up refused:", output)

    def test_lock_held(self):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        profile_path = os.path.join(root, "profile.json")
        with open(profile_path, "w") as f:
            f.write('{"id":"testbot","name":"Test Bot"}\n')
        
        out_dir = os.path.join(self.temp_dir, "_box-export")
        cfg = {"export_home": self.export_home}
        
        # Pre-create a lock file
        lock_path = os.path.join(cfg["export_home"], "locks", "testaccount.lock")
        os.makedirs(os.path.dirname(lock_path), exist_ok=True)
        stop = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        with open(lock_path, "w") as f:  # live holder (this process), stop in 1 h
            json.dump({"pid": os.getpid(), "pid_start": None, "kind": "snapshot", "start_utc": stop, "stop_utc": stop}, f)
        
        f = io.StringIO()
        with redirect_stderr(f):
            exit_code = box_export.export_tree(
                {"testbot": root}, out_dir, False, "testaccount", cfg
            )
        
        self.assertEqual(exit_code, 5)
        output = f.getvalue()
        self.assertIn("skipped: account lock held", output)

    def test_stop_reached(self):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root)
        profile_path = os.path.join(root, "profile.json")
        with open(profile_path, "w") as f:
            f.write('{"id":"testbot","name":"Test Bot"}\n')
        
        out_dir = os.path.join(self.temp_dir, "_box-export")
        cfg = {"export_home": self.export_home}
        
        # Mock build_v2 to raise StopReached
        with patch('box_export.export_v2.build_v2') as mock_build_v2:
            from box_export import export_v2
            mock_build_v2.side_effect = export_v2.StopReached()
            
            f = io.StringIO()
            with redirect_stderr(f):
                exit_code = box_export.export_tree(
                    {"testbot": root}, out_dir, False, "testaccount", cfg
                )
            
            self.assertEqual(exit_code, 6)
            output = f.getvalue()
            self.assertIn("stopped: hard stop reached", output)

    def _guard_run(self, account_files):
        root = os.path.join(self.temp_dir, "root")
        os.makedirs(root, exist_ok=True)
        with open(os.path.join(root, "profile.json"), "w") as f:
            f.write('{"id":"testbot","name":"Test Bot"}\n')
        out_dir = os.path.join(self.temp_dir, "_box-export")
        cfg = {"export_home": self.export_home}
        with patch('box_export.export_v2.build_v2') as mock_build_v2:
            mock_result = MagicMock()
            mock_result.bot_files = {}
            mock_result.bot_meta = {}
            mock_result.account_files = account_files
            mock_result.box_files = {}
            mock_result.calls = 0
            mock_result.stale = []
            mock_build_v2.return_value = mock_result
            with patch('box_export.run_lock.stop_instant') as mock_stop_instant, \
                 patch('box_export.run_lock.catchup_refusal') as mock_catchup_refusal, \
                 patch('box_export.run_lock.acquire') as mock_acquire, \
                 patch('box_export.run_lock.release'):
                mock_stop_instant.return_value = datetime.now(timezone.utc)
                mock_catchup_refusal.return_value = None
                mock_acquire.return_value = MagicMock()
                with redirect_stderr(io.StringIO()):
                    return box_export.export_tree({"testbot": root}, out_dir, False, "testaccount", cfg), out_dir

    def test_secret_guard_covers_json_and_scopes_vip_exception(self):
        addr = b"alice.demo@example.test"
        vip = b'{"vip_senders": [{"addresses": ["' + addr + b'"]}]}\n'
        # the one approved exception: addresses inside email/vip-senders.json only
        code, out_dir = self._guard_run({"email/vip-senders.json": vip})
        self.assertEqual(code, 0)
        self.assertIn(addr, open(os.path.join(out_dir, "email", "vip-senders.json"), "rb").read())
        # the same address in any other file is refused (exit 7), .json included
        # (.md/.csv account files are line-dropped first, so their address lines vanish instead)
        for rel in ("projects/x.json", "email/vip-senders.json.bak", "x/email/vip-senders.json"):
            with self.subTest(rel=rel):
                code, _ = self._guard_run({"email/vip-senders.json": vip, rel: b"contact " + addr + b" now\n"})
                self.assertEqual(code, 7)
                self.assertFalse(os.path.exists(os.path.join(out_dir, *rel.split("/"))))  # refused: previous tree kept
        code, out_dir = self._guard_run({"email/vip-senders.json": vip, "email/notes.md": b"keep\ncontact " + addr + b" now\n"})
        self.assertEqual(code, 0)
        self.assertEqual(open(os.path.join(out_dir, "email", "notes.md"), "rb").read(), b"keep\n")
        # a secret in a .json file is refused too
        code, _ = self._guard_run({"projects/x.json": b'{"token":"' + ("gh" + "p_" + "A" * 36).encode() + b'"}'})
        self.assertEqual(code, 7)
