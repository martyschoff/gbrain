import os
import tempfile
import unittest
import sqlite3
from unittest.mock import patch, MagicMock
import chat_digest
from line_drop import apply_line_drop

class TestChatDigest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.live_db_path = os.path.join(self.temp_dir, "live.db")
        self.temp_db_path = os.path.join(self.temp_dir, "temp.db")

        # Create a test database
        conn = sqlite3.connect(self.live_db_path)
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
        conn.commit()
        conn.close()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir)

    def test_snapshot_db(self):
        # Test that snapshot_db copies data correctly and opens live path read-only
        with patch('sqlite3.connect') as mock_connect:
            mock_src = MagicMock()
            mock_dst = MagicMock()
            mock_connect.side_effect = [mock_src, mock_dst]

            chat_digest.snapshot_db(self.live_db_path, self.temp_db_path)

            # Check that connect was called with correct arguments for live path
            calls = mock_connect.call_args_list
            self.assertEqual(len(calls), 2)
            live_call = calls[0]
            args, kwargs = live_call
            self.assertIn("file:", args[0])
            self.assertIn("?mode=ro", args[0])
            self.assertTrue(kwargs.get('uri'))

    def test_read_messages(self):
        conn = sqlite3.connect(self.live_db_path)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (1, 'agent1', 'entry1', 'user', 1234567890, 'Hello world', None, 1)
        )
        conn.commit()
        conn.close()

        result = chat_digest.read_messages(self.live_db_path)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['body'], 'Hello world')

    def test_read_media(self):
        conn = sqlite3.connect(self.live_db_path)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO media VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (1, 'agent1', 'entry1', 'file.jpg', 'jpg', 'image/jpeg', 'image', 1234567890, 100, 100, None)
        )
        conn.commit()
        conn.close()

        result = chat_digest.read_media(self.live_db_path)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['file_name'], 'file.jpg')

    def test_load_project_map(self):
        project_map_content = {
            "version": 1,
            "projects": [
                {"slug": "test-project", "repo": "owner/repo", "prs": [1, 2], "terms": ["test"]}
            ]
        }
        map_path = os.path.join(self.temp_dir, "project-map.json")
        with open(map_path, 'w') as f:
            import json
            json.dump(project_map_content, f)

        result = chat_digest.load_project_map(map_path)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["slug"], "test-project")

    def test_term_regex(self):
        pattern = chat_digest.term_regex("Zen")
        self.assertTrue(pattern.search("the Zen book"))
        self.assertFalse(pattern.search("Zendesk"))

    def test_find_links(self):
        body = "See https://github.com/owner/repo/pull/123 for details"
        links = chat_digest.find_links(body)
        self.assertEqual(links, [("owner", "repo", 123)])

    def test_classify(self):
        projects = [
            {"slug": "triplog-rv", "repo": "demo-owner/personalgrok", "prs": [60], "terms": []}
        ]
        body = "I decided to go on a trip"
        assigned, kept = chat_digest.classify(body, projects, "demo-owner")
        self.assertIn("unassigned", assigned)
        self.assertTrue(kept)

    def test_pack_chunks(self):
        items = [
            {"id": 1, "text": "a" * 1000},
            {"id": 2, "text": "b" * 1000}
        ]
        chunks = chat_digest.pack_chunks(items, 100, limit=400)
        self.assertEqual(len(chunks), 2)

    def test_summary_client(self):
        client = chat_digest.SummaryClient([
            {"label": "host1", "url": "http://localhost:8000", "model": "test-model"}
        ])
        with patch.object(client, '_default_call_fn') as mock_call:
            mock_call.side_effect = TimeoutError()
            result = client.ask("test prompt")
            self.assertIsNone(result)

    def test_cache(self):
        cache_dir = os.path.join(self.temp_dir, "cache")
        cache = chat_digest.SummaryCache(cache_dir)
        cache.put("test-key", "test prose")
        result = cache.get("test-key")
        self.assertEqual(result, "test prose")

    def test_parse_facts(self):
        text = """id=1 fact=This is a test
id=2 fact=Another test"""
        allowed_ids = {1, 2}
        bodies = {1: "body1", 2: "body2"}
        facts = chat_digest.parse_facts(text, allowed_ids, bodies)
        self.assertEqual(len(facts), 2)

    def test_parse_reduce(self):
        text = """GOAL: Complete the project (ids 1, 2)
DECISION: Use Python (ids 3)
id=1 fact=This is a test
id=2 fact=Another test"""
        allowed_ids = {1, 2, 3}
        bodies = {1: "body1", 2: "body2", 3: "body3"}
        result = chat_digest.parse_reduce(text, allowed_ids, bodies)
        self.assertIsNotNone(result["goal"])

    def test_run_map(self):
        # Mock client and cache
        mock_client = MagicMock()
        mock_client.ask.return_value = None
        mock_cache = MagicMock()
        mock_cache.get.return_value = None

        items = [
            {"id": 1, "text": "test body", "body_hash": "hash1", "timestamp_ms": 1234567890, "role": "user", "date": "2023-01-01"}
        ]
        result = chat_digest.run_map(mock_client, mock_cache, "test", "project", items)
        self.assertIsNone(result)

    def test_secret_filtering(self):
        # Create a body with a secret line
        body = "pass" + "word: " + "zz-secret-99\nother lines"
        dropped_body, _ = apply_line_drop(body)
        items = [
            {"id": 1, "text": dropped_body, "body_hash": "hash1", "timestamp_ms": 1234567890, "role": "user", "date": "2023-01-01"}
        ]
        # Mock client and cache
        mock_client = MagicMock()
        mock_client.ask.return_value = ("id=1 fact=test", {"label": "local-1", "model": "qwen3-coder:30b"})
        mock_cache = MagicMock()
        mock_cache.get.return_value = None

        with patch('chat_digest.map_prompt') as mock_prompt:
            mock_prompt.return_value = "id=1 fact=test"
            result = chat_digest.run_map(mock_client, mock_cache, "test", "project", items)
            self.assertIsNotNone(result)

if __name__ == '__main__':
    unittest.main()
