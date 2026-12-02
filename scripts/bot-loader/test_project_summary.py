import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from project_summary import (
    ny_stamp_ms,
    ny_date_ms,
    repo_links,
    render_project,
    render_unassigned,
    render_bot_digest,
    render_project_map,
)


class TestProjectSummary(unittest.TestCase):
    def test_ny_stamp_ms(self):
        self.assertEqual(ny_stamp_ms(0), "1969-12-31T19:00:00-05:00")

    def test_ny_date_ms(self):
        self.assertEqual(ny_date_ms(0), "1969-12-31")

    def test_repo_links(self):
        self.assertEqual(
            repo_links("demo-owner", "demo-repo", [1, 2]),
            "- [demo-owner/demo-repo](https://github.com/demo-owner/demo-repo) — [#1](https://github.com/demo-owner/demo-repo/pull/1), [#2](https://github.com/demo-owner/demo-repo/pull/2)"
        )
        self.assertEqual(repo_links("demo-owner", "demo-repo", []), "- none")
        self.assertEqual(repo_links(None, "demo-repo", [1]), "- none")
        self.assertEqual(repo_links("demo-owner", None, [1]), "- none")

    def test_render_project(self):
        summary = {
            "goal": ((12, 15), "Test goal"),
            "decisions": [((13,), "Decision one")],
            "state": ((14,), "Current state"),
            "model": "gpt-4",
            "host": "demo-host"
        }
        meta = {
            "ids": {12, 13, 14},
            "min_ts": 0,
            "max_ts": 1000,
            "gh_owner": "demo-owner",
            "repo": "demo-repo",
            "prs": [1, 2]
        }
        usage_rows = []

        result = render_project("test-slug", summary, meta, usage_rows, None)
        self.assertIn("# test-slug", result)
        self.assertIn("**Model:** gpt-4 (demo-host)", result)
        self.assertIn("**Goal:** Test goal (ids 12, 15)", result)
        self.assertIn("- Decision one (ids 13)", result)
        self.assertIn("**Current state:** Current state (ids 14)", result)
        self.assertIn("demo-owner/demo-repo", result)

    def test_render_project_stale(self):
        previous = "# test-slug\n\n**Stale:** true\n\n"
        result = render_project("test-slug", None, {}, [], previous)
        self.assertEqual(result, previous)

    def test_render_project_no_summary(self):
        result = render_project("test-slug", None, {}, [], None)
        self.assertIn("_summary unavailable_", result)
        self.assertIn("**Model:** none", result)
        self.assertIn("**Repos & PRs:**\n- none", result)

    def test_render_unassigned(self):
        summary = {
            "goal": ((12, 15), "Test goal"),
            "decisions": [((13,), "Decision one")],
            "state": ((14,), "Current state"),
            "model": "gpt-4",
            "host": "demo-host"
        }
        meta = {
            "ids": {12, 13, 14},
            "min_ts": 0,
            "max_ts": 1000,
            "gh_owner": "demo-owner",
            "repo": "demo-repo",
            "prs": [1, 2]
        }
        other_links = [("owner", "repo", 3)]
        usage_rows = []

        result = render_unassigned(summary, meta, other_links, 5, usage_rows, None)
        self.assertIn("# unassigned", result)
        self.assertIn("Other repos & PRs:", result)
        self.assertIn("Images not mapped to a project:", result)

    def test_render_bot_digest(self):
        facts = [
            ("project1", (1, 2), "fact one"),
        ]
        meta = {
            "min_ts": 0,
            "max_ts": 1000
        }
        result = render_bot_digest("bot1", facts, meta, None)
        self.assertIn("# Chat digest: bot1", result)
        self.assertIn("Paraphrased facts from this bot's chats.", result)
        self.assertIn("fact one", result)

    def test_render_bot_digest_no_facts(self):
        result = render_bot_digest("bot1", [], {}, "no kept messages")
        self.assertIn("_No digest: no kept messages._", result)

    def test_render_project_map(self):
        projects = [{"slug": "test"}]
        result = render_project_map(projects, "demo-owner")
        self.assertIn('"gh_owner": "demo-owner"', result.decode("utf-8"))
        self.assertIn('"version": 1', result.decode("utf-8"))

    def test_render_unassigned_stale(self):
        previous = "# unassigned\n\n**Stale:** true\n\n"
        result = render_unassigned(None, {}, [], 0, [], previous)
        self.assertEqual(result, previous)

    def test_render_bot_digest_dedupe(self):
        facts = [
            ("project1", (1, 2), "fact one"),
            ("project1", (1, 2), "fact one"),  # duplicate
        ]
        meta = {
            "min_ts": 0,
            "max_ts": 1000
        }
        result = render_bot_digest("bot1", facts, meta, None)
        self.assertEqual(result.count("fact one"), 1)

    def test_render_project_no_meta(self):
        result = render_project("test-slug", None, {}, [], None)
        self.assertIn("_summary unavailable_", result)
        self.assertIn("**Model:** none", result)
