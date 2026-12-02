import re
import unittest
import tempfile
import shutil

import export_v2
from export_v2 import build_v2, load_v2_config
import chat_digest
from chat_digest import SummaryCache, pack_chunks, est_tokens
import test_export_v2 as tev
from summary_config import (
    SUMMARY_TIMEOUT_CATCHUP_S,
    SUMMARY_TIMEOUT_NIGHTLY_S,
    DEFAULT_MAP_TOKENS,
    summary_timeout,
    map_tokens
)
from email_digest import digest_email

def make_helper():
    h = tev.TestExportV2("test_basic_functionality")
    h.setUp()
    return h

class TestSummaryConfig(unittest.TestCase):
    def tearDown(self):
        # Clean up helper if needed
        pass

    def test_summary_timeout_defaults(self):
        self.assertEqual(summary_timeout(True, None), SUMMARY_TIMEOUT_CATCHUP_S)
        self.assertEqual(summary_timeout(False, None), SUMMARY_TIMEOUT_NIGHTLY_S)
        self.assertEqual(summary_timeout(True, {}), SUMMARY_TIMEOUT_CATCHUP_S)
        self.assertEqual(summary_timeout(False, {}), SUMMARY_TIMEOUT_NIGHTLY_S)

    def test_summary_timeout_overrides(self):
        cfg = {"summary_timeout_catchup_s": 900.0, "summary_timeout_nightly_s": 45.0}
        self.assertEqual(summary_timeout(True, cfg), 900.0)
        self.assertEqual(summary_timeout(False, cfg), 45.0)

    def test_summary_timeout_invalid_values(self):
        for key in ["summary_timeout_catchup_s", "summary_timeout_nightly_s"]:
            with self.subTest(key=key):
                catch = key == "summary_timeout_catchup_s"
                cfg = {key: 0}
                with self.assertRaises(ValueError):
                    summary_timeout(catch, cfg)
                cfg = {key: -1}
                with self.assertRaises(ValueError):
                    summary_timeout(catch, cfg)
                cfg = {key: "5"}
                with self.assertRaises(ValueError):
                    summary_timeout(catch, cfg)
                cfg = {key: True}
                with self.assertRaises(ValueError):
                    summary_timeout(catch, cfg)

    def test_map_tokens_defaults(self):
        self.assertEqual(map_tokens(None), DEFAULT_MAP_TOKENS)
        self.assertEqual(map_tokens({}), DEFAULT_MAP_TOKENS)

    def test_map_tokens_override(self):
        cfg = {"map_chunk_tokens": 3000}
        self.assertEqual(map_tokens(cfg), 3000)

    def test_map_tokens_invalid_values(self):
        for key in ["map_chunk_tokens"]:
            with self.subTest(key=key):
                cfg = {key: 0}
                with self.assertRaises(ValueError):
                    map_tokens(cfg)
                cfg = {key: 499}
                with self.assertRaises(ValueError):
                    map_tokens(cfg)
                cfg = {key: 1.5}
                with self.assertRaises(ValueError):
                    map_tokens(cfg)
                cfg = {key: "x"}
                with self.assertRaises(ValueError):
                    map_tokens(cfg)
                cfg = {key: True}
                with self.assertRaises(ValueError):
                    map_tokens(cfg)

    def test_constants_match(self):
        self.assertEqual(chat_digest.MAP_TOKENS, DEFAULT_MAP_TOKENS)

    def test_pack_chunks_with_limit(self):
        items = [{"id": i, "text": "x" * 4000} for i in range(40)]
        chunks = pack_chunks(items, 500)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            total = sum(est_tokens(500 + len(i["text"]) + 64) for i in chunk)
            self.assertLessEqual(total, DEFAULT_MAP_TOKENS)
        all_items = [item for chunk in chunks for item in chunk]
        self.assertEqual(len(all_items), len(items))
        self.assertEqual([i["id"] for i in all_items], list(range(40)))

        # Test with explicit limit
        chunks2 = pack_chunks(items, 500, limit=2000)
        self.assertGreater(len(chunks2), len(chunks))
        for chunk in chunks2:
            total = sum(est_tokens(500 + len(i["text"]) + 64) for i in chunk)
            self.assertLessEqual(total, 2000)

    def test_build_v2_timeout_modes(self):
        helper = make_helper()
        try:
            helper.create_db()
            cfg_path = helper.create_config()
            bots = helper.create_agent_dirs()
            cfg = load_v2_config(cfg_path)
            
            class RecClient(tev.FakeClient):
                seen = []
                def __init__(self, hosts, timeout=None, deadline=None, **kw):
                    super().__init__(hosts)
                    RecClient.seen.append((timeout, deadline))
            
            # Save original
            orig_client = export_v2.SummaryClient
            export_v2.SummaryClient = RecClient
            
            try:
                build_v2(bots, cfg, helper.tmp, "personalgrok", catch_up=True)
                self.assertEqual(len(RecClient.seen), 1)
                self.assertEqual(RecClient.seen[0][0], SUMMARY_TIMEOUT_CATCHUP_S)
                self.assertIsNone(RecClient.seen[0][1])
                
                RecClient.seen.clear()
                build_v2(bots, cfg, helper.tmp, "personalgrok", catch_up=False)
                self.assertEqual(len(RecClient.seen), 1)
                self.assertEqual(RecClient.seen[0][0], SUMMARY_TIMEOUT_NIGHTLY_S)
                self.assertIsNotNone(RecClient.seen[0][1])
                
                # Test with custom config
                RecClient.seen.clear()
                cfg["summary_timeout_catchup_s"] = 900.0
                cfg["summary_timeout_nightly_s"] = 45.0
                build_v2(bots, cfg, helper.tmp, "personalgrok", catch_up=True)
                self.assertEqual(RecClient.seen[0][0], 900.0)
                
                RecClient.seen.clear()
                build_v2(bots, cfg, helper.tmp, "personalgrok", catch_up=False)
                self.assertEqual(RecClient.seen[0][0], 45.0)
            finally:
                export_v2.SummaryClient = orig_client
        finally:
            helper.tearDown()

    def test_build_v2_chunk_limit(self):
        helper = make_helper()
        try:
            helper.create_db()
            cfg_path = helper.create_config()
            bots = helper.create_agent_dirs()
            cfg = load_v2_config(cfg_path)
            
            calls = []
            orig_pack_chunks = export_v2.pack_chunks
            
            def rec(items, overhead, limit=None):
                calls.append(limit)
                return orig_pack_chunks(items, overhead, limit)
            
            # Save original
            export_v2.pack_chunks = rec
            
            try:
                client = tev.FakeClient(cfg["summary_hosts"])
                build_v2(bots, cfg, helper.tmp, "personalgrok", catch_up=False, client=client)
                self.assertGreater(len(calls), 0)
                for call in calls:
                    self.assertEqual(call, DEFAULT_MAP_TOKENS)
                
                # Test with custom config
                calls.clear()
                cfg["map_chunk_tokens"] = 3000
                build_v2(bots, cfg, helper.tmp, "personalgrok", catch_up=False, client=client)
                self.assertGreater(len(calls), 0)
                for call in calls:
                    self.assertEqual(call, 3000)
            finally:
                export_v2.pack_chunks = orig_pack_chunks
        finally:
            helper.tearDown()

    def test_digest_email_map_tokens(self):
        records = [
            {
                "gmail_id": format(i, '016x'),
                "internal_date_ms": str(1000 + i),
                "direction": "sent",
                "sender_key": "owner",
                "thread_id": "t1",
                "subject": "kiln order",
                "body": "kiln " * 500
            } for i in range(12)
        ]
        
        class StubClient:
            def __init__(self):
                self.hosts = [{"label":"l","model":"m"}]
                self.calls = []
            
            def ask(self, prompt):
                self.calls.append(prompt)
                if prompt.startswith("you are summarizing chat messages"):
                    first = re.search(r"### id=(\d+)", prompt).group(1)
                    return ("id=%s fact=kiln ordered" % first, self.hosts[0])
                first = re.search(r"id=(\d+)", prompt).group(1)
                return ("GOAL: kiln plan (ids %s)" % first, self.hosts[0])
        
        projects = [{"slug":"kiln","repo":None,"prs":[],"terms":["kiln"]}]
        gh_owner = "demo-owner"
        
        # Test with map_tokens=2000
        cache1 = SummaryCache(tempfile.mkdtemp())
        try:
            c1 = StubClient()
            digest_email(records, projects, gh_owner, c1, cache1, map_tokens=2000)
            calls_2000 = len(c1.calls)
        finally:
            shutil.rmtree(cache1.directory)
        
        # Test with map_tokens=6000
        cache2 = SummaryCache(tempfile.mkdtemp())
        try:
            c2 = StubClient()
            digest_email(records, projects, gh_owner, c2, cache2, map_tokens=6000)
            calls_6000 = len(c2.calls)
        finally:
            shutil.rmtree(cache2.directory)
        
        self.assertGreater(calls_2000, calls_6000)
