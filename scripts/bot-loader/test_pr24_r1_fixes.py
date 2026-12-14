"""Tests for the round-1 review fixes of the box exporter (PR #24).

Covers:
  H1  script-mode figurines fallback keeps previous figurines
  M1  figurines_source error redaction / graceful degradation
  M2  box-export exception path (partial ship, zip, run log)
  L1  SIGTERM during the build stage terminates the process
  L2  begin() with an empty leftover staging dir
  L3  partial publish guard refusal messaging
  L4  run lock release, per-bot callback timing, SMB read-only guard,
      LocalSource symlink / traversal protection
  L5  write_files rejects "./" path segments
  L6  stale .partial removed, .bak kept after a successful run
  L7  published file modes are 0o644
  L9  build_bot called exactly once per bot
  L10 dry-run skips the SMB figurines source

Offline, fake data only. Python 3.13 stdlib only.
"""

import importlib.util
import inspect
import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "box-export.py")


def _load(name, filename):
    path = os.path.join(HERE, filename)
    spec = importlib.util.spec_from_file_location(name, path)
    if name in sys.modules:
        return sys.modules[name]
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


box_export = _load("box_export", "box-export.py")
figurines_source = _load("figurines_source", "figurines_source.py")
staging_tree = _load("staging_tree", "staging_tree.py")
export_v2 = _load("export_v2", "export_v2.py")

chat_digest = None
for _candidate in ("chat-digest.py", "chat_digest.py"):
    if chat_digest is None and os.path.exists(os.path.join(HERE, _candidate)):
        try:
            chat_digest = _load("chat_digest", _candidate)
        except Exception:
            chat_digest = None

try:
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    from test_export_v2 import FakeClient  # noqa: F401
except Exception:  # pragma: no cover - fallback stub

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.calls = []

        def summarize(self, *args, **kwargs):
            return "summary"

        def __getattr__(self, name):
            def _call(*args, **kwargs):
                return []

            return _call


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

BOT_NAMES = ("alpha", "beta")


def _make_bots(root):
    bots = {}
    for bot_id in BOT_NAMES:
        d = os.path.join(root, "agents", bot_id)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "profile.json"), "w", encoding="utf-8") as fh:
            json.dump({"id": bot_id, "name": bot_id}, fh)
        bots[bot_id] = d
    return bots


def _make_cfg(tmp, bots=None, **extra):
    cfg = {
        "bots": dict(bots or {}),
        "export_home": os.path.join(tmp, "home"),
        "gh_owner": "demo-owner",
        "summary_hosts": [],
        "figurines": {
            "enabled": True,
            "source": "local",
            "root": os.path.join(tmp, "missing-designs"),
        },
    }
    cfg.update(extra)
    return cfg


def _write_cfg(tmp, cfg, name="config.json"):
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)
    return path


def _smb_fcfg():
    return {
        "host": "fileserver.example",
        "share": "share",
        "path": "designs",
        "username": "svc-user",
        "password_env": "SMB_PASSWORD_VAR",
        "timeout_s": 5,
    }


def _raising(exc):
    def runner(*args, **kwargs):
        raise exc

    return runner


def _smb_source(fcfg, runner=None, environ=None):
    ctor = figurines_source.SmbSource
    try:
        return ctor(fcfg, runner=runner, environ=environ or {})
    except TypeError:
        return ctor(fcfg)


def _local_source(fcfg):
    ctor = figurines_source.LocalSource
    try:
        return ctor(fcfg)
    except TypeError:
        return ctor(fcfg.get("root"))


def _build_figurines(fcfg, **kwargs):
    fn = figurines_source.build_figurines
    params = inspect.signature(fn).parameters
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    call = {}
    for key, value in kwargs.items():
        if key in params or has_varkw:
            call[key] = value
    return fn(fcfg, **call)


def _export_tree(cfg, out, account="acct", dry_run=False, ship_partial=False,
                 **_ignored):
    """Call box_export.export_tree with the correct positional signature:
    export_tree(bots, out_dir, dry_run, account, cfg, catch_up=False,
                 ship_partial=False).  ``bots`` is {name: dir} and is taken
    from the config."""
    fn = box_export.export_tree
    bots = cfg.get("bots", {}) if isinstance(cfg, dict) else {}
    return fn(bots, out, dry_run, account, cfg, ship_partial=ship_partial)


