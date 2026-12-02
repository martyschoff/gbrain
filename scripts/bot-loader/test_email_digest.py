import unittest
import tempfile
import os
import json
from datetime import datetime

from chat_digest import SummaryCache
from email_digest import load_inbox, prompt_text, assign_projects, digest_email, index_rows, index_csv, trim_rows, render_email_digest, vip_senders_json

class FakeClient:
    def __init__(self):
        self.hosts = [{"label":"local-1","url":"http://x","model":"qwen3-coder:30b"}]
        self.calls = 0
        self.prompts = []
        
    def ask(self, prompt):
        self.calls += 1
        self.prompts.append(prompt)
        
        # parse id from prompt
        import re
        match = re.search(r'### id=([0-9]+)', prompt)
        if not match:
            return ("id=1 fact=paraphrased point", self.hosts[0])
            
        first_id = int(match.group(1))
        return (f"id={first_id} fact=paraphrased point", self.hosts[0])

class TestEmailDigest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.inbox_dir = os.path.join(self.temp_dir, "email-inbox", "ann@example.org")
        os.makedirs(self.inbox_dir)
        
    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir)
        
    def test_load_inbox_empty(self):
        result = load_inbox(self.inbox_dir)
        self.assertEqual(result, [])
        
    def test_load_inbox_with_files(self):
        # Create some fake JSON files
        records = [
            {
                "gmail_id": "18c0000000000001",
                "internal_date_ms": 1678886400000,
                "from": "test@example.org",
                "direction": "received",
                "subject": "gbrain decided update",
                "body": "Test body content"
            },
            {
                "gmail_id": "18c0000000000002",
                "internal_date_ms": "1678886400000",
                "from": "test@example.org",
                "subject": "Test Subject 2",
                "body": "Test body content 2"
            }
        ]
        
        for i, record in enumerate(records):
            with open(os.path.join(self.inbox_dir, f"msg_{i}.json"), 'w') as f:
                json.dump(record, f)
                
        result = load_inbox(self.inbox_dir)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["gmail_id"], "18c0000000000001")
        self.assertEqual(result[1]["gmail_id"], "18c0000000000002")
        
    def test_load_inbox_dedupes(self):
        # Create duplicate records
        record = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": "1678886400000",
            "from": "test@example.org",
            "subject": "Test Subject",
            "body": "Test body content"
        }
        
        with open(os.path.join(self.inbox_dir, "msg_1.json"), 'w') as f:
            json.dump(record, f)
            
        with open(os.path.join(self.inbox_dir, "msg_2.json"), 'w') as f:
            json.dump(record, f)  # duplicate
            
        result = load_inbox(self.inbox_dir)
        self.assertEqual(len(result), 1)
        
    def test_load_inbox_skips_watermark_and_report(self):
        record = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": "1678886400000",
            "from": "test@example.org",
            "subject": "Test Subject",
            "body": "Test body content"
        }
        
        with open(os.path.join(self.inbox_dir, "watermark.json"), 'w') as f:
            json.dump(record, f)
            
        with open(os.path.join(self.inbox_dir, "collect-report.json"), 'w') as f:
            json.dump(record, f)
            
        result = load_inbox(self.inbox_dir)
        self.assertEqual(result, [])
        
    def test_load_inbox_skips_invalid_json(self):
        with open(os.path.join(self.inbox_dir, "bad.json"), 'w') as f:
            f.write("invalid json")
            
        result = load_inbox(self.inbox_dir)
        self.assertEqual(result, [])
        
    def test_load_inbox_skips_non_hex_gmail_id(self):
        record = {
            "gmail_id": "not-a-hex-id",
            "internal_date_ms": "1678886400000",
            "from": "test@example.org",
            "subject": "Test Subject",
            "body": "Test body content"
        }
        
        with open(os.path.join(self.inbox_dir, "msg.json"), 'w') as f:
            json.dump(record, f)
            
        result = load_inbox(self.inbox_dir)
        self.assertEqual(result, [])
        
    def test_load_inbox_sorts_by_date_and_id(self):
        records = [
            {
                "gmail_id": "18c0000000000002",
                "internal_date_ms": "1678886400000",
                "from": "test@example.org",
                "subject": "Test Subject 2",
                "body": "Test body content 2"
            },
            {
                "gmail_id": "18c0000000000001",
                "internal_date_ms": "1678886400000",
                "from": "test@example.org",
                "subject": "Test Subject 1",
                "body": "Test body content 1"
            }
        ]
        
        for i, record in enumerate(records):
            with open(os.path.join(self.inbox_dir, f"msg_{i}.json"), 'w') as f:
                json.dump(record, f)
                
        result = load_inbox(self.inbox_dir)
        self.assertEqual(result[0]["gmail_id"], "18c0000000000001")
        self.assertEqual(result[1]["gmail_id"], "18c0000000000002")
        
    def test_index_rows(self):
        records = [
            {
                "gmail_id": "18c0000000000001",
                "internal_date_ms": "1678886400000",
                "from": "test@example.org",
                "subject": "Test Subject",
                "body": "Test body content",
                "sender_key": "alpha@example.org",
                "thread_id": "thread123",
                "direction": "in",
                "vip": True
            }
        ]
        
        assignment = {"18c0000000000001": ["gbrain"]}
        
        rows = index_rows(records, assignment)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["project"], "gbrain")
        self.assertEqual(rows[0]["vip"], "true")
        
    def test_trim_rows(self):
        rows = [
            {"date": "2023-01-01"},
            {"date": "2023-04-01"}
        ]
        
        result = trim_rows(rows, "2023-05-01", 90)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["date"], "2023-04-01")
        
        # input list unchanged
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["date"], "2023-01-01")
        
    def test_vip_senders_json(self):
        senders = {
            "alpha": {"label": "Alpha", "vip": True, "addresses": ["a@example.org", "a.b@example.com"]},
            "beta": {"label": "Beta", "vip": False, "addresses": ["b@example.org"]}
        }
        
        result = vip_senders_json(senders)
        self.assertIn(b"alpha", result)
        self.assertIn(b"Alpha", result)
        self.assertNotIn(b"@", result)
        self.assertEqual(result.count(b"alpha"), 1)
        self.assertEqual(result.count(b"address_count"), 1)
        
    def test_render_email_digest(self):
        records = []
        senders_meta = {"alpha": {"label": "Alpha"}}
        
        result = {
            "by_project": {},
            "assignment": {}
        }
        
        text = render_email_digest(result, records, senders_meta)
        self.assertIn("## VIP senders", text)
        self.assertIn("alpha (Alpha)", text)
        self.assertNotIn("@", text)
        
    def test_assign_projects(self):
        records = [
            {
                "gmail_id": "18c0000000000001",
                "internal_date_ms": 1678886400000,
                "from": "test@example.org",
                "direction": "received",
                "subject": "gbrain decided update",
                "body": "Test body content"
            }
        ]
        
        projects = [{"slug":"gbrain","repo":"gbrain","prs":[1],"terms":["gbrain"]}]
        client = FakeClient()
        cache = tempfile.mkdtemp()
        
        assignment = assign_projects(records, projects, "test-owner")
        self.assertEqual(assignment["18c0000000000001"], ["gbrain"])
        
    def test_digest_email_twice(self):
        records = [
            {
                "gmail_id": "18c0000000000001",
                "internal_date_ms": 1678886400000,
                "from": "test@example.org",
                "direction": "received",
                "subject": "gbrain decided update",
                "body": "Test body content"
            }
        ]
        
        projects = [{"slug":"gbrain","repo":"gbrain","prs":[1],"terms":["gbrain"]}]
        client = FakeClient()
        cache_dir = tempfile.mkdtemp()
        
        result1 = digest_email(records, projects, "test-owner", client, SummaryCache(cache_dir))
        calls_before = client.calls
        
        result2 = digest_email(records, projects, "test-owner", client, SummaryCache(cache_dir))
        calls_after = client.calls
        
        self.assertEqual(calls_before, calls_after)
