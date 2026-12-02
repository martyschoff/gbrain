import unittest
import tempfile
import os
import json
import datetime
from unittest.mock import patch, MagicMock

from email_collect import (
    normalize_address,
    load_senders,
    build_matcher,
    classify_message,
    normalize_record,
    write_message,
    read_watermark,
    incremental_queries,
    collect,
    main
)

class TestEmailCollect(unittest.TestCase):
    def test_normalize_address(self):
        self.assertEqual(normalize_address("Fictional.Demo.User0001@Gmail.com"), "fictionaldemouser0001@gmail.com")
        self.assertEqual(normalize_address("f.ictionaldemouser0001@gmail.com"), "fictionaldemouser0001@gmail.com")
        self.assertEqual(normalize_address("Ann <ANN@Example.org>"), "ann@example.org")
        self.assertEqual(normalize_address("a.b@example.org"), "a.b@example.org")
        self.assertIsNone(normalize_address("invalid"))
        self.assertIsNone(normalize_address(""))
        self.assertIsNone(normalize_address(None))
        
    def test_load_senders(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "senders.json")
            with open(path, 'w') as f:
                json.dump({"version": 1, "senders": {"test": {"addresses": ["test@example.org"]}}}, f)
                
            result = load_senders(path)
            self.assertEqual(result["senders"]["test"]["addresses"], ["test@example.org"])
            
    def test_build_matcher(self):
        senders = {
            "version": 1,
            "senders": {
                "confirmed": {"addresses": ["ann@example.org"], "confirmed": True},
                "unconfirmed": {"addresses": ["bob@example.org"], "confirmed": False},
                "vip": {"addresses": ["zed@example.net"], "vip": True},
                "no_valid": {"addresses": ["not-an-address"], "confirmed": True}
            }
        }
        
        address_map, unconfirmed_keys, vip_keys = build_matcher(senders)
        self.assertIn("ann@example.org", address_map)
        self.assertEqual(address_map["ann@example.org"], "confirmed")
        self.assertIn("unconfirmed", unconfirmed_keys)
        self.assertIn("vip", vip_keys)
        # no_valid should be in unconfirmed_keys because it has no valid addresses
        self.assertIn("no_valid", unconfirmed_keys)
        # vip should not be in vip_keys because no_valid is unconfirmed
        self.assertNotIn("no_valid", vip_keys)
        
    def test_classify_message(self):
        address_map = {"ann@example.org": "confirmed"}
        vip_keys = {"vip"}
        
        # Valid message
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Ann <ann@example.org>",
            "labels": []
        }
        
        cls, reason = classify_message(msg, address_map, vip_keys)
        self.assertIsNotNone(cls)
        self.assertIsNone(reason)
        self.assertEqual(cls["direction"], "received")
        self.assertEqual(cls["sender_key"], "confirmed")
        self.assertFalse(cls["vip"])
        
        # Spam message
        msg["labels"] = ["SPAM"]
        cls, reason = classify_message(msg, address_map, vip_keys)
        self.assertIsNone(cls)
        self.assertEqual(reason, "spam_trash")
        
        # Sent message
        msg["labels"] = ["SENT"]
        cls, reason = classify_message(msg, address_map, vip_keys)
        self.assertIsNotNone(cls)
        self.assertIsNone(reason)
        self.assertEqual(cls["direction"], "sent")
        self.assertEqual(cls["sender_key"], "owner")
        
    def test_normalize_record(self):
        msg = {
            "gmail_id": "18c0000000000001",
            "thread_id": "thread123",
            "internal_date_ms": 1234567890,
            "from": "Ann <ann@example.org>",
            "to": ["bob@example.org"],
            "cc": ["zed@example.net"],
            "subject": "Test Subject",
            "body": "Test Body",
            "labels": ["INBOX"],
            "attachment_names": ["file1.txt"]
        }
        
        cls = {"direction": "received", "sender_key": "confirmed", "vip": False}
        record = normalize_record(msg, cls)
        
        self.assertEqual(record["gmail_id"], "18c0000000000001")
        self.assertEqual(record["subject"], "Test Subject")
        self.assertEqual(record["body"], "Test Body")
        self.assertEqual(record["direction"], "received")
        self.assertEqual(record["sender_key"], "confirmed")
        self.assertFalse(record["vip"])
        
    def test_write_message(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            record = {"gmail_id": "18c000000001", "subject": "Test"}
            result = write_message(tmpdir, record)
            self.assertTrue(result)
            
            # Try to write again
            result = write_message(tmpdir, record)
            self.assertFalse(result)
            
    def test_read_watermark(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            watermark_path = os.path.join(tmpdir, "watermark.json")
            data = {"newest": [1234567890, "18c0000000000001"], "oldest": [1234567800, "18c0000000000000"]}
            with open(watermark_path, 'w') as f:
                json.dump(data, f)
                
            result = read_watermark(tmpdir)
            self.assertEqual(result, data)
            
    def test_incremental_queries(self):
        address_map = {"ann@example.org": "confirmed"}
        
        # No watermark
        result = incremental_queries(None, address_map)
        self.assertIn("after_epoch_s", result)
        self.assertEqual(len(result["queries"]), 2)
        
        # With watermark
        watermark = {"newest": [1234567890, "18c0000000000001"], "oldest": [1234567800, "18c0000000000000"]}
        result = incremental_queries(watermark, address_map)
        self.assertIsNotNone(result["after_epoch_s"])
        
    def test_collect(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            inbox_dir = os.path.join(tmpdir, "email-inbox", "test")
            lock_path = os.path.join(tmpdir, "lock")
            
            messages = [
                {
                    "gmail_id": "18c0000000000001",
                    "thread_id": "thread123",
                    "internal_date_ms": 1234567890,
                    "from": "Ann <ann@example.org>",
                    "labels": []
                }
            ]
            
            senders = {
                "version": 1,
                "senders": {
                    "confirmed": {"addresses": ["ann@example.org"], "confirmed": True}
                }
            }
            
            mock_now = datetime.datetime(2026, 12, 2, 10, 0, 0, tzinfo=datetime.timezone.utc)
            report = collect(inbox_dir, messages, senders, "incremental", lock_path, now_fn=lambda: mock_now)
            self.assertEqual(report["written"], 1)
                        
    def test_watermark_ids_match_timestamps(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            inbox = os.path.join(tmpdir, "inbox")
            msgs = [{"gmail_id": g, "thread_id": "t", "internal_date_ms": ms, "from": "Ann <ann@example.org>", "labels": []}
                    for g, ms in (("18c00000000000a1", 3000), ("18c00000000000ff", 1000), ("18c0000000000001", 2000))]
            senders = {"version": 1, "senders": {"ann": {"addresses": ["ann@example.org"], "confirmed": True}}}
            now = datetime.datetime(2026, 12, 2, 10, 0, 0, tzinfo=datetime.timezone.utc)
            collect(inbox, msgs, senders, "incremental", os.path.join(tmpdir, "lock"), now_fn=lambda: now)
            self.assertEqual(read_watermark(inbox), {"newest": [3000, "18c00000000000a1"], "oldest": [1000, "18c00000000000ff"]})
            older = [dict(msgs[0], gmail_id="18c00000000000b2", internal_date_ms=500)]
            collect(inbox, older, senders, "incremental", os.path.join(tmpdir, "lock"), now_fn=lambda: now)
            self.assertEqual(read_watermark(inbox), {"newest": [3000, "18c00000000000a1"], "oldest": [500, "18c00000000000b2"]})

    def test_main(self):
        # This is a basic test to ensure the main function can be called
        with tempfile.TemporaryDirectory() as tmpdir:
            senders_path = os.path.join(tmpdir, "senders.json")
            inbox_dir = os.path.join(tmpdir, "email-inbox", "test")
            lock_path = os.path.join(tmpdir, "lock")
            
            with open(senders_path, 'w') as f:
                json.dump({"version": 1, "senders": {"test": {"addresses": ["test@example.org"]}}}, f)
                
            # Test query command
            argv = ['query', '--senders', senders_path, '--inbox', inbox_dir]
            with patch('sys.stdout') as mock_stdout:
                result = main(argv)
                self.assertEqual(result, 0)
                
            # Test collect command with dummy input file
            input_file = os.path.join(tmpdir, "input.jsonl")
            with open(input_file, 'w') as f:
                f.write('{"gmail_id": "18c0000000000001", "thread_id": "thread123", "internal_date_ms": 1234567890, "from": "Ann <ann@example.org>", "labels": []}\n')
                
            argv = ['collect', '--senders', senders_path, '--inbox', inbox_dir, '--lock', lock_path, '--mode', 'incremental', '--input', input_file]
            with patch('sys.stdout') as mock_stdout:
                result = main(argv)
                self.assertEqual(result, 0)

if __name__ == '__main__':
    unittest.main()