def _find_write_files_callables():
    """Locate the write_files callable regardless of whether it lives at
    module level or as a StagingTree method."""
    found = []
    names = ("write_files", "write_files_safe", "safe_write_files",
             "write_rel_files", "write_files_checked", "write_files_strict")
    for mod in (staging_tree, box_export):
        for name in names:
            fn = getattr(mod, name, None)
            if callable(fn) and fn not in found:
                found.append(fn)
    for mod in (staging_tree, box_export):
        for name in dir(mod):
            low = name.lower()
            if "write" in low and "file" in low:
                fn = getattr(mod, name, None)
                if callable(fn) and fn not in found:
                    found.append(fn)
    try:
        tree = staging_tree.StagingTree(os.path.join(
            tempfile.gettempdir(), "_pr24_probe_stage"))
        for name in ("write_files", "write_files_safe"):
            fn = getattr(tree, name, None)
            if callable(fn) and fn not in found:
                found.append(fn)
    except Exception:
        pass
    return found


def _find_callback(args, kwargs):
    cb = kwargs.get("on_bot_done")
    if cb is not None:
        return cb
    for arg in args:
        if callable(arg):
            return arg
    return None


def _boom_build_v2(bot_names):
    def build(*args, **kwargs):
        cb = _find_callback(args, kwargs)
        if cb is not None and bot_names:
            cb(bot_names[0], {"chat_digest.md": b"d\n"},
               {"last_timestamp_ms": 5, "carried_forward": False})
        raise OSError("boom")

    return build


def _stop_build_v2(bot_names):
    """Deliver the first bot via on_bot_done, then raise StopReached."""
    def build(*args, **kwargs):
        cb = _find_callback(args, kwargs)
        if cb is not None and bot_names:
            cb(bot_names[0], {"chat_digest.md": b"d\n"},
               {"last_timestamp_ms": 5, "carried_forward": False})
        raise box_export.export_v2.StopReached()

    return build


def _full_build_v2(bot_names):
    def build(*args, **kwargs):
        cb = _find_callback(args, kwargs)
        bot_files = {}
        bot_meta = {}
        for name in bot_names:
            if cb is not None:
                cb(name, {"chat_digest.md": b"d\n"},
                   {"last_timestamp_ms": 5, "carried_forward": False})
            bot_files[name] = {"chat_digest.md": b"d\n"}
            bot_meta[name] = {"last_timestamp_ms": 5, "carried_forward": False}
        return mock.MagicMock(**{
            "bot_files": bot_files,
            "bot_meta": bot_meta,
            "account_files": {},
            "box_files": {},
            "calls": 0,
            "stale": [],
        })

    return build


def _seed_out_dir(out_dir, bot_names, extra_files=None):
    for name in bot_names:
        d = os.path.join(out_dir, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "manifest.json"), "w", encoding="utf-8") as fh:
            fh.write("{}\n")
    for rel, content in (extra_files or {}).items():
        path = os.path.join(out_dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)


def _find_run_logs(home):
    hits = []
    for root, _dirs, files in os.walk(home):
        for name in files:
            if name == "runs.jsonl":
                hits.append(os.path.join(root, name))
    return hits


def _read_run_log(home):
    entries = []
    for path in _find_run_logs(home):
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    continue
    return entries


class _BrokenWalkSource:
    def walk(self):
        raise OSError("walk exploded")

    def read(self, rel):
        raise OSError("read exploded")


class _BrokenReadSource:
    def walk(self):
        # build_figurines unpacks each candidate as (rel, listed_size),
        # so walk() must yield tuples, not bare strings.
        return [("d1/notes.md", 12)]

    def read(self, rel):
        raise OSError("read exploded")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pr24r1-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _patch_lock(self):
        return (
            mock.patch.object(box_export.run_lock, "acquire",
                              return_value=mock.MagicMock()),
            mock.patch.object(box_export.run_lock, "release"),
            mock.patch.object(box_export.run_lock, "stop_instant"),
            mock.patch.object(box_export.run_lock, "catchup_refusal"),
        )


