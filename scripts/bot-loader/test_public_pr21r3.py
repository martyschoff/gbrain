"""Tests for path-redaction boundary behaviour (PR 21 revision 3)."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import public_infra


class TestRequiredResults(unittest.TestCase):
    """Paths with spaces in the last segment followed by safe boundaries."""

    ROWS = [
        (
            "/workspace/my dir, /workspace/x",
            "<path>, <path>",
        ),
        (
            "`/workspace/my dir`",
            "`<path>`",
        ),
        (
            "see /workspace/my dir.",
            "see <path>.",
        ),
        (
            "/home/bob/My Documents, x",
            "<path>, x",
        ),
        (
            "C:\\Program Files, D:\\x\\y",
            "<path>, <path>",
        ),
        (
            "\\\\srv\\share\\my dir;",
            "<path>;",
        ),
        (
            "//server/share/my dir, x",
            "<path>, x",
        ),
        (
            "under /workspace/my dir; next",
            "under <path>; next",
        ),
        (
            "/workspace/my dir)",
            "<path>)",
        ),
        (
            "(/workspace/my dir)",
            "(<path>)",
        ),
        (
            "'/workspace/my dir'",
            "'<path>'",
        ),
    ]

    def test_required_results(self):
        for idx, (inp, expected) in enumerate(self.ROWS, start=1):
            with self.subTest(row=idx, input=inp):
                new_text, counts = public_infra.redact_text(inp)
                self.assertEqual(new_text, expected)
                # Idempotent
                new_text2, _ = public_infra.redact_text(new_text)
                self.assertEqual(new_text2, new_text)


class TestMustStayUnchanged(unittest.TestCase):
    """Paths whose last segment has no space — must not swallow prose."""

    ROWS = [
        (
            "see /workspace/notes and more text",
            "see <path> and more text",
        ),
        (
            "copy /workspace/a b to /workspace/c",
            "copy <path> b to <path>",
        ),
        (
            "open /workspace/My Folder and read it",
            "open <path> Folder and read it",
        ),
        (
            "under /workspace/x/ done",
            "under <path> done",
        ),
        (
            "C:\\Program Files\\App\\x.txt",
            "<path>",
        ),
        (
            "I:\\Grok Bot\\content\\x; I:\\Other Dir\\y",
            "<path>; <path>",
        ),
        (
            "D:\\a\\b.mp4; D:\\c\\d.png",
            "<path>; <path>",
        ),
        (
            "//cdn.example.com/lib.js",
            "//cdn.example.com/lib.js",
        ),
        (
            "//server/share/x",
            "<path>",
        ),
        (
            "I:/a b/c d/e",
            "I:/a b/c d/e",
        ),
        (
            "/workspace/my dir",
            "<path> dir",
        ),
        (
            "/home/bob/My Documents",
            "<path> Documents",
        ),
        (
            "see /workspace/notes and more, then",
            "see <path> and more, then",
        ),
        (
            "route GET /home and /homepage ok; /home/alice/x.txt is bad; /opt/homebrew/bin",
            "route GET /home and /homepage ok; <path> is bad; <path>",
        ),
        (
            "under /workspace/x (a, b)",
            "under <path> (a, b)",
        ),
        (
            "run /workspace/x -Flag` end",
            "run <path> -Flag` end",
        ),
    ]

    def test_must_stay_unchanged(self):
        for idx, (inp, expected) in enumerate(self.ROWS, start=1):
            with self.subTest(row=idx, input=inp):
                new_text, counts = public_infra.redact_text(inp)
                self.assertEqual(new_text, expected)
                # Idempotent
                new_text2, _ = public_infra.redact_text(new_text)
                self.assertEqual(new_text2, new_text)


class TestExistingTestCases(unittest.TestCase):
    """Rows from test_public_r2lows.py that involve path redaction."""

    ROWS = [
        (
            "- Startup: `C:\\Users\\AB\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\tool.cmd` (log x)",
            "- Startup: `<path>` (log x)",
        ),
        (
            "set TOOL=C:\\Users\\PERSON 1-3\\AppData\\Local\\tool\\agent.cmd",
            "set TOOL=<path>",
        ),
        (
            "copy C:\\My Folder\\x to D:\\y",
            "copy <path> to <path>",
        ),
        (
            "under C:\\ may require UAC",
            "under <path> may require UAC",
        ),
        (
            "see C:\\Games\\x.",
            "see <path>.",
        ),
        (
            "mlsfs `I:\\GrokBot\\content\\artmanager\\` was not mounted",
            "mlsfs `<path>` was not mounted",
        ),
        (
            "/home/alice/My Docs/x ok",
            "<path> ok",
        ),
        (
            "/workspace/a b/c done",
            "<path> done",
        ),
        (
            "i:/games/ta and I:/Games/TA ok",
            "<path> and <path> ok",
        ),
        (
            "//fileserver/share/dir here",
            "<path> here",
        ),
        (
            "//srv/My Share/x ok",
            "<path> ok",
        ),
    ]

    def test_existing_test_cases(self):
        for idx, (inp, expected) in enumerate(self.ROWS, start=1):
            with self.subTest(row=idx, input=inp):
                new_text, counts = public_infra.redact_text(inp)
                self.assertEqual(new_text, expected)
                # Idempotent
                new_text2, _ = public_infra.redact_text(new_text)
                self.assertEqual(new_text2, new_text)


class TestNoCatastrophicBacktracking(unittest.TestCase):
    """Ensure 20000-char inputs finish well under 2 seconds."""

    def test_large_input_performance(self):
        import time

        # Build a large input with many path-like segments
        base = "/workspace/a b/c d/e f/g h/i j/k"
        text = base * (20000 // len(base) + 1)
        text = text[:20000]

        start = time.time()
        new_text, counts = public_infra.redact_text(text)
        elapsed = time.time() - start
        self.assertLess(elapsed, 2.0)


if __name__ == "__main__":
    unittest.main()
