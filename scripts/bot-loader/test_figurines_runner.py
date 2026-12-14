"""Tests for Bug 1 (runner=None) and Bug 2 (backslash header parsing)."""

import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

# ---------------------------------------------------------------------------
# Import the module under test – adjust the import path to match your project
# ---------------------------------------------------------------------------
import figurines_source
from figurines_source import SmbSource, build_figurines


# ===================================================================
# Helpers
# ===================================================================

def _make_fake_smbclient(tmpdir: str) -> str:
    """Write a small Python script that mimics smbclient and return its path."""
    script = textwrap.dedent(f"""\
        #!{sys.executable}
        import sys, os, re

        args = sys.argv[1:]
        cmd_str = ""
        for i, a in enumerate(args):
            if a == "-c" and i + 1 < len(args):
                cmd_str = args[i + 1]

        # --- recurse ON; ls ---------------------------------------------------
        if "recurse ON; ls" in cmd_str:
            lines = [
                "",
                "\\\\designs",
                "  .                                   D        0  Sun Dec 14 09:00:00 2026",
                "  ..                                  D        0  Sun Dec 14 09:00:00 2026",
                "  design-a                            D        0  Sun Dec 14 09:00:00 2026",
                "",
                "\\\\designs\\\\design-a",
                "  .                                   D        0  Sun Dec 14 09:00:00 2026",
                "  ..                                  D        0  Sun Dec 14 09:00:00 2026",
                "  concept                             D        0  Sun Dec 14 09:00:00 2026",
                "  notes.md                            A      812  Sun Dec 14 09:00:00 2026",
                "",
                "\\\\designs\\\\design-a\\\\concept",
                "  .                                   D        0  Sun Dec 14 09:00:00 2026",
                "  ..                                  D        0  Sun Dec 14 09:00:00 2026",
                "  job.json                            A       99  Sun Dec 14 09:00:00 2026",
                "",
                "                1000000 blocks of size 4096. 500000 blocks available",
            ]
            print("\\n".join(lines))
            sys.exit(0)

        # --- get "remote" "local" ---------------------------------------------
        m = re.search(r'get\\s+"([^"]+)"\\s+"([^"]+)"', cmd_str)
        if m:
            remote_name = m.group(1)
            local_path  = m.group(2)
            if remote_name == "notes.md":
                content = "# Design Notes\\nSome content here.\\n"
            elif remote_name == "job.json":
                content = '{{"job": "concept", "id": 42}}\\n'
            else:
                content = "placeholder\\n"
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            with open(local_path, "w") as f:
                f.write(content)
            sys.exit(0)

        sys.exit(1)
    """)
    script_path = os.path.join(tmpdir, "smbclient")
    with open(script_path, "w") as fh:
        fh.write(script)
    os.chmod(script_path, 0o755)
    return script_path


def _smb_fcfg(smbclient_path: str) -> dict:
    """Return a minimal figurines config for SmbSource."""
    return {
        "source": "smb",
        "smbclient": smbclient_path,
        "host": "fileserver.example",
        "share": "share",
        "path": "designs",
        "username": "svc-user",
        "password_env": "SYNTH_SMB_PASS",
    }


# ===================================================================
# Test 1 – End-to-end with the DEFAULT runner (no runner kwarg)
# ===================================================================