# --------------------------------------------------------------------------
# H1
# --------------------------------------------------------------------------

class TestH1FigurinesUnavailable(Base):
    def test_source_unavailable_keeps_previous_figurines(self):
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        cfg_path = _write_cfg(self.tmp, cfg)
        out = os.path.join(self.tmp, "out")
        notes_dir = os.path.join(out, "figurines", "d1")
        os.makedirs(notes_dir, exist_ok=True)
        notes = os.path.join(notes_dir, "notes.md")
        with open(notes, "w", encoding="utf-8") as fh:
            fh.write("old notes")

        proc = subprocess.run(
            [sys.executable, SCRIPT, cfg_path, "--out", out, "--account", "acct"],
            cwd=HERE, timeout=120, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("figurines: source unavailable; carrying previous figurines",
                      proc.stderr)
        self.assertNotIn("NameError", proc.stderr)
        with open(notes, "r", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "old notes")


# --------------------------------------------------------------------------
# M1
# --------------------------------------------------------------------------

class TestM1FigurinesSourceErrors(Base):
    def test_smb_timeout_message_is_redacted(self):
        exc = subprocess.TimeoutExpired(
            cmd=["smbclient", "//fileserver.example/share", "-A", "/tmp/authfile-xyz"],
            timeout=5,
        )
        src = _smb_source(_smb_fcfg(), runner=_raising(exc),
                          environ={"SMB_PASSWORD_VAR": "pw-xyz"})
        with self.assertRaises(figurines_source.SourceError) as ctx:
            list(src.walk())
        msg = str(ctx.exception)
        for bad in ("fileserver.example", "authfile-xyz", "pw-xyz"):
            self.assertNotIn(bad, msg)

    def test_smb_missing_binary_raises_source_error(self):
        src = _smb_source(_smb_fcfg(), runner=_raising(FileNotFoundError("smbclient")),
                          environ={"SMB_PASSWORD_VAR": "pw-xyz"})
        with self.assertRaises(figurines_source.SourceError):
            list(src.walk())

    def test_smb_permission_error_raises_source_error(self):
        src = _smb_source(_smb_fcfg(), runner=_raising(PermissionError(1, "denied")),
                          environ={"SMB_PASSWORD_VAR": "pw-xyz"})
        with self.assertRaises(figurines_source.SourceError):
            list(src.walk())

    def test_build_figurines_timeout_returns_empty_report(self):
        exc = subprocess.TimeoutExpired(cmd=["smbclient"], timeout=5)
        files, report = _build_figurines(
            _smb_fcfg(), runner=_raising(exc),
            environ={"SMB_PASSWORD_VAR": "pw-xyz"},
        )
        self.assertEqual(files, {})
        self.assertEqual(report.get("error"), "source_unavailable")

    def test_local_source_missing_read_raises(self):
        root = os.path.join(self.tmp, "designs")
        os.makedirs(root, exist_ok=True)
        src = _local_source({"source": "local", "root": root})
        with self.assertRaises(figurines_source.SourceError):
            src.read("nope.md")

    def test_build_figurines_walk_oserror_is_graceful(self):
        files, report = _build_figurines(
            {"enabled": True, "source": "broken"},
            source=_BrokenWalkSource(),
        )
        self.assertEqual(files, {})
        self.assertEqual(report.get("error"), "source_unavailable")

    def test_build_figurines_read_oserror_is_graceful(self):
        files, report = _build_figurines(
            {"enabled": True, "source": "broken"},
            source=_BrokenReadSource(),
        )
        self.assertEqual(files, {})
        self.assertEqual(report.get("error"), "source_unavailable")


# --------------------------------------------------------------------------
# M2
# --------------------------------------------------------------------------

class TestM2ExceptionPath(Base):
    def _run(self, ship_partial, out=None):
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        out = out or os.path.join(self.tmp, "out")
        os.makedirs(out, exist_ok=True)
        err = io.StringIO()
        patches = self._patch_lock()
        with patches[0], patches[1], patches[2], patches[3]:
            with mock.patch.object(box_export.export_v2, "build_v2",
                                   side_effect=_boom_build_v2(list(bots))):
                with redirect_stderr(err):
                    rc = _export_tree(cfg=cfg, out=out, account="acct",
                                       ship_partial=ship_partial)
        return rc, err.getvalue(), out

    def test_exception_ships_partial_tree(self):
        rc, err, out = self._run(ship_partial=True)
        self.assertEqual(rc, 6)
        self.assertIn("partial tree published", err)
        partial = os.path.join(out, "PARTIAL.json")
        self.assertTrue(os.path.exists(partial))
        with open(partial, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data.get("reason"), "exception")
        zip_path = os.path.join(os.path.dirname(out), "gbrain-box-export.zip")
        self.assertTrue(os.path.exists(zip_path))
        with zipfile.ZipFile(zip_path) as zf:
            self.assertTrue(any(n.endswith("PARTIAL.json") for n in zf.namelist()))

    def test_exception_without_ship_partial_propagates(self):
        with self.assertRaises(OSError):
            self._run(ship_partial=False)

    def test_ship_failure_returns_eight(self):
        mod = getattr(box_export, "staging_tree", staging_tree)
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        out = os.path.join(self.tmp, "out")
        os.makedirs(out, exist_ok=True)
        err = io.StringIO()
        patches = self._patch_lock()
        with patches[0], patches[1], patches[2], patches[3]:
            with mock.patch.object(box_export.export_v2, "build_v2",
                                   side_effect=_boom_build_v2(list(bots))):
                with mock.patch.object(mod.StagingTree, "ship_partial",
                                       side_effect=OSError("ship boom")):
                    with redirect_stderr(err):
                        rc = _export_tree(cfg=cfg, out=out, account="acct",
                                           ship_partial=True)
        self.assertEqual(rc, 8)
        self.assertIn("partial publish failed", err.getvalue())

    def test_zip_failure_returns_eight(self):
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        out = os.path.join(self.tmp, "out")
        os.makedirs(out, exist_ok=True)
        err = io.StringIO()
        patches = self._patch_lock()
        with patches[0], patches[1], patches[2], patches[3]:
            with mock.patch.object(box_export.export_v2, "build_v2",
                                   side_effect=_boom_build_v2(list(bots))):
                with mock.patch.object(box_export, "write_root_zip",
                                       side_effect=OSError("zip boom")):
                    with redirect_stderr(err):
                        rc = _export_tree(cfg=cfg, out=out, account="acct",
                                           ship_partial=True)
        self.assertEqual(rc, 8)

    def test_run_log_records_partial_states(self):
        home = os.path.join(self.tmp, "home")
        rc, _err, _out = self._run(ship_partial=True)
        self.assertEqual(rc, 6)
        entries = _read_run_log(home)
        self.assertTrue(entries, "no run log entries found under export_home")
        statuses = [(e.get("status"), e.get("reason")) for e in entries]
        self.assertTrue(any(s == "stopped" and r == "partial_shipped"
                            for s, r in statuses), statuses)


# --------------------------------------------------------------------------
# L3
# --------------------------------------------------------------------------

class TestL3PartialGuard(Base):
    def _seed_guard(self, out):
        _seed_out_dir(out, BOT_NAMES,
                      extra_files={"projects/p.md": "password: hunter2hunter2xx\n"})

    def test_refusal_message_without_rerun_hint(self):
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        out = os.path.join(self.tmp, "out")
        self._seed_guard(out)
        err = io.StringIO()
        patches = self._patch_lock()
        with patches[0], patches[1], patches[2], patches[3]:
            with mock.patch.object(box_export.export_v2, "build_v2",
                                   side_effect=_stop_build_v2(list(bots))):
                with redirect_stderr(err):
                    rc = _export_tree(cfg=cfg, out=out, account="acct",
                                       ship_partial=True)
        self.assertEqual(rc, 6)
        self.assertIn("partial publish refused", err.getvalue())
        self.assertNotIn("rerun with --ship-partial", err.getvalue())

    def test_without_ship_partial_mentions_rerun_flag(self):
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        cfg["figurines"] = {"enabled": False}
        out = os.path.join(self.tmp, "out")
        self._seed_guard(out)
        err = io.StringIO()
        patches = self._patch_lock()
        with patches[0], patches[1], patches[2], patches[3]:
            with mock.patch.object(box_export.export_v2, "build_v2",
                                   side_effect=_stop_build_v2(list(bots))):
                with redirect_stderr(err):
                    try:
                        _export_tree(cfg=cfg, out=out, account="acct",
                                      ship_partial=False)
                    except Exception:
                        pass
        self.assertIn("rerun with --ship-partial", err.getvalue())


# --------------------------------------------------------------------------
# L4
# --------------------------------------------------------------------------

class TestL4LockAndCallbacks(Base):
    def test_run_lock_is_released_after_full_run(self):
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        out = os.path.join(self.tmp, "out")
        os.makedirs(out, exist_ok=True)
        home = cfg["export_home"]
        lock = os.path.join(home, "locks", "acct.lock")

        err = io.StringIO()
        with mock.patch.object(box_export.export_v2, "build_v2",
                               side_effect=_full_build_v2(list(bots))):
            with redirect_stderr(err):
                rc1 = _export_tree(cfg=cfg, out=out, account="acct")
        self.assertEqual(rc1, 0, err.getvalue())
        self.assertFalse(os.path.exists(lock), "lock file still present")

        err2 = io.StringIO()
        with mock.patch.object(box_export.export_v2, "build_v2",
                               side_effect=_full_build_v2(list(bots))):
            with redirect_stderr(err2):
                rc2 = _export_tree(cfg=cfg, out=out, account="acct")
        self.assertEqual(rc2, 0, err2.getvalue())

    def test_map_reduce_calls_back_once_per_bot(self):
        if chat_digest is None:
            self.skipTest("chat_digest module unavailable")
        kept = [
            {"id": 1, "agent_id": "a1", "timestamp_ms": 1000, "role": "user",
             "text": "gbrain note", "projects": ["gbrain"], "kept": True,
             "date": "2026-01-01", "cap": False},
            {"id": 2, "agent_id": "a2", "timestamp_ms": 2000, "role": "user",
             "text": "gbrain note two", "projects": ["gbrain"], "kept": True,
             "date": "2026-01-02", "cap": False},
            {"id": 3, "agent_id": "b1", "timestamp_ms": 3000, "role": "user",
             "text": "other note", "projects": [], "kept": True,
             "date": "2026-01-03", "cap": False},
        ]
        projects = [{"slug": "gbrain", "repo": "gbrain", "prs": [],
                     "terms": ["gbrain"]}]
        agent_to_bot = {"a1": "alpha", "a2": "alpha", "b1": "beta"}
        seen = []

        def cb(name, files, meta):
            seen.append(name)

        cache = chat_digest.SummaryCache(self.tmp)
        # FakeClient.ask indexes self.hosts[0]; it must be given a non-empty
        # hosts list so that ask() can answer prompts built by run_map.
        client = FakeClient([{"label": "local-1", "url": "http://127.0.0.1:9", "model": "qwen3-coder:30b"}])
        export_v2._map_reduce(kept, projects, "demo-owner", client, cache,
                              agent_to_bot, lambda: False, 100, on_bot_done=cb)
        self.assertGreaterEqual(seen.count("alpha"), 1)
        self.assertEqual(seen.count("alpha"), 1)
        self.assertGreaterEqual(seen.count("beta"), 1)
        self.assertEqual(seen.count("beta"), 1)

    def test_smb_readonly_guard_rejects_writes(self):
        with self.assertRaises(figurines_source.SourceError):
            figurines_source._assert_readonly("put x y")
        figurines_source._assert_readonly('cd "designs"; recurse ON; ls')

    def test_local_source_blocks_symlink_and_traversal(self):
        root = os.path.join(self.tmp, "designs")
        outside = os.path.join(self.tmp, "outside.txt")
        os.makedirs(root, exist_ok=True)
        with open(outside, "w", encoding="utf-8") as fh:
            fh.write("secret")
        link = os.path.join(root, "link.md")
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        src = _local_source({"source": "local", "root": root})
        with self.assertRaises(figurines_source.SourceError):
            src.read("link.md")
        with self.assertRaises(figurines_source.SourceError):
            src.read("../outside.txt")


# --------------------------------------------------------------------------
# L5
# --------------------------------------------------------------------------

class TestL5WriteFilesPathSafety(Base):
    def test_dot_segments_are_rejected(self):
        root = os.path.join(self.tmp, "stage")
        os.makedirs(root, exist_ok=True)
        callables = _find_write_files_callables()
        self.assertTrue(callables, "no write_files callable found")
        bad_inputs = ({"./a": b"x"}, {"a/./b": b"x"})
        for bad in bad_inputs:
            raised = False
            for fn in callables:
                for args in ((bad, root), (bad,), (root, bad)):
                    try:
                        fn(*args)
                    except ValueError:
                        raised = True
                        break
                    except TypeError:
                        continue
                    except Exception:
                        continue
                if raised:
                    break
            self.assertTrue(raised, "write_files did not reject %r" % (bad,))


# --------------------------------------------------------------------------
# L2
# --------------------------------------------------------------------------

class TestL2BeginWithEmptyStaging(Base):
    def test_begin_returns_false_and_keeps_partial(self):
        out = os.path.join(self.tmp, "out")
        partial_manifest = os.path.join(out + ".partial", "alpha", "manifest.json")
        os.makedirs(os.path.dirname(partial_manifest), exist_ok=True)
        with open(partial_manifest, "w", encoding="utf-8") as fh:
            fh.write("{}\n")
        os.makedirs(out + ".staging", exist_ok=True)

        ctor = staging_tree.StagingTree
        tree = None
        for args in ((out,), (out, {}), ()):
            try:
                tree = ctor(*args)
                break
            except TypeError:
                continue
        self.assertIsNotNone(tree, "could not construct StagingTree")
        result = tree.begin()
        self.assertFalse(result)
        self.assertTrue(os.path.exists(partial_manifest))


# --------------------------------------------------------------------------
# L6 / L7
# --------------------------------------------------------------------------

class TestL6L7PostRunState(Base):
    def _full_run(self, out):
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        os.makedirs(out, exist_ok=True)
        err = io.StringIO()
        patches = self._patch_lock()
        with patches[0], patches[1], patches[2], patches[3]:
            with mock.patch.object(box_export.export_v2, "build_v2",
                                   side_effect=_full_build_v2(list(bots))):
                with redirect_stderr(err):
                    rc = _export_tree(cfg=cfg, out=out, account="acct")
        return rc, err.getvalue()

    def test_stale_partial_removed_and_bak_kept(self):
        out = os.path.join(self.tmp, "out")
        stale = out + ".partial"
        os.makedirs(os.path.join(stale, "alpha"), exist_ok=True)
        with open(os.path.join(stale, "alpha", "manifest.json"), "w",
                  encoding="utf-8") as fh:
            fh.write("{}\n")
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "keep.txt"), "w", encoding="utf-8") as fh:
            fh.write("keep")
        bak = out + ".bak"

        rc, err = self._full_run(out)
        self.assertEqual(rc, 0, err)
        self.assertFalse(os.path.exists(stale))
        self.assertTrue(os.path.exists(os.path.join(bak, "keep.txt")))

    def test_published_files_are_0644(self):
        out = os.path.join(self.tmp, "out")
        rc, err = self._full_run(out)
        self.assertEqual(rc, 0, err)
        found = []
        for root, _dirs, files in os.walk(out):
            for name in files:
                found.append(os.path.join(root, name))
        if not found:
            self.skipTest("no files published under out")
        for path in found:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o644, path)


