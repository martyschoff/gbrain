import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import public_infra


class TestHostPortOverRedaction(unittest.TestCase):
    """Low 1a: host_port must not redact v1:23, flight AA:12, etc."""

    # Inputs that must stay unchanged (no redaction)
    UNCHANGED = [
        "v1:23",
        "flight AA:12",
        "v2:80",
        "at 12:30",
        "qwen3-coder:30b gpt-oss:120b",
        "config.py:185",
    ]

    # Inputs that must be redacted to <host:port>
    REDACTED = [
        ("tower2:80", "<host:port>"),
        ("mlsfs:22", "<host:port>"),
        ("localhost:80", "<host:port>"),
        ("nimo129:80", "<host:port>"),
        ("host:443", "<host:port>"),
    ]

    def test_unchanged_inputs(self):
        for inp in self.UNCHANGED:
            with self.subTest(input=inp):
                result, _ = public_infra.redact_text(inp)
                self.assertEqual(result, inp)
                self.assertEqual(public_infra.hard_hits(inp), [])

    def test_redacted_inputs(self):
        for inp, expected in self.REDACTED:
            with self.subTest(input=inp):
                result, _ = public_infra.redact_text(inp)
                self.assertEqual(result, expected)


class TestProtocolRelativeURLs(unittest.TestCase):
    """Low 1b: protocol-relative URLs with dots in hostname must not be redacted."""

    UNCHANGED = [
        "//cdn.example.com/lib.js",
        "//cdn.example.com/a/b.js",
        "//example.com/x",
    ]

    REDACTED = [
        ("//server/share/x", "<path>"),
        ("//fileserver/share/dir", "<path>"),
        ("//srv/My Share/x", "<path>"),
    ]

    def test_unchanged_inputs(self):
        for inp in self.UNCHANGED:
            with self.subTest(input=inp):
                result, _ = public_infra.redact_text(inp)
                self.assertEqual(result, inp)
                self.assertEqual(public_infra.hard_hits(inp), [])

    def test_redacted_inputs(self):
        for inp, expected in self.REDACTED:
            with self.subTest(input=inp):
                result, _ = public_infra.redact_text(inp)
                self.assertEqual(result, expected)


class TestTrailingSlash(unittest.TestCase):
    """Low 4a: trailing slash after forward-slash paths is absorbed."""

    ROWS = [
        ("under /workspace/x/", "under <path>"),
        ("/home/alice/docs/", "<path>"),
        ("/mnt/data/", "<path>"),
    ]

    def test_trailing_slash_absorbed(self):
        for inp, expected in self.ROWS:
            with self.subTest(input=inp):
                result, _ = public_infra.redact_text(inp)
                self.assertEqual(result, expected)


class TestAdjacentPaths(unittest.TestCase):
    """Low 4b: adjacent paths separated by ; or , stay separate."""

    ROWS = [
        (r"D:\a\b.mp4; D:\c\d.png; x", "<path>; <path>; x"),
        (r"C:\My Folder\x; C:\y\z", "<path>; <path>"),
    ]

    def test_adjacent_paths_separate(self):
        for inp, expected in self.ROWS:
            with self.subTest(input=inp):
                result, _ = public_infra.redact_text(inp)
                self.assertEqual(result, expected)


class TestPathsWithSpacesStillWork(unittest.TestCase):
    """Paths with spaces in segment names still redact as one <path>."""

    ROWS = [
        (
            r"C:\Users\AB\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\tool.cmd",
            "<path>",
        ),
        (
            r"I:\Grok Bot\content\x",
            "<path>",
        ),
    ]

    def test_paths_with_spaces(self):
        for inp, expected in self.ROWS:
            with self.subTest(input=inp):
                result, _ = public_infra.redact_text(inp)
                self.assertEqual(result, expected)


class TestDriveLetterFormsUnchanged(unittest.TestCase):
    """Drive-letter forms like i:/grokbot/x are still redacted."""

    ROWS = [
        ("i:/grokbot/x", "<path>"),
        ("d:/x/y", "<path>"),
    ]

    def test_drive_letter_forms(self):
        for inp, expected in self.ROWS:
            with self.subTest(input=inp):
                result, _ = public_infra.redact_text(inp)
                self.assertEqual(result, expected)


class TestHardHitsEmptyForUnchanged(unittest.TestCase):
    """hard_hits returns empty for inputs that should not be redacted."""

    UNCHANGED = [
        "v1:23",
        "flight AA:12",
        "v2:80",
        "at 12:30",
        "qwen3-coder:30b gpt-oss:120b",
        "config.py:185",
        "//cdn.example.com/lib.js",
        "//cdn.example.com/a/b.js",
        "//example.com/x",
    ]

    def test_hard_hits_empty(self):
        for inp in self.UNCHANGED:
            with self.subTest(input=inp):
                self.assertEqual(public_infra.hard_hits(inp), [])


if __name__ == "__main__":
    unittest.main()
