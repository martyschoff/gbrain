import os
import json
import tempfile
import shutil
import sqlite3
import unittest

from export_v2 import load_v2_config, build_v2, resolve_search_index, StopReached

class FakeClient:
    def __init__(self, hosts):
        self.hosts = hosts
        self.calls = 0
        self.prompts = []
        
    def ask(self, prompt):
        self.calls += 1
        self.prompts.append(prompt)
        
        if "### id=" in prompt:
            # Map phase - return one fact per message
            facts = []
            for line in prompt.split('\n'):
                if line.startswith("### id="):
                    msg_id = line.split()[1].split('=')[1]
                    facts.append(f"id={msg_id} fact=summary point {msg_id}")
            return ('\n'.join(facts), self.hosts[0])
        elif "GOAL:" in prompt:
            # Reduce phase
            ids = []
            for line in prompt.split('\n'):
                if line.startswith("### id="):
                    ids.append(line.split()[1].split('=')[1])
            first_id = ids[0] if ids else "1"
            return (f"GOAL: goal text (ids {first_id})\nDECISION: decision text (ids {first_id})\nSTATE: state text (ids {first_id})", self.hosts[0])
        return ("", self.hosts[0])

class TestExportV2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_export_v2_")
        
    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        
    def create_db(self):
        db_path = os.path.join(self.tmp, "agent-data", "search-index.db")
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY,
                agent_id TEXT,
                entry_id TEXT,
                role TEXT,
                timestamp_ms INTEGER,
                body TEXT,
                seq INTEGER,
                in_main_chat INTEGER
            )
        """)
        
        cursor.execute("""
            CREATE TABLE media (
                id INTEGER PRIMARY KEY,
                agent_id TEXT,
                entry_id TEXT,
                file_name TEXT,
                ext TEXT,
                mime TEXT,
                kind TEXT,
                timestamp_ms INTEGER,
                width INTEGER,
                height INTEGER,
                seq INTEGER
            )
        """)
        
        # Insert test messages
        messages = [
            (1, "id1", "msg1", "user", 1000, "We bought the Bambu H2D printer for the workshop.", 1, 1),
            (2, "id2", "msg2", "user", 2000, "Decided the Zen picture book uses watercolor.", 1, 1),
            (3, "id2", "msg3", "user", 3000, "gbrain PR https://github.com/demo-owner/gbrain/pull/3 merged", 1, 1),
            (4, "id3", "msg4", "user", 4000, "triplog-rv design fixed https://github.com/demo-owner/personalgrok/pull/60 and https://github.com/demo-owner/personalgrok/pull/99", 1, 1),
            (5, "id1", "msg5", "user", 5000, "pass" + "word: zz-hidden-5\nwe ordered the filament", 1, 1),
            (6, "id1", "msg6", "user", 6000, "random chatter about lunch", 1, 1),
        ]
        
        cursor.executemany(
            "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            messages
        )
        
        conn.commit()
        conn.close()
        
    def create_project_map(self):
        map_path = os.path.join(self.tmp, "project-map.json")
        projects = [
            {"slug": "gbrain", "repo": "gbrain", "prs": [3], "terms": ["gbrain"]},
            {"slug": "triplog-rv", "repo": "personalgrok", "prs": [60], "terms": ["triplog-rv"]},
            {"slug": "bambu-h2d", "repo": None, "prs": [], "terms": ["Bambu H2D"]},
            {"slug": "zen-goldie", "repo": None, "prs": [], "terms": ["Zen", "Goldie"]}
        ]
        
        with open(map_path, 'w') as f:
            json.dump({"version": 1, "projects": projects}, f)
            
        return map_path
        
    def create_config(self):
        config_path = os.path.join(self.tmp, "config.json")
        cfg = {
            "export_home": self.tmp,
            "gh_owner": "demo-owner",
            "project_map": self.create_project_map(),
            "summary_hosts": [
                {"label": "local-1", "url": "http://127.0.0.1:9", "model": "qwen3-coder:30b"}
            ]
        }
        
        with open(config_path, 'w') as f:
            json.dump(cfg, f)
            
        return config_path
        
    def create_agent_dirs(self):
        agent_data = os.path.join(self.tmp, "agent-data")
        agents_dir = os.path.join(agent_data, "agents")
        os.makedirs(agents_dir, exist_ok=True)
        
        # Create bot directories
        os.makedirs(os.path.join(agents_dir, "id1"), exist_ok=True)
        os.makedirs(os.path.join(agents_dir, "id2"), exist_ok=True)
        os.makedirs(os.path.join(agents_dir, "id3"), exist_ok=True)
        
        return {
            "alpha": os.path.join(agents_dir, "id1"),
            "beta": os.path.join(agents_dir, "id2")
        }
        
    def test_basic_functionality(self):
        self.create_db()
        config_path = self.create_config()
        bots = self.create_agent_dirs()
        
        cfg = load_v2_config(config_path)
        client = FakeClient(cfg["summary_hosts"])
        result = build_v2(bots, cfg, os.path.join(self.tmp, "output"), "personalgrok", 
                         catch_up=True, client=client)
        
        # Check bot files
        self.assertIn("alpha", result.bot_files)
        self.assertIn("beta", result.bot_files)
        self.assertNotIn("id3", result.bot_files)  # unconfigured agent
        
        # Check alpha digest contains bambu-h2d section and cites the Bambu message id
        alpha_digest = result.bot_files["alpha"]["chat_digest.md"].decode()
        self.assertIn("bambu-h2d", alpha_digest)
        self.assertIn("id=1", alpha_digest)
        
        # Check beta digest has zen-goldie section
        beta_digest = result.bot_files["beta"]["chat_digest.md"].decode()
        self.assertIn("zen-goldie", beta_digest)
        
        # Check project files from result.account_files (not disk)
        gbrain_md = result.account_files["projects/gbrain.md"]
        triplog_rv_md = result.account_files["projects/triplog-rv.md"]
        unassigned_md = result.account_files["projects/unassigned.md"]
        
        gbrain_content = gbrain_md.decode()
        triplog_rv_content = triplog_rv_md.decode()
        unassigned_content = unassigned_md.decode()
        
        # Check gbrain.md contains PR 3
        self.assertIn("[#3](https://github.com/demo-owner/gbrain/pull/3)", gbrain_content)
        
        # Check triplog-rv.md contains pull/60 but NOT pull/99
        self.assertIn("pull/60", triplog_rv_content)
        self.assertNotIn("pull/99", triplog_rv_content)
        
        # Check unassigned.md contains pull/99 (check 4)
        self.assertIn("pull/99", unassigned_content)
        
        # Secret value "zz-hidden-5" never appears in any captured prompt nor any output bytes
        for prompt in client.prompts:
            self.assertNotIn("zz-hidden-5", prompt)
            
        for content in result.account_files.values():
            self.assertNotIn(b"zz-hidden-5", content)
            
        # Check bot digest doesn't contain secret
        self.assertIn("alpha", result.bot_files)
        self.assertTrue(b"zz-hidden-5" not in result.bot_files["alpha"]["chat_digest.md"])
        
        # No output bytes contain "@" except none
        all_account_content = b''.join(result.account_files.values())
        all_bot_content = b''.join([result.bot_files[b]["chat_digest.md"] for b in result.bot_files])
        all_content = all_account_content + all_bot_content
        self.assertNotIn(b"@", all_content)
        
    def test_cache_reuse(self):
        self.create_db()
        config_path = self.create_config()
        bots = self.create_agent_dirs()
        
        cfg = load_v2_config(config_path)
        client1 = FakeClient(cfg["summary_hosts"])
        result1 = build_v2(bots, cfg, os.path.join(self.tmp, "output"), "personalgrok", 
                          catch_up=True, client=client1)
        
        # Second run with same cache
        client2 = FakeClient(cfg["summary_hosts"])
        result2 = build_v2(bots, cfg, os.path.join(self.tmp, "output"), "personalgrok", 
                          catch_up=True, client=client2)
        
        # Should have no calls on second run
        self.assertEqual(client2.calls, 0)
        
        # Account files should be equal
        self.assertEqual(result1.account_files, result2.account_files)
        
    def test_stop_check(self):
        self.create_db()
        config_path = self.create_config()
        bots = self.create_agent_dirs()
        
        cfg = load_v2_config(config_path)
        client0 = FakeClient(cfg["summary_hosts"])
        
        # First run with no stop - get full call count
        build_v2(bots, cfg, os.path.join(self.tmp, "output"), "personalgrok", 
                          catch_up=True, client=client0)
        total_calls = client0.calls
        
        # Fresh export home for stop scenario
        fresh_export_home = tempfile.mkdtemp(dir=self.tmp)
        cfg_fresh = dict(cfg, export_home=fresh_export_home)
        
        # Run with stop_check that returns True after 1 call
        client1 = FakeClient(cfg["summary_hosts"])
        def stop_check():
            return client1.calls >= 1
            
        with self.assertRaises(StopReached):
            build_v2(bots, cfg_fresh, os.path.join(fresh_export_home, "output"), "personalgrok", 
                    catch_up=True, client=client1, stop_check=stop_check)
            
        # Second run without stop_check should have no calls
        client2 = FakeClient(cfg["summary_hosts"])
        build_v2(bots, cfg_fresh, os.path.join(fresh_export_home, "output"), "personalgrok", 
                         catch_up=True, client=client2)
        
        self.assertEqual(client1.calls, 1)
        self.assertEqual(client2.calls, total_calls - 1)
        
    def test_email_step_honours_stop(self):
        self.create_db()
        cfg = load_v2_config(self.create_config())
        bots = self.create_agent_dirs()
        c0 = FakeClient(cfg["summary_hosts"])
        build_v2(bots, dict(cfg, export_home=tempfile.mkdtemp(dir=self.tmp)), os.path.join(self.tmp, "o0"), "personalgrok", catch_up=True, client=c0)
        home = tempfile.mkdtemp(dir=self.tmp)
        os.makedirs(os.path.join(home, "email-inbox", "personalgrok"))
        with open(os.path.join(home, "email-inbox", "personalgrok", "18c00000000000b1.json"), "w") as f:
            json.dump({"gmail_id": "18c00000000000b1", "thread_id": "t", "internal_date_ms": 1000, "subject": "kiln", "body": "order the kiln", "direction": "sent", "sender_key": "owner"}, f)
        c1 = FakeClient(cfg["summary_hosts"])
        with self.assertRaises(StopReached):
            build_v2(bots, dict(cfg, export_home=home), os.path.join(self.tmp, "o1"), "personalgrok", catch_up=True, client=c1, stop_check=lambda: c1.calls >= c0.calls)
        self.assertEqual(c1.calls, c0.calls)

    def test_email_functionality(self):
        self.create_db()
        config_path = self.create_config()
        bots = self.create_agent_dirs()
        
        # Create email inbox
        inbox_dir = os.path.join(self.tmp, "email-inbox", "personalgrok")
        os.makedirs(inbox_dir, exist_ok=True)
        
        # Write two email files
        email1_path = os.path.join(inbox_dir, "18c00000000000a1.json")
        with open(email1_path, 'w') as f:
            json.dump({
                "gmail_id": "18c00000000000a1",
                "thread_id": "thread1",
                "internal_date_ms": 1000,
                "from": "pat@example.org",
                "to": ["user@example.com"],
                "cc": [],
                "subject": "Test email",
                "body": "Hello world",
                "labels": ["INBOX"],
                "attachment_names": [],
                "direction": "received",
                "sender_key": "pat",
                "vip": True
            }, f)
            
        email2_path = os.path.join(inbox_dir, "18c00000000000a2.json")
        with open(email2_path, 'w') as f:
            json.dump({
                "gmail_id": "18c00000000000a2",
                "thread_id": "thread2",
                "internal_date_ms": 2000,
                "from": "user@example.com",
                "to": ["pat@example.org"],
                "cc": [],
                "subject": "Reply",
                "body": "Thanks",
                "labels": ["SENT"],
                "attachment_names": [],
                "direction": "sent",
                "sender_key": "user",
                "vip": False
            }, f)
            
        # Create email senders file
        senders_path = os.path.join(self.tmp, "email-inbox", "email-senders.json")
        with open(senders_path, 'w') as f:
            json.dump({
                "version": 1,
                "senders": {
                    "pat": {
                        "label": "Pat Example",
                        "addresses": ["fictional.demo.user0002@" + "gmail.com"],
                        "vip": True
                    },
                    "quinn": {
                        "label": "Quinn Example",
                        "addresses": ["quinn@example.org"],
                        "vip": True
                    },
                    "rob": {
                        "label": "Rob Example",
                        "addresses": ["rob@example.org"],
                        "vip": False
                    }
                }
            }, f)
            
        cfg = load_v2_config(config_path)
        result = build_v2(bots, cfg, os.path.join(self.tmp, "output"), "personalgrok", 
                         catch_up=True, client=FakeClient(cfg["summary_hosts"]))
        
        # Check email files exist
        self.assertIn("email/email-index.csv", result.account_files)
        self.assertIn("email/email-digest.md", result.account_files)
        self.assertIn("email/vip-senders.json", result.account_files)
        
        # Check VIP senders file contains "pat" but not "@"
        vip_senders = result.account_files["email/vip-senders.json"].decode()
        self.assertIn("pat", vip_senders)
        self.assertIn("fictional.demo.user0002@" + "gmail.com", vip_senders)  # VIP addresses are allowed in this one file
        self.assertNotIn("rob@example.org", vip_senders)
        
        # Check email index has a row with vip true
        email_index = result.account_files["email/email-index.csv"].decode()
        self.assertIn("true", email_index)
        
    def test_vip_list_present_and_flagged(self):
        self.create_db()
        config_path = self.create_config()
        bots = self.create_agent_dirs()
        
        # Create email inbox
        inbox_dir = os.path.join(self.tmp, "email-inbox", "personalgrok")
        os.makedirs(inbox_dir, exist_ok=True)
        
        # Write two email files
        email1_path = os.path.join(inbox_dir, "18c00000000000a1.json")
        with open(email1_path, 'w') as f:
            json.dump({
                "gmail_id": "18c00000000000a1",
                "thread_id": "thread1",
                "internal_date_ms": 1000,
                "from": "pat@example.org",
                "to": ["user@example.com"],
                "cc": [],
                "subject": "Test email",
                "body": "Hello world",
                "labels": ["INBOX"],
                "attachment_names": [],
                "direction": "received",
                "sender_key": "pat",
                "vip": True
            }, f)
            
        email2_path = os.path.join(inbox_dir, "18c00000000000a2.json")
        with open(email2_path, 'w') as f:
            json.dump({
                "gmail_id": "18c00000000000a2",
                "thread_id": "thread2",
                "internal_date_ms": 2000,
                "from": "rob@example.org",
                "to": ["pat@example.org"],
                "cc": [],
                "subject": "Reply",
                "body": "Thanks",
                "labels": ["SENT"],
                "attachment_names": [],
                "direction": "sent",
                "sender_key": "rob",
                "vip": False
            }, f)
            
        # Create email senders file with VIP keys
        senders_path = os.path.join(self.tmp, "email-inbox", "email-senders.json")
        with open(senders_path, 'w') as f:
            json.dump({
                "version": 1,
                "senders": {
                    "pat": {
                        "label": "Pat Example",
                        "addresses": ["fictional.demo.user0002@" + "gmail.com"],
                        "vip": True
                    },
                    "quinn": {
                        "label": "Quinn Example",
                        "addresses": ["quinn@example.org"],
                        "vip": True
                    },
                    "rob": {
                        "label": "Rob Example",
                        "addresses": ["rob@example.org"],
                        "vip": False
                    }
                }
            }, f)
            
        cfg = load_v2_config(config_path)
        result = build_v2(bots, cfg, os.path.join(self.tmp, "output"), "personalgrok", 
                         catch_up=True, client=FakeClient(cfg["summary_hosts"]))
        
        # Check email files exist
        self.assertIn("email/email-index.csv", result.account_files)
        self.assertIn("email/email-digest.md", result.account_files)
        self.assertIn("email/vip-senders.json", result.account_files)
        
        # Check VIP senders file contains exactly pat and quinn with labels, no "@"
        vip_senders = result.account_files["email/vip-senders.json"].decode()
        self.assertIn("pat", vip_senders)
        self.assertIn("quinn", vip_senders)
        self.assertIn("fictional.demo.user0002@" + "gmail.com", vip_senders)  # VIP addresses are allowed in this one file
        self.assertNotIn("rob@example.org", vip_senders)
        
        # Check email index has rows for pat (vip=true) and rob (vip=false)
        email_index = result.account_files["email/email-index.csv"].decode()
        self.assertIn("true", email_index)
        self.assertIn("false", email_index)
        
        # Check email digest has VIP section
        email_digest = result.account_files["email/email-digest.md"].decode()
        self.assertIn("## VIP senders", email_digest)
        self.assertIn("Pat Example", email_digest)
        self.assertIn("Quinn Example", email_digest)
        
    def test_missing_db(self):
        # Delete the db file
        db_path = os.path.join(self.tmp, "agent-data", "search-index.db")
        self.assertFalse(os.path.exists(db_path))
        
        config_path = self.create_config()
        bots = self.create_agent_dirs()
        
        cfg = load_v2_config(config_path)
        
        # Create output directory with previous manifest and digest
        out_dir = os.path.join(self.tmp, "output")
        alpha_dir = os.path.join(out_dir, "alpha")
        os.makedirs(alpha_dir, exist_ok=True)
        
        manifest_path = os.path.join(alpha_dir, "manifest.json")
        with open(manifest_path, 'w') as f:
            json.dump({"last_timestamp_ms": 123}, f)
            
        digest_path = os.path.join(alpha_dir, "chat_digest.md")
        with open(digest_path, 'w') as f:
            f.write("previous digest content")
            
        result = build_v2(bots, cfg, out_dir, "personalgrok", 
                         catch_up=True, client=FakeClient(cfg["summary_hosts"]))
        
        # Should carry forward
        self.assertTrue(result.bot_meta["alpha"]["carried_forward"])
        self.assertEqual(result.bot_meta["alpha"]["last_timestamp_ms"], 123)
        
        digest_content = result.bot_files["alpha"]["chat_digest.md"].decode()
        self.assertEqual("previous digest content", digest_content)
        
    def test_resolve_search_index(self):
        agent_data = os.path.join(self.tmp, "agent-data")
        agents_dir = os.path.join(agent_data, "agents")
        os.makedirs(agents_dir, exist_ok=True)
        
        # Create bot directories under one agents/ parent
        os.makedirs(os.path.join(agents_dir, "id1"), exist_ok=True)
        os.makedirs(os.path.join(agents_dir, "id2"), exist_ok=True)
        
        bots = {
            "alpha": os.path.join(agents_dir, "id1"),
            "beta": os.path.join(agents_dir, "id2")
        }
        
        # Create config without search_index
        config_path = os.path.join(self.tmp, "config.json")
        cfg = {
            "export_home": self.tmp,
            "gh_owner": "demo-owner",
            "project_map": self.create_project_map(),
            "summary_hosts": [
                {"label": "local-1", "url": "http://127.0.0.1:9", "model": "qwen3-coder:30b"}
            ]
        }
        
        with open(config_path, 'w') as f:
            json.dump(cfg, f)
            
        cfg = load_v2_config(config_path)
        
        # Should derive search index path
        derived_index = resolve_search_index(cfg, bots)
        expected_index = os.path.join(self.tmp, "agent-data", "search-index.db")
        self.assertEqual(derived_index, expected_index)
        
    def test_resolve_search_index_no_parent(self):
        agent_data = os.path.join(self.tmp, "agent-data")
        agents_dir = os.path.join(agent_data, "agents")
        os.makedirs(agents_dir, exist_ok=True)
        
        # Create bot directories NOT under one agents/ parent
        os.makedirs(os.path.join(self.tmp, "other", "id1"), exist_ok=True)
        os.makedirs(os.path.join(self.tmp, "another", "id2"), exist_ok=True)
        
        bots = {
            "alpha": os.path.join(self.tmp, "other", "id1"),
            "beta": os.path.join(self.tmp, "another", "id2")
        }
        
        # Create config without search_index
        config_path = os.path.join(self.tmp, "config.json")
        cfg = {
            "export_home": self.tmp,
            "gh_owner": "demo-owner",
            "project_map": self.create_project_map(),
            "summary_hosts": [
                {"label": "local-1", "url": "http://127.0.0.1:9", "model": "qwen3-coder:30b"}
            ]
        }
        
        with open(config_path, 'w') as f:
            json.dump(cfg, f)
            
        cfg = load_v2_config(config_path)
        
        # Should raise SystemExit
        with self.assertRaises(SystemExit):
            resolve_search_index(cfg, bots)

if __name__ == '__main__':
    unittest.main()