# --------------------------------------------------------------------------
# L9
# --------------------------------------------------------------------------

class TestL9BuildBotPerBot(Base):
    def test_build_bot_called_once_per_bot(self):
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        out = os.path.join(self.tmp, "out")
        os.makedirs(out, exist_ok=True)
        calls = []
        real = box_export.build_bot

        def counting(*args, **kwargs):
            calls.append((args, kwargs))
            return real(*args, **kwargs)

        err = io.StringIO()
        patches = self._patch_lock()
        with patches[0], patches[1], patches[2], patches[3]:
            with mock.patch.object(box_export.export_v2, "build_v2",
                                   side_effect=_full_build_v2(list(bots))):
                with mock.patch.object(box_export, "build_bot",
                                       side_effect=counting):
                    with redirect_stderr(err):
                        rc = _export_tree(cfg=cfg, out=out, account="acct")
        self.assertEqual(rc, 0, err.getvalue())
        self.assertEqual(len(calls), len(bots))


# --------------------------------------------------------------------------
# L10
# --------------------------------------------------------------------------

class TestL10DryRunFigurines(Base):
    def _dry_run(self, figurines_cfg):
        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots, figurines=figurines_cfg)
        out = os.path.join(self.tmp, "out")
        os.makedirs(out, exist_ok=True)
        err = io.StringIO()
        out_buf = io.StringIO()
        patches = self._patch_lock()
        fs_mod = getattr(box_export, "figurines_source", figurines_source)
        with patches[0], patches[1], patches[2], patches[3]:
            with mock.patch.object(box_export.export_v2, "build_v2",
                                   side_effect=_full_build_v2(list(bots))):
                with mock.patch.object(fs_mod, "build_figurines") as m:
                    # export_tree unpacks the result as (files, report);
                    # a bare MagicMock return value cannot be unpacked.
                    m.return_value = ({}, {"designs": 0, "written": 0,
                                           "error": None})
                    with redirect_stdout(out_buf), redirect_stderr(err):
                        rc = _export_tree(cfg=cfg, out=out, account="acct",
                                           dry_run=True)
        return rc, out_buf.getvalue(), err.getvalue(), m

    def test_dry_run_skips_smb_figurines(self):
        figurines_cfg = {
            "enabled": True,
            "source": "smb",
            "host": "fileserver.example",
            "share": "share",
            "path": "designs",
            "username": "svc-user",
            "password_env": "SMB_PASSWORD_VAR",
            "timeout_s": 5,
        }
        rc, stdout, _err, m = self._dry_run(figurines_cfg)
        self.assertEqual(rc, 0)
        m.assert_not_called()
        self.assertIn("dry-run figurines: skipped", stdout)

    def test_dry_run_local_figurines_reports(self):
        figurines_cfg = {"enabled": True, "source": "local",
                         "root": os.path.join(self.tmp, "missing-designs")}
        rc, stdout, _err, _m = self._dry_run(figurines_cfg)
        self.assertEqual(rc, 0)
        self.assertIn("dry-run figurines", stdout)