class TestDefaultRunnerEndToEnd(unittest.TestCase):
    """build_figurines called without *runner* must use subprocess.run."""

    def test_end_to_end_default_runner(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_path = _make_fake_smbclient(tmpdir)
            fcfg = _smb_fcfg(fake_path)

            environ = {
                "PATH": tmpdir + os.pathsep + os.environ.get("PATH", ""),
                "SYNTH_SMB_PASS": "synthetic-password",
            }

            files, report = build_figurines(fcfg, environ=environ)

            # No error
            self.assertIsNone(report["error"], msg=f"report error: {report['error']}")

            # Expected files
            self.assertIn("figurines/design-a/notes.md", files)
            self.assertIn("figurines/design-a/concept/job.json", files)
            self.assertIn("figurines/manifest.json", files)

            # Content checks
            self.assertIn(b"Design Notes", files["figurines/design-a/notes.md"])
            self.assertIn(b"concept", files["figurines/design-a/concept/job.json"])


# ===================================================================
# Test 2 – Prove default runner is subprocess.run via patching
# ===================================================================

class TestDefaultRunnerIsSubprocessRun(unittest.TestCase):
    """Patch subprocess.run and confirm it is called when runner is not given."""

    def test_subprocess_run_is_used(self):
        real_run = subprocess.run
        call_log: list = []

        def recording_run(*args, **kwargs):
            call_log.append((args, kwargs))
            return real_run(*args, **kwargs)

        with tempfile.TemporaryDirectory() as tmpdir:
            fake_path = _make_fake_smbclient(tmpdir)
            fcfg = _smb_fcfg(fake_path)

            environ = {
                "PATH": tmpdir + os.pathsep + os.environ.get("PATH", ""),
                "SYNTH_SMB_PASS": "synthetic-password",
            }

            with mock.patch.object(
                figurines_source.subprocess, "run",
                side_effect=recording_run,
            ):
                files, report = build_figurines(fcfg, environ=environ)

            self.assertIsNone(report["error"])
            self.assertGreater(len(call_log), 0,
                               "subprocess.run was never called")


# ===================================================================
# Test 3 – Parser tests for backslash headers (Bug 2)
# ===================================================================

class TestParseLsBackslashHeaders(unittest.TestCase):
    """_parse_ls must correctly handle backslash directory headers."""

    def _make_source(self, path: str) -> SmbSource:
        fcfg = {
            "host": "h",
            "share": "s",
            "path": path,
            "username": "u",
            "password_env": "E",
        }
        return SmbSource(fcfg, runner=lambda *a, **kw: "")

    # --- path "designs" with nested headers ---------------------------------

    def test_path_designs_nested(self):
        src = self._make_source("designs")
        output = (
            "\n"
            "\\designs\n"
            "  .                                   D        0  Sun Dec 14 09:00:00 2026\n"
            "  ..                                  D        0  Sun Dec 14 09:00:00 2026\n"
            "  design-a                            D        0  Sun Dec 14 09:00:00 2026\n"
            "\n"
            "\\designs\\design-a\n"
            "  .                                   D        0  Sun Dec 14 09:00:00 2026\n"
            "  ..                                  D        0  Sun Dec 14 09:00:00 2026\n"
            "  concept                             D        0  Sun Dec 14 09:00:00 2026\n"
            "  notes.md                            A      812  Sun Dec 14 09:00:00 2026\n"
            "\n"
            "\\designs\\design-a\\concept\n"
            "  .                                   D        0  Sun Dec 14 09:00:00 2026\n"
            "  ..                                  D        0  Sun Dec 14 09:00:00 2026\n"
            "  job.json                            A       99  Sun Dec 14 09:00:00 2026\n"
            "\n"
            "                1000000 blocks of size 4096. 500000 blocks available\n"
        )
        results = list(src._parse_ls(output))
        rels = [r for r, _ in results]
        self.assertIn("design-a/notes.md", rels)
        self.assertIn("design-a/concept/job.json", rels)
        # The prefix "designs" must NOT appear in relative paths
        for r in rels:
            self.assertFalse(r.startswith("designs/"),
                             f"prefix 'designs/' leaked into rel path: {r}")

    # --- path "designs/sub" with forward-slash in config --------------------

    def test_path_with_forward_slash(self):
        src = self._make_source("designs/sub")
        output = (
            "\n"
            "\\designs\\sub\n"
            "  .                                   D        0  Sun Dec 14 09:00:00 2026\n"
            "  ..                                  D        0  Sun Dec 14 09:00:00 2026\n"
            "  design-a                            D        0  Sun Dec 14 09:00:00 2026\n"
            "\n"
            "\\designs\\sub\\design-a\\concept\n"
            "  .                                   D        0  Sun Dec 14 09:00:00 2026\n"
            "  ..                                  D        0  Sun Dec 14 09:00:00 2026\n"
            "  job.json                            A       99  Sun Dec 14 09:00:00 2026\n"
            "\n"
            "                1000000 blocks of size 4096. 500000 blocks available\n"
        )
        results = list(src._parse_ls(output))
        rels = [r for r, _ in results]
        self.assertIn("design-a/concept/job.json", rels)
        # Must NOT contain the full prefix
        for r in rels:
            self.assertFalse(r.startswith("designs/sub/"),
                             f"prefix 'designs/sub/' leaked into rel path: {r}")
            self.assertFalse(r.startswith("designs/"),
                             f"prefix 'designs/' leaked into rel path: {r}")

    # --- path "designs" must NOT strip "designsX" ---------------------------

    def test_path_does_not_strip_partial_component(self):
        src = self._make_source("designs")
        output = (
            "\n"
            "\\designsX\n"
            "  .                                   D        0  Sun Dec 14 09:00:00 2026\n"
            "  ..                                  D        0  Sun Dec 14 09:00:00 2026\n"
            "  design-a                            D        0  Sun Dec 14 09:00:00 2026\n"
            "\n"
            "\\designsX\\design-a\n"
            "  .                                   D        0  Sun Dec 14 09:00:00 2026\n"
            "  ..                                  D        0  Sun Dec 14 09:00:00 2026\n"
            "  notes.md                            A      812  Sun Dec 14 09:00:00 2026\n"
            "\n"
            "                1000000 blocks of size 4096. 500000 blocks available\n"
        )
        results = list(src._parse_ls(output))
        rels = [r for r, _ in results]
        # "designsX" is a different folder – it should NOT be stripped
        self.assertIn("designsX/design-a/notes.md", rels)

# ===================================================================
# Test 4 – runner=None explicitly passed (Bug 1 direct)
# ===================================================================

class TestRunnerNoneExplicit(unittest.TestCase):
    """Passing runner=None must not cause TypeError."""

    def test_runner_none_does_not_crash(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_path = _make_fake_smbclient(tmpdir)
            fcfg = _smb_fcfg(fake_path)

            environ = {
                "PATH": tmpdir + os.pathsep + os.environ.get("PATH", ""),
                "SYNTH_SMB_PASS": "synthetic-password",
            }

            # Explicitly pass runner=None – should behave like default
            files, report = build_figurines(fcfg, environ=environ, runner=None)
            self.assertIsNone(report["error"])
            self.assertIn("figurines/design-a/notes.md", files)


if __name__ == "__main__":
    unittest.main()
