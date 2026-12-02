import unittest
from email_collect import normalize_address, build_matcher, classify_message

class TestEmailVIP(unittest.TestCase):
    def setUp(self):
        self.senders = {
            "version": 1,
            "senders": {
                "pat": {
                    "label": "Pat",
                    "vip": True,
                    "confirmed": True,
                    "addresses": ["fictional.demo.user0002@gmail.com"]
                },
                "quinn": {
                    "label": "Quinn",
                    "vip": True,
                    "confirmed": True,
                    "addresses": ["Quinn@Example.org"]
                },
                "rob": {
                    "label": "Rob",
                    "vip": False,
                    "confirmed": True,
                    "addresses": ["rob@example.org"]
                }
            }
        }

    def test_vip_flag_true_gmail_undotted(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Pat <fictionaldemouser0002@gmail.com>",
            "labels": ["INBOX"]
        }
        result, error = classify_message(msg, addr_map, vip_keys)
        self.assertIsNone(error)
        self.assertEqual(result["sender_key"], "pat")
        self.assertTrue(result["vip"])

    def test_vip_flag_true_gmail_dotted(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Pat <FICTIONAL.DEMO.USER0002@GMAIL.COM>",
            "labels": ["INBOX"]
        }
        result, error = classify_message(msg, addr_map, vip_keys)
        self.assertIsNone(error)
        self.assertEqual(result["sender_key"], "pat")
        self.assertTrue(result["vip"])

    def test_vip_flag_true_gmail_partial_dotted(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Pat <f.i.c.t.i.o.n.a.l.demo.user0002@gmail.com>",
            "labels": ["INBOX"]
        }
        result, error = classify_message(msg, addr_map, vip_keys)
        self.assertIsNone(error)
        self.assertEqual(result["sender_key"], "pat")
        self.assertTrue(result["vip"])

    def test_vip_flag_true_example_org(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Quinn <quinn@example.org>",
            "labels": ["INBOX"]
        }
        result, error = classify_message(msg, addr_map, vip_keys)
        self.assertIsNone(error)
        self.assertEqual(result["sender_key"], "quinn")
        self.assertTrue(result["vip"])

    def test_vip_flag_true_example_org_uppercase(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Quinn <QUINN@EXAMPLE.ORG>",
            "labels": ["INBOX"]
        }
        result, error = classify_message(msg, addr_map, vip_keys)
        self.assertIsNone(error)
        self.assertEqual(result["sender_key"], "quinn")
        self.assertTrue(result["vip"])

    def test_dots_not_ignored_non_gmail(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Quinn <q.uinn@example.org>",
            "labels": ["INBOX"]
        }
        result, error = classify_message(msg, addr_map, vip_keys)
        self.assertEqual(error, "not_allowed")

    def test_vip_flag_false_rob(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Rob <rob@example.org>",
            "labels": ["INBOX"]
        }
        result, error = classify_message(msg, addr_map, vip_keys)
        self.assertIsNone(error)
        self.assertEqual(result["sender_key"], "rob")
        self.assertFalse(result["vip"])

    def test_unknown_sender(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Stranger <stranger@example.org>",
            "labels": ["INBOX"]
        }
        result, error = classify_message(msg, addr_map, vip_keys)
        self.assertEqual(error, "not_allowed")

    def test_sent_label(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Any <any@example.org>",
            "labels": ["SENT"]
        }
        result, error = classify_message(msg, addr_map, vip_keys)
        self.assertIsNone(error)
        self.assertEqual(result["direction"], "sent")
        self.assertEqual(result["sender_key"], "owner")
        self.assertFalse(result["vip"])

    def test_matching_exact_address_not_name(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        msg = {
            "gmail_id": "18c0000000000001",
            "internal_date_ms": 1234567890,
            "from": "Pat <other@example.org>",
            "labels": ["INBOX"]
        }
        result, error = classify_message(msg, addr_map, vip_keys)
        self.assertEqual(error, "not_allowed")

    def test_build_matcher_vip_keys(self):
        addr_map, unconfirmed, vip_keys = build_matcher(self.senders)
        self.assertEqual(vip_keys, {"pat", "quinn"})