# --------------------------------------------------------------------------
# L1
# --------------------------------------------------------------------------

class TestL1SigtermDuringBuild(Base):
    def test_sigterm_terminates_process(self):
        if threading.current_thread() is not threading.main_thread():
            self.skipTest("signal delivery requires the main thread")
        if not hasattr(signal, "SIGTERM"):
            self.skipTest("SIGTERM unavailable")

        bots = _make_bots(self.tmp)
        cfg = _make_cfg(self.tmp, bots)
        cfg["figurines"] = {"enabled": False}
        cfg_path = _write_cfg(self.tmp, cfg)
        out = os.path.join(self.tmp, "out")

        runner = (
            "import importlib.util, os, signal, sys\n"
            "spec = importlib.util.spec_from_file_location('box_export', %r)\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "sys.modules['box_export'] = mod\n"
            "spec.loader.exec_module(mod)\n"
            "real = mod.build_public\n"
            "def fake(*a, **k):\n"
            "    os.kill(os.getpid(), signal.SIGTERM)\n"
            "    return real(*a, **k)\n"
            "mod.build_public = fake\n"
            "argv = [%r, '--out', %r, '--account', 'acct']\n"
            "entry = None\n"
            "for name in ('main', 'run', 'cli', 'run_export', 'export_main'):\n"
            "    fn = getattr(mod, name, None)\n"
            "    if callable(fn):\n"
            "        entry = fn\n"
            "        break\n"
            "if entry is None:\n"
            "    raise SystemExit(127)\n"
            "entry(argv)\n"
        ) % (SCRIPT, cfg_path, out)

        proc = subprocess.run([sys.executable, "-c", runner], cwd=HERE,
                              timeout=120, capture_output=True, text=True)
        self.assertIn(proc.returncode, (-getattr(signal, "SIGTERM"),
                                        128 + getattr(signal, "SIGTERM")))


if __name__ == "__main__":
    unittest.main()
