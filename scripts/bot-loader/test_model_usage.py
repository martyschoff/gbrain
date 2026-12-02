import unittest
from model_usage import chat_rows, extract_tags, image_rows, ran_where_from, summary_row, validate_model_tag, write_csvs

class TestModelUsage(unittest.TestCase):
    def test_validate_model_tag(self):
        self.assertTrue(validate_model_tag("qwen3-coder:30b", "ran on qwen3-coder:30b"))
        self.assertFalse(validate_model_tag("local", "ran on local"))
        self.assertTrue(validate_model_tag("gpt-oss:120b", "ran on gpt-oss:120b"))
        self.assertTrue(validate_model_tag("grok-medium", "ran on grok-medium"))
        self.assertTrue(validate_model_tag("qwen3.8:27b", "ran on qwen3.8:27b"))  # exact allow list
        self.assertFalse(validate_model_tag("H2D", "ran on H2D"))
        self.assertFalse(validate_model_tag("#62", "ran on #62"))
        self.assertFalse(validate_model_tag("2026-12-01", "ran on 2026-12-01"))
        self.assertFalse(validate_model_tag("8a929df", "ran on 8a929df"))
        self.assertFalse(validate_model_tag("03:22", "ran on 03:22"))
        self.assertTrue(validate_model_tag("claude-sonnet-4", "ran via claude-sonnet-4"))
        self.assertTrue(validate_model_tag("llama3:latest", "ran with llama3:latest"))
        self.assertFalse(validate_model_tag("oss120", "ran on oss120"))
        for bad in ["cloud", "grok", "claude", "", None, "62", "PR:62"]:
            self.assertFalse(validate_model_tag(bad, "x cloud grok claude 62 PR:62"))

    def test_extract_tags(self):
        text = "ran on qwen3-coder:30b via the :11500 proxy, PR:62 at 03:22 on H2D"
        tags = extract_tags(text)
        self.assertEqual(tags, ["qwen3-coder:30b"])

    def test_ran_where_from(self):
        self.assertEqual(ran_where_from(":11500"), ("local", "local-proxy"))
        self.assertEqual(ran_where_from("proxy"), ("local", "local-proxy"))
        self.assertEqual(ran_where_from("cursor"), ("cloud", "cursor"))
        self.assertEqual(ran_where_from("anthropic"), ("cloud", "anthropic"))
        self.assertEqual(ran_where_from("openai"), ("cloud", "openai"))
        self.assertEqual(ran_where_from("grok bot"), ("grokbot", "grokbot"))
        self.assertEqual(ran_where_from("unknown"), ("unknown", "unknown"))

    def test_chat_rows(self):
        messages = [
            {"id": 1, "agent_id": 1, "timestamp_ms": 1000, "body": "ran on qwen3-coder:30b", "projects": ["proj1"]},
            {"id": 2, "agent_id": 1, "timestamp_ms": 2000, "body": "also ran on qwen3-coder:30b", "projects": ["proj1"]}
        ]
        rows = chat_rows(messages)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].model, "qwen3-coder:30b")
        self.assertIn("2 msgs", rows[0].evidence)

    def test_image_rows(self):
        media = [{"id": 1, "agent_id": 1, "file_name": "test.jpg", "kind": "image", "timestamp_ms": 1500}]
        messages = [{"id": 1, "agent_id": 1, "timestamp_ms": 1000, "body": "ran on local", "projects": ["proj1"]}]
        rows = image_rows(media, messages)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].model, "GrokBot-unknown")
        self.assertIn("file:test.jpg", rows[0].evidence)

    def test_write_csvs(self):
        records = [summary_row("2023-01-01", "proj1", "test", "test-model", "host")]
        csv_data = write_csvs(records)
        self.assertIn("model-usage/2023-01-01.csv", csv_data)
        content = csv_data["model-usage/2023-01-01.csv"].decode("utf-8")
        self.assertIn("date,project,piece,model,ran_where,host_or_provider,source,evidence", content)

    def test_no_body_words_in_csv(self):
        messages = [
            {"id": 1, "agent_id": 1, "timestamp_ms": 1000, "body": "zebracorn on qwen3-coder:30b", "projects": ["proj1"]},
        ]
        rows = chat_rows(messages)
        csv_data = write_csvs(rows)
        content = list(csv_data.values())[0].decode("utf-8")
        self.assertNotIn("zebracorn", content)

if __name__ == '__main__':
    unittest.main()
