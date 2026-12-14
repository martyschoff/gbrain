"""Tests for figurines_source."""

import hashlib
import json
import os
import stat
import tempfile
import unittest

from figurines_source import (
    SourceError,
    LocalSource,
    SmbSource,
    build_figurines,
    load_config,
    summary_lines,
)
from secret_rules import secret_name, secret_content
from export_deny import denied_name, denied_content
from line_drop import apply_line_drop


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write(path: str, content: str | bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(content, bytes) else "w"
    with open(path, mode) as fh:
        fh.write(content)


def _base_cfg(**overrides) -> dict:
    cfg = {
        "enabled": True,
        "source": "local",
        "root": "/tmp/fake-root",
    }
    cfg.update(overrides)
    return {"figurines": cfg}


def _smb_cfg(**overrides) -> dict:
    cfg = {
        "enabled": True,
        "source": "smb",
        "host": "fileserver.example",
        "share": "share",
        "path": "designs",
        "username": "svc-user",
        "password_env": "SMB_PASSWORD_VAR",
    }
    cfg.update(overrides)
    return {"figurines": cfg}


def _fake_runner_factory(stdout="", stderr="", returncode=0):
    """Return a runner callable that produces a fixed result."""

    class _Result:
        pass

    def runner(argv, **kwargs):
        r = _Result()
        r.returncode = returncode
        r.stdout = stdout
        r.stderr = stderr
        return r

    return runner


def _smb_ls_output() -> str:
    """Sample smbclient 'recurse ON; ls' output."""
    return (
        "\n"
        "\\design-a\n"
        "  .                                   D        0  Sun Dec 14 09:00:00 2026\n"
        "  ..                                  D        0  Sun Dec 14 09:00:00 2026\n"
        "  concept                             D        0  Sun Dec 14 09:00:00 2026\n"
        "  notes.md                            A      812  Sun Dec 14 09:00:00 2026\n"
        "  my model.stl                        A  1048576  Sun Dec 14 09:00:00 2026\n"
        "\n"
        "\\design-a\\concept\n"
        "  .                                   D        0  Sun Dec 14 09:00:00 2026\n"
        "  ..                                  D        0  Sun Dec 14 09:00:00 2026\n"
        "  job.json                            A       99  Sun Dec 14 09:00:00 2026\n"
        "\n"
        "                1000000 blocks of size 4096. 500000 blocks available\n"
    )


# ---------------------------------------------------------------------------
# FakeSource for build_figurines tests
# ---------------------------------------------------------------------------


class FakeSource:
    """In-memory source for testing build_figurines."""

    def __init__(self, files: dict[str, bytes]):
        self._files = files

    def walk(self):
        for rel in sorted(self._files):
            yield rel, len(self._files[rel])

    def read(self, rel: str) -> bytes:
        return self._files[rel]


class ErrorSource:
    """Source that always raises SourceError."""

    def walk(self):
        raise SourceError("boom")

    def read(self, rel):
        raise SourceError("boom")


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestLoadConfig(unittest.TestCase):

    def test_absent_returns_none(self):
        self.assertIsNone(load_config({}))

    def test_disabled_returns_none(self):
        self.assertIsNone(load_config({"figurines": {"enabled": False}}))

    def test_bad_source_raises(self):
        with self.assertRaises(ValueError):
            load_config({"figurines": {"enabled": True, "source": "ftp"}})

    def test_missing_root_raises(self):
        with self.assertRaises(ValueError):
            load_config({"figurines": {"enabled": True, "source": "local"}})

    def test_clamps_limits(self):
        cfg = _base_cfg(
            max_file_bytes=999999,
            max_total_bytes=999999,
            max_files=9999,
            max_depth=99,
            timeout_s=9999,
        )
        result = load_config(cfg)
        self.assertIsNotNone(result)
        self.assertEqual(result["max_file_bytes"], 262144)
        self.assertEqual(result["max_total_bytes"], 393216)
        self.assertEqual(result["max_files"], 500)
        self.assertEqual(result["max_depth"], 6)
        self.assertEqual(result["timeout_s"], 300)

    def test_valid_local(self):
        result = load_config(_base_cfg())
        self.assertIsNotNone(result)
        self.assertEqual(result["source"], "local")


class TestLocalSource(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def test_walk_finds_files(self):
        _write(os.path.join(self.tmpdir, "a", "b.txt"), "hello")
        src = LocalSource(self.tmpdir)
        results = list(src.walk())
        self.assertIn(("a/b.txt", 5), results)

    def test_skips_symlinks(self):
        _write(os.path.join(self.tmpdir, "real.txt"), "data")
        link = os.path.join(self.tmpdir, "link.txt")
        os.symlink(os.path.join(self.tmpdir, "real.txt"), link)
        src = LocalSource(self.tmpdir)
        rels = [r for r, _ in src.walk()]
        self.assertIn("real.txt", rels)
        self.assertNotIn("link.txt", rels)

    def test_read_returns_bytes(self):
        _write(os.path.join(self.tmpdir, "f.md"), "content")
        src = LocalSource(self.tmpdir)
        self.assertEqual(src.read("f.md"), b"content")


class TestSmbSourceWalk(unittest.TestCase):

    def test_parses_ls_output(self):
        runner = _fake_runner_factory(stdout=_smb_ls_output())
        src = SmbSource(
            {
                "host": "fileserver.example",
                "share": "share",
                "path": "designs",
                "username": "svc-user",
                "password_env": "SMB_PASSWORD_VAR",
            },
            runner=runner,
            environ={"SMB_PASSWORD_VAR": "s3cret-value-xyz"},
        )
        results = list(src.walk())
        rels = {r for r, _ in results}
        self.assertIn("design-a/notes.md", rels)
        self.assertIn("design-a/concept/job.json", rels)
        # .stl should be skipped (not a directory, but it is a file)
        # Actually .stl is a file so it appears in walk; filtering is in build_figurines
        self.assertIn("design-a/my model.stl", rels)

    def test_password_not_in_argv(self):
        captured_argv = []

        def runner(argv, **kwargs):
            captured_argv.extend(argv)
            class R:
                returncode = 0
                stdout = ""
                stderr = ""
            return R()

        src = SmbSource(
            {
                "host": "fileserver.example",
                "share": "share",
                "path": "designs",
                "username": "svc-user",
                "password_env": "SMB_PASSWORD_VAR",
            },
            runner=runner,
            environ={"SMB_PASSWORD_VAR": "s3cret-value-xyz"},
        )
        list(src.walk())
        for arg in captured_argv:
            self.assertNotIn("s3cret-value-xyz", arg)

    def test_password_scrubbed_from_error(self):
        runner = _fake_runner_factory(
            stderr="NT_STATUS_ACCESS_DENIED for s3cret-value-xyz on fileserver.example",
            returncode=1,
        )
        src = SmbSource(
            {
                "host": "fileserver.example",
                "share": "share",
                "path": "designs",
                "username": "svc-user",
                "password_env": "SMB_PASSWORD_VAR",
            },
            runner=runner,
            environ={"SMB_PASSWORD_VAR": "s3cret-value-xyz"},
        )
        with self.assertRaises(SourceError) as ctx:
            list(src.walk())
        msg = str(ctx.exception)
        self.assertNotIn("s3cret-value-xyz", msg)
        self.assertNotIn("fileserver.example", msg)

    def test_missing_env_raises(self):
        runner = _fake_runner_factory()
        src = SmbSource(
            {
                "host": "fileserver.example",
                "share": "share",
                "path": "designs",
                "username": "svc-user",
                "password_env": "SMB_PASSWORD_VAR",
            },
            runner=runner,
            environ={},
        )
        with self.assertRaises(SourceError) as ctx:
            list(src.walk())
        self.assertIn("credentials unavailable", str(ctx.exception))

    def test_read_only_assertion(self):
        from figurines_source import _assert_readonly
        with self.assertRaises(SourceError):
            _assert_readonly("del foo")
        with self.assertRaises(SourceError):
            _assert_readonly("rm bar")
        # Valid verbs should not raise
        _assert_readonly('cd "designs"; recurse ON; ls')
        _assert_readonly('cd "designs"; get "f.md" "/tmp/f.md"')

    def test_auth_file_removed(self):
        auth_paths = []
        original_mkstemp = tempfile.mkstemp

        def tracking_mkstemp(*args, **kwargs):
            fd, path = original_mkstemp(*args, **kwargs)
            auth_paths.append(path)
            return fd, path

        import figurines_source
        old = figurines_source.tempfile.mkstemp
        figurines_source.tempfile.mkstemp = tracking_mkstemp
        try:
            runner = _fake_runner_factory(stdout="")
            src = SmbSource(
                {
                    "host": "fileserver.example",
                    "share": "share",
                    "path": "designs",
                    "username": "svc-user",
                    "password_env": "SMB_PASSWORD_VAR",
                },
                runner=runner,
                environ={"SMB_PASSWORD_VAR": "s3cret-value-xyz"},
            )
            list(src.walk())
        finally:
            figurines_source.tempfile.mkstemp = old

        self.assertTrue(len(auth_paths) > 0)
        for p in auth_paths:
            self.assertFalse(os.path.exists(p), f"auth file {p} was not removed")

    def test_config_driven_path(self):
        """Two different configs produce commands with each config's own path."""
        commands_seen = []

        def runner(argv, **kwargs):
            commands_seen.append(argv[-1])  # -c argument is last
            class R:
                returncode = 0
                stdout = ""
                stderr = ""
            return R()

        for path in ("alpha", "beta"):
            src = SmbSource(
                {
                    "host": "fileserver.example",
                    "share": "share",
                    "path": path,
                    "username": "svc-user",
                    "password_env": "SMB_PASSWORD_VAR",
                },
                runner=runner,
                environ={"SMB_PASSWORD_VAR": "s3cret-value-xyz"},
            )
            list(src.walk())

        self.assertTrue(any("alpha" in c for c in commands_seen))
        self.assertTrue(any("beta" in c for c in commands_seen))


class TestBuildFigurines(unittest.TestCase):

    def _cfg(self, **kw):
        base = {
            "max_depth": 4,
            "max_file_bytes": 65536,
            "max_total_bytes": 196608,
            "max_files": 200,
            "extensions": [".md", ".txt", ".json"],
        }
        base.update(kw)
        return base

    def test_allowlist_filters(self):
        files = {
            "d1/a.md": b"# hi",
            "d1/b.txt": b"hello",
            "d1/c.json": b"{}",
            "d1/d.png": b"\x89PNG",
            "d1/e.stl": b"solid",
            "d1/f.3mf": b"zip",
            "d1/g.jpg": b"\xff\xd8",
            "d1/h.py": b"print()",
            "d1/.keep": b"",
            "d1/noext": b"data",
        }
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        keys = set(result.keys())
        self.assertIn("figurines/d1/a.md", keys)
        self.assertIn("figurines/d1/b.txt", keys)
        self.assertIn("figurines/d1/c.json", keys)
        self.assertNotIn("figurines/d1/d.png", keys)
        self.assertNotIn("figurines/d1/e.stl", keys)
        self.assertNotIn("figurines/d1/f.3mf", keys)
        self.assertNotIn("figurines/d1/g.jpg", keys)
        self.assertNotIn("figurines/d1/h.py", keys)
        self.assertNotIn("figurines/d1/.keep", keys)
        self.assertNotIn("figurines/d1/noext", keys)

    def test_uppercase_extension_accepted(self):
        files = {"d1/NOTE.MD": b"# upper"}
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        self.assertIn("figurines/d1/NOTE.MD", result)

    def test_nested_folders_kept(self):
        files = {"d1/concept/notes.md": b"deep"}
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        self.assertIn("figurines/d1/concept/notes.md", result)

    def test_oversized_skipped(self):
        big = b"x" * 1000
        files = {"d1/big.txt": big}
        result, report = build_figurines(
            self._cfg(max_file_bytes=500), source=FakeSource(files)
        )
        self.assertNotIn("figurines/d1/big.txt", result)
        self.assertEqual(report["skipped_size"], 1)

    def test_non_utf8_skipped(self):
        files = {"d1/bad.txt": b"\xff\xfe\xfd"}
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        self.assertNotIn("figurines/d1/bad.txt", result)
        self.assertEqual(report["skipped_decode"], 1)

    def test_nul_skipped(self):
        files = {"d1/nul.txt": b"hello\x00world"}
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        self.assertNotIn("figurines/d1/nul.txt", result)
        self.assertEqual(report["skipped_decode"], 1)

    def test_dotdot_component_skipped(self):
        files = {"d1/../etc/passwd": b"nope"}
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        self.assertEqual(report["skipped_name"], 1)

    def test_backslash_in_name_skipped(self):
        files = {"d1/a\\b.txt": b"nope"}
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        self.assertEqual(report["skipped_name"], 1)

    def test_depth_cap(self):
        deep = "d1/" + "/".join(f"l{i}" for i in range(10)) + "/f.txt"
        files = {deep: b"deep"}
        result, report = build_figurines(
            self._cfg(max_depth=2), source=FakeSource(files)
        )
        self.assertEqual(report["skipped_depth"], 1)

    def test_total_cap_deterministic(self):
        files = {f"d1/f{i:03d}.txt": b"x" * 100 for i in range(10)}
        result, report = build_figurines(
            self._cfg(max_files=3, max_total_bytes=999999),
            source=FakeSource(files),
        )
        written = [k for k in result if k != "figurines/manifest.json"]
        self.assertEqual(len(written), 3)
        # Deterministic: sorted by rel, so f000, f001, f002
        self.assertIn("figurines/d1/f000.txt", result)
        self.assertIn("figurines/d1/f001.txt", result)
        self.assertIn("figurines/d1/f002.txt", result)
        self.assertEqual(report["skipped_cap"], 7)

    def test_secret_name_skipped(self):
        files = {"d1/.env": b"KEY=val"}
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        # .env has no allowed extension so it would be skipped by ext first
        # Let's use a name that has .txt extension but is denied
        files2 = {"d1/credentials.txt": b"KEY=val"}
        result2, report2 = build_figurines(self._cfg(), source=FakeSource(files2))
        # Check if denied_name catches it
        self.assertNotIn("figurines/d1/credentials.txt", result2)
        self.assertEqual(report2["skipped_secret"], 1)

    def test_secret_content_line_dropped(self):
        sample = "line1\n" + "pass" + "word: hunter2hunter2xx\nline3\n"
        files = {"d1/notes.txt": sample.encode("utf-8")}
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        self.assertIn("figurines/d1/notes.txt", result)
        self.assertGreater(report["lines_dropped"], 0)
        text = result["figurines/d1/notes.txt"].decode("utf-8")
        self.assertNotIn("hunter2hunter2xx", text)
        self.assertIn("line1", text)
        self.assertIn("line3", text)

    def test_secret_content_all_dropped(self):
        sample = "pass" + "word: hunter2hunter2xx\n"
        files = {"d1/only.txt": sample.encode("utf-8")}
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        self.assertNotIn("figurines/d1/only.txt", result)
        self.assertEqual(report["skipped_secret"], 1)

    def test_manifest_contents(self):
        content = b"hello world"
        files = {"d1/a.txt": content}
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        manifest_key = "figurines/manifest.json"
        self.assertIn(manifest_key, result)
        manifest = json.loads(result[manifest_key])
        self.assertEqual(manifest["version"], 1)
        self.assertIn("d1", manifest["designs"])
        self.assertEqual(manifest["file_count"], 1)
        self.assertEqual(manifest["byte_count"], len(content))
        entry = manifest["designs"]["d1"]["files"]["a.txt"]
        self.assertEqual(entry["size"], len(content))
        self.assertEqual(entry["sha256"], hashlib.sha256(content).hexdigest())

    def test_source_error_returns_empty(self):
        result, report = build_figurines(self._cfg(), source=ErrorSource())
        self.assertEqual(result, {})
        self.assertEqual(report["error"], "source_unavailable")

    def test_no_sensitive_strings_in_output(self):
        files = {"d1/a.txt": b"safe content"}
        cfg = dict(self._cfg(), path="zz-path-marker", share="zz-share-marker")
        result, report = build_figurines(cfg, source=FakeSource(files))
        all_text = b" ".join(result.values()).decode("utf-8", errors="replace")
        for sensitive in ("fileserver.example", "zz-path-marker", "zz-share-marker",
                          "svc-user", "SMB_PASSWORD_VAR"):
            self.assertNotIn(sensitive, all_text)

    def test_summary_lines(self):
        report = {
            "designs": 3, "written": 5,
            "skipped_name": 2, "skipped_depth": 1,
            "skipped_ext": 4, "skipped_size": 1,
            "skipped_secret": 3, "skipped_decode": 1,
            "skipped_cap": 1, "lines_dropped": 0, "error": None,
        }
        lines = summary_lines(report)
        self.assertEqual(len(lines), 1)
        self.assertIn("designs=3", lines[0])
        self.assertIn("written=5", lines[0])
        self.assertIn("skipped=13", lines[0])
        self.assertNotIn("error=", lines[0])

    def test_summary_lines_with_error(self):
        report = {
            "designs": 0, "written": 0,
            "skipped_name": 0, "skipped_depth": 0,
            "skipped_ext": 0, "skipped_size": 0,
            "skipped_secret": 0, "skipped_decode": 0,
            "skipped_cap": 0, "lines_dropped": 0,
            "error": "source_unavailable",
        }
        lines = summary_lines(report)
        self.assertIn("error=source_unavailable", lines[0])

    def test_symlink_skipped_in_local_source(self):
        tmpdir = tempfile.mkdtemp()
        _write(os.path.join(tmpdir, "d1", "real.txt"), "data")
        os.symlink(
            os.path.join(tmpdir, "d1", "real.txt"),
            os.path.join(tmpdir, "d1", "link.txt"),
        )
        src = LocalSource(tmpdir)
        result, report = build_figurines(self._cfg(), source=src)
        keys = [k for k in result if k != "figurines/manifest.json"]
        self.assertIn("figurines/d1/real.txt", keys)
        self.assertNotIn("figurines/d1/link.txt", keys)

    def test_design_name_validation(self):
        files = {
            "-bad/a.txt": b"no",       # starts with -
            "good/a.txt": b"yes",
        }
        result, report = build_figurines(self._cfg(), source=FakeSource(files))
        self.assertNotIn("figurines/-bad/a.txt", result)
        self.assertIn("figurines/good/a.txt", result)
        self.assertEqual(report["skipped_name"], 1)


if __name__ == "__main__":
    unittest.main()
