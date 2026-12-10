import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import public_infra
import public_sources


def _make_cfg(tmp, **overrides):
    cfg = {
        "version": 1,
        "visibility": "world",
        "allow_groups": ["kidbooks", "games", "dev", "travel", "fleet"],
        "deny_groups": [],
        "roots": {"work": tmp},
        "limits": {"max_file_bytes": 400000, "max_total_bytes": 1000000, "max_dropped_lines": 10},
        "deny_paths": [], "deny_page_content": [], "deny_line_content": [], "sources": [],
    }
    cfg.update(overrides)
    public_infra.merge_baseline(cfg)
    return cfg


class TestPathsWithSpaces(unittest.TestCase):
    """Rows 1-8: paths containing spaces."""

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
    ]

    def test_redact_paths_with_spaces(self):
        for idx, (inp, expected) in enumerate(self.ROWS, start=1):
            with self.subTest(row=idx, input=inp):
                new_text, counts = public_infra.redact_text(inp)
                self.assertEqual(new_text, expected)
                self.assertEqual(public_infra.hard_hits(new_text), [])
                # Idempotent
                new_text2, _ = public_infra.redact_text(new_text)
                self.assertEqual(new_text2, new_text)


class TestPortWords(unittest.TestCase):
    """Rows 9-14: port numbers in words."""

    ROWS = [
        (
            "plain http, port 11500, x",
            "plain http, port <port>, x",
        ),
        (
            "on **port 8126**, y",
            "on **port <port>**, y",
        ),
        (
            "ports 11436-42; end",
            "ports <port>; end",
        ),
        (
            "Port 9443 is not served",
            "Port <port> is not served",
        ),
        (
            "python3 serve.py --port 8126",
            "python3 serve.py --port <port>",
        ),
        (
            "support 1234 and passport 99",
            "support 1234 and passport 99",
        ),
        (
            "Do not use Hermes ports 8771 or 8765-8767.",
            "Do not use Hermes ports <port>.",
        ),
    ]

    def test_redact_port_words(self):
        for idx, (inp, expected) in enumerate(self.ROWS, start=9):
            with self.subTest(row=idx, input=inp):
                new_text, counts = public_infra.redact_text(inp)
                self.assertEqual(new_text, expected)
                self.assertEqual(public_infra.hard_hits(new_text), [])
                # Idempotent
                new_text2, _ = public_infra.redact_text(new_text)
                self.assertEqual(new_text2, new_text)


class TestShortPortsAndForms(unittest.TestCase):
    """Rows 15-27: short ports, lowercase drives, UNC, and negative rows."""

    ROWS = [
        # Positive rows
        (
            "alpha1:80 and beta2:22",
            "<host:port> and <host:port>",
        ),
        (
            "alpha1: 1919",
            "<host:port>",
        ),
        (
            "`alpha1:22`",
            "`<host:port>`",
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
        # Negative rows (must NOT change)
        (
            "qwen3-coder:30b gpt-oss:120b",
            "qwen3-coder:30b gpt-oss:120b",
        ),
        (
            "config.py:185 cli.py:29",
            "config.py:185 cli.py:29",
        ),
        (
            "at 12:30 and ratio 3:2",
            "at 12:30 and ratio 3:2",
        ),
        (
            "(band_h - 300)//2 + 4",
            "(band_h - 300)//2 + 4",
        ),
        (
            "https://example.com/a",
            "https://example.com/a",
        ),
        (
            "r1: 402 lines",
            "r1: 402 lines",
        ),
        (
            "(DESIGN v3 :957)",
            "(DESIGN v3 :957)",
        ),
        (
            "- **alpha1 :11435:** 28 calls",
            "- **alpha1 <port>:** 28 calls",
        ),
    ]

    def test_redact_short_ports_and_forms(self):
        for idx, (inp, expected) in enumerate(self.ROWS, start=15):
            with self.subTest(row=idx, input=inp):
                new_text, counts = public_infra.redact_text(inp)
                self.assertEqual(new_text, expected)
                self.assertEqual(public_infra.hard_hits(new_text), [])
                # Idempotent
                new_text2, _ = public_infra.redact_text(new_text)
                self.assertEqual(new_text2, new_text)


class TestMissingRootFleetEnabled(unittest.TestCase):
    """Fleet-enabled missing-root tests using shipped config."""

    def test_shipped_config_missing_root_fleet(self):
        cfg = public_sources.load_config()
        roots = public_sources.resolve_roots(cfg, env={})
        pages, report = public_sources.build_public_pages(cfg, roots)
        # No exception raised
        self.assertEqual(report["fleet"]["fleet_source"], "missing_root")
        self.assertEqual(report["skipped"]["missing_root"], 27)
        lines = public_sources.summary_lines(report)
        self.assertIn("public missing_root sources=27", lines)

    def test_build_fleet_pages_directly(self):
        import public_fleet

        cfg = public_sources.load_config()
        fleet_cfg = cfg["fleet"]
        test_cfg = {"fleet": fleet_cfg}
        pages, rep = public_fleet.build_fleet_pages(test_cfg, {})
        self.assertEqual(rep["fleet_source"], "missing_root")
        self.assertIn("public/fleet/low-power-plan.md", pages)
        for key in pages:
            self.assertNotIn("machines/", key)


class TestMissingRootThroughBoxExport(unittest.TestCase):
    """box-export.build_public with the shipped config and no GBRAIN_PUBLIC_ROOT_* env."""

    def test_box_export_build_public_logs_missing_root_without_crash(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "box_export", os.path.join(HERE, "box-export.py")
        )
        box_export = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(box_export)
        saved = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("GBRAIN_PUBLIC_ROOT_")}
        try:
            pages, report = box_export.build_public({"public_projects": True})
        finally:
            os.environ.update(saved)
        self.assertEqual(report["fleet"]["fleet_source"], "missing_root")
        self.assertIn("public missing_root sources=27", public_sources.summary_lines(report))
        self.assertIn("public/fleet/low-power-plan.md", pages)


if __name__ == "__main__":
    unittest.main()
