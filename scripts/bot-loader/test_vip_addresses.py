import os
import json
import tempfile
import unittest
import sqlite3

from vip_export import VIP_EXPORT_PATH, vip_senders_json
from line_drop import scan_tree, apply_line_drop
import test_export_v2 as tev
from export_v2 import load_v2_config, build_v2
from chat_digest import SummaryCache


class TestVipAddresses(unittest.TestCase):
    def test_vip_senders_json(self):
        senders = {
            "alice": {
                "label": "Alice Demo",
                "vip": True,
                "addresses": [
                    "Alice.Demo@Example.Test",
                    "alice.demo@example.test",  # duplicate, different case
                    "  alice.demo@example.test  ",  # whitespace
                    "",  # empty ignored
                    None,
                ],
            },
            "bob": {
                "label": "Bob Demo",
                "vip": False,
                "addresses": ["bob.demo@example.test"],
            },
            "carol": {
                # no label, fallback to key
                "vip": True,
                "addresses": ["carol.demo@example.test"],
            },
        }

        out_bytes = vip_senders_json(senders)
        self.assertTrue(out_bytes.endswith(b"\n"))
        data = json.loads(out_bytes.decode("utf-8"))
        self.assertEqual(data["version"], 2)
        self.assertIn("vip_senders", data)

        # Only VIP entries present
        keys = {entry["key"] for entry in data["vip_senders"]}
        self.assertSetEqual(keys, {"alice", "carol"})
        # Address handling for alice
        alice_entry = next(e for e in data["vip_senders"] if e["key"] == "alice")
        self.assertEqual(alice_entry["address_count"], 1)
        self.assertEqual(alice_entry["addresses"], ["alice.demo@example.test"])
        # Carol fallback label
        carol_entry = next(e for e in data["vip_senders"] if e["key"] == "carol")
        self.assertEqual(carol_entry["label"], "carol")
        self.assertEqual(carol_entry["address_count"], 1)

        # Export path constant
        self.assertEqual(VIP_EXPORT_PATH, "email/vip-senders.json")

    def test_scan_tree_scoping(self):
        with tempfile.TemporaryDirectory() as root:
            # Create the allowed VIP export file
            vip_path = os.path.join(root, "email", "vip-senders.json")
            os.makedirs(os.path.dirname(vip_path), exist_ok=True)
            with open(vip_path, "wb") as f:
                f.write(vip_senders_json({"alice": {"vip": True, "addresses": ["alice.demo@example.test"]}}))

            # Files that should be flagged as content
            other_files = [
                "email/notes.md",
                "kimberly/memory.md",
                "email/vip-senders.json.bak",
                "x/email/vip-senders.json",
                "vip-senders.json",
                "project-map.json",
            ]
            for rel in other_files:
                p = os.path.join(root, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as f:
                    f.write("contact alice.demo@example.test now")

            # A denied name file (should be reported as name)
            denied_name = os.path.join(root, "email", "holdings.md")
            os.makedirs(os.path.dirname(denied_name), exist_ok=True)
            with open(denied_name, "w") as f:
                f.write("secret content")

            # Without allow set: vip file reported as content
            hits = scan_tree(root)
            self.assertIn(("email/vip-senders.json", "content"), hits)

            # With allow set: vip file exempt, others still reported
            hits_allowed = scan_tree(root, allow_content_paths=frozenset({VIP_EXPORT_PATH}))
            # vip file should not appear
            self.assertNotIn(("email/vip-senders.json", "content"), hits_allowed)
            # other files should appear as content
            for rel in other_files:
                self.assertIn((rel, "content"), hits_allowed)
            # denied name still appears
            self.assertIn(("email/holdings.md", "name"), hits_allowed)

    def test_apply_line_drop(self):
        text = "keep this\ncontact alice.demo@example.test now\nalso keep"
        cleaned, dropped = apply_line_drop(text)
        self.assertEqual(cleaned, "keep this\nalso keep")
        self.assertEqual(dropped, [2])  # line numbers are 1‑based

    def test_prompt_payloads_no_addresses(self):
        # Build a single email record containing an address
        records = [
            {
                "gmail_id": "%016x" % 1,
                "internal_date_ms": "1000",
                "direction": "received",
                "sender_key": "alice",
                "thread_id": "t1",
                "subject": "kiln order",
                "body": (
                    "we ordered the kiln\n"
                    "reply to alice.demo@example.test please\n"
                    "from: Alice Demo <alice.demo@example.test>"
                ),
                "vip": True,
            }
        ]
        projects = [{"slug": "kiln", "repo": None, "prs": [], "terms": ["kiln"]}]
        client = tev.FakeClient([{"label": "l", "url": "x", "model": "m"}])  # hosts not needed for this check
        cache = SummaryCache(tempfile.mkdtemp())

        # Import the digest function lazily to avoid circular imports
        from email_digest import digest_email

        digest_email(records, projects, "demo-owner", client, cache)

        self.assertTrue(client.prompts)  # at least one prompt recorded
        for prompt in client.prompts:
            lowered = prompt.lower()
            self.assertNotIn("alice.demo@example.test", lowered)
            self.assertNotIn("example.test", lowered)

    def test_end_to_end_vip_exclusion(self):
        # Set up the reference test harness
        h = tev.TestExportV2("test_basic_functionality")
        h.setUp()
        try:
            h.create_db()
            config_path = h.create_config()
            bots = h.create_agent_dirs()
            cfg = load_v2_config(config_path)

            # Append extra chat row with an address
            db_path = os.path.join(h.tmp, "agent-data", "search-index.db")
            conn = sqlite3.connect(db_path)
            conn.execute(
                "INSERT INTO messages (id, agent_id, entry_id, role, timestamp_ms, body, seq, in_main_chat) "
                "VALUES (7, 'id1', 'msg7', 'user', 7000, "
                "'we decided the kiln plan; mail alice.demo@example.test about it', 1, 1)"
            )
            conn.commit()
            conn.close()

            # Create email inbox with two senders
            inbox_dir = os.path.join(h.tmp, "email-inbox", "personalgrok")
            os.makedirs(inbox_dir, exist_ok=True)

            # Alice (VIP)
            alice_record = {
                "gmail_id": "18c00000000000a1",
                "thread_id": "tA",
                "internal_date_ms": "1000",
                "from": "alice.demo@example.test",
                "to": ["user@example.com"],
                "cc": [],
                "subject": "VIP mail",
                "body": "kiln order from alice\nmail me at alice.demo@example.test",
                "labels": ["INBOX"],
                "attachment_names": [],
                "direction": "received",
                "sender_key": "alice",
                "vip": True,
            }
            with open(os.path.join(inbox_dir, "alice.json"), "w") as f:
                json.dump(alice_record, f)

            # Bob (non‑VIP)
            bob_record = {
                "gmail_id": "18c00000000000a2",
                "thread_id": "tB",
                "internal_date_ms": "2000",
                "from": "bob.demo@example.test",
                "to": ["user@example.com"],
                "cc": [],
                "subject": "regular mail",
                "body": "kiln order from bob\nmail me at bob.demo@example.test",
                "labels": ["INBOX"],
                "attachment_names": [],
                "direction": "received",
                "sender_key": "bob",
                "vip": False,
            }
            with open(os.path.join(inbox_dir, "bob.json"), "w") as f:
                json.dump(bob_record, f)

            # Email senders file
            senders_path = os.path.join(h.tmp, "email-inbox", "email-senders.json")
            senders_content = {
                "version": 1,
                "senders": {
                    "alice": {
                        "label": "Alice Demo",
                        "addresses": ["alice.demo@example.test"],
                        "vip": True,
                    },
                    "bob": {
                        "label": "Bob Demo",
                        "addresses": ["bob.demo@example.test"],
                        "vip": False,
                    },
                },
            }
            with open(senders_path, "w") as f:
                json.dump(senders_content, f)

            # Run the build
            client = tev.FakeClient(cfg["summary_hosts"])
            result = build_v2(bots, cfg, os.path.join(h.tmp, "output"), "personalgrok",
                              catch_up=True, client=client)

            # 1) VIP export contains Alice address only
            vip_bytes = result.account_files[VIP_EXPORT_PATH]
            vip_data = json.loads(vip_bytes.decode("utf-8"))
            alice_entry = next(e for e in vip_data["vip_senders"] if e["key"] == "alice")
            self.assertIn("alice.demo@example.test", alice_entry["addresses"])
            # Ensure Bob does NOT appear anywhere in the VIP export
            for entry in vip_data["vip_senders"]:
                self.assertNotIn("bob.demo@example.test", json.dumps(entry).lower())

            # 2) No addresses elsewhere
            def assert_no_address(container):
                if isinstance(container, dict):
                    for v in container.values():
                        assert_no_address(v)
                elif isinstance(container, (list, tuple)):
                    for v in container:
                        assert_no_address(v)
                elif isinstance(container, (bytes, bytearray)):
                    txt = container.decode("utf-8", errors="ignore").lower()
                    self.assertNotIn("alice.demo@example.test", txt)
                    self.assertNotIn("bob.demo@example.test", txt)
                elif isinstance(container, str):
                    txt = container.lower()
                    self.assertNotIn("alice.demo@example.test", txt)
                    self.assertNotIn("bob.demo@example.test", txt)

            # account files (except the VIP export already checked)
            for path, data in result.account_files.items():
                if path == VIP_EXPORT_PATH:
                    continue
                assert_no_address(data)

            # bot files payloads
            for bot_dict in result.bot_files.values():
                for payload in bot_dict.values():
                    assert_no_address(payload)

            # box files
            for payload in result.box_files.values():
                assert_no_address(payload)

            # the email path really ran (so the checks above are not vacuous)
            self.assertIn("alice", result.account_files["email/email-index.csv"].decode())
            self.assertTrue(any("kiln order from alice" in pr for pr in client.prompts))

            # 3) No address in any prompt
            for prompt in client.prompts:
                lowered = prompt.lower()
                self.assertNotIn("alice.demo@example.test", lowered)
                self.assertNotIn("bob.demo@example.test", lowered)
                self.assertNotIn("example.test", lowered)

        finally:
            h.tearDown()


if __name__ == "__main__":
    unittest.main()
